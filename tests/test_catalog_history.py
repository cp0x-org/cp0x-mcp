"""A cached catalog and a timestamped observation carry different evidence."""

import asyncio
import csv
from io import StringIO
import json

import pytest

from cp0x_mcp import sources
from cp0x_mcp.server import build_server
from cp0x_mcp.service import Cp0xService
from cp0x_mcp.upstream import Fetcher


@pytest.fixture()
def catalog(clock):
    shared = {
        "geo_feature": {"s": "reported", "countries": ["BY"], "scope": "Historical, scoped"},
        "networks": ["Ethereum", "Base"],
    }
    rows = [
        {"id": "current", "name": "New", **shared},
        {
            "id": "old",
            "name": "Legacy",
            "lifecycle": "legacy",
            "version": "V2",
            "family": "example",
            **shared,
        },
        {"id": "hop", "name": "Hop", "lifecycle": "defunct", "lifecycle_note": "Retired", **shared},
    ]

    def probe(country, at, state):
        return {"interface_id": "hop", "country": country, "ui_state": state, "at": at}

    records = [
        probe("BY", "2026-10-28T21:47:54Z", "unknown"),
        probe("BY", "2026-10-28T23:10:04+03:00", "blocked"),
        probe("BY", "2026-10-29T01:00:00", "blocked"),
        probe("BY", "malformed", "blocked"),
        probe("US", "2026-10-29T07:11:00Z", "blocked"),
    ]
    pages = {
        sources.MONITOR_INTERFACES_URL: {"meta": {"generated": "2026-10-28"}, "interfaces": rows},
        sources.MONITOR_OBSERVATIONS_URL: {"observations": records},
    }
    return Cp0xService(Fetcher(pages.__getitem__, clock=clock, wall=clock)), rows


def test_defunct_requires_history_opt_in_but_has_a_direct_card(catalog):
    service, _ = catalog
    current = service.list_restricted_interfaces("by")
    assert [r["id"] for r in current["interfaces"]] == ["current", "old"]
    assert "csv" not in current
    assert current["interfaces"][0]["lifecycle"] is None
    assert current["interfaces"][1]["lifecycle"] == "legacy"
    assert current["interfaces"][1]["version"] == "V2"
    assert current["interfaces"][1]["family"] == "example"
    assert service.check_interface_restrictions("Hop")["interface"]["historical"] is True


def test_sdk_list_card_and_export_share_evidence(catalog):
    service, _ = catalog
    server = build_server(service)
    response = asyncio.run(
        server.call_tool(
            "list_restricted_interfaces",
            {
                "country": "by",
                "include_defunct": True,
                "include_csv": True,
            },
        )
    )
    assert not response.is_error
    listing = json.loads(response.content[0].text)
    assert listing["data_version"] == "2026-10-28"
    csv_rows = list(csv.DictReader(StringIO(listing["csv"])))
    assert [r["id"] for r in csv_rows] == ["current", "old", "hop"]
    for row, exported in zip(listing["interfaces"], csv_rows, strict=True):
        card = service.check_interface_restrictions(row["id"], country="BY")
        assert row == card["interface"]
        for key in (
            "country",
            "version",
            "lifecycle",
            "lifecycle_note",
            "scope",
            "feature_scope",
            "fetched_at",
            "data_version",
            "observed_at",
            "observed_block_at",
        ):
            assert exported[key] == (row[key] or "")
        assert json.loads(exported["networks"]) == row["networks"]
    hop = listing["interfaces"][-1]
    assert hop["scope"] == "national"
    assert hop["observed_at"] == "2026-10-28T21:47:54Z"
    assert hop["observed_block_at"] == "2026-10-28T20:10:04Z"
    assert hop["observed_block"] is True
    assert hop["feature_scope"] == "Historical, scoped"
    assert hop["historical"] and hop["lifecycle"] == "defunct" and hop["lifecycle_note"] == "Retired"


def test_new_fetch_does_not_move_evidence_or_create_a_probe(catalog, clock):
    service, _ = catalog
    before = service.check_interface_restrictions("Hop", "BY")["interface"]
    clock.advance(sources.TTL_MONITOR_S + 1)
    after = service.check_interface_restrictions("Hop", "BY")["interface"]
    assert after["fetched_at"] != before["fetched_at"]
    assert before["observed_at"] == after["observed_at"] == "2026-10-28T21:47:54Z"
    assert before["data_version"] == after["data_version"] == "2026-10-28"
    undated = service.check_interface_restrictions("current", "BY")["interface"]
    assert undated["observed_at"] is None and undated["observed_block_at"] is None
    assert service.check_interface_restrictions("Hop", "US")["interface"]["scope"] == "observed"
    assert service.check_interface_restrictions("Hop", "BR")["interface"]["scope"] is None


def test_empty_history_export_has_header_and_text_is_safe_for_spreadsheets(catalog):
    service, rows = catalog
    rows[0]["name"] = " =1+2"
    listing = service.list_restricted_interfaces("BY", include_csv=True)
    assert list(csv.DictReader(StringIO(listing["csv"])))[0]["name"] == "' =1+2"
    assert listing["interfaces"][0]["name"] == " =1+2"
    empty = service.list_restricted_interfaces("BR", include_csv=True)
    assert "observed_at" in empty["csv"] and len(empty["csv"].splitlines()) == 1
