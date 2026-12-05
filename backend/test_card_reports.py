"""
Tests for custom reports: spec checks (card_reports.Spec), periods, the computed table, and the
Assistant's show_report tool (what the user's card holds versus what Claude is told).
No database or network.
"""

from __future__ import annotations

import json
import os
from datetime import date

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg2://test@localhost/test")
os.environ.setdefault("SECRET_KEY", "test-" * 8)

import ask_proposals as P  # noqa: E402
import card_reports as R  # noqa: E402
from ask_data import AskData, Card  # noqa: E402
from card_analytics import Row  # noqa: E402

TODAY = date(2026, 12, 5)
_ids = iter(range(1, 100000))
NAMES = {1: "Travel Rewards Card", 2: "Everyday Cash Back"}


def row(d, spend, merchant, l1, l2, l3="", card=1, txn_type="purchase", family=""):
    return Row(id=next(_ids), card_account_id=card, card=NAMES[card], date=d, amount=-spend, txn_type=txn_type,
               txn_subtype="", is_spend=txn_type != "payment", canonical_merchant=merchant,
               merchant_family=family or merchant, cat_l1=l1, cat_l2=l2, cat_l3=l3 or l2,
               raw_description=f"{merchant.upper()} #4471 OAK GROVE IL")


ROWS = [
    row(date(2026, 9, 3), 100.0, "Kroger", "Food & Beverage", "Groceries"),
    row(date(2026, 10, 3), 150.0, "Kroger", "Food & Beverage", "Groceries"),
    row(date(2026, 11, 3), 200.0, "Kroger", "Food & Beverage", "Groceries"),
    row(date(2026, 11, 9), -20.0, "Kroger", "Food & Beverage", "Groceries", txn_type="refund"),
    row(date(2026, 10, 12), 60.0, "Olive Garden", "Food & Beverage", "Dining", "Full service", card=2),
    row(date(2026, 11, 12), 90.0, "Olive Garden", "Food & Beverage", "Dining", "Full service", card=2),
    row(date(2026, 11, 20), 500.0, "Delta", "Travel", "Airfare", "Delta"),
    row(date(2026, 11, 21), 900.0, "Card payment", "Excluded (non-spend)", "Payment", txn_type="payment"),
    row(date(2026, 12, 2), 40.0, "Olive Garden", "Food & Beverage", "Dining", "Full service", card=2),
]
COVERAGE = {1: (date(2026, 1, 1), date(2026, 12, 3)), 2: (date(2026, 1, 1), date(2026, 12, 3))}
REAL = R.Labels(card=lambda i: NAMES.get(i, "?"))


def spec(**kw):
    return R.Spec.from_json({"title": "Food", **kw})


# ── Spec ─────────────────────────────────────────────────────────────────────

def test_spec_round_trips_and_ignores_unknown_keys():
    s = spec(group_by="subcategory", columns="periods", months=2, categories=["Food & Beverage > Dining"],
             merchants=["Kroger", "Kroger"], cards=[2], top=5, chart="none", extra="ignored")
    assert s.categories == (("Food & Beverage", "Dining", ""),) and s.merchants == ("Kroger",)
    assert R.Spec.from_json(s.to_json()) == s
    assert "extra" not in s.to_json()


@pytest.mark.parametrize("bad, words", [
    ({"title": ""}, "title"), ({"title": "x" * 81}, "title"), ({"group_by": "weekday"}, "group_by"),
    ({"months": 0}, "months"), ({"months": 37}, "months"), ({"months": 2.5}, "months"), ({"months": True}, "months"),
    ({"start": "2026-01"}, "both"), ({"start": "2026-05", "end": "2026-01"}, "after"),
    ({"start": "2023-01", "end": "2026-12"}, "at most"), ({"start": "2026-13", "end": "2026-12"}, "YYYY-MM"),
    ({"chart": "line", "columns": "total"}, "line"), ({"chart": "stacked", "group_by": "none"}, "stacked"),
    ({"categories": "Travel"}, "list"), ({"categories": ["Travel"] * 13}, "At most"),
    ({"cards": ["Card A"]}, "card"), ({"top": 26}, "top"), ({"merchants": [5]}, "merchant"),
])
def test_spec_refuses_bad_input(bad, words):
    with pytest.raises(R.ReportError, match=words):
        R.Spec.from_json({"title": "Food", **bad})


