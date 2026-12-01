"""Lifecycle, presentation and focused editing for named Creo models."""

from __future__ import annotations

from functools import partial
from pathlib import PurePath

from . import drawing_workflows, operations, variant_workflows, workspace_workflows
from .catalog import BOOLEAN, DRAWING, IDS, INDEX, MODEL, STRING, VALUE, binding, choices, direct
from .creoson import CreosonError
from .workflow import array, field, match_name, read_after_write, records, require_match, unique_names


TEXT = {"type": "string", "maxLength": 16384}
NAMES = array(STRING, maximum=50, unique=True)
SOURCE_TARGET = {**MODEL, "name": STRING, "target_model": STRING, "target_name": STRING}


def _loaded(client, model):
    data = client.call("file", "list", {"file": model})
    return any(match_name(item, model) for item in field(data, "files", (list,)))


def rename_document(client, args):
    current, renamed = unique_names([args["model"], args["new_name"]])
    if PurePath(current).suffix.lower() not in {".prt", ".asm", ".drw"}:
        raise CreosonError("Use the current model name with its Creo extension.")
    if PurePath(current).suffix.casefold() != PurePath(renamed).suffix.casefold():
        raise CreosonError("Use the same Creo extension for both names.")
    request = {"file": current, "new_name": renamed, "onlysession": not args.get("persistent", False)}
    with client.transaction:
        if not _loaded(client, current) or _loaded(client, renamed):
            raise CreosonError("The source model must be loaded and the target name unused.")
        client.call("file", "rename", request, write=True)
        actual = read_after_write(lambda: _loaded(client, renamed) and not _loaded(client, current))
        require_match(actual, "Creo did not confirm the renamed in-session model.")
    return {"previous_name": current, "model": renamed, "session_only": request["onlysession"], "verified": True}


def unload_document(client, args):
    model = operations.exact_name(args["model"])
    with client.transaction:
        present = _loaded(client, model)
        if present:
            client.call("file", "erase", {"file": model, "erase_children": False}, write=True)
            require_match(not read_after_write(lambda: _loaded(client, model)),
                          "Creo still reports the model loaded.", model=model)
    return {"model": model, "unloaded": True, "changed": present}


def _item(client, group, model, name):
    if group == "note":
        target = {"file": model, "name": name}
        present = field(client.call("note", "exists", target), "exists", (bool,))
        return client.call("note", "get", target) if present else None
    return operations._read_named(client, group, {"parameter": "paramlist", "dimension": "dimlist"}[group], model, name)


def copy_item(client, args, *, group):
    model, name, target_model, target_name = (
        operations.exact_name(args[key]) for key in ("model", "name", "target_model", "target_name")
    )
    with client.transaction:
        source = _item(client, group, model, name)
        if source is None or _item(client, group, target_model, target_name) is not None:
            raise CreosonError("The source item must exist and the target name must be unused.")
        client.call(group, "copy", {"file": model, "name": name, "to_file": target_model,
                                   "to_name": target_name}, write=True)
        copied = read_after_write(lambda: _item(client, group, target_model, target_name))
        # Copied dimensions can be exposed under a symbolic value rather than a
        # driving dimension value by the running Creo version.
        require_match(copied is not None, "Creo did not return the copied item.", target=target_name)
        if group in {"parameter", "note"}:
            require_match("value" in source and operations._same_value(copied.get("value"), source["value"]),
                          "The copied item differs from the source.", target=target_name)
    return {"model": target_model, "name": target_name, "item": copied, "verified": True}


def delete_item(client, args, *, group):
    model, name = (operations.exact_name(args[key]) for key in ("model", "name"))
    with client.transaction:
        source = _item(client, group, model, name)
        if source is None:
            return {"model": model, "name": name, "removed": False, "verified": True}
        if "expected_value" in args and not operations._same_value(source.get("value"), args["expected_value"]):
            raise CreosonError("The item changed since inspection.", observed=source.get("value"))
        client.call(group, "delete", {"file": model, "name": name}, write=True)
        require_match(read_after_write(lambda: _item(client, group, model, name)) is None,
                      "Creo still reports the deleted item.", name=name)
    return {"model": model, "name": name, "removed": True, "verified": True}


