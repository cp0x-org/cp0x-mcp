"""m35: cp0x's x402 resources are live pay-per-call APIs, so x402 carries no "test" label and no longer goes last."""
import re
from pathlib import Path

import anyio

ROOT = Path(__file__).resolve().parents[1]
ORDER = [
    "list_deals", "get_deal", "get_referral_code", "compare_referral_benefits", "list_races", "get_leaderboard",
    "check_interface_restrictions", "list_restricted_interfaces", "list_x402_facilitators",
    "list_cp0x_x402_resources", "about_cp0x", "list_cp0x_open_source",
]
INSTRUCTIONS = (
    "Twelve read-only tools for cp0x data: referral deals and races, a comparison of the cp0x referral benefit with "
    "each venue's own offer, a monitor of DeFi interface geo-restrictions, x402 facilitators and cp0x's pay-per-call "
    "x402 resources, a static cp0x fact sheet with mission, values, sites, channels and 2025 figures, and public "
    "open-source repositories from GitHub. Referral links include a cp0x referral code."
)
RESOURCES_DESCRIPTION = (
    "List cp0x's pay-per-call x402 resources with their listed prices and tags; optionally filter by tag. "
    "Use this when the user asks about x402 resources or pay-per-call APIs."
)
RESOURCES_README_ROW = (
    "| `list_cp0x_x402_resources` | cp0x pay-per-call x402 resource catalog entries, including prices, tags, "
    "and target URLs. | Optional `tag`: case-insensitive tag match. |"
)
SOURCES = [
    "cp0x deals and races", "DeFi interface restrictions monitor", "cp0x x402 catalogs",
    "cp0x open-source repositories", "Token prices", "cp0x static fact sheet",
]


def _tools(service):
    from cp0x_mcp.server import build_server

    return anyio.run(build_server(service).list_tools)


def _section(text, heading):
    start = text.index(heading)
    rest = text[start + len(heading):]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def test_x402_tools_follow_the_restrictions_monitor(service):
    assert [t.name for t in _tools(service)] == ORDER


def test_instructions_name_x402_in_place_and_as_pay_per_call(service):
    from cp0x_mcp.server import build_server

    assert build_server(service).instructions == INSTRUCTIONS


def test_resources_tool_is_described_as_pay_per_call(service):
    tools = {t.name: t for t in _tools(service)}
    assert tools["list_cp0x_x402_resources"].description == RESOURCES_DESCRIPTION
    assert tools["list_cp0x_x402_resources"].title == "List cp0x x402 resources"


def test_readme_tool_table_follows_the_server_order():
    section = _section((ROOT / "README.md").read_text(encoding="utf-8"), "## Tools")
    assert re.findall(r"^\| `([a-z0-9_]+)` \|", section, re.M) == ORDER
    row = next(line for line in section.splitlines() if line.startswith("| `list_cp0x_x402_resources` |"))
    assert row == RESOURCES_README_ROW


def test_readme_data_sources_keep_x402_after_the_monitor():
    section = _section((ROOT / "README.md").read_text(encoding="utf-8"), "## Data sources and freshness")
    rows = [line.split(" | ")[0].lstrip("| ").strip() for line in section.splitlines()
            if line.startswith("| ") and not line.startswith("| Source") and not line.startswith("| ---")]
    assert rows == SOURCES


def test_no_test_or_experimental_label_on_x402():
    for rel in ("cp0x_mcp/server.py", "README.md"):
        text = (ROOT / rel).read_text(encoding="utf-8").lower()
        assert "test resource" not in text, rel
        assert "experiment" not in text, rel
