"""One failed leaderboard must never erase another race."""

from datetime import date
from copy import deepcopy

import pytest

from cp0x_mcp import sources
from cp0x_mcp.service import Cp0xService
from cp0x_mcp.upstream import Fetcher
from tests.conftest import load


def build(failures=(), reverse=False, change=None, inactive=False, codes=("a","b"), metadata=None):
    deal = next(d for d in load("deals.json")["deals"] if d["slug"] == "risex")
    first = next(r for r in deal["races"] if r["status"] == "active")
    deal["races"] = [] if inactive else [dict(first, code=name) for name in codes]
    if metadata:
        for race, details in zip(deal["races"], metadata, strict=True):
            race.update(details)
    if reverse:
        deal["races"].reverse()

    def read(url):
        if url == sources.DEALS_URL:
            return {"deals": [deepcopy(deal)]}
        code = url.rsplit("/", 1)[1]
        if code in failures:
            raise ConnectionError("offline")
        board = load("leaderboard_risex.json")
        board["race"].update(code=code, prize={"pool": 100 if code == "a" else 120, "currency": "USD"})
        if change:
            change(board)
        return board

    return Cp0xService(Fetcher(read), benefits=load("benefits.json"), today=lambda: date(2026, 10, 25))


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize(
    "failures,expect", [((), "complete"), (("b",), "partial"), (("a", "b"), "unavailable")]
)
def test_availability_by_code_is_independent_of_order(reverse, failures, expect):
    service = build(failures, reverse)
    result = service.get_deal("risex")
    comparison = service.compare_referral_benefits()["deals"][0]
    for payload in (result, comparison):
        coverage = payload["race_coverage"]
        assert coverage["status"] == expect
        assert payload["benefit"] and payload.get("error") is None
        assert [row["code"] for row in coverage["items"]] == ["a", "b"]
        for row in coverage["items"]:
            if row["code"] in failures:
                assert row["reason"] and row["examples"] is None
            else:
                assert row["leaderboard_updated"] == "2026-10-23 21:00"
                assert row["examples"]["race"]["code"] == row["code"]
                assert row["examples"]["cases"] and row["freshness"]["fetched_at"]
                assert row["eligibility"]["applicable"] is None
        assert coverage["selected_code"] == (None if failures else "b")
        if failures:
            assert payload["race_cases"] is None
        else:
            assert payload["race_cases"]["race"]["code"] == "b"


def test_absence_of_active_races_is_not_an_outage():
    payload = build(inactive=True).get_deal("risex")
    assert payload["race_coverage"]["status"] == "none"
    assert payload["race_coverage"]["items"] == []
    assert "error" not in payload


@pytest.mark.parametrize("failure", ["identity", "columns", "empty", "invalid_entry", "different_deal"])
def test_one_invalid_table_cannot_erase_valid_results(failure):
    def break_board(board):
        if board["race"]["code"] == "a":
            if failure == "identity":
                board["race"]["code"] = "other"
            elif failure == "different_deal":
                board["race"]["deal_slug"] = "other"
            elif failure == "columns":
                board["columns"] = []
            else:
                board["entries"] = [] if failure == "empty" else [None]

    out = build(change=break_board).get_deal("risex")["race_coverage"]
    assert out["status"] == "partial" and out["selected_code"] is None
    assert out["items"][1]["examples"] and out["items"][0]["reason"]


def test_incomparable_prizes_do_not_produce_a_recommendation():
    def change(board):
        if board["race"]["code"] == "a":
            board["race"]["prize"]["currency"] = "points"

    out = build(change=change).get_deal("risex")["race_coverage"]
    assert out["status"] == "complete"
    assert out["selected_code"] is None
    assert out["selection_reason"] == "incomparable_prizes"


def test_independent_prize_components_and_eligibility():
    def dual(board):
        board["columns"] = ["rank", "wallet", "volume", "prize", "prize_usdc", "eligible"]
        board["race"]["prize"] = {"tiers": [{"name": "points", "pool": 500}, {"name": "USDC", "pool": 5000}]}
        board["entries"] = [
            {"rank": 1, "volume": 1864225862.960502, "prize": 175, "prize_usdc": 1750, "eligible": True},
            {"rank": 2, "volume": 15, "prize": 0, "prize_usdc": 1, "eligible": True},
            {"rank": 3, "volume": 0, "prize": 0, "prize_usdc": 0, "eligible": False},
        ]

    svc = build(change=dual, codes=("dual",))
    for result in [svc.get_deal("risex"), svc.compare_referral_benefits()["deals"][0]]:
        coverage = result["race_coverage"]
        assert coverage["status"] == "complete"
        cases = {c["case"]: c for c in result["race_cases"]["cases"]}
        first = cases["first"]
        assert first["prize_components"] == {"points": 175, "USDC": 1750}
        assert first["race_prize"] is None and first["total_usd"] is None
        assert result["race_cases"]["race"]["prize_pools"] == {"points": 500, "USDC": 5000}
        assert cases["last_paid"]["rank"] == 2
        item = coverage["items"][0]
        assert item["eligibility"]["applicable"] is None
        assert item["eligibility"]["examples"] == {"first": True, "top10": False, "last_paid": True}
        assert "conditions" not in item["eligibility"]
        assert item["referral_conditions"] == result["benefit"].get("conditions")


