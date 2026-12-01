"""Model edits that run directly on a loaded Creo part through Pro/TOOLKIT."""

from functools import partial
from pathlib import Path

from .catalog import BOOLEAN, binding, choices, schema
from .creoson import CreosonError
from .native_schema import ENTITY_ID
from .skeleton_tools import ASSEMBLY, NAME, TEMPLATE, helper_protocol, request


def _fields(data, keys):
    if any(type(data.get(key)) is not int or data[key] < 0 for key in keys):
        raise CreosonError("Creo's helper returned incomplete geometry evidence.", write_outcome="unknown")
    return {key: data[key] for key in keys}


def create_body(client, args, *, runner):
    part = args["model"]
    data = request(client, runner, ["body_create", Path(part).stem], writes=True)
    return {"model": part, **_fields(data, ("body_id", "body_count", "active_bodies")), "verified": True}


def partition_body(client, args, *, runner):
    part = args["model"]
    cutter_kind, cutter_id = next(iter(args["cutter"].items()))
    operation = args["operation"]
    if operation == "split" and "keep_region" in args:
        raise CreosonError("Select a region only when trimming one side of the body.")
    data = request(client, runner, ["body_partition", Path(part).stem, operation, str(args["body_id"]),
                                    "quilt" if cutter_kind == "quilt_id" else "surface", str(cutter_id),
                                    "1" if args.get("keep_region") == "second" else "0",
                                    "1" if args.get("extend_cutter") else "0"], writes=True)
    return {"model": part, "operation": operation, "source_body": args["body_id"],
            **_fields(data, ("feature_id", "body_count", "active_bodies", "previous_active_bodies")),
            "verified": True}


def shrinkwrap(client, args, *, runner):
    source, result = Path(args["model"]), args["new_part"]
    is_assembly = source.suffix.lower() == ".asm"
    if not is_assembly and source.stem.casefold() == result.casefold():
        raise CreosonError("Use a new part name for the shrinkwrap output.")
    data = request(client, runner, ["shrinkwrap", source.stem, "assembly" if is_assembly else "part",
                                    result, str(args.get("quality", 2))], writes=True)
    counts = _fields(data, ("solid_surface_count", "quilt_count"))
    if counts["solid_surface_count" if is_assembly else "quilt_count"] < 1:
        raise CreosonError("Creo did not confirm geometry in the shrinkwrap part.", write_accepted=True)
    return {"source": args["model"], "part": f"{result}.prt",
            "representation": "merged_solid" if is_assembly else "surface_subset",
            **counts, "verified": True}


def tools(runner):
    if helper_protocol(runner) < 2:
        return {}
    cutter = {"oneOf": [schema({"plane_id": ENTITY_ID}), schema({"quilt_id": ENTITY_ID})]}
    return {entry.tool.name: entry for entry in (
        binding("body_create_empty", "Create an empty body in a loaded part and verify its native ID.",
                partial(create_body, runner=runner), {"model": TEMPLATE}, writes=True),
        binding("body_partition", "Split or trim a loaded part body using a reference plane or surface set.",
                partial(partition_body, runner=runner),
                {"model": TEMPLATE, "body_id": ENTITY_ID, "cutter": cutter, "operation": choices("split", "trim"),
                 "keep_region": choices("first", "second"), "extend_cutter": BOOLEAN},
                required=("model", "body_id", "cutter", "operation"), writes=True),
        binding("document_shrinkwrap", "Create a separate shrinkwrap part from a loaded part or assembly.",
                partial(shrinkwrap, runner=runner),
                {"model": {"oneOf": [TEMPLATE, ASSEMBLY]}, "new_part": NAME,
                 "quality": {"type": "integer", "minimum": 1, "maximum": 10}},
                required=("model", "new_part"), writes=True),
    )}