def test_windows_relative_and_fixed():
    assert R.window(spec(months=2), TODAY) == [(2026, 10), (2026, 11)]
    assert R.window(spec(months=2, include_current=True), TODAY) == [(2026, 11), (2026, 12)]
    assert R.window(spec(months=3), date(2026, 2, 10)) == [(2025, 11), (2025, 12), (2026, 1)]
    fixed = spec(start="2025-12", end="2026-02")
    assert fixed.months == 3 and R.window(fixed, TODAY) == [(2025, 12), (2026, 1), (2026, 2)]
    assert R.period_text(spec(months=2), TODAY) == "The last 2 full months: Oct–Nov 2026"
    assert R.period_text(fixed, TODAY) == "Dec 2025–Feb 2026 (fixed)"


# ── Compute ──────────────────────────────────────────────────────────────────

def test_months_by_subcategory_nets_refunds_and_skips_non_spend():
    out = R.compute(spec(group_by="subcategory", months=3), ROWS, TODAY, COVERAGE, REAL)
    assert [c["key"] for c in out["columns"]] == ["2026-09", "2026-10", "2026-11"]
    rows = {r["label"]: r for r in out["rows"]}
    assert rows["Food & Beverage › Groceries"]["values"] == [100.0, 150.0, 180.0]   # Nov refund netted
    assert rows["Travel › Airfare"]["total"] == 500.0
    assert "Excluded (non-spend) › Payment" not in rows                              # payments are not spend
    assert out["rows"][0]["label"] == "Travel › Airfare"                             # largest first
    assert out["totals"]["values"] == [100.0, 210.0, 770.0] and out["totals"]["total"] == 1080.0
    assert out["count"] == 7 and out["notes"] == []


def test_periods_compare_with_the_months_before():
    out = R.compute(spec(group_by="merchant", columns="periods", months=1, categories=[["Food & Beverage"]]),
                    ROWS, TODAY, COVERAGE, REAL)
    assert [c["label"] for c in out["columns"]] == ["Oct 2026", "Nov 2026"]
    kroger = next(r for r in out["rows"] if r["label"] == "Kroger")
    assert kroger["values"] == [150.0, 180.0] and kroger["change"] == 30.0 and kroger["change_pct"] == 20.0
    assert all(r["label"] != "Delta" for r in out["rows"])                          # filtered out


def test_filters_top_and_everything_else():
    out = R.compute(spec(group_by="merchant", columns="total", months=3, top=1), ROWS, TODAY, COVERAGE, REAL)
    assert [r["label"] for r in out["rows"]] == ["Delta", "Everything else (2)"]
    assert out["rows"][1]["total"] == 580.0 and out["totals"]["total"] == 1080.0
    card2 = R.compute(spec(group_by="card", months=3, cards=[2]), ROWS, TODAY, COVERAGE, REAL)
    assert [r["label"] for r in card2["rows"]] == ["Everyday Cash Back"] and card2["filters"] == ["Cards: Everyday Cash Back"]
    detail = R.compute(spec(group_by="none", months=3, categories=[["Food & Beverage", "Dining", "Full service"]]),
                       ROWS, TODAY, COVERAGE, REAL)
    assert detail["rows"] == [{"label": "Total", "values": [0.0, 60.0, 90.0], "total": 150.0}]
    brand = R.compute(spec(group_by="none", months=3, merchants=["delta"]), ROWS, TODAY, COVERAGE, REAL)
    assert brand["totals"]["total"] == 500.0


def test_notes_say_where_data_is_missing():
    cov = {1: (date(2026, 10, 15), date(2026, 11, 10))}   # well past the week of slack
    out = R.compute(spec(months=3, include_current=True), ROWS, TODAY, cov, REAL)
    assert any("starts 2026-10-15" in n for n in out["notes"]) and any("ends 2026-11-10" in n for n in out["notes"])
    assert any("still in progress" in n for n in out["notes"])
    assert R.compute(spec(), [], TODAY, {}, REAL)["notes"] == ["No card statements are imported yet."]