def label_dimension(client, args):
    model, name = (operations.exact_name(args[key]) for key in ("model", "name"))
    target = {"file": model, "name": name}
    with client.transaction:
        if _item(client, "dimension", model, name) is None:
            raise CreosonError("The exact dimension was not found.")
        result = client.call("dimension", "set_text", {**target, "text": args["text"]}, write=True)
        rows = records(read_after_write(lambda: client.call("dimension", "list_detail", {
            "file": model, "names": [name],
        })), "dimlist")
        details = next((row for row in rows if match_name(row.get("name"), name)), {})
        value = details.get("text", result.get("text"))
        if value is not None:
            require_match(value == args["text"], "The displayed dimension text differs.", observed=value)
    return {"model": model, "name": name, "write_accepted": True, "text_verified": value is not None}


def edit_feature_parameter(client, args, *, remove):
    model, feature, parameter = (operations.exact_name(args[key]) for key in ("model", "feature", "parameter"))
    target = {"file": model, "name": feature}

    def current():
        rows = records(client.call("feature", "list_params", {**target, "params": [parameter]}), "paramlist")
        matches = [row for row in rows if match_name(row.get("name", row.get("param")), parameter)]
        if len(matches) > 1:
            raise CreosonError("The feature parameter is ambiguous.")
        return next(iter(matches), None)

    with client.transaction:
        before = current()
        if "expected_value" in args and (before is None or not operations._same_value(
            before.get("value"), args["expected_value"]
        )):
            raise CreosonError("The feature parameter changed since inspection.")
        if remove:
            if before is not None:
                client.call("feature", "delete_param", {**target, "param": parameter}, write=True)
        else:
            value_type = operations.parameter_type(before, args)
            client.call("feature", "set_param", {**target, "param": parameter, "type": value_type,
                                                "value": args["value"], "no_create": before is not None}, write=True)
        actual = read_after_write(current)
        matches = actual is None if remove else actual is not None and operations._same_value(
            actual.get("value"), args["value"]
        )
        require_match(matches, "The feature parameter readback differs.", observed=actual)
    return {"model": model, "feature": feature, "parameter": parameter, "item": actual, "verified": True}


def remove_sheet(client, args):
    with client.transaction:
        target = drawing_workflows._sheet_target(client, args)
        before = drawing_workflows._sheets(client, target)
        if before != args["expected_sheets"] or before <= 1:
            raise CreosonError("The sheet count changed or the sheet is the drawing's last sheet.", observed=before)
        client.call("drawing", "delete_sheet", target, write=True)
        count = read_after_write(lambda: drawing_workflows._sheets(client, target))
        require_match(count == before - 1, "Creo did not confirm deletion of one drawing sheet.", sheet_count=count)
    return {"drawing": target["drawing"], "sheet": target["sheet"], "sheet_count": count, "verified": True}


def remove_view(client, args):
    target = drawing_workflows._target(args)
    name = operations.exact_name(args["view"])
    with client.transaction:
        before = drawing_workflows._find_view(drawing_workflows._views(client, target), name)
        if before is None:
            raise CreosonError("The drawing view was not found.")
        sheet = before.get("sheet")
        payload = {**target, "view": name, "del_children": args.get("with_children", False)}
        if type(sheet) is int:
            payload["sheet"] = sheet
        client.call("drawing", "delete_view", payload, write=True)
        views = read_after_write(lambda: drawing_workflows._views(client, target))
        require_match(drawing_workflows._find_view(views, name) is None, "Creo still reports the removed view.")
    return {"drawing": target["drawing"], "view": name, "verified": True}


def detach_model(client, args):
    target = drawing_workflows._target(args)
    model = operations.exact_name(args["model"])

    def present():
        files = field(client.call("drawing", "list_models", target), "files", (list,))
        return any(match_name(value if isinstance(value, str) else value.get("file"), model)
                   for value in files if isinstance(value, (str, dict)))

    with client.transaction:
        before = present()
        if before:
            client.call("drawing", "delete_models", {**target, "model": model,
                                                     "delete_views": args.get("with_views", False)}, write=True)
            require_match(not read_after_write(present), "Creo still reports the linked drawing model.")
    return {"drawing": target["drawing"], "model": model, "changed": before, "verified": True}


