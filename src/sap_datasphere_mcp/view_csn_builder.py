"""Build SAP Datasphere graphical-view CSN payloads for CLI `objects views create`.

Graphical views share the same API as SQL views. Runtime behaviour comes from the
mandatory CSN ``query`` block; ``editorSettings`` marks the object for the Graphical
View Builder (``GRAPHICALVIEWBUILDER``). ``uiModel`` is optional — it only restores
the diagram layout in the UI.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping, Sequence


def _col_ref(alias: str, column: str) -> dict[str, Any]:
    return {"ref": [alias, column]}


def _output_col(name: str, *, key: bool = False) -> dict[str, Any]:
    item: dict[str, Any] = {"ref": [name]}
    if key:
        item["key"] = True
    return item


def build_inner_join_query(
    left_table: str,
    right_table: str,
    join_keys: Sequence[tuple[str, str]],
    columns: Sequence[tuple[str, str, str, bool]],
    *,
    left_alias: str | None = None,
    right_alias: str | None = None,
    join_type: str = "inner",
) -> dict[str, Any]:
    """Return a CSN ``query`` for a join + projection.

    ``join_keys`` — ``(left_column, right_column)`` pairs.
    ``columns`` — ``(side, source_column, output_name, is_key)`` where ``side`` is
    ``left`` or ``right``.
    """
    left_alias = left_alias or left_table
    right_alias = right_alias or right_table
    alias_for_side = {"left": left_alias, "right": right_alias}

    on: list[Any] = []
    for idx, (left_col, right_col) in enumerate(join_keys):
        if idx:
            on.append("and")
        on.extend([_col_ref(left_alias, left_col), "=", _col_ref(right_alias, right_col)])

    join_columns: list[dict[str, Any]] = []
    output_columns: list[dict[str, Any]] = []
    for side, source_col, output_name, is_key in columns:
        alias = alias_for_side[side]
        join_item = _col_ref(alias, source_col)
        if is_key:
            join_item["key"] = True
        join_columns.append(join_item)
        output_columns.append(_output_col(output_name, key=is_key))

    return {
        "SELECT": {
            "from": {
                "SELECT": {
                    "from": {
                        "join": join_type,
                        "args": [
                            {"ref": [left_table], "as": left_alias},
                            {"ref": [right_table], "as": right_alias},
                        ],
                        "on": on,
                    },
                    "columns": join_columns,
                },
                "as": "Join 1",
            },
            "columns": output_columns,
        }
    }


def build_graphical_editor_settings(
    *,
    include_ui_model: bool = False,
    ui_model: str | None = None,
) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "editor": {
            "lastModifier": "GRAPHICALVIEWBUILDER",
            "default": "GRAPHICALVIEWBUILDER",
        }
    }
    if include_ui_model and ui_model:
        settings["uiModel"] = ui_model
    return settings


def load_ui_model_template(path: str | Path) -> str | None:
    """Load ``uiModel`` from a UI-exported view or transformation-flow JSON file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "editorSettings" in data:
        for entry in data["editorSettings"].values():
            if isinstance(entry, dict) and entry.get("uiModel"):
                return entry["uiModel"]
    for root_key in ("transformationflows", "dataflows"):
        for flow in data.get(root_key, {}).values():
            for proc in flow.get("contents", {}).get("processes", {}).values():
                ui = proc.get("metadata", {}).get("config", {}).get("editorSettings", {}).get("uiModel")
                if ui:
                    return ui
    return None


def build_view_definition(
    view_name: str,
    elements: Mapping[str, Mapping[str, Any]],
    query: Mapping[str, Any],
    *,
    label: str | None = None,
    expose_for_consumption: bool = True,
    modeling_pattern: str = "DATA_STRUCTURE",
) -> dict[str, Any]:
    return {
        "kind": "entity",
        "@EndUserText.label": label or view_name,
        "@ObjectModel.modelingPattern": {"#": modeling_pattern},
        "@ObjectModel.supportedCapabilities": [{"#": modeling_pattern}],
        "@DataWarehouse.consumption.external": expose_for_consumption,
        "elements": copy.deepcopy(dict(elements)),
        "query": copy.deepcopy(dict(query)),
    }


def wrap_view_payload(
    view_name: str,
    definition: Mapping[str, Any],
    *,
    editor_settings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"definitions": {view_name: copy.deepcopy(dict(definition))}}
    if editor_settings:
        payload["editorSettings"] = {view_name: copy.deepcopy(dict(editor_settings))}
    return payload


def build_inner_join_view_payload(
    view_name: str,
    left_table: str,
    right_table: str,
    join_keys: Sequence[tuple[str, str]],
    columns: Sequence[tuple[str, str, str, bool]],
    elements: Mapping[str, Mapping[str, Any]],
    *,
    label: str | None = None,
    expose_for_consumption: bool = True,
    include_editor_settings: bool = True,
    ui_model_template: str | Path | None = None,
) -> dict[str, Any]:
    """Inner-join graphical view payload ready for ``objects views create``."""
    query = build_inner_join_query(left_table, right_table, join_keys, columns)
    definition = build_view_definition(
        view_name,
        elements,
        query,
        label=label,
        expose_for_consumption=expose_for_consumption,
    )
    editor_settings = None
    if include_editor_settings:
        ui_model = load_ui_model_template(ui_model_template) if ui_model_template else None
        editor_settings = build_graphical_editor_settings(
            include_ui_model=bool(ui_model),
            ui_model=ui_model,
        )
    return wrap_view_payload(view_name, definition, editor_settings=editor_settings)