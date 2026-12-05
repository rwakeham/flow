"""
Custom spending reports: a spec (what to total, how to group it, over which months, as which chart)
that code turns into a table and a chart. The Assistant writes specs (ask_proposals ``show_report``)
and never the numbers; Cards → Insights → Your reports runs each saved spec over the current data,
so a report with a relative period ("the last 6 full months") rolls forward.

The measure is card net spend (card_analytics.spend_rows: purchases with refunds netted, benefit
credits, card fees), spend-positive, by charge date. Pure: no database.

A spec is someone else's data once it is stored (it travels in backups) or sent from a browser:
``Spec.from_json`` rebuilds it from known keys, enums and bounded values and ignores the rest.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

import card_analytics

GROUP_BY = ("none", "category", "subcategory", "detail", "merchant", "card")
COLUMNS = ("months", "periods", "total")
CHARTS = ("bar", "stacked", "line", "none")
MAX_MONTHS = 36
MAX_FILTER = 12
MAX_TOP = 25
DEFAULT_TOP = 10
MAX_TITLE = 80
MAX_NAME = 120
OTHER = "Everything else"
GAP_DAYS = 7                   # coverage gaps shorter than this are not worth a note
TOTAL = "Total"
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


class ReportError(ValueError):
    """A spec that can't be run; the message says what to change."""


def _line(v, cap: int) -> str:
    return " ".join(str(v or "").split())[:cap]


