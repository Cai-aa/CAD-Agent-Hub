"""Model review, engineering edits, annotations and material workflows."""

from functools import partial
from math import isfinite
from sys import float_info

from . import operations
from .catalog import BOOLEAN, DIRECTORY, INDEX, MODEL, NUMBER, STRING, VALUE, binding, choices, schema
from .creoson import CreosonError
from .workflow import array, field, match_name, read_after_write, records, require_match, run_batch, unique_names

MODEL_SET = array(STRING, maximum=50, unique=True)
TRIPLE = {"type": "array", "minItems": 3, "maxItems": 3, "items": NUMBER}
TEXT_LINES = array({"type": "string"}, minimum=0, maximum=500)


def dimension_details(client, args):
    model = operations.exact_name(args["model"])
    names = unique_names(args.get("dimensions", []))
    request = {"file": model}
    if names:
        request["names"] = names
    dimensions = records(client.call("dimension", "list_detail", request), "dimlist")
    if names:
        requested = {name.casefold() for name in names}
        dimensions = [item for item in dimensions if str(item.get("name", "")).casefold() in requested]
    found = {str(item.get("name", "")).casefold() for item in dimensions}
    return {"model": model, "dimensions": dimensions,
            "missing": [name for name in names if name.casefold() not in found]}


def feature_metadata(client, args):
    model = operations.exact_name(args["model"])
    feature = args["feature_id"]
    target = {"file": model, "feat_id": feature, "inc_unnamed": True}
    if "parameter_names" in args:
        target["params"] = unique_names(args["parameter_names"])
    data = client.call("feature", "list_params", target)
    return {"model": model, "feature_id": feature, "parameters": records(data, "paramlist")}


def feature_members(client, args):
    model = operations.exact_name(args["model"])
    name = operations.exact_name(args["container"])
    function, selector = {"group": ("list_group_features", "group_name"),
                          "pattern": ("list_pattern_features", "pattern_name")}[args["kind"]]
    return {"model": model, "container": name, "kind": args["kind"],
            "members": records(client.call("feature", function, {"file": model, selector: name}), "featlist")}


def unit_system(client, args):
    model = operations.exact_name(args["model"])
    with client.transaction:
        units = operations.model_units(client, {"model": model})
        name = field(client.call("file", "get_unit_system", {"file": model}), "name", (str,))
    return {**units, "system": name}


def switch_units(client, args):
    model = operations.exact_name(args["model"])
    wanted = operations.exact_name(args["system"])
    with client.transaction:
        before = unit_system(client, {"model": model})
        if not match_name(before["system"], args["expected_system"]):
            raise CreosonError("The unit system changed since inspection.", observed=before)
        if match_name(before["system"], wanted):
            return {**before, "changed": False, "verified": True}
        client.call("file", "set_unit_system", {"file": model, "name": wanted,
                    "convert": args["behavior"] == "preserve_geometry"}, write=True)
        after = read_after_write(lambda: unit_system(client, {"model": model}))
        require_match(match_name(after["system"], wanted),
                      "The active unit system did not match the request.", observed=after)
    return {"before": before, "after": after, "changed": True, "verified": True}


