"""Generate the additional tool contracts from Simplified Logic's MIT JSON specs."""

import argparse
import json
from pathlib import Path


# The original tool signatures and their verification behavior remain public.
EXISTING = frozenset("""
connection-connect connection-disconnect connection-is_creo_running creo-pwd
creo-set_creo_version file-get_active file-get_fileinfo file-open_errors
file-get_length_units file-get_mass_units file-massprops geometry-bound_box
geometry-get_edges geometry-get_surfaces file-get_transform file-list_instances
file-relations_get familytable-get_row view-activate file-backup
drawing-get_num_sheets interface-import_file
""".split())

# Server process commands use a different HTTP endpoint from the Creo API.
EXCLUDED = {"server-pwd"}

READS = frozenset("""
creo-get_config creo-get_std_color creo-list_dirs creo-list_files
dimension-list dimension-list_detail drawing-get_cur_model drawing-get_cur_sheet
drawing-get_sheet_format drawing-get_sheet_scale drawing-get_sheet_size
drawing-get_view_loc drawing-get_view_scale drawing-get_view_sheet
drawing-is_symbol_def_loaded drawing-list_models drawing-list_symbols drawing-list_view_details
drawing-list_views drawing-view_bound_box
familytable-exists familytable-get_cell familytable-get_header familytable-get_parents
familytable-list_tree familytable-list feature-list feature-list_group_features
feature-list_params feature-list_pattern_features feature-list_selected feature-param_exists
file-exists file-get_accuracy file-get_cur_material file-get_cur_material_wildcard
file-get_unit_system file-has_instances file-is_active file-list file-list_materials file-list_simp_reps
file-list_materials_wildcard file-postregen_relations_get note-exists note-get note-list
layer-list parameter-exists parameter-list view-list view-list_exploded windchill-file_checked_out
windchill-get_workspace windchill-list_workspace_files windchill-list_workspaces
windchill-server_exists windchill-workspace_exists bom-get_paths
""".split())

# Dimension queries can change selection. The adapter marks that case as a write.
SELECTION_TOOLS = {"dimension-list", "dimension-list_detail"}
TYPE_NAMES = {"string": "string", "integer": "integer", "double": "number", "boolean": "boolean"}


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def object_schema(fields: list[dict], objects: dict) -> dict:
    properties = {}
    required = []
    for field in fields:
        name = field["name"]
        properties[name] = field_schema(field, objects)
        if field.get("required") is True:
            required.append(name)
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


def field_schema(field: dict, objects: dict) -> dict:
    kind, _, sub_type = field["type"].partition(":")
    if kind == "array":
        result = {"type": "array", "items": {"type": TYPE_NAMES[sub_type]}}
    elif kind in {"object", "object_array"}:
        nested = object_schema(objects[sub_type]["data"], objects) if sub_type in objects else {"type": "object"}
        result = {"type": "array", "items": nested} if kind == "object_array" else nested
    elif kind == "depends on data type":
        result = {"type": ["string", "number", "boolean"]}
    else:
        result = {"type": TYPE_NAMES[kind]}
    values = field.get("valid_values")
    if values and kind == "string" and "range of" not in values:
        result["enum"] = [item.strip() for item in values.split(",")]
    description = field.get("description", "")
    default = field.get("default")
    if default:
        description += f" Default: {default}."
    if values and "enum" not in result:
        description += f" Values: {values}."
    if field.get("wildcards_allowed"):
        description += " Supports wildcards."
    result["description"] = description.strip()
    return result


def generate(spec_dir: Path) -> list[dict]:
    objects = {path.stem.removeprefix("object-"): load(path) for path in spec_dir.glob("object-*.json")}
    entries = []
    for path in sorted(spec_dir.glob("*.json")):
        if path.stem in EXISTING or path.stem in EXCLUDED or path.stem.startswith("object-"):
            continue
        source = load(path)
        if not isinstance(source, dict) or "spec" not in source:
            continue
        spec = source["spec"]
        notes = spec.get("notes", [])
        command, function = spec["command"], spec["function"]
        fields = spec.get("request", [])
        if path.stem == "windchill-authorize":
            fields = []
        if path.stem == "creo-delete_files":
            # A missing filter means delete everything in the upstream implementation.
            fields = [{**field, "required": True} for field in fields if field["name"] != "filename"]
        contract = object_schema(fields, objects)
        if path.stem == "creo-delete_files":
            contract["properties"]["filenames"]["minItems"] = 1
        if path.stem == "windchill-authorize":
            notes = ["Uses CREO_WINDCHILL_USER and CREO_WINDCHILL_PASSWORD from the server environment."]
        entries.append({
            "command": command,
            "function": function,
            "description": " ".join([spec["function_description"], *notes]),
            "input_schema": contract,
            "writes": path.stem not in READS or path.stem in SELECTION_TOOLS,
            "version_sensitive": any("creo:set_creo_version" in note for note in notes),
        })
    if not entries:
        raise ValueError(f"No CREOSON specs found in {spec_dir}")
    return entries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec_dir", type=Path)
    args = parser.parse_args()
    destination = Path(__file__).parent / "src" / "creo_mcp" / "creoson_catalog.json"
    rows = generate(args.spec_dir)
    lines = ",\n".join("  " + json.dumps(entry, ensure_ascii=False) for entry in rows)
    destination.write_text(f"[\n{lines}\n]\n", encoding="utf-8", newline="\n")
    print(f"Wrote {len(rows)} CREOSON contracts to {destination}")
