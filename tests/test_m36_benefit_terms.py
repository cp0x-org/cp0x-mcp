"""Machine-readable benefit terms and volume caps.

Dated values (`valid_from` / `valid_until` / `then`) resolve to the value in force on the request date, and a volume cap
(`volume_cap_usd`) limits the dollar saving in race examples. Records without the new fields keep their responses.
Numbers are synthetic, except the golden fixtures, which freeze the published file and its responses of 2026-12-12.
"""
import copy
import itertools
import json
import math
import re
from datetime import date
from pathlib import Path

import pytest

from cp0x_mcp import benefits as benefits_module
from cp0x_mcp.benefits import calculate_benefit, calculate_race_cases

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 12)


def promo_record():
    return {
        "category": "perps",
        "cp0x": [{
            "kind": "fee_rebate", "value": 47, "unit": "%", "applies_to": "trading_fees",
            "quote": "47% of your fees back for accounts registered from December 8, 2026 to January 7, 2027 "
                     "(37% for accounts registered at other times)",
            "source_url": "https://cp0x.com/deals/alpha",
            "valid_from": "2026-12-08", "valid_until": "2027-01-07",
            "then": {"value": 37, "quote": "(37% for accounts registered at other times)",
                     "source_url": "https://cp0x.com/deals/alpha"},
        }],
        "original": {"status": "found", "items": [{
            "kind": "fee_rebate", "value": 10, "unit": "%", "applies_to": "trading_fees",
            "quote": "The person you refer receives a 10% fee discount.", "source_url": "https://docs.alpha.example/referral",
        }]},
        "taker_fee_bps": 5, "fees_source_url": "https://docs.alpha.example/fees", "checked_at": "2026-12-11",
    }


@pytest.mark.parametrize("today, value, phase", [
    (date(2026, 12, 7), 37, "before"),
    (date(2026, 12, 8), 47, "now"),
    (date(2027, 1, 7), 47, "now"),
    (date(2027, 1, 8), 37, "after"),
])
def test_the_value_in_force_follows_the_date(today, value, phase):
    benefit = calculate_benefit(promo_record(), today)
    item = benefit["cp0x"][0]
    assert item["value"] == value
    assert item["term"] == {"from": "2026-12-08", "until": "2027-01-07", "phase": phase}
    assert benefit["delta"][0]["cp0x"] == value
    assert benefit["per_10k_usd_traded"]["saving_usd"] == pytest.approx(5 * value / 100)


def test_a_term_without_a_start_is_in_force_until_it_ends():
    record = promo_record()
    del record["cp0x"][0]["valid_from"]
    assert calculate_benefit(record, date(2026, 11, 1))["cp0x"][0]["term"] == {
        "from": None, "until": "2027-01-07", "phase": "now"}
    assert calculate_benefit(record, date(2027, 1, 8))["cp0x"][0]["value"] == 37


def test_term_quotes_stay_out_of_responses_and_the_record_is_not_mutated():
    record = promo_record()
    before = copy.deepcopy(record)
    benefit = calculate_benefit(record, TODAY)
    assert "quote" not in json.dumps(benefit)
    assert record == before


def test_race_cases_use_the_value_in_force():
    board = {"columns": ["rank", "volume", "prize"], "race": {"code": "r", "prize": {"currency": "USD", "pool": 1000}},
             "entries": [{"rank": 1, "volume": 1_000_000, "prize": 500}]}
    after = calculate_race_cases(calculate_benefit(promo_record(), date(2027, 1, 8)), board)
    assert after["cases"][0]["base_saving_usd"] == pytest.approx(1_000_000 * 5 / 10_000 * 37 / 100)