def _edit_values(client, args, *, dimensions):
    model = operations.exact_name(args["model"])
    edits = args["changes"]
    unique_names(item["name"] for item in edits)
    group, key = ("dimension", "dimlist") if dimensions else ("parameter", "paramlist")
    setter = operations.set_dimension if dimensions else operations.set_parameter
    regenerate = args.get("regenerate", False)
    if regenerate and client.creo_version is None:
        raise CreosonError("Batch regeneration needs --creo-version before any edit.", completed=[])
    with client.transaction:
        for change in edits:
            current = operations._read_named(client, group, key, model, change["name"])
            if dimensions:
                if not -float_info.max <= change["value"] <= float_info.max:
                    raise CreosonError("Specify a finite dimension value.", completed=[])
                if current is not None and type(current.get("value")) not in (float, int):
                    raise CreosonError(f"Dimension {change['name']} did not read as a number.", completed=[])
            else:
                operations.parameter_type(current, change)
            if current is None:
                if not dimensions and "create_type" in change and "expected_value" not in change:
                    continue
                raise CreosonError(f"{group.capitalize()} {change['name']} does not exist.", completed=[])
            if "expected_value" in change and not operations._same_value(current.get("value"), change["expected_value"]):
                raise CreosonError(f"{group.capitalize()} {change['name']} changed since inspection.",
                                   actual=current.get("value"), completed=[])
        changed = run_batch(edits, lambda item: setter(client, {"model": model, **item}))
        if regenerate:
            try:
                client.call("file", "regenerate", {"file": model}, write=True, version_sensitive=True)
            except CreosonError as error:
                raise CreosonError(f"Edits were applied. Regeneration failed: {error}",
                                   **{**error.details, "completed": changed}) from error
            for change in edits:
                current = read_after_write(
                    lambda: operations._read_named(client, group, key, model, change["name"]), completed=changed
                )
                after = current.get("value") if current else None
                require_match(operations._same_value(after, change["value"]),
                              "A value changed during regeneration.", name=change["name"], observed=after,
                              completed=changed)
    return {"model": model, "changes": changed, "regenerated": regenerate}


def relation_lines(client, args):
    model = operations.exact_name(args["model"])
    group = args["phase"]
    request = {"file": model}
    function = "postregen_relations_get" if group == "after_regeneration" else "relations_get"
    reply = client.call("file", function, request)
    lines = reply.get("relations", [])
    if not isinstance(lines, list) or any(not isinstance(line, str) for line in lines):
        raise CreosonError("Creo did not return usable relation lines.")
    return {"model": model, "phase": group, "lines": lines}


def replace_relations(client, args):
    with client.transaction:
        before = relation_lines(client, args)
        if before["lines"] != args["expected_lines"]:
            raise CreosonError("Relation lines changed since review.", observed=before["lines"])
        if before["lines"] == args["lines"]:
            return {**before, "changed": False, "verified": True}
        function = "postregen_relations_set" if args["phase"] == "after_regeneration" else "relations_set"
        client.call("file", function, {"file": before["model"], "relations": args["lines"]}, write=True)
        after = read_after_write(lambda: relation_lines(client, args))
        require_match(after["lines"] == args["lines"], "The relation lines read back differ.", observed=after["lines"])
        return {**after, "changed": True, "verified": True}


def rename_feature(client, args):
    model = operations.exact_name(args["model"])
    feature_id = args["feature_id"]
    name = operations.exact_name(args["label"])
    def inventory():
        return records(client.call("feature", "list", {"file": model, "paths": True, "inc_unnamed": True}), "featlist")
    def feature_name(rows):
        matches = [row.get("name") for row in rows if row.get("feat_id") == feature_id
                   and len(row.get("path") or []) == 0]
        if len(matches) != 1:
            raise CreosonError(f"Could not identify one feature numbered {feature_id} in {model}.")
        return matches[0]
    with client.transaction:
        before = inventory()
        previous = feature_name(before)
        if match_name(previous, name):
            return {"model": model, "feature_id": feature_id, "label": previous, "changed": False}
        if any(match_name(row.get("name"), name) and not row.get("path") for row in before):
            raise CreosonError(f"Feature name {name} is already in use.")
        client.call("feature", "rename", {"file": model, "feat_id": feature_id, "new_name": name}, write=True)
        actual = read_after_write(lambda: feature_name(inventory()))
        require_match(match_name(actual, name), "The feature name read back differs.", observed=actual)
    return {"model": model, "feature_id": feature_id, "label": actual, "previous_label": previous,
            "changed": True, "verified": True}


