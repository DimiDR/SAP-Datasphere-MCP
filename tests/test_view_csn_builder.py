"""Tests for graphical view CSN builder."""

from sap_datasphere_mcp.view_csn_builder import (
    build_graphical_editor_settings,
    build_inner_join_query,
    build_inner_join_view_payload,
    wrap_view_payload,
)


def test_inner_join_query_shape():
    query = build_inner_join_query(
        "T1_STG_ORDER_HDR",
        "T1_STG_ORDER_ITM",
        [("VBELN", "VBELN")],
        [
            ("left", "VBELN", "VBELN", True),
            ("left", "KUNNR", "KUNNR", False),
            ("right", "POSNR", "POSNR", True),
        ],
    )
    assert query["SELECT"]["from"]["SELECT"]["from"]["join"] == "inner"
    assert query["SELECT"]["columns"][0]["key"] is True


def test_graphical_editor_settings():
    es = build_graphical_editor_settings()
    assert es["editor"]["lastModifier"] == "GRAPHICALVIEWBUILDER"


def test_wrap_view_payload():
    payload = wrap_view_payload(
        "V_TEST",
        {"kind": "entity", "elements": {}, "query": {}},
        editor_settings=build_graphical_editor_settings(),
    )
    assert "V_TEST" in payload["definitions"]
    assert payload["editorSettings"]["V_TEST"]["editor"]["default"] == "GRAPHICALVIEWBUILDER"


def test_build_inner_join_view_payload():
    elements = {
        "VBELN": {"type": "cds.String", "length": 10, "key": True, "notNull": True},
        "KUNNR": {"type": "cds.String", "length": 10},
        "POSNR": {"type": "cds.String", "length": 6, "key": True, "notNull": True},
    }
    payload = build_inner_join_view_payload(
        "V_JOIN",
        "HDR",
        "ITM",
        [("VBELN", "VBELN")],
        [
            ("left", "VBELN", "VBELN", True),
            ("left", "KUNNR", "KUNNR", False),
            ("right", "POSNR", "POSNR", True),
        ],
        elements,
    )
    assert payload["definitions"]["V_JOIN"]["query"]
    assert "editorSettings" in payload