def delete_family_table(client, args):
    target = {"file": operations.exact_name(args["model"])}
    with client.transaction:
        expected = {row.casefold() for row in unique_names(args["expected_instances"])}
        definition = variant_workflows.table_definition(client, args)
        found = {value.casefold() for value in definition["instances"] if isinstance(value, str)}
        if expected != found:
            raise CreosonError("The family instance list changed since inspection.", observed=sorted(found))
        client.call("familytable", "delete", target, write=True)
        items = read_after_write(lambda: client.call("file", "list_instances", target))
        values = field(items, "instances", (list,))
        require_match(not values, "Creo still reports family table instances.", observed=values)
    return {"model": target["file"], "removed": True, "verified": True}


def replace_family_occurrence(client, args):
    assembly, current, replacement = (
        operations.exact_name(args[key]) for key in ("assembly", "current_instance", "replacement")
    )
    path = args["occurrence_path"]
    with client.transaction:
        target = {"file": assembly, "cur_inst": current, "cur_model": operations.exact_name(args["generic"]),
                  "path": path, "new_inst": replacement}
        client.call("familytable", "replace", target, write=True)
        # Use the occurrence address rather than a name appearing elsewhere in the assembly.
        info = read_after_write(lambda: client.call("bom", "get_paths", {"file": assembly, "paths": True}))
        pending = [info.get("children")]
        while pending:
            node = pending.pop()
            if isinstance(node, list):
                pending.extend(node)
            elif isinstance(node, dict):
                if node.get("path") == path and match_name(node.get("file"), replacement):
                    return {"assembly": assembly, "occurrence_path": path, "instance": replacement, "verified": True}
                pending.append(node.get("children"))
    raise CreosonError("Creo accepted the replacement, but the target occurrence could not be confirmed.",
                       write_accepted=True, occurrence_path=path)


def modify_workspace(client, args, *, delete):
    name = operations.exact_name(args["name"])
    with client.transaction:
        if not workspace_workflows._exists(client, name):
            raise CreosonError("The named Windchill workspace was not found.")
        target = {"workspace": name}
        if delete:
            client.call("windchill", "delete_workspace", target, write=True)
            require_match(not read_after_write(lambda: workspace_workflows._exists(client, name)),
                          "Windchill still reports the deleted workspace.")
            return {"workspace": name, "removed": True, "verified": True}
        files = unique_names(args["files"])
        result = client.call("windchill", "clear_workspace", {**target, "filenames": files}, write=True)
        return {"workspace": name, "requested_files": files, "response": result, "write_accepted": True}


def empty_workspace(client, args):
    name = operations.exact_name(args["name"])
    expected = {file.casefold() for file in unique_names(args["expected_files"])}

    def contents():
        result = workspace_workflows.workspace_contents(client, {"expected_active": name})
        values = [item if isinstance(item, str) else item.get("filename") if isinstance(item, dict) else None
                  for item in result["files"]]
        if any(not isinstance(value, str) for value in values):
            raise CreosonError("Windchill did not return a usable complete filename list.")
        return unique_names(values)

    with client.transaction:
        before = contents()
        if {file.casefold() for file in before} != expected:
            raise CreosonError("The workspace file list changed since review.", observed=before)
        if before:
            client.call("windchill", "clear_workspace", {"workspace": name, "filenames": before}, write=True)
            remaining = read_after_write(contents)
            require_match(not remaining, "Windchill still reports files in the workspace.", remaining=remaining)
    return {"workspace": name, "removed_files": before, "verified": True}


