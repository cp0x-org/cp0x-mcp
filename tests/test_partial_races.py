"""One failed leaderboard must never erase another race."""

from datetime import date
from copy import deepcopy

import pytest

from cp0x_mcp import sources
from cp0x_mcp.service import Cp0xService
from cp0x_mcp.upstream import Fetcher
from tests.conftest import load


def build(failures=(), reverse=False, change=None, inactive=False):
    deal = next(d for d in load("deals.json")["deals"] if d["slug"] == "risex")
    first = next(r for r in deal["races"] if r["status"] == "active")
    deal["races"] = [] if inactive else [dict(first, code=name) for name in ("a", "b")]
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