def capped_record(kind="fee_discount", taker=3.5, cap=25_000_000):
    return {
        "category": "perps",
        "cp0x": [{
            "kind": kind, "value": 10, "unit": "%", "applies_to": "trading_fees_first_25M_USD_volume",
            "quote": "a 10% discount on trading fees for your first $25 million in volume",
            "source_url": "https://cp0x.com/deals/beta", "volume_cap_usd": cap,
        }],
        "original": {"status": "none", "items": [{
            "kind": "other", "value": None, "unit": None, "applies_to": "standard_referral",
            "quote": "Standard referral.", "source_url": "https://docs.beta.example/referral",
        }]},
        "taker_fee_bps": taker, "fees_source_url": "https://docs.beta.example/fees", "checked_at": "2026-12-11",
    }


def board(ranked_by, amount):
    return {"columns": ["rank", ranked_by, "prize"], "race": {"code": "r", "prize": {"currency": "USD", "pool": 1000}},
            "entries": [{"rank": 1, ranked_by: amount, "prize": 500}]}


def test_a_volume_cap_limits_the_saving_when_ranked_by_volume():
    cases = calculate_race_cases(calculate_benefit(capped_record(), TODAY), board("volume", 50_000_000))
    assert cases["cases"][0]["base_saving_usd"] == pytest.approx(25_000_000 * 3.5 / 10_000 * 10 / 100)   # 875


def test_a_capped_saving_ranked_by_fees_is_unknown():
    # Paid fees can hold any share of fees below the volume cap (fee tiers), so one taker rate cannot price the cap.
    cases = calculate_race_cases(calculate_benefit(capped_record(), TODAY), board("fees", 15_750))
    assert cases["cases"][0]["base_saving_usd"] is None


def test_an_item_without_a_successor_drops_after_its_term():
    record = promo_record()
    del record["cp0x"][0]["then"]
    record["cp0x"].append({"kind": "other", "value": None, "unit": None, "applies_to": "race_access",
                           "quote": "Access to cp0x races.", "source_url": "https://cp0x.com/deals/alpha"})
    during = calculate_benefit(record, date(2026, 12, 20))
    assert [item["applies_to"] for item in during["cp0x"]] == ["trading_fees", "race_access"]
    after = calculate_benefit(record, date(2027, 1, 8))
    assert [item["applies_to"] for item in after["cp0x"]] == ["race_access"]
    before = calculate_benefit(record, date(2026, 12, 7))          # not yet in force, and no fallback value
    assert [item["applies_to"] for item in before["cp0x"]] == ["race_access"]


def test_after_the_term_the_item_keeps_its_own_source():
    record = promo_record()
    record["cp0x"][0]["then"]["source_url"] = "https://cp0x.com/deals/alpha#later"
    item = calculate_benefit(record, date(2027, 1, 8))["cp0x"][0]
    assert item["source_url"] == "https://cp0x.com/deals/alpha" and item["value"] == 37


def test_a_saving_below_the_cap_is_unchanged():
    cases = calculate_race_cases(calculate_benefit(capped_record(), TODAY), board("volume", 10_000_000))
    assert cases["cases"][0]["base_saving_usd"] == pytest.approx(10_000_000 * 3.5 / 10_000 * 10 / 100)   # 350


@pytest.mark.parametrize("taker", [0, None])
def test_a_cap_without_a_taker_rate_gives_an_unknown_saving_by_volume(taker):
    record = capped_record(kind="fee_rebate", taker=taker, cap=100_000_000)
    cases = calculate_race_cases(calculate_benefit(record, TODAY), board("volume", 1_000_000))
    assert cases["cases"][0]["base_saving_usd"] is None


@pytest.mark.parametrize("capped", [False, True])
def test_a_full_fee_discount_ranked_by_fees_is_unknown_not_an_error(capped):
    record = capped_record()
    record["cp0x"][0]["value"] = 100
    if not capped:
        del record["cp0x"][0]["volume_cap_usd"]
    cases = calculate_race_cases(calculate_benefit(record, TODAY), board("fees", 1_000))
    assert cases["cases"][0]["base_saving_usd"] is None


