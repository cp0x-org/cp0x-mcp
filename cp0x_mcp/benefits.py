"""Compare referral benefits and illustrate them with live race standings."""

import copy
import json
import math
import re
from datetime import date, datetime, timezone
from importlib.resources import files
from pathlib import Path


RACE_NOTE = "Prizes as of the current leaderboard; final standings can differ."
_FEE_KINDS = {"fee_discount", "fee_rebate"}


def load_benefits(path=None) -> dict:
    """Read the bundled benefit records, or a supplied JSON file."""
    source = Path(path) if path is not None else files("cp0x_mcp").joinpath("data/benefits.json")
    return json.loads(source.read_text(encoding="utf-8"))


def today_utc() -> date:
    """Return today's date in UTC."""
    return datetime.now(timezone.utc).date()


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _without_quotes(value):
    if isinstance(value, dict):
        return {key: _without_quotes(item) for key, item in value.items() if key not in {"quote", "fees_quote", "cap_quote"}}
    if isinstance(value, list):
        return [_without_quotes(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _strict_json(value):
    """Replace non-finite floats with None at any depth."""
    if isinstance(value, dict):
        return {key: _strict_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_strict_json(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _parse_date(value) -> date | None:
    """Parse a strict YYYY-MM-DD calendar date; anything else is None."""
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _resolve_item(item: dict, today: date) -> dict | None:
    if not isinstance(item, dict) or not ({"valid_from", "valid_until", "then"} & item.keys()):
        return item
    start, end = item.get("valid_from"), item.get("valid_until")
    end_date = _parse_date(end)
    if end_date is None:
        return None  # a term without a computable end cannot be evaluated
    start_date = None
    if "valid_from" in item:
        start_date = _parse_date(start)
        if start_date is None or start_date > end_date:
            return None
    if "then" in item and not (isinstance(item["then"], dict) and _number(item["then"].get("value"))):
        return None  # a successor without a numeric value makes the term unevaluable
    if start_date is not None and today < start_date:
        phase = "before"
    elif today > end_date:
        phase = "after"
    else:
        phase = "now"
    if phase != "now" and not item.get("then"):
        return None  # outside its term with no successor: the item is absent
    resolved = {key: value for key, value in item.items() if key not in {"valid_from", "valid_until", "then"}}
    if phase != "now":
        then = item["then"]
        for key in ("value", "applies_to"):
            if key in then:
                resolved[key] = then[key]
    resolved["term"] = {"from": start, "until": end, "phase": phase}
    return resolved


def resolve_terms(record: dict, today: date) -> dict:
    """Project a record onto the values in force on `today`; the input is not changed."""
    projected = copy.deepcopy(record)
    if isinstance(projected.get("cp0x"), list):
        resolved = [_resolve_item(item, today) for item in projected["cp0x"]]
        projected["cp0x"] = [item for item in resolved if item is not None]
    return projected


def _numeric_items(items: list[dict]) -> dict:
    totals = {}
    for item in items:
        if item.get("kind") in {"loyalty", "other"} or not _number(item.get("value")):
            continue
        pair = (item.get("kind"), item.get("unit"))
        totals[pair] = totals.get(pair, 0) + item["value"]
    return totals


def _fee_percent(items: list[dict]):
    values = [item["value"] for item in items
              if item.get("kind") in _FEE_KINDS and item.get("unit") == "%"
              and _number(item.get("value"))]
    return sum(values) if values else None


def _bad_cap(item: dict) -> bool:
    """A cap key is present but its value is not a finite number >= 10 000."""
    if "volume_cap_usd" not in item:
        return False
    cap = item["volume_cap_usd"]
    return not (_number(cap) and cap >= 10000)


def _cap_unestimable(item: dict, taker_bps) -> bool:
    """The item carries a cap key that cannot be priced: bad cap value or no positive finite taker rate."""
    if "volume_cap_usd" not in item:
        return False
    return _bad_cap(item) or not (_number(taker_bps) and taker_bps > 0)


def _is_fee_percent(item) -> bool:
    return (isinstance(item, dict) and item.get("kind") in _FEE_KINDS
            and item.get("unit") == "%" and _number(item.get("value")))


def _capped_percent(items: list[dict]):
    """Sum fee percents under each item's cap on $10 000; None entry-wise via _bad_cap."""
    values = []
    for item in items:
        if item.get("kind") in _FEE_KINDS and item.get("unit") == "%" and _number(item.get("value")):
            cap = item.get("volume_cap_usd")
            share = max(0, min(1, cap / 10000)) if "volume_cap_usd" in item and not _bad_cap(item) else 1
            values.append(item["value"] * share)
    return sum(values) if values else None


def calculate_benefit(record: dict, today: date) -> dict:
    """Compute comparable numeric benefits without changing the source record."""
    benefit = _without_quotes(resolve_terms(record, today))
    cp0x_items = benefit.get("cp0x", [])
    original = benefit.get("original", {})
    original_items = [] if original.get("status") == "none" else original.get("items", [])
    cp0x_values = _numeric_items(cp0x_items)
    original_values = _numeric_items(original_items)
    unsized_original_kinds = {
        item.get("kind") for item in original_items if not _number(item.get("value"))
    }
    delta = None
    if (cp0x_values or original_values) and original.get("status") in {"found", "none"}:
        delta = []
        for kind, unit in dict.fromkeys([*cp0x_values, *original_values]):
            pair = (kind, unit)
            cp0x_value = cp0x_values.get(pair)
            original_value = original_values.get(pair, 0)
            note = None
            # A sum that overflowed to a non-finite float is unknown before any flag is computed.
            overflowed = False
            if isinstance(cp0x_value, float) and not math.isfinite(cp0x_value):
                cp0x_value, overflowed = None, True
            if isinstance(original_value, float) and not math.isfinite(original_value):
                original_value = None
            if cp0x_value is None and not overflowed:
                note = "not stated for the cp0x code"
            elif pair not in original_values and kind in unsized_original_kinds:
                original_value = None
                note = "original size not stated"
            comparable = cp0x_value is not None and original_value is not None
            comparison = {
                "kind": kind, "unit": unit, "cp0x": cp0x_value, "original": original_value,
                "better": comparable and cp0x_value > original_value,
                "worse": comparable and cp0x_value < original_value,
            }
            if note is not None:
                comparison["note"] = note
            delta.append(comparison)
    benefit["delta"] = delta
    benefit["per_10k_usd_traded"] = None
    taker_bps = benefit.get("taker_fee_bps")
    percent = _capped_percent(cp0x_items)
    cp0x_cap_bad = any(_cap_unestimable(item, taker_bps) for item in cp0x_items if _is_fee_percent(item))
    original_cap_bad = any(_cap_unestimable(item, taker_bps) for item in original_items if _is_fee_percent(item))
    if _number(taker_bps) and percent is not None:
        original_percent = _capped_percent(original_items)
        original_fee_unknown = (original_percent is None and bool(_FEE_KINDS & unsized_original_kinds)) \
            or original_cap_bad
        if cp0x_cap_bad:
            benefit["per_10k_usd_traded"] = None
        else:
            benefit["per_10k_usd_traded"] = {
                "taker_fee_bps": taker_bps,
                "fees_source_url": benefit.get("fees_source_url"),
                "saving_usd": taker_bps * percent / 100,
                "saving_vs_original_usd": (
                    taker_bps * (percent - (original_percent or 0)) / 100
                    if original.get("status") in {"found", "none"} and not original_fee_unknown else None
                ),
            }
    try:
        benefit["stale"] = (today - date.fromisoformat(benefit["checked_at"])).days > 30
    except (KeyError, TypeError, ValueError):
        benefit["stale"] = True
    return _strict_json(benefit)


def _base_benefits(items: list[dict]) -> list[str]:
    descriptions = []
    for item in items:
        if item.get("kind") in _FEE_KINDS:
            continue
        value = item.get("value")
        label = item.get("applies_to") or (item.get("kind") or "benefit").replace("_", " ")
        if _number(value):
            unit = item.get("unit") or ""
            descriptions.append(f"{value:+g}{unit} {label}")
        else:
            descriptions.append(label)
    return descriptions


def _is_reward(key: str) -> bool:
    return key in {"prize", "points"} or key.startswith("prize_")


def _reward_columns(columns: list, prize: dict) -> dict:
    """Map each supported reward column to its unit and pool."""
    rewards = {key for key in columns if _is_reward(key)}
    if "tiers" in prize:
        # The two-pool source uses prize for points and prize_usdc for cash.
        tiers = prize["tiers"]
        if (rewards != {"prize", "prize_usdc"} or not isinstance(tiers, list) or len(tiers) != 2
                or prize.get("currency") is not None or prize.get("pool") is not None):
            return {}
        pools = {tier["name"]: tier["pool"] for tier in tiers}
        if set(pools) != {"points", "USDC"}:
            return {}
        return {"prize": ("points", pools["points"]), "prize_usdc": ("USDC", pools["USDC"])}
    unit = prize.get("currency")
    if rewards not in ({"prize"}, {"points"}) or not isinstance(unit, str) or not unit.strip():
        return {}
    return {next(iter(rewards)): (unit, prize.get("pool"))}


def _ranked_entries(board: dict, ranked_by: str, rewards: dict) -> list:
    columns = board["columns"]
    entries = board.get("entries", [])
    if "rank" not in columns or not entries or len(set(columns)) != len(columns):
        return []
    if any(not _number(pool) or pool < 0 for _, pool in rewards.values()):
        return []
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get("rank")) is not int:
            return []
        if any(not _number(entry.get(key)) or entry[key] < 0 for key in (ranked_by, *rewards)):
            return []
        if any(_is_reward(key) and key not in rewards for key in entry):
            return []
        if "eligible" in entry and entry["eligible"] is not None and type(entry["eligible"]) is not bool:
            return []
    result = sorted(entries, key=lambda entry: entry["rank"])
    if any(row["rank"] != expected for expected, row in enumerate(result, 1)):
        return []
    return result


def calculate_race_cases(benefit: dict, board: dict) -> dict | None:
    """Use the current first, tenth and last paid ranks as benefit examples."""
    ranked_by = next((column for column in board.get("columns", [])
                      if column in {"volume", "fees"}), None)
    race = board.get("race") or {}
    prize = race.get("prize") or {}
    rewards = _reward_columns(board.get("columns", []), prize)
    if not ranked_by or not rewards:
        return None
    entries = _ranked_entries(board, ranked_by, rewards)
    if not entries:
        return None
    selected = [
        ("first", entries[0]),
        ("top10", next((entry for entry in entries if entry["rank"] == 10), entries[-1])),
    ]
    paid = [entry for entry in entries if any(entry[key] > 0 for key in rewards)]
    if paid:
        selected.append(("last_paid", paid[-1]))
    fee_items = [item for item in benefit.get("cp0x", [])
                 if item.get("kind") in _FEE_KINDS and item.get("unit") == "%"
                 and _number(item.get("value"))]
    percent = _fee_percent(fee_items)
    taker_bps = benefit.get("taker_fee_bps")
    cases = []
    for name, entry in selected:
        amount = entry.get(ranked_by)
        saving = None
        if percent is not None and _number(amount):
            saving = 0
            for item in fee_items:
                value = item["value"]
                has_cap = "volume_cap_usd" in item
                if has_cap and (_cap_unestimable(item, taker_bps) or ranked_by == "fees"):
                    # An invalid cap leaves the saving unknown; a cap cannot be applied to fees.
                    saving = None
                    break
                if ranked_by == "fees":
                    if item["kind"] == "fee_discount" and value >= 100:
                        saving = None
                        break
                    # Paid fees already include discounts; rebates use the paid amount directly.
                    part = amount * value / (100 - value if item["kind"] == "fee_discount" else 100)
                elif _number(taker_bps):
                    part = amount * taker_bps / 10000 * value / 100
                else:
                    saving = None
                    break
                if has_cap:
                    cap = item["volume_cap_usd"]
                    part = min(part, cap * taker_bps / 10000 * value / 100)
                saving += part
        components = {unit: entry[key] for key, (unit, _) in rewards.items()}
        race_prize = next(iter(components.values())) if len(components) == 1 else None
        cases.append({
            "case": name, "rank": entry["rank"], ranked_by: amount,
            "race_prize": race_prize, "prize_components": components,
            "eligible": entry.get("eligible"), "base_saving_usd": saving,
            "total_usd": (
                saving + race_prize
                if saving is not None and prize.get("currency") == "USD" and _number(race_prize)
                else None
            ),
        })
    return _strict_json({
        "race": {
            "code": race.get("code"), "title": race.get("title"), "ranked_by": ranked_by,
            "ends_at": race.get("end_at"),
            "prize_currency": prize.get("currency"), "prize_pool": prize.get("pool"),
            "prize_pools": {unit: value for unit, value in rewards.values()},
            "leaderboard_updated": race.get("last_update"),
        },
        "cases": cases,
        "base_benefits": _base_benefits(benefit.get("cp0x", [])),
        "note": RACE_NOTE,
    })
