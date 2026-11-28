"""Expose the additional documented CREOSON command contracts."""

from __future__ import annotations

import json
import os
from importlib.resources import files
from pathlib import Path

from jsonschema import ValidationError, validate
from mcp import types

from .creoson import CreosonClient, CreosonError
from .operations import exact_name


def _tool_name(spec: dict) -> str:
    return f"creo_creoson_api_{spec['command']}_{spec['function']}"


_SPECS = {
    _tool_name(spec): spec for spec in json.loads(
        files(__package__).joinpath("creoson_catalog.json").read_text(encoding="utf-8")
    )
}
TOOLS = {
    name: types.Tool(
        name=name, description=spec["description"], inputSchema=spec["input_schema"],
        annotations=types.ToolAnnotations(
            readOnlyHint=not spec["writes"], destructiveHint=True if spec["writes"] else None,
            openWorldHint=spec["command"] == "windchill",
        ),
    )
    for name, spec in _SPECS.items()
}

# The core tool keeps its existing contract and exposes the additional vendor
# options under one named field. Old raw names remain directly callable.
MERGES = {
    "list_models": ("file_list",),
    "features": ("feature_list",),
    "dimensions": ("dimension_list",),
    "parameters": ("parameter_list",),
    "current_material": ("file_get_cur_material",),
    "materials": ("file_list_materials",),
    "bom": ("bom_get_paths",),
    "simplified_representations": ("file_list_simp_reps",),
    "layers": ("layer_list",),
    "views": ("view_list",),
    "drawing_views": ("drawing_list_view_details",),
    "drawing_models": ("drawing_list_models",),
    "activate_model": ("file_display",),
    "regenerate_model": ("file_regenerate",),
    "save_model": ("file_save",),
    "create_drawing": ("drawing_create",),
    "create_drawing_view": ("drawing_create_gen_view",),
    "open_model": ("file_open",),
    "set_dimension": ("dimension_set",),
    "set_parameter": ("parameter_set",),
    "set_feature_state": ("feature_suppress", "feature_resume"),
    "assemble_component": ("file_assemble",),
    "export_model": ("interface_export_file",),
    "export_drawing_pdf": ("interface_export_pdf",),
    "export_image": ("interface_export_image",),
}
MERGES = {f"creo_creoson_{core}": tuple(f"creo_creoson_api_{raw}" for raw in raw_names)
          for core, raw_names in MERGES.items()}
MERGED_ALIASES = {raw: core for core, raw_names in MERGES.items() for raw in raw_names}
PUBLIC_TOOLS = {name: tool for name, tool in TOOLS.items() if name not in MERGED_ALIASES}
ADVANCED_OPTIONS = "creoson_options"


def canonical_tool(tool: types.Tool) -> types.Tool:
    raw_names = MERGES.get(tool.name)
    if raw_names is None:
        return tool
    raw_tools = [TOOLS[name] for name in raw_names]
    options = (
        raw_tools[0].inputSchema if len(raw_tools) == 1 else {
            "type": "object",
            "properties": {_SPECS[raw.name]["function"]: raw.inputSchema for raw in raw_tools},
            "minProperties": 1, "maxProperties": 1, "additionalProperties": False,
        }
    )
    standard = tool.inputSchema
    merged = {
        **standard,
        "properties": {
            **standard["properties"],
            ADVANCED_OPTIONS: {
                **options,
                "description": "Alternative CREOSON request. Send this field by itself. "
                "Results use CREOSON's response fields and may omit the standard mode's additional readback.",
            },
        },
        "required": [],
        "oneOf": [
            {"required": standard["required"], "not": {"required": [ADVANCED_OPTIONS]}},
            {"required": [ADVANCED_OPTIONS], "maxProperties": 1},
        ],
    }
    annotations = tool.annotations
    if annotations and any(raw.annotations and raw.annotations.readOnlyHint is False for raw in raw_tools):
        annotations = annotations.model_copy(update={"readOnlyHint": False})
    return tool.model_copy(update={
        "inputSchema": merged, "annotations": annotations,
        "description": f"{tool.description} Optional creoson_options provides the detailed CREOSON contract.",
    })


def execute_advanced(client: CreosonClient, core: str, options: dict) -> dict:
    raw_names = MERGES[core]
    if len(raw_names) == 1:
        return execute(client, raw_names[0], options)
    action, payload = next(iter(options.items()))
    raw = next(name for name in raw_names if _SPECS[name]["function"] == action)
    return execute(client, raw, payload)


def execute_legacy_alias(client: CreosonClient, name: str, arguments: dict) -> dict:
    try:
        validate(instance=arguments, schema=TOOLS[name].inputSchema)
    except ValidationError as error:
        raise CreosonError(f"Input validation error: {error.message}") from error
    return execute(client, name, arguments)


def execute(client: CreosonClient, name: str, arguments: dict) -> dict:
    spec = _SPECS[name]
    command, function = spec["command"], spec["function"]
    if (command, function) == ("windchill", "authorize"):
        user, password = os.environ.get("CREO_WINDCHILL_USER"), os.environ.get("CREO_WINDCHILL_PASSWORD")
        if not user or not password:
            raise CreosonError("Configure CREO_WINDCHILL_USER and CREO_WINDCHILL_PASSWORD first.")
        return client.call(
            command, function, {"user": user, "password": password}, write=True,
            redact_error=True,
        )
    if (command, function) == ("creo", "delete_files"):
        destination = Path(arguments["dirname"])
        if not destination.is_absolute() or not destination.is_dir():
            raise CreosonError("Specify an existing absolute directory and exact filenames to delete.")
        for filename in arguments["filenames"]:
            if filename in {".", ".."} or ":" in filename:
                raise CreosonError("Specify exact file basenames to delete.")
            exact_name(filename)

    writes = spec["writes"]
    if command == "dimension" and function in {"list", "list_detail"}:
        writes = arguments.get("select", False)
    return client.call(command, function, arguments or None, write=writes,
                       version_sensitive=spec["version_sensitive"])