@pytest.mark.parametrize("bad_cap", ["25000000", None, -1, float("nan")])
def test_an_invalid_explicit_cap_makes_the_saving_unknown(bad_cap):
    benefit = calculate_benefit(capped_record(cap=bad_cap), TODAY)
    assert benefit["per_10k_usd_traded"] is None
    cases = calculate_race_cases(benefit, board("volume", 50_000_000))
    assert cases["cases"][0]["base_saving_usd"] is None


def test_non_finite_numbers_leave_the_response_as_null_and_keep_their_keys():
    record = capped_record(cap=float("nan"))
    record["taker_fee_bps"] = float("inf")
    benefit = calculate_benefit(record, TODAY)
    json.dumps(benefit, allow_nan=False)                     # strict JSON clients reject NaN and Infinity
    assert "volume_cap_usd" in benefit["cp0x"][0] and benefit["cp0x"][0]["volume_cap_usd"] is None
    assert benefit["taker_fee_bps"] is None and benefit["per_10k_usd_traded"] is None


def test_a_capped_fee_item_with_a_zero_taker_rate_gives_an_unknown_per_10k_saving():
    # Same rule as the race examples: a zero rate cannot price the fees under a cap.
    assert calculate_benefit(capped_record(taker=0), TODAY)["per_10k_usd_traded"] is None
    record = capped_record(taker=0)
    del record["cp0x"][0]["volume_cap_usd"]
    record["original"] = {"status": "found", "items": [{
        "kind": "fee_discount", "value": 5, "unit": "%", "applies_to": "trading_fees", "quote": "5% off your fees.",
        "source_url": "https://docs.beta.example/referral", "volume_cap_usd": 1_000_000}]}
    per_10k = calculate_benefit(record, TODAY)["per_10k_usd_traded"]
    assert per_10k["saving_usd"] == 0 and per_10k["saving_vs_original_usd"] is None


def test_a_malformed_cap_on_an_item_that_is_not_a_fee_percent_does_not_hide_the_fee_saving():
    record = capped_record()
    del record["cp0x"][0]["volume_cap_usd"]
    record["cp0x"].append({"kind": "points_boost", "value": 10, "unit": "%", "applies_to": "points",
                           "quote": "10% more points.", "source_url": "https://cp0x.com/deals/beta", "volume_cap_usd": None})
    per_10k = calculate_benefit(record, TODAY)["per_10k_usd_traded"]
    assert per_10k["saving_usd"] == pytest.approx(3.5 * 10 / 100)


def test_an_overflowing_sum_is_unknown_in_the_comparison():
    record = capped_record()
    record["cp0x"] = [{"kind": "points_boost", "value": 1e308, "unit": "points", "applies_to": "points",
                       "quote": "Points.", "source_url": "https://cp0x.com/deals/beta"} for _ in range(2)]
    benefit = calculate_benefit(record, TODAY)
    json.dumps(benefit, allow_nan=False)
    entry = next(part for part in benefit["delta"] if part["kind"] == "points_boost")
    assert entry["cp0x"] is None and entry["better"] is False and entry["worse"] is False


def test_an_invalid_cap_on_the_original_offer_makes_the_comparison_unknown():
    record = capped_record()
    record["original"] = {"status": "found", "items": [{
        "kind": "fee_discount", "value": 5, "unit": "%", "applies_to": "trading_fees", "quote": "5% off your fees.",
        "source_url": "https://docs.beta.example/referral", "volume_cap_usd": "1000000"}]}
    per_10k = calculate_benefit(record, TODAY)["per_10k_usd_traded"]
    assert per_10k["saving_usd"] == pytest.approx(3.5 * 10 / 100)
    assert per_10k["saving_vs_original_usd"] is None


