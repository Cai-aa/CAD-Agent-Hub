"""Assembly inspection and occurrence-level placement."""

from collections import Counter
from math import isfinite

from .catalog import BOOLEAN, DIRECTORY, IDS, NUMBER, STRING, binding, choices, schema
from .creoson import CreosonError
from .operations import _local_path, exact_name
from .workflow import array, field, match_name, read_after_write, records, require_match, run_batch


def _nodes(client, assembly, *, skeletons=False):
    tree = client.call("bom", "get_paths", {"file": assembly, "paths": True, "skeletons": skeletons})
    root = tree.get("children")
    if isinstance(root, dict):
        tree = root
    reported = tree.get("file")
    if reported is not None and not match_name(reported, assembly):
        raise CreosonError("Creo returned a BOM for a different assembly.", observed=reported)
    def visit(children):
        for item in children:
            yield item
            yield from visit(records(item, "children"))
    return list(visit(records(tree, "children")))


def _path(row):
    return row.get("path", row.get("component_path"))


def inventory(client, args):
    root = exact_name(args["assembly"])
    parts = {}
    for item in _nodes(client, root, skeletons=args.get("include_skeletons", False)):
        name = item.get("file", item.get("name"))
        if not isinstance(name, str):
            raise CreosonError("Creo did not identify a component in the assembly tree.")
        part = parts.setdefault(name.casefold(), {"model": name, "quantity": 0, "paths": []})
        part["quantity"] += 1
        if isinstance(path := _path(item), list):
            part["paths"].append(path)
    return {"assembly": root, "occurrences": sum(part["quantity"] for part in parts.values()),
            "models": sorted(parts.values(), key=lambda part: part["model"].casefold())}


def inspect_placements(client, args):
    root = exact_name(args["assembly"])
    paths = args["occurrences"]
    with client.transaction:
        index = {}
        for item in _nodes(client, root, skeletons=True):
            path = _path(item)
            if isinstance(path, list) and all(type(value) is int for value in path):
                index[tuple(path)] = item
        missing = [path for path in paths if tuple(path) not in index]
        if missing:
            raise CreosonError("Some occurrence paths were not found in the assembly.", missing=missing)
        def inspect(path):
            row = index[tuple(path)]
            result = client.call("file", "get_transform", {"asm": root, "path": path})
            return {"path": path, "model": row.get("file", row.get("name")), "transform": result}
        placements = run_batch(paths, inspect)
    return {"assembly": root, "placements": placements}


def place_component(client, args):
    root, component = [exact_name(args[key]) for key in ("assembly", "component")]
    wires = []
    for pair in args["constraints"]:
        kind = pair["relation"]
        offset = pair.get("offset")
        if (offset is not None) != (kind in {"mate_offset", "align_offset"}):
            raise CreosonError("Supply an offset for offset constraints only.")
        wire = {"type": kind, "asmref": exact_name(pair["assembly_reference"]),
                "compref": exact_name(pair["component_reference"])}
        if offset is not None:
            if not isfinite(offset):
                raise CreosonError("Use a finite component offset.")
            wire["offset"] = offset
        wires.append(wire)
    payload = {"file": component, "into_asm": root, "constraints": wires}
    parent = args.get("parent_path", [])
    if parent:
        payload["path"] = parent
    if "directory" in args:
        path = _local_path(args["directory"])
        if not path.is_dir():
            raise CreosonError("The model directory must already exist.")
        payload["dirname"] = str(path)
    with client.transaction:
        before = _nodes(client, root, skeletons=True)
        paths = {tuple(path) for item in before if isinstance(path := _path(item), list)
                 and all(type(value) is int for value in path)}
        if parent and tuple(parent) not in paths:
            raise CreosonError("The requested parent occurrence does not exist.")
        write = client.call("file", "assemble", payload, write=True, version_sensitive=True)
        feature_id = read_after_write(lambda: field(write, "featureid", (int,)))
        occurrence = [*parent, feature_id]
        observed = read_after_write(lambda: inspect_placements(client, {"assembly": root, "occurrences": [occurrence]}))
        observed = observed["placements"][0]
        require_match(tuple(occurrence) not in paths and match_name(observed["model"], component),
                      "The placed component identity did not verify.", observed=observed)
    return {"assembly": root, "component": component, "occurrence": occurrence,
            "transform": observed["transform"], "verified": True}


def review_bom_delta(client, args):
    left, right = [exact_name(args[key]) for key in ("reference", "candidate")]
    with client.transaction:
        def counts(assembly):
            models = inventory(client, {"assembly": assembly, "include_skeletons": args.get("include_skeletons", False)})
            return Counter({item["model"].casefold(): item["quantity"] for item in models["models"]})
        before, after = counts(left), counts(right)
    delta = [{"model": model, "reference_quantity": before[model], "candidate_quantity": after[model]}
             for model in sorted(before.keys() | after.keys()) if before[model] != after[model]]
    return {"reference": left, "candidate": right, "quantity_changes": delta, "same_quantities": not delta}


ASSEMBLY = {"assembly": STRING}
CONSTRAINT = schema({"relation": choices("mate", "align", "mate_offset", "align_offset", "insert", "csys"),
                     "assembly_reference": STRING, "component_reference": STRING, "offset": NUMBER},
                    ("relation", "assembly_reference", "component_reference"))
TOOLS = {entry.tool.name: entry for entry in (
    binding("assembly_component_inventory", "Roll up native occurrence counts by model and include their paths.",
            inventory, {**ASSEMBLY, "include_skeletons": BOOLEAN}, required=("assembly",)),
    binding("assembly_review_placements", "Read the root-frame transforms of explicit occurrence paths.",
            inspect_placements, {**ASSEMBLY, "occurrences": array(IDS, maximum=30, unique=True)}),
    binding("assembly_place_constrained", "Insert a component with several constraints and verify its occurrence.",
            place_component, {**ASSEMBLY, "component": STRING, "constraints": array(CONSTRAINT, maximum=8),
                              "directory": DIRECTORY, "parent_path": IDS},
            required=("assembly", "component", "constraints"), writes=True),
    binding("assembly_compare_quantities", "Compare component quantities in two loaded assemblies.",
            review_bom_delta, {"reference": STRING, "candidate": STRING, "include_skeletons": BOOLEAN},
            required=("reference", "candidate")),
)}
