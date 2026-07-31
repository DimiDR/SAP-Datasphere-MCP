"""
Tests for smart_query's endpoint selection.

Three defects sat here, all found by querying a live tenant rather than by
reading the code, because each one failed quietly:

* the capability lookup called /api/v1/datasphere/catalog/assets, which 404s.
  The exception was swallowed and logged as "asset not in catalog", so every
  asset looked unknown and no routing decision was ever informed by the catalog.
* routing was decided by the shape of the SQL alone. An analytic model has no
  relational endpoint, so `SELECT * FROM <model>` went to /relational/ and
  returned 400.
* the analytical branch addressed the asset without its entity set, which is a
  service document and answers a data request with 400 as well.

The catalog record carries no type field. What it carries is one data URL per
supported protocol, and that is the signal these tests pin.
"""

import json

import pytest
from unittest.mock import AsyncMock

from sap_datasphere_mcp import server as srv

SPACE = "DIMITRITEST"

# Shaped after the real payload of
# /consumption/catalog/spaces('DIMITRITEST')/assets on the demo tenant.
ANALYTIC_MODEL = {
    "name": "AM_SD_SALES",
    "label": "SD Sales Analytic Model",
    "spaceName": SPACE,
    "assetRelationalMetadataUrl": None,
    "assetRelationalDataUrl": None,
    "assetAnalyticalMetadataUrl": f"https://host/api/v1/datasphere/consumption/analytical/{SPACE}/AM_SD_SALES/$metadata",
    "assetAnalyticalDataUrl": f"https://host/api/v1/datasphere/consumption/analytical/{SPACE}/AM_SD_SALES/",
    "supportsAnalyticalQueries": True,
    "hasParameters": False,
}

VIEW = {
    "name": "AV_SD_SALES_FACT",
    "label": "SD Sales Fact",
    "spaceName": SPACE,
    "assetRelationalMetadataUrl": f"https://host/api/v1/datasphere/consumption/relational/{SPACE}/AV_SD_SALES_FACT/$metadata",
    "assetRelationalDataUrl": f"https://host/api/v1/datasphere/consumption/relational/{SPACE}/AV_SD_SALES_FACT/",
    "assetAnalyticalMetadataUrl": None,
    "assetAnalyticalDataUrl": None,
    "supportsAnalyticalQueries": False,
    "hasParameters": False,
}

CATALOG = [ANALYTIC_MODEL, VIEW]


@pytest.fixture
def real_mode():
    original = srv.DATASPHERE_CONFIG["use_mock_data"]
    srv.DATASPHERE_CONFIG["use_mock_data"] = False
    yield
    srv.DATASPHERE_CONFIG["use_mock_data"] = original


@pytest.fixture
def connector(monkeypatch):
    """Serve the catalog, record every endpoint the tool asks for."""
    calls = []

    async def get(endpoint, params=None, **kwargs):
        calls.append(endpoint)
        if "catalog" in endpoint:
            return {"value": CATALOG}
        return {"value": []}

    fake = AsyncMock()
    fake.get.side_effect = get
    fake.calls = calls
    monkeypatch.setattr(srv, "datasphere_connector", fake)
    return fake


async def _run(query):
    result = await srv._execute_tool("smart_query", {"space_id": SPACE, "query": query})
    text = result[0].text
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


# ---------------------------------------------------------------------------
# The catalog endpoint
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_capability_lookup_uses_the_consumption_catalog(real_mode, connector):
    """The bare /datasphere/catalog/assets path does not exist; it returns 404."""
    await _run("SELECT * FROM AV_SD_SALES_FACT LIMIT 3")

    catalog_calls = [c for c in connector.calls if "catalog" in c]
    assert catalog_calls, "no catalog lookup happened at all"
    for call in catalog_calls:
        assert "/consumption/catalog/" in call
        assert f"spaces('{SPACE}')" in call


@pytest.mark.unit
async def test_catalog_lookup_is_not_filtered_server_side(real_mode, connector):
    """The endpoint rejects OData filters and needs $top and $skip together."""
    await _run("SELECT * FROM AV_SD_SALES_FACT LIMIT 3")

    params = [
        kwargs.get("params") or (args[1] if len(args) > 1 else None)
        for args, kwargs in connector.get.call_args_list
        if "catalog" in (args[0] if args else kwargs.get("endpoint", ""))
    ]
    assert params, "catalog call carried no parameters"
    for p in params:
        assert "$filter" not in p
        assert "$top" in p and "$skip" in p


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_analytic_model_goes_to_the_analytical_endpoint(real_mode, connector):
    """SQL shape says relational; the asset has no relational URL. Asset wins."""
    result = await _run("SELECT * FROM AM_SD_SALES LIMIT 3")

    assert result.get("method") == "analytical"
    data_calls = [c for c in connector.calls if "consumption/analytical" in c]
    assert data_calls, "never reached the analytical endpoint"


@pytest.mark.unit
async def test_analytical_call_addresses_the_entity_set(real_mode, connector):
    """The asset URL alone is a service document and 400s on a data request."""
    await _run("SELECT * FROM AM_SD_SALES LIMIT 3")

    call = next(c for c in connector.calls if "consumption/analytical" in c)
    assert call.endswith(f"/{SPACE}/AM_SD_SALES/AM_SD_SALES")