MODEL_NAME = {**MODEL, "name": STRING}
FEATURE_PARAMETER = {**MODEL, "feature": STRING, "parameter": STRING, "expected_value": VALUE}
TOOLS = {route.tool.name: route for route in (
    binding("document_rename", "Rename the exact loaded Creo model and verify the new identity.",
            rename_document, {**MODEL, "new_name": STRING, "persistent": BOOLEAN},
            required=("model", "new_name"), writes=True),
    direct("document_close_window", "Close the display window for one exact Creo model.", "file:close_window", MODEL,
           writes=True),
    binding("document_unload", "Erase one exact model from Creo memory and verify its absence. Disk files remain.",
            unload_document, MODEL, writes=True),
    direct("document_refresh_view", "Refit and refresh the window for one exact model.", "file:refresh", MODEL, writes=True),
    direct("document_repaint_view", "Repaint the display of one exact Creo model.", "file:repaint", MODEL, writes=True),
    direct("document_exploded_views", "List the named exploded states of a loaded assembly.", "view:list_exploded", MODEL),
    direct("document_capture_orientation", "Save the displayed orientation under an explicit model view name.",
           "view:save", MODEL_NAME, writes=True),
    direct("layer_set_visibility", "Show or hide one named layer on an exact model.", "layer:show",
           {**MODEL, "name": STRING, "visible": BOOLEAN}, rename={"model": "file", "visible": "show"}, writes=True),
    direct("layer_remove", "Remove one exact layer from a named model.", "layer:delete", MODEL_NAME, writes=True),
    binding("parameter_duplicate", "Copy one model parameter to a distinct explicit destination and read it back.",
            partial(copy_item, group="parameter"), SOURCE_TARGET, writes=True),
    binding("parameter_remove", "Remove an exact model parameter and verify its absence.",
            partial(delete_item, group="parameter"), {**MODEL_NAME, "expected_value": VALUE},
            required=("model", "name"), writes=True),
    binding("annotation_duplicate_note", "Copy one named note between explicit model targets.",
            partial(copy_item, group="note"), SOURCE_TARGET, writes=True),
    binding("annotation_remove_note", "Remove an exact note and verify its absence.",
            partial(delete_item, group="note"), {**MODEL_NAME, "expected_value": TEXT},
            required=("model", "name"), writes=True),
    binding("dimension_duplicate", "Copy one named dimension using Creo's dimension copy interface.",
            partial(copy_item, group="dimension"), SOURCE_TARGET, writes=True),
    binding("dimension_set_display_text", "Set the display text of a named Creo dimension.",
            label_dimension, {**MODEL_NAME, "text": TEXT}, writes=True),
    direct("dimension_pick_in_window", "Wait for dimension selection in the named model's active Creo window.",
           "dimension:user_select", {**MODEL, "max": {**INDEX, "maximum": 20}}, required=("model",)),
    binding("feature_write_parameter", "Set a parameter on one exact named feature and verify its value.",
            partial(edit_feature_parameter, remove=False),
            {**FEATURE_PARAMETER, "value": VALUE, "create_type": choices("STRING", "INTEGER", "DOUBLE", "BOOL")},
            required=("model", "feature", "parameter", "value"), writes=True),
    binding("feature_remove_parameter", "Remove a parameter from one exact named feature.",
            partial(edit_feature_parameter, remove=True), FEATURE_PARAMETER,
            required=("model", "feature", "parameter"), writes=True),
    binding("drawing_remove_sheet", "Delete a sheet and confirm the drawing lost exactly one sheet.",
            remove_sheet, {**DRAWING, "sheet": INDEX, "expected_sheets": INDEX}, writes=True),
    binding("drawing_remove_view", "Delete an exact view. Optionally include its dependent child views.",
            remove_view, {**DRAWING, "view": STRING, "with_children": BOOLEAN}, required=("drawing", "view"), writes=True),
    binding("drawing_unlink_model", "Remove one model association from the drawing and verify its absence.",
            detach_model, {**DRAWING, **MODEL, "with_views": BOOLEAN}, required=("drawing", "model"), writes=True),
    direct("family_materialize_variant", "Generate or retrieve the file for a named family instance.",
           "familytable:create_inst", {**MODEL, "instance": STRING}, writes=True),
    binding("family_remove_table", "Delete a generic's family table after checking its complete instance list.",
            delete_family_table, {**MODEL, "expected_instances": array(STRING, minimum=0, maximum=500, unique=True)},
            writes=True),
    binding("family_replace_occurrence", "Replace a specific occurrence with another instance of its generic.",
            replace_family_occurrence, {"assembly": STRING, "generic": STRING, "current_instance": STRING,
                                        "replacement": STRING, "occurrence_path": IDS}, writes=True),
    binding("workspace_remove_files", "Remove explicit files from the named Windchill workspace.",
            partial(modify_workspace, delete=False), {"name": STRING, "files": NAMES}, writes=True),
    binding("workspace_empty", "Empty the active workspace after checking the complete expected file list.",
            empty_workspace, {"name": STRING, "expected_files": array(STRING, minimum=0, maximum=2000, unique=True)},
            writes=True),
    binding("workspace_delete", "Delete the exact named Windchill workspace and verify its absence.",
            partial(modify_workspace, delete=True), {"name": STRING}, writes=True),
)}
