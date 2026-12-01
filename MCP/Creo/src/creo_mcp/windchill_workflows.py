"""Resolve Windchill CAD associations in an explicit local Creo directory."""

from __future__ import annotations

import re
from pathlib import Path

from . import operations, windchill
from .catalog import BOOLEAN, DESTINATION, DIRECTORY, STRING
from .creoson import CreosonClient, CreosonError
from .windchill import WindchillError


LOCAL_MODEL = {**windchill.OID, "model_directory": DIRECTORY, "cad_document_oid": STRING}
FETCH = {"download_if_missing": BOOLEAN}
REQUIRED = ("part_oid", "model_directory")
TOOLS = {tool.name: tool for tool in (
    windchill._tool("open_creo_model", "Open a Windchill part's associated Creo model from a local directory.",
                    {**LOCAL_MODEL, **FETCH}, REQUIRED, writes=True),
    windchill._tool("export_creo_step", "Open the linked local Creo model and export it as a verified STEP file.",
                    {**LOCAL_MODEL, **FETCH, "destination": DESTINATION}, (*REQUIRED, "destination"), writes=True),
    windchill._tool("export_creo_pdf", "Resolve a compatible Windchill drawing and export its native Creo sheets to PDF.",
                    {**windchill.CAD_OID, **FETCH, "drawing_oid": STRING, "model_directory": DIRECTORY,
                     "destination": DESTINATION, "sheet_range": STRING},
                    ("cad_document_oid", "model_directory", "destination"), writes=True),
    windchill._tool("analyze_dependencies", "Read a Windchill BOM and inspect the associated local Creo models.",
                    {**LOCAL_MODEL, **windchill.BOM_OPTIONS,
                     "max_models": windchill._bounded_integer(50, 10)}, REQUIRED, writes=True),
)}


def _resolve_cad(part: dict, directory: Path, cad_oid: str | None, *, local_only=True) -> tuple[dict, str]:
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
        if (not local_only or name in files
            or any(entry.startswith(prefix) and entry[len(prefix):].isdigit() for entry in files)):
            choices[(doc.get("ID"), name)] = (doc, filename)
    if len(choices) != 1:
        raise WindchillError("Expected one associated local Creo model. Check the folder or specify cad_document_oid.")
    return next(iter(choices.values()))


def _local_copy(directory, filename):
    name = filename.casefold()
    return any(entry.is_file() and (entry.name.casefold() == name or re.fullmatch(
        re.escape(name) + r"\.\d+", entry.name.casefold())) for entry in directory.iterdir())


def _stage_if_needed(oid, directory, filename, allow_download):
    if _local_copy(directory, filename):
        return None
    if not allow_download or not isinstance(oid, str):
        raise WindchillError("The associated native file is missing from the selected directory.")
    with windchill._client() as client:
        return windchill.stage_cad_content(client, oid, directory, expected_name=filename)


def _drawing_pdf(creoson, directory, arguments):
    with windchill._client() as client:
        data = windchill.cad_drawings(client, arguments["cad_document_oid"])
    expected = arguments.get("drawing_oid")
    matches = [row for row in data["drawings"] if expected is None or row.get("ID") == expected]
    if len(matches) != 1 or not data["complete"] and expected is None:
        raise WindchillError("Select the ID of one compatible related engineering drawing.")
    drawing = matches[0]
    filename = windchill._filename(drawing.get("FileName"))
    if not filename.lower().endswith(".drw"):
        raise WindchillError("The associated file is not a native Creo drawing.")
    staged = _stage_if_needed(drawing.get("ID"), directory, filename, arguments.get("download_if_missing", False))
    with creoson.transaction:
        opened = _open(creoson, directory, filename, False)
        exported = operations.export_file(creoson, {"model": filename, "destination": arguments["destination"],
                                                     "sheet_range": arguments.get("sheet_range", "all")}, format_="PDF")
    return {"cad_document": data["model"], "drawing": drawing, "staged": staged, **opened, "export": exported}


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
    if name == "creo_plm_export_creo_pdf":
        return _drawing_pdf(creoson, directory, arguments)
    part_oid = arguments["part_oid"]
    cad_oid = arguments.get("cad_document_oid")
    if name == "creo_plm_analyze_dependencies":
        structure = windchill.execute("creo_plm_get_bom", arguments)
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
    download = arguments.get("download_if_missing", False)
    try:
        doc, filename = _resolve_cad(part, directory, cad_oid)
    except WindchillError:
        if not download:
            raise
        doc, filename = _resolve_cad(part, directory, cad_oid, local_only=False)
    staged = _stage_if_needed(doc.get("ID"), directory, filename, download)
    with creoson.transaction:
        result = {"part": part, "cad_document": doc, **_open(creoson, directory, filename, True)}
        if staged:
            result["staged"] = staged
        if name == "creo_plm_export_creo_step":
            result["export"] = operations.export_file(creoson, {
                "model": filename, "destination": arguments["destination"], "format": "STEP",
            })
    return result