@pytest.mark.unit
async def test_relational_asset_still_goes_relational(real_mode, connector):
    """Guard against overcorrecting: ordinary views must not move."""
    result = await _run("SELECT * FROM AV_SD_SALES_FACT LIMIT 3")

    assert result.get("method") == "relational"
    assert any("consumption/relational" in c for c in connector.calls)


@pytest.mark.unit
async def test_aggregation_on_analytic_model_stays_analytical(real_mode, connector):
    """Routing, not the label: the method string also carries the aggregation
    stage, so match the prefix."""
    result = await _run("SELECT COUNT(*) FROM AM_SD_SALES")

    assert result.get("method", "").startswith("analytical")


# ---------------------------------------------------------------------------
# Name matching
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_substring_does_not_count_as_a_catalog_hit(real_mode, connector):
    """SD_CUSTOMER is a substring of AV_SD_CUSTOMER_DIM. Treating that as a hit
    reports an unexposed table as present and suppresses the correct diagnosis."""
    connector.get.side_effect = None
    connector.get.return_value = {"value": [
        {**VIEW, "name": "AV_SD_CUSTOMER_DIM"},
    ]}

    result = await _run("SELECT * FROM SD_CUSTOMER LIMIT 3")

    log = " ".join(result.get("execution_log", []))
    assert "not in catalog" in log or "not found in catalog" in log
    assert "Asset found" not in log


# ---------------------------------------------------------------------------
# Aggregation
#
# The analytical service accepts OData $apply with HTTP 200 and ignores it: it
# returns every row with the requested aliases missing, and its $metadata
# declares no ApplySupported. So aggregation is computed here, and it is only
# correct over the whole result set.
# ---------------------------------------------------------------------------


def _rows(n, netwr=10.0):
    return [
        {"VBELN": f"{i:010d}", "VKORG": "1000" if i % 2 else "2000", "NETWR": netwr}
        for i in range(n)
    ]


@pytest.fixture
def catalog_and_rows(monkeypatch):
    """Serve the catalog, then a configurable number of data rows."""
    state = {"rows": _rows(12), "params": []}

    async def get(endpoint, params=None, **kwargs):
        if "catalog" in endpoint:
            return {"value": CATALOG}
        state["params"].append(params or {})
        return {"value": state["rows"]}

    fake = AsyncMock()
    fake.get.side_effect = get
    fake.state = state
    monkeypatch.setattr(srv, "datasphere_connector", fake)
    return fake


@pytest.mark.unit
async def test_analytic_model_aggregation_returns_an_aggregate(real_mode, catalog_and_rows):
    """Previously this returned the raw rows and called them the result."""
    result = await _run("SELECT COUNT(*) FROM AM_SD_SALES")

    assert "aggregation" in result["method"]
    assert result["rows_returned"] == 1
    assert result["data"][0] == {"COUNT_ALL": 12}


@pytest.mark.unit
async def test_aggregation_reads_past_the_sql_limit(real_mode, catalog_and_rows):
    """A LIMIT bounds the result rows, not the input. Counting the first page
    and calling it a total is the failure this guards."""
    await _run("SELECT COUNT(*) FROM AM_SD_SALES LIMIT 3")

    top = catalog_and_rows.state["params"][-1]["$top"]
    assert top >= 50000, f"aggregation fetched only $top={top}"


@pytest.mark.unit
async def test_non_aggregating_query_still_honours_the_limit(real_mode, catalog_and_rows):
    """Guard the other direction: plain selects must not pull 50k rows."""
    await _run("SELECT * FROM AM_SD_SALES LIMIT 3")

    assert catalog_and_rows.state["params"][-1]["$top"] == 3


@pytest.mark.unit
async def test_truncated_fetch_is_flagged_as_partial(real_mode, catalog_and_rows):
    """An aggregate over a capped fetch is wrong, and looks like a number.
    It has to say so."""
    catalog_and_rows.state["rows"] = _rows(50000)

    result = await _run("SELECT SUM(NETWR) FROM AM_SD_SALES")

    assert result.get("partial") is True
    assert "incomplete" in result.get("warning", "").lower()


@pytest.mark.unit
async def test_complete_fetch_is_not_flagged(real_mode, catalog_and_rows):
    result = await _run("SELECT SUM(NETWR) FROM AM_SD_SALES")

    assert "partial" not in result
    assert "warning" not in result


@pytest.mark.unit
async def test_group_by_aggregates_on_the_analytical_path(real_mode, catalog_and_rows):
    result = await _run("SELECT VKORG, SUM(NETWR) FROM AM_SD_SALES GROUP BY VKORG")

    assert result["rows_returned"] == 2
    totals = {row["VKORG"]: row["SUM_NETWR"] for row in result["data"]}
    assert totals == {"1000": 60.0, "2000": 60.0}


@pytest.mark.unit
async def test_relational_aggregation_keeps_working(real_mode, catalog_and_rows):
    """The relational branch was rewritten onto the shared helper."""
    result = await _run("SELECT COUNT(*) FROM AV_SD_SALES_FACT")

    assert result["method"] == "relational + client-side aggregation"
    assert result["data"][0] == {"COUNT_ALL": 12}
    assert result["raw_rows_fetched"] == 12