def test_one_comparison_projects_every_record_on_one_date():
    from cp0x_mcp import sources
    from cp0x_mcp.service import Cp0xService
    from cp0x_mcp.upstream import Fetcher
    from tests.conftest import FakeClock, FakeHTTP, load, routes_for_sources

    routes = routes_for_sources()
    routes[sources.DEALS_URL] = "deals_with_raw_benefit.json"
    benefits = load("benefits.json")
    slugs = ("risex", "extended")
    for slug in slugs:
        benefits["venues"][slug] = promo_record()
    dates = itertools.cycle([date(2027, 1, 7), date(2027, 1, 8)])     # each call to the clock lands on the other side
    service = Cp0xService(Fetcher(FakeHTTP(routes), clock=FakeClock()), benefits=benefits, today=lambda: next(dates))
    result = service.compare_referral_benefits()
    values = {item["slug"]: item["benefit"]["cp0x"][0]["value"] for item in result["deals"] if item["slug"] in slugs}
    assert len(values) == 2 and len(set(values.values())) == 1, values


def test_a_cap_below_10k_is_invalid_and_leaves_both_savings_unknown():
    # The schema requires caps of at least $10,000 (a smaller cap would change the per-$10,000 figure and could reverse
    # the nominal comparison used for ranking), so such a cap is treated like any other invalid cap.
    benefit = calculate_benefit(capped_record(cap=5_000), TODAY)
    assert benefit["per_10k_usd_traded"] is None
    cases = calculate_race_cases(benefit, board("volume", 1_000_000))
    assert cases["cases"][0]["base_saving_usd"] is None
    assert calculate_benefit(capped_record(cap=10_000), TODAY)["per_10k_usd_traded"]["saving_usd"] == pytest.approx(0.35)


def test_computed_savings_stay_strict_json():
    record = capped_record()
    del record["cp0x"][0]["volume_cap_usd"]
    record["cp0x"][0]["value"] = 1e308                     # finite, but the arithmetic overflows
    benefit = calculate_benefit(record, TODAY)
    json.dumps(benefit, allow_nan=False)
    entry = {"rank": 1, "volume": float("inf"), "prize": float("nan")}
    cases = calculate_race_cases(calculate_benefit(capped_record(), TODAY),
                                 {"columns": ["rank", "volume", "prize"],
                                  "race": {"code": "r", "prize": {"currency": "USD", "pool": 1000}}, "entries": [entry]})
    json.dumps(cases, allow_nan=False)


def _until_after_start(record):
    record["cp0x"][0]["valid_from"] = "2027-01-10"


def _then_not_a_mapping(record):
    record["cp0x"][0]["then"] = [37]


def _no_until(record):
    del record["cp0x"][0]["valid_until"]


def _garbage_start(record):
    record["cp0x"][0]["valid_from"] = "soon"


def _then_without_value(record):
    del record["cp0x"][0]["then"]["value"]


def _then_value_null(record):
    record["cp0x"][0]["then"]["value"] = None


def _null_start(record):
    record["cp0x"][0]["valid_from"] = None


@pytest.mark.parametrize("break_term", [_until_after_start, _then_not_a_mapping, _no_until, _garbage_start,
                                        _then_without_value, _then_value_null, _null_start])
def test_a_term_that_cannot_be_evaluated_drops_the_item(break_term):
    record = promo_record()
    break_term(record)
    assert calculate_benefit(record, TODAY)["cp0x"] == []


class _LenientDate(date):
    """Python 3.11+ `date.fromisoformat` also reads the basic form 20270107; the container runs 3.12."""

    @classmethod
    def fromisoformat(cls, value):
        if isinstance(value, str) and len(value) == 8 and value.isdigit():
            value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
        return date.fromisoformat(value)


def test_term_dates_must_be_written_as_yyyy_mm_dd(monkeypatch):
    monkeypatch.setattr(benefits_module, "date", _LenientDate)
    assert benefits_module.date.fromisoformat("20270107") == date(2027, 1, 7)
    record = promo_record()
    record["cp0x"][0]["valid_until"] = "20270107"
    assert calculate_benefit(record, TODAY)["cp0x"] == []