# ── The Assistant's tool ─────────────────────────────────────────────────────

def data():
    return AskData(today=TODAY, cards=[Card(1, NAMES[1], "Card A", date(2026, 1, 1), date(2026, 12, 3)),
                                       Card(2, NAMES[2], "Card B", date(2026, 1, 1), date(2026, 12, 3))],
                   rows=list(ROWS), recurring=[], names=["Jane Doe"])


def tool_args(**kw):
    base = {"title": "Dining on Card B", "group_by": "card", "columns": "months", "months": 3,
            "include_current_month": False, "start_month": "", "end_month": "", "categories": ["Food & Beverage > Dining"],
            "merchants": ["Olive Garden"], "cards": ["Card B"], "top": 0, "chart": "bar", "reason": ""}
    return {**base, **kw}


def test_show_report_card_has_real_names_and_claude_gets_aliases():
    told, card = P.run("show_report", tool_args(), data(), P.State())
    assert card["type"] == "report" and card["action"] == "save_report" and card["title"] == "Dining on Everyday Cash Back"
    assert card["report"]["rows"][0]["label"] == "Everyday Cash Back"
    body = card["apply"]["body"]["spec"]
    assert card["apply"]["url"] == "/api/cards/reports" and body["cards"] == [2] and body["top"] == R.DEFAULT_TOP
    assert body["categories"] == [["Food & Beverage", "Dining", ""]] and body["merchants"] == ["Olive Garden"]
    assert R.Spec.from_json(body).title == "Dining on Everyday Cash Back"
    t = json.loads(told)
    assert t["saved"] is False and t["result"]["rows"][0]["label"] == "Card B" and t["result"]["totals"]["total"] == 150.0
    for real in (*NAMES.values(), "OAK GROVE", "Jane"):
        assert real not in told


def test_show_report_checks_names():
    for bad, words in [({"cards": ["Card Z"]}, "No card"), ({"merchants": ["Nobody Inc"]}, "No merchant"),
                       ({"merchants": ["(withheld)"]}, "withheld"), ({"categories": ["Nowhere"]}, "not a category"),
                       ({"categories": ["Food & Beverage > Nowhere"]}, "no subcategory"),
                       ({"chart": "line", "columns": "total"}, "line"), ({"cards": "Card B"}, "list"),
                       ({"start_month": "2026-01"}, "both")]:
        with pytest.raises(P.ProposalError, match=words):
            P.run("show_report", tool_args(**bad), data(), P.State())


def test_show_report_is_a_cards_tool_and_not_strict():
    t = next(t for t in P.TOOLS if t["name"] == "show_report")
    assert not t.get("strict") and P.TOOL_AREA["show_report"] == "cards"
    assert "show_report" not in {x["name"] for x in P.tools_for({"cards": False, "cash": True, "balances": True})}


def test_a_report_in_an_answer_is_a_card_and_its_numbers_check_out():
    import test_ask as T
    args = tool_args(categories=["Food & Beverage > Groceries"], merchants=[], cards=[], group_by="none", months=2)
    events, fake, _ = T.run([T.msg(T.tool("show_report", args)),
                             T.msg(T.text("Groceries came to $960 over the two months; the chart is below."))],
                            question="Chart my groceries for the last 2 months")
    f = T.final(events)
    assert f["type"] == "final" and [p["type"] for p in f["proposals"]] == ["report"]
    assert f["unverified"] == []                 # 960 was in the report Claude was told about
    told = fake.calls[1]["messages"][-1]["content"][0]["content"]
    assert "Travel Rewards Card" not in told and "Everyday Cash Back" not in told


def test_a_few_days_short_is_not_a_gap():
    cov = {1: (date(2026, 1, 3), date(2026, 12, 2))}
    assert R.compute(spec(start="2026-01", end="2026-12"), ROWS, TODAY, cov, REAL)["notes"] == []