@pytest.mark.parametrize("invalid", [
    "only_rank", "no_rank", "duplicate_rank", "rank_gap", "boolean", "missing_prize",
    "infinite", "negative", "missing_tier", "extra_reward", "pool", "eligible", "missing_unit",
])
def test_invalid_race_data_cannot_be_selected_even_on_its_own(invalid):
    def change(board):
        if board["race"]["code"] != "b":
            return
        row = board["entries"][0]
        if invalid == "only_rank":
            board["entries"] = [{"rank": 1}]
        elif invalid == "no_rank":
            del row["rank"]
        elif invalid == "duplicate_rank":
            row["rank"] = 2
        elif invalid == "rank_gap":
            board["entries"].pop(8)
        elif invalid == "boolean":
            row["volume"] = False
        elif invalid == "missing_prize":
            del row["prize"]
        elif invalid == "infinite":
            row["prize"] = float("inf")
        elif invalid == "negative":
            row["volume"] = -1
        elif invalid == "missing_tier":
            board["race"]["prize"] = {"tiers": [{"name": "points", "pool": 500}, {"name": "BTC", "pool": 1}]}
        elif invalid == "extra_reward":
            board["columns"].append("prize_usdc")
        elif invalid == "pool":
            board["race"]["prize"]["pool"] = None
        elif invalid == "eligible":
            board["columns"].append("eligible")
            row["eligible"] = "false"
        else:
            del board["race"]["prize"]["currency"]
    for codes in [("a", "b"), ("b",)]:
        result = build(change=change, codes=codes).get_deal("risex")
        coverage = result["race_coverage"]
        assert coverage["status"] == ("partial" if len(codes) == 2 else "unavailable")
        assert coverage["selected_code"] is None
        assert coverage["items"][-1]["reason"]
        if len(codes) == 2:
            assert coverage["items"][0]["examples"]


def test_one_ambiguous_record_per_code():
    coverage = build(codes=("b", "a", "b")).get_deal("risex")["race_coverage"]
    assert [r["code"] for r in coverage["items"]] == ["a", "b"]
    assert coverage["items"][1]["reason"] == "duplicate_race_code"
    assert coverage["items"][0]["eligibility"]["examples"]["first"] is None


@pytest.mark.parametrize("field", ["points", "prize", "prize_usdc"])
def test_undeclared_rewards_cannot_disappear(field):
    def extra(board):
        if board["race"]["code"]!="a":
            return
        if field=="prize":
            board["columns"]=["rank","wallet","volume","points"]
            for row in board["entries"]:
                row["points"]=row.pop("prize")
        board["entries"][-1][field]=500
    result=build(change=extra).get_deal("risex")["race_coverage"]
    assert result["status"]=="partial"
    assert result["items"][0]["examples"] is None and result["items"][1]["examples"]


def test_only_the_missing_entry_has_unknown_eligibility():
    def flags(board):
        board["columns"].append("eligible")
        board["entries"][0]["eligible"]=True
        board["entries"][1]["eligible"]=False
    result=build(change=flags).get_deal("risex")["race_coverage"]
    assert result["status"]=="complete"
    cases=result["items"][0]["eligibility"]["examples"]
    assert cases["first"] is True and cases["top10"] is None


def test_conflicting_duplicate_metadata_is_not_published():
    data=[{"title":"old","regions":["EU"],"end_at":"2026-10-27"},
          {"title":"new","regions":["US"],"end_at":"2026-10-28"}]
    items=[build(codes=("a","a"),metadata=data,reverse=rev).get_deal("risex")["race_coverage"]["items"]
           for rev in [False,True]]
    assert items[0]==items[1]
    item,=items[0]
    assert item["code"]=="a" and item["reason"]=="duplicate_race_code"
    assert item["title"] is None and item["end_at"] is None and item["eligibility"]["regions"] is None