def test_a_malformed_term_date_drops_the_item_instead_of_failing():
    record = promo_record()
    record["cp0x"][0]["valid_until"] = "2027-02-29"
    benefit = calculate_benefit(record, TODAY)
    assert benefit["cp0x"] == []


def test_records_without_terms_or_caps_keep_their_responses():
    data = json.loads((ROOT / "tests/fixtures/benefits_terms_golden_input.json").read_text(encoding="utf-8"))
    golden = json.loads((ROOT / "tests/fixtures/benefits_terms_golden_output.json").read_text(encoding="utf-8"))
    for slug, record in data["venues"].items():
        assert calculate_benefit(record, TODAY) == golden[slug], slug


def _service_without_bundled(slug, deals=None):
    from cp0x_mcp import sources
    from cp0x_mcp.service import Cp0xService
    from cp0x_mcp.upstream import Fetcher
    from tests.conftest import FakeClock, FakeHTTP, load, routes_for_sources

    payload = load("deals_with_raw_benefit.json") if deals is None else deals

    class PayloadHTTP(FakeHTTP):
        def __call__(self, url):
            if url == sources.DEALS_URL:
                self.calls.append(url)
                return copy.deepcopy(payload)
            return super().__call__(url)

    benefits = load("benefits.json")
    benefits["venues"].pop(slug, None)
    return Cp0xService(Fetcher(PayloadHTTP(routes_for_sources()), clock=FakeClock()), benefits=benefits,
                       today=lambda: date(2027, 1, 8))


def test_a_venue_missing_from_the_bundle_has_no_benefit_even_if_the_site_embeds_one():
    # The MCP serves only its bundled records: the site's copy bypasses the data tests, and the coverage watchdog
    # reports a venue the MCP does not serve.
    service = _service_without_bundled("ondo_perps")
    result = service.get_deal("ondo_perps")
    assert result["benefit"] is None and "benefit" not in result["deal"]
    assert service.get_referral_code("ondo_perps")["benefit"] is None


def test_comparisons_stay_on_the_bundled_records():
    # The coverage watchdog reads this tool to notice an MCP still serving an older bundle.
    result = _service_without_bundled("ondo_perps").compare_referral_benefits()
    item = next(i for i in result["deals"] if i["slug"] == "ondo_perps")
    assert item["benefit"] is None


_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _day(value):
    if isinstance(value, str) and _DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _term_problems(record):
    problems = []
    sides = (("cp0x", record.get("cp0x", [])), ("original", record.get("original", {}).get("items", [])))
    for side, items in sides:
        for item in items:
            value = item.get("value")
            if value is not None and item.get("unit") not in {"%", "USD", "x"}:
                problems.append("unit")                  # numbers only where their written form is unambiguous
            if {"valid_from", "valid_until", "then"} & item.keys():
                if item.get("unit") != "%":
                    problems.append("unit")              # terms only for percentages
                if "valid_from" not in item:
                    problems.append("valid_from")        # both boundaries: their order gives their roles
                if "volume_cap_usd" in item:
                    problems.append("volume_cap_usd")    # a capped item has no term
                if side == "original":
                    problems.append("term on an original item")
                    continue
                until = _day(item.get("valid_until"))
                if until is None:
                    problems.append("valid_until")
                value = item.get("value")
                if not (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)):
                    problems.append("value")
                if "valid_from" in item and (_day(item["valid_from"]) is None
                                             or (until is not None and _day(item["valid_from"]) > until)):
                    problems.append("valid_from")
                then = item.get("then")
                if "then" in item and not (
                        isinstance(then, dict) and isinstance(then.get("value"), (int, float))
                        and not isinstance(then.get("value"), bool) and math.isfinite(then["value"])
                        and isinstance(then.get("quote"), str) and then["quote"].strip()
                        and isinstance(then.get("source_url"), str) and then["source_url"].startswith("https://")
                        and set(then) <= {"value", "quote", "source_url", "applies_to"}
                        and (item.get("kind") not in {"fee_discount", "fee_rebate"} or item.get("unit") != "%"
                             or 0 < then["value"] < 100)):
                    problems.append("then")
            if "volume_cap_usd" in item:
                cap = item["volume_cap_usd"]
                if not (isinstance(cap, (int, float)) and not isinstance(cap, bool) and math.isfinite(cap) and cap >= 10_000):
                    problems.append("volume_cap_usd")
                if "cap_quote" in item and not str(item.get("cap_source_url", "")).startswith("https://"):
                    problems.append("cap_source_url")
    return problems