def parameter_designation(client, args):
    model = operations.exact_name(args["model"])
    parameter = operations.exact_name(args["parameter"])
    desired = args["publish_to_plm"]
    def read():
        row = operations._read_named(client, "parameter", "paramlist", model, parameter)
        if row is None:
            raise CreosonError(f"Parameter {parameter} was not found in {model}.")
        return field(row, "designate", (bool,))
    with client.transaction:
        before = read()
        if before != desired:
            client.call("parameter", "set_designated", {"file": model, "name": parameter, "designate": desired},
                        write=True)
            require_match(read_after_write(read) == desired, "Parameter designation did not match the request.")
    return {"model": model, "parameter": parameter, "designated": desired, "changed": before != desired,
            "verified": True}


def material_inventory(client, args):
    def inspect(model):
        target = {"file": model}
        current = client.call("file", "get_cur_material", target).get("material")
        materials = client.call("file", "list_materials", target).get("materials", [])
        if not isinstance(materials, list):
            raise CreosonError(f"Creo did not return the loaded materials for {model}.")
        return {"model": model, "assigned": current, "loaded": materials}
    with client.transaction:
        return {"parts": run_batch(unique_names(args["models"]), inspect)}


def assign_material(client, args):
    model = operations.exact_name(args["model"])
    material = operations.exact_name(args["material"])
    target = {"file": model}
    def current():
        return client.call("file", "get_cur_material", target).get("material")
    with client.transaction:
        before = current()
        if "expected_material" in args and not match_name(before, args["expected_material"]):
            raise CreosonError("The material assignment changed since inspection.", observed=before)
        if match_name(before, material):
            return {"model": model, "material": before, "changed": False, "verified": True}
        if "library_file" in args:
            path = operations._local_path(args["library_file"])
            if not path.is_file() or path.suffix.lower() not in {".mtl", ".mat"} or not match_name(path.stem, material):
                raise CreosonError("Provide an existing .mtl or .mat file whose base name matches the material.")
            client.call("file", "load_material_file", {**target, "material": path.name,
                        "dirname": str(path.parent)}, write=True)
        client.call("file", "set_cur_material", {**target, "material": material}, write=True)
        actual = read_after_write(current)
        require_match(match_name(actual, material), "The assigned material read back differs.", observed=actual)
    return {"model": model, "material": actual, "previous_material": before, "changed": True, "verified": True}


def read_notes(client, args):
    model = operations.exact_name(args["model"])
    target = {"file": model, "get_expanded": args.get("expand_symbols", False)}
    if "labels" in args:
        target["names"] = unique_names(args["labels"])
    return {"model": model, "notes": records(client.call("note", "list", target), "itemlist")}


def write_note(client, args):
    model, name = [operations.exact_name(args[key]) for key in ("model", "label")]
    target = {"file": model, "name": name}
    def current():
        reply = client.call("note", "exists", target)
        if not reply.get("exists"):
            return None
        return field(client.call("note", "get", target), "value", (str,))
    point = args.get("location")
    if point is not None and not all(isfinite(value) for value in point):
        raise CreosonError("Use finite coordinates for a note location.")
    with client.transaction:
        before = current()
        if "expected_text" in args and before != args["expected_text"]:
            raise CreosonError("The note text changed since inspection.", observed=before)
        payload = {**target, "value": args["text"]}
        if point is not None:
            payload["location"] = dict(zip(("x", "y", "z"), point))
        client.call("note", "set", payload, write=True)
        actual = read_after_write(current)
        require_match(actual == args["text"], "The note text read back differs.", observed=actual)
    return {"model": model, "label": name, "text": actual, "previous_text": before, "text_verified": True}


def working_folder(client, args):
    directory = operations._local_path(args["folder"])
    if not directory.is_dir():
        raise CreosonError("The Creo working folder must already exist.")
    def read():
        return operations._local_path(field(client.call("creo", "pwd"), "dirname", (str,)))
    with client.transaction:
        before = read()
        if before != directory:
            client.call("creo", "cd", {"dirname": str(directory)}, write=True)
            require_match(read_after_write(read) == directory, "Creo did not switch to the requested folder.")
    return {"folder": str(directory), "previous_folder": str(before), "verified": True}


