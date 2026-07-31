"""
Pin the CSN produced by create_table against the canonical CLI examples.

create_table builds a CSN document and hands it to `datasphere objects
local-tables create`. The CLI skill repo carries worked examples of exactly
that document. Two implementations of the same format drift silently: the
shape here was verified by hand once, and nothing kept it verified.

These tests derive the tool arguments *from* the example file and compare the
result back against it, so the example stays the source of truth. They skip
when the sibling repo is absent, like the help-dump test in test_cli_runner.
"""

import json
import os
from pathlib import Path

import pytest

from sap_datasphere_mcp import server as srv


def _examples_dir():
    """Locate the CSN examples, which live in a sibling repo."""
    relative = Path(".cursor") / "skills" / "datasphere-cli" / "examples"
    candidates = [
        Path(__file__).resolve().parents[2] / "DataphereCLI" / relative,
        Path(__file__).resolve().parents[3] / "DataphereCLI" / relative,
    ]
    override = os.getenv("DATASPHERE_CLI_EXAMPLES_DIR")
    if override:
        candidates.insert(0, Path(override))
    return next((p for p in candidates if p.is_dir()), None)


def _load_example(filename: str):
    directory = _examples_dir()
    if directory is None:
        pytest.skip("DataphereCLI repo not available - cannot verify CSN shape")
    path = directory / filename
    if not path.is_file():
        pytest.skip(f"{filename} not present in the CLI examples")
    return json.loads(path.read_text(encoding="utf-8-sig"))


# Reverse of the mapping in create_table: the example states cds types, the
# tool takes SQL-flavoured ones.
CDS_TO_INPUT = {
    "cds.String": "NVARCHAR",
    "cds.Integer": "INTEGER",
    "cds.Integer64": "BIGINT",
    "cds.Decimal": "DECIMAL",
    "cds.Double": "DOUBLE",
    "cds.Date": "DATE",
    "cds.Timestamp": "TIMESTAMP",
    "cds.Boolean": "BOOLEAN",
    "cds.LargeString": "NCLOB",
}


def _arguments_from(example: dict, space_id: str = "DIMITRITEST"):
    """Turn an example CSN document back into create_table arguments."""
    (table_name, entity), = example["definitions"].items()

    columns = []
    primary_keys = []
    for col_name, element in entity["elements"].items():
        column = {
            "name": col_name,
            "type": CDS_TO_INPUT[element["type"]],
            "description": element.get("@EndUserText.label", col_name),
        }
        for optional in ("length", "precision", "scale"):
            if optional in element:
                column[optional] = element[optional]
        # notNull is implied by the key; anything else is explicitly nullable.
        if element.get("notNull") and not element.get("key"):
            column["nullable"] = False
        if element.get("key"):
            primary_keys.append(col_name)
        columns.append(column)

    return {
        "space_id": space_id,
        "table_name": table_name,
        "label": entity.get("@EndUserText.label", table_name),
        "columns": columns,
        "primary_keys": primary_keys,
    }


async def _produce_csn(arguments: dict):
    """Run create_table in mock mode and return the CSN it built."""
    original = srv.DATASPHERE_CONFIG["use_mock_data"]
    srv.DATASPHERE_CONFIG["use_mock_data"] = True
    try:
        result = await srv._execute_tool("create_table", arguments)
    finally:
        srv.DATASPHERE_CONFIG["use_mock_data"] = original

    text = result[0].text
    assert "Validation Errors" not in text, text
    payload = json.loads(text[text.find("{"):text.rfind("}") + 1])
    return payload["csn_definition"]


@pytest.mark.unit
async def test_csn_matches_the_orders_example():
    """The richest example: key column, String, Date and Decimal with scale."""
    example = _load_example("local-table-orders.json")
    produced = await _produce_csn(_arguments_from(example))

    (name, expected), = example["definitions"].items()
    actual = produced["definitions"][name]

    # The definitions key names the object - `local-tables create` has no
    # --technical-name flag, so a qualified key here creates the wrong object.
    assert list(produced["definitions"]) == [name]
    assert "." not in name

    assert actual["kind"] == expected["kind"]
    assert actual["@EndUserText.label"] == expected["@EndUserText.label"]
    assert actual["@ObjectModel.modelingPattern"] == expected["@ObjectModel.modelingPattern"]
    assert actual["@ObjectModel.supportedCapabilities"] == expected["@ObjectModel.supportedCapabilities"]

    assert list(actual["elements"]) == list(expected["elements"])
    for col_name, expected_element in expected["elements"].items():
        assert actual["elements"][col_name] == expected_element, (
            f"element {col_name} diverged from the canonical example"
        )


@pytest.mark.unit
async def test_only_documented_extra_annotation_is_added():
    """create_table adds @EndUserText.description; nothing else may creep in."""
    example = _load_example("local-table-orders.json")
    produced = await _produce_csn(_arguments_from(example))

    (name, expected), = example["definitions"].items()
    extra = set(produced["definitions"][name]) - set(expected)

    assert extra == {"@EndUserText.description"}


@pytest.mark.unit
async def test_minimal_example_shape_holds_for_uppercase_names():
    """The SAP Help example uses a mixed-case element name (`Name`), which this
    server rejects on purpose - every other example in the CLI repo, and the
    Open SQL schema convention, use uppercase, which needs no quoting in SQL.
    The structure is still pinned; only the name casing differs."""
    example = _load_example("local-table.json")
    arguments = _arguments_from(example)
    for column in arguments["columns"]:
        column["name"] = column["name"].upper()

    produced = await _produce_csn(arguments)
    (name, expected), = example["definitions"].items()
    actual = produced["definitions"][name]

    assert actual["kind"] == expected["kind"]
    assert actual["@ObjectModel.modelingPattern"] == expected["@ObjectModel.modelingPattern"]

    for col_name, expected_element in expected["elements"].items():
        assert actual["elements"][col_name.upper()] == expected_element


@pytest.mark.unit
async def test_mixed_case_column_is_rejected_with_a_usable_message():
    """Guard the deliberate divergence above: if the rule is ever relaxed, this
    test should be deleted knowingly, not fail by surprise."""
    original = srv.DATASPHERE_CONFIG["use_mock_data"]
    srv.DATASPHERE_CONFIG["use_mock_data"] = True
    try:
        result = await srv._execute_tool("create_table", {
            "space_id": "DIMITRITEST",
            "table_name": "T1",
            "columns": [{"name": "Name", "type": "NVARCHAR", "length": 100}],
        })
    finally:
        srv.DATASPHERE_CONFIG["use_mock_data"] = original

    text = result[0].text
    assert "Validation Errors" in text
    assert "Name" in text
    assert "^[A-Z][A-Z0-9_]*$" in text
