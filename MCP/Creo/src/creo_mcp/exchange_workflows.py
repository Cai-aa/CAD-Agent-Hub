"""File and Pro/PROGRAM exchange using the current Creo session."""

from functools import partial
from pathlib import Path

from . import operations
from .catalog import DESTINATION, DIRECTORY, INDEX, MODEL, POSITIVE, STRING, binding, choices
from .creoson import CreosonError
from .workflow import field, match_name


def _file(result, directory=None):
    folder = operations._local_path(field(result, "dirname", (str,)))
    name = operations.exact_name(field(result, "filename", (str,)))
    path = folder / name
    if (directory is not None and folder != directory) or not path.is_file() or path.stat().st_size == 0:
        raise CreosonError("Creo accepted the export but no matching non-empty output was verified.",
                           write_accepted=True, path=str(path))
    return {"path": str(path), "bytes": path.stat().st_size, "file_verified": True}


def _program_export(client, args):
    model = operations.exact_name(args["model"])
    with client.transaction:
        result = client.call("interface", "export_program", {"file": model}, write=True)
        return {"model": model, **_file(result)}


def _program_import(client, args):
    model = operations.exact_name(args["model"])
    source = operations._local_path(args["source"])
    if not source.is_file() or not match_name(source.stem, Path(model).stem):
        raise CreosonError("Supply an existing Pro/PROGRAM file whose basename matches the target model.")
    with client.transaction:
        before = client.call("file", "get_fileinfo", {"file": model})
        if not match_name(before.get("file"), model):
            raise CreosonError("The target model identity could not be confirmed.")
        reply = client.call("interface", "import_program", {"filename": source.name, "dirname": str(source.parent)},
                            write=True)
        actual = reply.get("file")
        if not match_name(actual, model):
            raise CreosonError("Creo did not confirm the model updated by the program import.",
                               write_accepted=True, reported_model=actual)
    return {"model": model, "source": str(source), "target_verified": True}


def _plot(client, args):
    model = operations.exact_name(args["model"])
    directory = operations._local_path(args["directory"])
    if not directory.is_dir():
        raise CreosonError("The plot directory must exist.")
    result = client.call("interface", "plot", {"file": model, "dirname": str(directory),
                                              "driver": args.get("driver", "POSTSCRIPT")}, write=True)
    return {"model": model, **_file(result, directory)}


def _mapkey(client, args):
    model = operations.exact_name(args["model"])
    with client.transaction:
        active = client.call("file", "get_active")
        if not match_name(active.get("file"), model):
            raise CreosonError("Activate the intended Creo model before running its Mapkey.", active=active.get("file"))
        result = client.call("interface", "mapkey", {"script": args["script"],
                                                    "delay": args.get("delay_ms", 0)}, write=True)
    return {"starting_model": model, "write_accepted": result["write_accepted"],
            "effect_verified": False}


TOOLS = {entry.tool.name: entry for entry in (
    binding("exchange_pdf_3d", "Export a 3D PDF from the named Creo model and verify the output.",
            partial(operations.export_file, format_="PDF3D"),
            {**MODEL, "destination": DESTINATION, "height": POSITIVE, "width": POSITIVE,
             "dpi": {**INDEX, "maximum": 1200}, "sheet_range": STRING},
            required=("model", "destination"), writes=True),
    binding("exchange_export_program", "Export the named Creo model's Pro/PROGRAM and verify the reported file.",
            _program_export, MODEL, writes=True),
    binding("exchange_import_program", "Import an explicit Pro/PROGRAM file into the matching loaded model.",
            _program_import, {**MODEL, "source": STRING}, writes=True),
    binding("exchange_plot", "Create a Creo plot file using a selected plot driver.",
            _plot, {**MODEL, "directory": DIRECTORY, "driver": choices("POSTSCRIPT", "JPEG", "TIFF")},
            required=("model", "directory"), writes=True),
    binding("session_run_mapkey", "Send an explicit Creo Mapkey to the UI after checking the active model.",
            _mapkey, {**MODEL, "script": {**STRING, "maxLength": 64000},
                      "delay_ms": {"type": "integer", "minimum": 0, "maximum": 10000}},
            required=("model", "script"), writes=True),
)}
