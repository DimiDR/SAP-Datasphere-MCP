"""
Tests for the CLI back-reference in not-found responses.

This server reads through the Consumption and Catalog APIs, which only expose
objects that are deployed *and* flagged for consumption. An object modelled
without that flag exists in the repository and is invisible here. Reporting
that as a plain "not found" sends the caller down the wrong branch, so the
affected lookups have to name the design-time command that settles the
question.

The helper text is easy to write and easy to leave unreachable — it had zero
callers from server.py before these tests. Every test therefore drives the
real tool handler, not the helper.
"""

import pytest
from unittest.mock import AsyncMock

from sap_datasphere_mcp import server as srv
from sap_datasphere_mcp.error_helpers import ErrorHelpers

# The concrete design-time command the caller is supposed to see.
CLI_COMMAND = "datasphere objects views list"


@pytest.fixture
def real_mode():
    """Force the real-API branch; the mock branch never reaches this code."""
    original = srv.DATASPHERE_CONFIG["use_mock_data"]
    srv.DATASPHERE_CONFIG["use_mock_data"] = False
    yield
    srv.DATASPHERE_CONFIG["use_mock_data"] = original


@pytest.fixture
def connector(monkeypatch):
    """A stand-in for the OAuth connector, so the handler gets past its None check."""
    fake = AsyncMock()
    monkeypatch.setattr(srv, "datasphere_connector", fake)
    return fake


# ---------------------------------------------------------------------------
# The three lookups that can report a false negative
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_empty_space_listing_names_the_cli(real_mode, connector):
    """An empty catalog listing for a real space is the classic false negative."""
    connector.get.return_value = {"value": []}

    result = await srv._execute_tool("get_deployed_objects", {"space_id": "DIMITRITEST"})
    text = result[0].text

    assert CLI_COMMAND in text
    assert "--space DIMITRITEST" in text
    # No object name is known here, so none may be invented.
    assert "--technical-names" not in text


@pytest.mark.unit
async def test_populated_space_listing_stays_quiet(real_mode, connector):
    """The hint is for empty results only; it must not clutter successful ones."""
    connector.get.return_value = {"value": [{"name": "BESTELLUNGEN", "objectType": "Table"}]}

    result = await srv._execute_tool("get_deployed_objects", {"space_id": "DIMITRITEST"})

    assert CLI_COMMAND not in result[0].text


@pytest.mark.unit
async def test_catalog_search_without_hits_names_the_cli(real_mode, connector):
    """search_catalog spans the tenant, so it has no space to name - only the query."""
    connector.get.return_value = {"value": []}

    result = await srv._execute_tool(
        "search_catalog", {"query": "zzz_no_such_asset_zzz"}
    )
    text = result[0].text

    assert CLI_COMMAND in text
    assert "zzz_no_such_asset_zzz" in text
    # Without a known space the caller has to pick one first.
    assert "--space <SPACE>" in text
    assert "list_spaces()" in text


@pytest.mark.unit
async def test_object_definition_404_names_the_cli(real_mode, connector):
    """A 404 is ambiguous: absent, or present but not exposed."""
    connector.get.side_effect = Exception("HTTP 404 Not Found")

    result = await srv._execute_tool(
        "get_object_definition", {"space_id": "DIMITRITEST", "object_id": "ZR_OTC_CUST"}
    )
    text = result[0].text

    assert CLI_COMMAND in text
    assert "--space DIMITRITEST" in text
    assert 'ZR_OTC_CUST' in text


@pytest.mark.unit
async def test_object_definition_other_errors_stay_quiet(real_mode, connector):
    """A 500 or an auth failure is not a visibility question - do not misdirect."""
    connector.get.side_effect = Exception("HTTP 500 Internal Server Error")

    result = await srv._execute_tool(
        "get_object_definition", {"space_id": "DIMITRITEST", "object_id": "ZR_OTC_CUST"}
    )
    text = result[0].text

    assert "500" in text
    assert CLI_COMMAND not in text


# ---------------------------------------------------------------------------
# The helper itself: it must never fabricate a value it was not given
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_helper_omits_unknown_space():
    text = ErrorHelpers.not_visible_to_consumption(object_name="CUSTOMER")

    assert "<SPACE>" in text
    assert 'technical_names="CUSTOMER"' in text


@pytest.mark.unit
def test_helper_omits_unknown_object():
    text = ErrorHelpers.not_visible_to_consumption(space_id="DIMITRITEST")

    assert "--space DIMITRITEST" in text
    assert "technical_names" not in text


@pytest.mark.unit
def test_helper_keeps_positional_argument_order():
    """table_not_found calls it positionally; swapping the parameters would
    silently produce a command with space and object transposed."""
    text = ErrorHelpers.not_visible_to_consumption("MY_TABLE", "MY_SPACE")

    assert 'space_id="MY_SPACE"' in text
    assert 'technical_names="MY_TABLE"' in text
