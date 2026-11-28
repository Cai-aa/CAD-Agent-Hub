"""Resolve Windchill CAD associations in an explicit local Creo directory."""

from __future__ import annotations

import re
from pathlib import Path

from . import operations, windchill
from .catalog import DESTINATION, DIRECTORY, STRING
from .creoson import CreosonClient, CreosonError
from .windchill import WindchillError


LOCAL_MODEL = {**windchill.OID, "model_directory": DIRECTORY, "cad_document_oid": STRING}
REQUIRED = ("part_oid", "model_directory")
TOOLS = {tool.name: tool for tool in (
    windchill._tool("open_creo_model", "Open a Windchill part's associated Creo model from a local directory.",
                    LOCAL_MODEL, REQUIRED, writes=True),
    windchill._tool("export_creo_step", "Open the linked local Creo model and export it as a verified STEP file.",
                    {**LOCAL_MODEL, "destination": DESTINATION}, (*REQUIRED, "destination"), writes=True),
    windchill._tool("analyze_dependencies", "Read a Windchill BOM and inspect the associated local Creo models.",
                    {**LOCAL_MODEL, **windchill.BOM_OPTIONS,
                     "max_models": windchill._bounded_integer(50, 10)}, REQUIRED, writes=True),
)}


def _resolve_cad(part: dict, directory: Path, cad_oid: str | None) -> tuple[dict, str]:
    choices = {}
    files = {entry.name.casefold() for entry in directory.iterdir() if entry.is_file()}
    for association in part.get("PartDocAssociations") or []:
        doc = association.get("RelatedCADDoc") or {}
        filename = doc.get("FileName")
        if not isinstance(filename, str) or re.fullmatch(r"[^\\/:*?<>|\"\x00-\x1f]+\.(prt|asm)", filename, re.I) is None:
            continue
        if cad_oid is not None and doc.get("ID") != cad_oid:
            continue
        name = filename.casefold()
        prefix = f"{name}."
        if name in files or any(entry.startswith(prefix) and entry[len(prefix):].isdigit() for entry in files):
            choices[(doc.get("ID"), name)] = (doc, filename)
    if len(choices) != 1:
        raise WindchillError("Expected one associated local Creo model. Check the folder or specify cad_document_oid.")
    return next(iter(choices.values()))


def _open(creoson: CreosonClient, directory: Path, filename: str, activate: bool) -> dict:
    opened = operations.open_model(creoson, {"model": filename, "directory": str(directory), "activate": activate})
    info = creoson.call("file", "get_fileinfo", {"file": filename})
    reported = re.sub(r"^[a-z]:([a-z]:)", r"\1", info.get("dirname", ""), flags=re.I)
    if not reported or Path(reported).resolve() != directory or info.get("file", "").casefold() != filename.casefold():
        raise CreosonError("The loaded Creo model did not match the requested name and directory.", write_accepted=True)
    return {"open": opened, "model_info": info}


def _part_ids(structure: dict):
    pending = [structure]
    while pending:
        item = pending.pop()
        if item.get("Resolved", True) and item.get("PartId"):
            yield item["PartId"]
        pending.extend(reversed(item.get("Components") or []))


def _inspect_one(creoson: CreosonClient, directory: Path, part_oid: str, cad_oid: str | None) -> dict:
    part = windchill.cad_associations(part_oid)
    doc, filename = _resolve_cad(part, directory, cad_oid)
    with creoson.transaction:
        model = _open(creoson, directory, filename, False)
        data = {"file": filename}
        model["parameters"] = creoson.call("parameter", "list", data)
        if filename.lower().endswith(".asm"):
            model["assembly"] = creoson.call("bom", "get_paths", {**data, "paths": True})
        if creoson.call("file", "has_instances", data).get("has_instances"):
            model["family_instances"] = creoson.call("file", "list_instances", data)
    return {"cad_document": doc, **model}


def execute(creoson: CreosonClient, name: str, arguments: dict) -> dict:
    directory = Path(arguments["model_directory"])
    if not directory.is_absolute() or not directory.is_dir():
        raise WindchillError("Specify an existing absolute local model directory.")
    directory = directory.resolve()
    part_oid = arguments["part_oid"]
    cad_oid = arguments.get("cad_document_oid")
    if name == "creo_windchill_analyze_dependencies":
        structure = windchill.execute("creo_windchill_get_bom", arguments)
        ids = list(dict.fromkeys([part_oid, *_part_ids(structure)]))
        max_models = arguments.get("max_models", 10)
        inspected = {}
        for oid in ids[:max_models]:
            try:
                inspected[oid] = _inspect_one(creoson, directory, oid, cad_oid if oid == part_oid else None)
            except (CreosonError, WindchillError) as error:
                inspected[oid] = {"error": str(error), **getattr(error, "details", {})}
        return {"structure": structure, "models": inspected, "omitted_model_count": max(0, len(ids) - max_models)}

    part = windchill.cad_associations(part_oid)
    doc, filename = _resolve_cad(part, directory, cad_oid)
    with creoson.transaction:
        result = {"part": part, "cad_document": doc, **_open(creoson, directory, filename, True)}
        if name == "creo_windchill_export_creo_step":
            result["export"] = operations.export_file(creoson, {
                "model": filename, "destination": arguments["destination"], "format": "STEP",
            })
    return result
