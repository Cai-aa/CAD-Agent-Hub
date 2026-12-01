"""Family Table operations addressed by exact model, instance and column."""

from functools import partial
from math import isfinite

from .catalog import MODEL, STRING, VALUE, binding, schema
from .creoson import CreosonError
from .operations import _same_value, exact_name
from .workflow import array, field, read_after_write, records, require_match, run_batch, unique_names


def _base(args):
    return {"file": exact_name(args["model"])}


def _instance(args):
    return {**_base(args), "instance": exact_name(args["instance"])}


def _exists(client, target):
    return field(client.call("familytable", "exists", target), "exists", (bool,))


def _cell(client, target):
    reply = client.call("familytable", "get_cell", target)
    if "value" not in reply:
        raise CreosonError("Creo did not return a value for the requested family cell.")
    return {key: reply[key] for key in ("value", "datatype", "coltype") if key in reply}


def table_definition(client, args):
    target = _base(args)
    with client.transaction:
        columns = records(client.call("familytable", "get_header", target), "columns")
        instances = client.call("familytable", "list", target).get("instances", [])
        if not isinstance(instances, list):
            raise CreosonError("Creo did not return a usable list of family instances.")
    return {"model": target["file"], "columns": columns, "instances": instances}


def table_lineage(client, args):
    target = _base(args)
    with client.transaction:
        parents = client.call("familytable", "get_parents", target).get("parents", [])
        branches = client.call("familytable", "list_tree", {**target, "erase": False})
        if not isinstance(parents, list):
            raise CreosonError("Creo did not return a usable parent list.")
    return {"model": target["file"], "parents": parents, "hierarchy": branches}


def compare_instances(client, args):
    target = _base(args)
    names = unique_names(args["instances"])
    columns = unique_names(args["columns"])
    with client.transaction:
        for name in names:
            if not _exists(client, {**target, "instance": name}):
                raise CreosonError(f"Instance {name} does not exist in the family table.")
        values = [
            {"column": column, "cells": [
                {"instance": name, **_cell(client, {**target, "instance": name, "colid": column})}
                for name in names]}
            for column in columns
        ]
    for row in values:
        first, *others = [cell["value"] for cell in row["cells"]]
        row["different"] = any(not _same_value(first, value) for value in others)
    return {"model": target["file"], "instances": names, "columns": values}


def _validate_cell_value(value, current):
    types_by_kind = {"BOOL": (bool,), "DOUBLE": (int, float), "INTEGER": (int,), "STRING": (str,),
                     "NOTE": (str,)}
    kind = current.get("datatype")
    if kind in types_by_kind and type(value) not in types_by_kind[kind]:
        # Creo uses '*' to restore inheritance from the generic.
        if value != "*":
            raise CreosonError(f"Use a value of the family column's {kind} type.")
    if isinstance(value, float) and not isfinite(value):
        raise CreosonError("Use a finite family cell value.")


def update_cells(client, args):
    target = _instance(args)
    changes = args["changes"]
    columns = unique_names(change["column"] for change in changes)
    with client.transaction:
        if not _exists(client, target):
            raise CreosonError("The instance does not exist in the family table.")
        previous = []
        for column, change in zip(columns, changes):
            before = _cell(client, {**target, "colid": column})
            _validate_cell_value(change["value"], before)
            if "expected_value" in change and not _same_value(before["value"], change["expected_value"]):
                raise CreosonError(f"Family cell {column} changed since inspection.", observed=before["value"],
                                   completed=[])
            previous.append(before["value"])

        def write(entry):
            column, change, before = entry
            target_cell = {**target, "colid": column}
            wanted = change["value"]
            if not _same_value(before, wanted):
                client.call("familytable", "set_cell", {**target_cell, "value": wanted}, write=True)
                actual = read_after_write(lambda: _cell(client, target_cell))
                require_match(_same_value(actual["value"], wanted), "The family cell readback differs.",
                              column=column, observed=actual["value"])
            else:
                actual = {"value": before}
            return {"column": column, "previous_value": before, **actual}

        updated = run_batch(zip(columns, changes, previous), write)
    return {"model": target["file"], "instance": target["instance"], "changes": updated, "verified": True}


def edit_membership(client, args, *, add):
    target = _instance(args)
    with client.transaction:
        before = _exists(client, target)
        if before != add:
            client.call("familytable", "add_inst" if add else "delete_inst", target, write=True)
            require_match(read_after_write(lambda: _exists(client, target)) == add,
                          "The family instance membership readback differs.")
    return {"model": target["file"], "instance": target["instance"], "present": add, "changed": before != add,
            "verified": True}


INSTANCE = {**MODEL, "instance": STRING}
CELL = schema({"column": STRING, "value": VALUE, "expected_value": VALUE}, ("column", "value"))
TOOLS = {entry.tool.name: entry for entry in (
    binding("family_table_definition", "Read column definitions and instance names together for a generic model.",
            table_definition, MODEL),
    binding("family_table_lineage", "Trace a model's generic parents and nested variants.", table_lineage, MODEL),
    binding("family_compare_instances", "Compare selected columns across named family instances.",
            compare_instances, {**MODEL, "instances": array(STRING, minimum=2, maximum=12, unique=True),
                                "columns": array(STRING, maximum=30, unique=True)}),
    binding("family_update_cells", "Apply reviewed cell changes to one instance with per-column readback.",
            update_cells, {**INSTANCE, "changes": array(CELL, maximum=50)}, writes=True),
    binding("family_add_variant", "Add an instance row to a generic model and verify the row is present.",
            partial(edit_membership, add=True), INSTANCE, writes=True),
    binding("family_remove_variant", "Remove the explicitly named family row and verify its absence.",
            partial(edit_membership, add=False), INSTANCE, writes=True),
)}