def test_the_term_check_finds_each_malformed_field():
    assert _term_problems(promo_record()) == [] and _term_problems(capped_record()) == []
    for break_term, problem in ((_until_after_start, "valid_from"), (_then_not_a_mapping, "then"),
                                (_no_until, "valid_until"), (_garbage_start, "valid_from"),
                                (_then_without_value, "then"), (_then_value_null, "then"),
                                (_null_start, "valid_from")):
        record = promo_record()
        break_term(record)
        assert problem in _term_problems(record), problem
    assert "volume_cap_usd" in _term_problems(capped_record(cap=5_000))
    record = promo_record()
    record["cp0x"][0]["then"]["value"] = 100
    assert "then" in _term_problems(record)
    for broken in ({"value": float("inf")}, {"quote": None}, {"volume_cap_usd": 25_000_000}):
        record = promo_record()
        record["cp0x"][0]["kind"] = "points_boost"
        record["cp0x"][0]["then"].update(broken)
        assert "then" in _term_problems(record), broken
    record = promo_record()
    record["cp0x"][0]["value"] = None
    assert "value" in _term_problems(record)
    record = promo_record()
    del record["cp0x"][0]["valid_from"]
    assert "valid_from" in _term_problems(record)
    record = promo_record()
    record["cp0x"][0]["volume_cap_usd"] = 25_000_000
    assert "volume_cap_usd" in _term_problems(record)
    record = promo_record()
    record["cp0x"][0]["unit"] = "USD"
    assert "unit" in _term_problems(record)
    record = capped_record()
    record["cp0x"][0].update(kind="token_bonus", unit="tokens")
    assert "unit" in _term_problems(record)
    record = promo_record()
    record["original"]["items"][0]["valid_until"] = "2027-01-07"
    assert "term on an original item" in _term_problems(record)


def test_bundled_terms_and_caps_are_well_formed():
    data = json.loads((ROOT / "cp0x_mcp/data/benefits.json").read_text(encoding="utf-8"))
    for slug, record in data["venues"].items():
        assert _term_problems(record) == [], slug


def test_get_deal_returns_one_projected_benefit_and_no_raw_copy():
    # The site API embeds the raw record in `deal.benefit`; after a term ends the raw and projected values would disagree.
    from cp0x_mcp import sources
    from cp0x_mcp.service import Cp0xService
    from cp0x_mcp.upstream import Fetcher
    from tests.conftest import FakeClock, FakeHTTP, load, routes_for_sources

    routes = routes_for_sources()
    routes[sources.DEALS_URL] = "deals_with_raw_benefit.json"
    raw = next(d for d in load("deals_with_raw_benefit.json")["deals"] if d["slug"] == "ondo_perps")["benefit"]
    benefits = load("benefits.json")
    benefits["venues"]["ondo_perps"] = raw
    service = Cp0xService(Fetcher(FakeHTTP(routes), clock=FakeClock()), benefits=benefits, today=lambda: date(2027, 1, 8))
    result = service.get_deal("ondo_perps")
    assert "benefit" not in result["deal"]
    assert result["benefit"]["cp0x"][0]["value"] == 5
    assert result["benefit"]["cp0x"][0]["term"]["phase"] == "after"