PHASE = choices("before_regeneration", "after_regeneration")
DIMENSION_EDIT = schema({"name": STRING, "value": NUMBER, "expected_value": NUMBER}, ("name", "value"))
PARAMETER_EDIT = schema({"name": STRING, "value": VALUE, "expected_value": VALUE,
                         "create_type": choices("STRING", "INTEGER", "DOUBLE", "BOOL")}, ("name", "value"))

TOOLS = {entry.tool.name: entry for entry in (
    binding("inspect_dimension_details", "Review dimensions together with tolerances and drawing metadata.",
            dimension_details, {**MODEL, "dimensions": array(STRING, unique=True)}, required=("model",)),
    binding("inspect_feature_metadata", "Review parameters owned by one feature ID.",
            feature_metadata, {**MODEL, "feature_id": INDEX, "parameter_names": array(STRING, unique=True)},
            required=("model", "feature_id")),
    binding("inspect_feature_members", "Identify the Creo feature IDs belonging to a group or pattern.",
            feature_members, {**MODEL, "container": STRING, "kind": choices("group", "pattern")}),
    binding("inspect_unit_system", "Report a model's named unit system and its active length and mass units.",
            unit_system, MODEL),
    binding("edit_unit_system", "Switch to a named unit system with explicit geometry conversion behavior.",
            switch_units, {**MODEL, "system": STRING, "expected_system": STRING,
                           "behavior": choices("preserve_geometry", "reinterpret_values")}, writes=True),
    binding("edit_dimension_batch", "Preflight the old values, edit named dimensions and verify each new value.",
            partial(_edit_values, dimensions=True),
            {**MODEL, "changes": array(DIMENSION_EDIT), "regenerate": BOOLEAN},
            required=("model", "changes"), writes=True),
    binding("edit_parameter_batch", "Preflight and apply a set of typed parameter edits with per-item readback.",
            partial(_edit_values, dimensions=False),
            {**MODEL, "changes": array(PARAMETER_EDIT), "regenerate": BOOLEAN},
            required=("model", "changes"), writes=True),
    binding("inspect_relation_stage", "Read the ordered source lines for one regeneration phase.",
            relation_lines, {**MODEL, "phase": PHASE}),
    binding("edit_relation_stage", "Replace the relation lines for one phase if the reviewed source still matches.",
            replace_relations, {**MODEL, "phase": PHASE, "expected_lines": TEXT_LINES, "lines": TEXT_LINES}, writes=True),
    binding("edit_feature_label", "Rename one feature by ID and verify the new label in the feature tree.",
            rename_feature, {**MODEL, "feature_id": INDEX, "label": STRING}, writes=True),
    binding("edit_parameter_designation", "Set whether a model parameter is designated for PLM.",
            parameter_designation, {**MODEL, "parameter": STRING, "publish_to_plm": BOOLEAN}, writes=True),
    binding("material_review_parts", "Compare assigned and loaded materials across a named set of parts.",
            material_inventory, {"models": MODEL_SET}),
    binding("material_assign", "Assign a loaded material or load it from a library file and verify the assignment.",
            assign_material, {**MODEL, "material": STRING, "expected_material": STRING, "library_file": STRING},
            required=("model", "material"), writes=True),
    binding("annotation_read_notes", "Read model notes and optionally resolve their parameter symbols.",
            read_notes, {**MODEL, "labels": array(STRING, unique=True), "expand_symbols": BOOLEAN}, required=("model",)),
    binding("annotation_write_note", "Write a named model note with optional placement and verify the text.",
            write_note, {**MODEL, "label": STRING, "text": STRING, "expected_text": STRING, "location": TRIPLE},
            required=("model", "label", "text"), writes=True),
    binding("session_switch_folder", "Change Creo's working folder to an existing local directory and verify it.",
            working_folder, {"folder": DIRECTORY}, writes=True),
)}