def _int(v, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
        raise ReportError(f"{what} must be a whole number from {lo} to {hi}.")
    v = int(v)
    if not lo <= v <= hi:
        raise ReportError(f"{what} must be from {lo} to {hi}.")
    return v


def _month(s: str, what: str) -> tuple[int, int]:
    m = _MONTH_RE.match(s or "")
    if not m or not 1 <= int(m.group(2)) <= 12 or int(m.group(1)) < 1900:
        raise ReportError(f"{what} must be a month written YYYY-MM.")
    return int(m.group(1)), int(m.group(2))


def month_add(ym: tuple[int, int], k: int) -> tuple[int, int]:
    n = ym[0] * 12 + (ym[1] - 1) + k
    return n // 12, n % 12 + 1


def _span(a: tuple[int, int], b: tuple[int, int]) -> int:
    """Months from a to b, both included."""
    return (b[0] * 12 + b[1]) - (a[0] * 12 + a[1]) + 1


def _first_day(ym: tuple[int, int]) -> date:
    return date(ym[0], ym[1], 1)


def _last_day(ym: tuple[int, int]) -> date:
    return _first_day(month_add(ym, 1)) - timedelta(days=1)


def month_label(ym: tuple[int, int]) -> str:
    return _first_day(ym).strftime("%b %Y")


def range_label(a: tuple[int, int], b: tuple[int, int]) -> str:
    if a == b:
        return month_label(a)
    if a[0] == b[0]:
        return f"{_first_day(a).strftime('%b')}–{month_label(b)}"
    return f"{month_label(a)}–{month_label(b)}"


@dataclass(frozen=True)
class Spec:
    title: str
    group_by: str = "category"
    columns: str = "months"
    months: int = 6
    include_current: bool = False      # a relative period ends with this month (True) or the last full one
    start: str = ""                    # "YYYY-MM": with end, a fixed range instead of the last N months
    end: str = ""
    categories: tuple[tuple[str, str, str], ...] = ()   # (l1, l2 or "", l3 or "")
    merchants: tuple[str, ...] = ()    # canonical merchant or parent brand names
    cards: tuple[int, ...] = ()        # card account ids; empty = every card
    top: int = DEFAULT_TOP
    chart: str = "bar"

    @classmethod
    def from_json(cls, d) -> "Spec":
        if not isinstance(d, dict):
            raise ReportError("A report spec must be an object.")
        title = _line(d.get("title"), MAX_TITLE + 1)
        if not title or len(title) > MAX_TITLE:
            raise ReportError(f"The title needs 1 to {MAX_TITLE} characters.")
        choice = {}
        for key, allowed, default in (("group_by", GROUP_BY, "category"), ("columns", COLUMNS, "months"),
                                      ("chart", CHARTS, "bar")):
            v = d.get(key, default)
            if v not in allowed:
                raise ReportError(f"{key} must be one of: {', '.join(allowed)}.")
            choice[key] = v
        months = _int(d.get("months", 6), "months", 1, MAX_MONTHS)
        start, end = str(d.get("start") or "").strip(), str(d.get("end") or "").strip()
        if bool(start) != bool(end):
            raise ReportError("Give both a start and an end month, or neither (for the last N months).")
        if start:
            a, b = _month(start, "start"), _month(end, "end")
            if _span(a, b) < 1:
                raise ReportError("The start month must not be after the end month.")
            if _span(a, b) > MAX_MONTHS:
                raise ReportError(f"A report covers at most {MAX_MONTHS} months.")
            months = _span(a, b)
        cats = []
        for c in _list(d.get("categories"), "categories"):
            parts = c if isinstance(c, (list, tuple)) else split_category(c)
            parts = [_line(p, 80) for p in list(parts)[:3]] + ["", "", ""]
            l1, l2, l3 = parts[:3]
            if not l1 or (l3 and not l2):
                raise ReportError("Each category is a category, optionally with a subcategory and a detail.")
            cats.append((l1, l2, l3))
        merchants = []
        for m in _list(d.get("merchants"), "merchants"):
            name = _line(m, MAX_NAME)
            if not name or not isinstance(m, str):
                raise ReportError("Each merchant is a name.")
            merchants.append(name)
        cards = [_int(c, "A card", 1, 2**31 - 1) for c in _list(d.get("cards"), "cards")]
        top = _int(d.get("top", DEFAULT_TOP), "top", 1, MAX_TOP)
        if choice["chart"] == "line" and choice["columns"] != "months":
            raise ReportError("A line chart needs one column per month (columns: months).")
        if choice["chart"] == "stacked" and (choice["columns"] != "months" or choice["group_by"] == "none"):
            raise ReportError("A stacked chart needs columns: months and a group_by other than none.")
        return cls(title=title, group_by=choice["group_by"], columns=choice["columns"], months=months,
                   include_current=d.get("include_current") is True, start=start, end=end,
                   categories=tuple(dict.fromkeys(cats)), merchants=tuple(dict.fromkeys(merchants)),
                   cards=tuple(dict.fromkeys(cards)), top=top, chart=choice["chart"])

    def to_json(self) -> dict:
        return {"title": self.title, "group_by": self.group_by, "columns": self.columns, "months": self.months,
                "include_current": self.include_current, "start": self.start, "end": self.end,
                "categories": [list(c) for c in self.categories], "merchants": list(self.merchants),
                "cards": list(self.cards), "top": self.top, "chart": self.chart}


def _list(v, what: str) -> list:
    if v is None:
        return []
    if not isinstance(v, (list, tuple)):
        raise ReportError(f"{what} must be a list.")
    if len(v) > MAX_FILTER:
        raise ReportError(f"At most {MAX_FILTER} {what}.")
    return list(v)


def split_category(s) -> list[str]:
    """'Food & Beverage > Dining' or 'Food & Beverage › Dining › Delivery' → its parts."""
    if not isinstance(s, str):
        raise ReportError("Each category is text such as 'Food & Beverage > Dining'.")
    # Split on the separator alone and strip after: no backtracking on long runs of spaces.
    return [p.strip() for p in re.split(r"[>›]", s[:400])]


def window(spec: Spec, today: date) -> list[tuple[int, int]]:
    """The report's months, oldest first."""
    if spec.start:
        a, b = _month(spec.start, "start"), _month(spec.end, "end")
        return [month_add(a, k) for k in range(_span(a, b))]
    end = (today.year, today.month) if spec.include_current else month_add((today.year, today.month), -1)
    return [month_add(end, k - spec.months + 1) for k in range(spec.months)]


def period_text(spec: Spec, today: date) -> str:
    months = window(spec, today)
    span = range_label(months[0], months[-1])
    if spec.start:
        return f"{span} (fixed)"
    n = spec.months
    rel = ("this month" if n == 1 else f"the last {n} months, this one included") if spec.include_current \
        else ("last month" if n == 1 else f"the last {n} full months")
    return f"{rel[0].upper()}{rel[1:]}: {span}"


def _round(v: float) -> float:
    return float(Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) + 0.0


@dataclass
class Labels:
    """How groups are named: real names for the page, aliases and safe names for the Assistant."""
    card: Callable[[int], str]
    merchant: Callable[[str], str] = lambda name: name
    subcategory: Callable[[str, str], str] = lambda l1, l2: f"{l1} › {l2}"
    detail: Callable[[str, str, str], str] = lambda l1, l2, l3: f"{l1} › {l2} › {l3 or l2}"


def _matches(r: card_analytics.Row, spec: Spec) -> bool:
    if spec.cards and r.card_account_id not in spec.cards:
        return False
    if spec.categories and not any(r.cat_l1 == l1 and (not l2 or r.cat_l2 == l2) and (not l3 or (r.cat_l3 or r.cat_l2) == l3)
                                   for l1, l2, l3 in spec.categories):
        return False
    if spec.merchants:
        names = {(r.canonical_merchant or "").lower(), (r.merchant_family or "").lower()}
        if not any(m.lower() in names for m in spec.merchants):
            return False
    return True


def _key(r: card_analytics.Row, by: str, labels: Labels) -> str:
    if by == "category":
        return r.cat_l1
    if by == "subcategory":
        return labels.subcategory(r.cat_l1, r.cat_l2)
    if by == "detail":
        return labels.detail(r.cat_l1, r.cat_l2, r.cat_l3)
    if by == "merchant":
        return labels.merchant(r.canonical_merchant)
    if by == "card":
        return labels.card(r.card_account_id)
    return TOTAL


def filter_lines(spec: Spec, labels: Labels) -> list[str]:
    out = []
    if spec.categories:
        out.append("Categories: " + ", ".join(" › ".join(p for p in c if p) for c in spec.categories))
    if spec.merchants:
        out.append("Merchants: " + ", ".join(labels.merchant(m) for m in spec.merchants))
    if spec.cards:
        out.append("Cards: " + ", ".join(labels.card(c) for c in spec.cards))
    return out


def compute(spec: Spec, rows: list[card_analytics.Row], today: date,
            coverage: dict[int, tuple[date, date]], labels: Labels) -> dict:
    """
    The report's table and chart data. Columns: one per month (months), the months against the same
    number just before (periods: previous first), or one (total). Rows: the largest ``top`` groups
    by their sum across the columns, the rest as "Everything else"; totals cover every group.
    """
    months = window(spec, today)
    if spec.columns == "months":
        cols = [{"key": f"{y:04d}-{m:02d}", "label": month_label((y, m)), "months": [(y, m)]} for y, m in months]
    elif spec.columns == "periods":
        before = [month_add(months[0], k - len(months)) for k in range(len(months))]
        cols = [{"key": "previous", "label": range_label(before[0], before[-1]), "months": before},
                {"key": "current", "label": range_label(months[0], months[-1]), "months": months}]
    else:
        cols = [{"key": "total", "label": range_label(months[0], months[-1]), "months": months}]
    col_of = {ym: i for i, c in enumerate(cols) for ym in c["months"]}

    values: dict[str, list[float]] = defaultdict(lambda: [0.0] * len(cols))
    count = 0
    for r in card_analytics.spend_rows(rows):
        i = col_of.get((r.date.year, r.date.month))
        if i is None or not _matches(r, spec):
            continue
        values[_key(r, spec.group_by, labels)][i] += r.spend
        count += 1

    ranked = sorted(values.items(), key=lambda kv: (-sum(kv[1]), kv[0]))
    kept, rest = ranked[:spec.top], ranked[spec.top:]
    if rest:
        other = [sum(v[i] for _, v in rest) for i in range(len(cols))]
        kept.append((f"{OTHER} ({len(rest)})", other))
    totals = [sum(v[i] for v in values.values()) for i in range(len(cols))]

    def row(label: str, vals: list[float]) -> dict:
        d = {"label": label, "values": [_round(v) for v in vals], "total": _round(sum(vals))}
        if spec.columns == "periods":
            prev, cur = vals
            d["change"] = _round(cur - prev)
            d["change_pct"] = round((cur - prev) / prev * 100, 1) if abs(prev) >= 0.005 else None
        return d

    notes = []
    covered = [cov for cid, cov in coverage.items() if cov and (not spec.cards or cid in spec.cards)]
    first = _first_day(cols[0]["months"][0])
    last = _last_day(cols[-1]["months"][-1])
    if not covered:
        notes.append("No card statements are imported yet.")
    else:
        lo, hi = min(c[0] for c in covered), max(c[1] for c in covered)
        # A week's slack: statements rarely start on the 1st or end on the day it is viewed.
        if (lo - first).days > GAP_DAYS:
            notes.append(f"Card data starts {lo.isoformat()}: earlier months are missing, not zero.")
        if (min(last, today) - hi).days > GAP_DAYS:
            notes.append(f"Card data ends {hi.isoformat()}: later days are missing, not zero.")
    if spec.include_current and not spec.start and last >= today:
        notes.append(f"{month_label((today.year, today.month))} is still in progress.")
    return {
        "title": spec.title, "group_by": spec.group_by, "columns_kind": spec.columns, "chart": spec.chart,
        "period": period_text(spec, today), "from": first.isoformat(), "to": last.isoformat(),
        "filters": filter_lines(spec, labels),
        "columns": [{"key": c["key"], "label": c["label"]} for c in cols],
        "rows": [row(k, v) for k, v in kept],
        "totals": row(TOTAL, totals), "count": count, "notes": notes,
    }
