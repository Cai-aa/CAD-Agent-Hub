"""Multi-step operations that require target validation or result readback."""

from __future__ import annotations

from math import isclose, isfinite
from pathlib import Path
from sys import float_info

from .creoson import CreosonClient, CreosonError


def exact_name(value: str) -> str:
    if not value.strip() or value != value.strip() or any(char in value for char in "*?/\\"):
        raise CreosonError("Use an exact name without a path, wildcard, or surrounding spaces.")
    return value


def _local_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise CreosonError("Use an absolute path on the computer running Creo.")
    return path.resolve()


def _same_value(left, right) -> bool:
    if type(left) is int and type(right) is int:
        return left == right
    if type(left) in (int, float) and type(right) in (int, float):
        return isclose(left, right, rel_tol=1e-9, abs_tol=1e-9)
    return type(left) is type(right) and left == right


def _items(data: dict, key: str) -> list[dict]:
    items = data.get(key, [])
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise CreosonError(f"Invalid {key} in the CREOSON response.")
    return items


def _read_named(client, group, list_key, model, name) -> dict | None:
    data = client.call(group, "list", {"file": model, "name": name})
    matches = [
        item for item in _items(data, list_key)
        if isinstance(item.get("name"), str) and item["name"].casefold() == name.casefold()
    ]
    if len(matches) > 1:
        raise CreosonError(f"The name {name} matched multiple items in {model}.")
    return next(iter(matches), None)


def _verified_value(client, group, list_key, model, name, before, expected):
    try:
        item = _read_named(client, group, list_key, model, name)
    except CreosonError as error:
        raise CreosonError(f"Write accepted. Readback failed: {error}", write_accepted=True) from error
    actual = item.get("value") if item else None
    result = {"model": model, "name": name, "previous": before, "actual": actual, "write_accepted": True}
    if item is None or not _same_value(actual, expected):
        raise CreosonError("Write accepted. The value read back differs.", expected=expected, **result)
    return {**result, "value_verified": True}


def model_units(client: CreosonClient, args: dict) -> dict:
    target = {"file": args["model"]}
    with client.transaction:
        length = client.call("file", "get_length_units", target)
        mass = client.call("file", "get_mass_units", target)
    return {"model": args["model"], "length": length["units"], "mass": mass["units"]}


def model_summary(client: CreosonClient, args: dict) -> dict:
    model = exact_name(args["model"])
    target = {"file": model}
    with client.transaction:
        document = client.call("file", "get_fileinfo", target)
        units = model_units(client, args)
        summary = {
            "model": model,
            "document": document,
            "units": {key: units[key] for key in ("length", "mass")},
            "envelope": client.call("geometry", "bound_box", target),
        }
        if args.get("include_mass", False):
            summary["mass_properties"] = client.call("file", "massprops", target)
    return summary


def set_dimension(client: CreosonClient, args: dict) -> dict:
    model, name = exact_name(args["model"]), exact_name(args["name"])
    value = args["value"]
    if not -float_info.max <= value <= float_info.max:
        raise CreosonError("Specify a finite dimension value.")
    with client.transaction:
        item = _read_named(client, "dimension", "dimlist", model, name)
        if item is None:
            raise CreosonError(f"Dimension {name} was not found in {model}.")
        before = item.get("value")
        if "expected_value" in args and not _same_value(before, args["expected_value"]):
            raise CreosonError("Dimension changed since inspection.", actual=before)
        if before is None or type(before) not in (int, float):
            raise CreosonError(f"Dimension {name} did not read back as a numeric value.")
        client.call("dimension", "set", {"file": model, "name": name, "value": value}, write=True)
        return _verified_value(client, "dimension", "dimlist", model, name, before, value)


def parameter_type(item: dict | None, args: dict) -> str:
    value = args["value"]
    kind = item.get("type") if item else args.get("create_type")
    if kind is None:
        raise CreosonError(f"Parameter {args['name']} was not found. Supply create_type to create it.")
    valid_type = {"STRING": (str,), "INTEGER": (int,), "DOUBLE": (float, int), "BOOL": (bool,)}.get(kind, ())
    if type(value) not in valid_type or (type(value) is float and not isfinite(value)):
        raise CreosonError(f"Specify a value of Creo parameter type {kind}.")
    return kind


def set_parameter(client: CreosonClient, args: dict) -> dict:
    model, name = exact_name(args["model"]), exact_name(args["name"])
    value = args["value"]
    with client.transaction:
        item = _read_named(client, "parameter", "paramlist", model, name)
        before = item.get("value") if item else None
        kind = parameter_type(item, args)
        if "expected_value" in args and (item is None or not _same_value(before, args["expected_value"])):
            raise CreosonError("Parameter changed since inspection.", actual=before)
        client.call(
            "parameter", "set",
            {"file": model, "name": name, "type": kind, "value": value, "no_create": item is not None},
            write=True,
        )
        return _verified_value(client, "parameter", "paramlist", model, name, before, value)


def _feature_status(client: CreosonClient, model: str, feature_id: int) -> str | None:
    data = client.call("feature", "list", {"file": model, "paths": True, "inc_unnamed": True})
    item = next((item for item in _items(data, "featlist") if item.get("feat_id") == feature_id), None)
    return item.get("status") if item else None


def set_feature_state(client: CreosonClient, args: dict) -> dict:
    model, feature_id = exact_name(args["model"]), args["feature_id"]
    suppressed = args["suppressed"]
    operation, expected = ("suppress", "SUPPRESSED") if suppressed else ("resume", "ACTIVE")
    data = {"file": model, "feat_id": feature_id, "with_children": args.get("with_children", False)}
    if suppressed:
        data["clip"] = False
    with client.transaction:
        before = _feature_status(client, model, feature_id)
        if before is None:
            raise CreosonError(f"Feature ID {feature_id} was not found in {model}.")
        if before == expected:
            return {"model": model, "feature_id": feature_id, "status": before, "changed": False}
        client.call("feature", operation, data, write=True, version_sensitive=True)
        try:
            status = _feature_status(client, model, feature_id)
        except CreosonError as error:
            raise CreosonError(f"Write accepted. Feature readback failed: {error}", write_accepted=True) from error
        result = {"model": model, "feature_id": feature_id, "status": status, "write_accepted": True}
        if status != expected:
            raise CreosonError("Feature status did not match the requested state.", expected=expected, **result)
        return {**result, "previous_status": before, "state_verified": True}


def assemble_component(client: CreosonClient, args: dict) -> dict:
    data = {
        "file": exact_name(args["component"]),
        "into_asm": exact_name(args["assembly"]),
        "constraints": [{
            "type": "csys",
            "asmref": exact_name(args["assembly_csys"]),
            "compref": exact_name(args["component_csys"]),
        }],
    }
    if "component_path" in args:
        data["path"] = args["component_path"]
    if "directory" in args:
        data["dirname"] = str(_local_path(args["directory"]))
    return client.call("file", "assemble", data, write=True, version_sensitive=True)


def open_model(client: CreosonClient, args: dict) -> dict:
    data = {"file": exact_name(args["model"]), "display": args.get("activate", True),
            "activate": args.get("activate", True)}
    if "generic" in args:
        data["generic"] = exact_name(args["generic"])
    if "directory" in args:
        data["dirname"] = str(_local_path(args["directory"]))
    return client.call("file", "open", data, write=True)


def backup_model(client: CreosonClient, args: dict) -> dict:
    model = exact_name(args["model"])
    destination = _local_path(args["directory"])
    if not destination.is_dir():
        raise CreosonError("The backup destination must be an existing directory.")
    return client.call("file", "backup", {"file": model, "target_dir": str(destination)}, write=True)


def import_model(client: CreosonClient, args: dict) -> dict:
    source = _local_path(args["source"])
    if not source.is_file():
        raise CreosonError(f"Import file not found: {source}")
    data = {
        "type": args["format"], "dirname": str(source.parent), "filename": source.name,
        "new_name": exact_name(args["new_name"]), "new_model_type": args["model_type"],
    }
    result = client.call("interface", "import_file", data, write=True)
    return {**result, "geometry_kind": "imported"}


EXPORT_EXTENSIONS = {
    "STEP": ".stp", "IGES": ".igs", "NEUTRAL": ".neu", "DXF": ".dxf",
    "PDF": ".pdf", "PDF3D": ".pdf", "JPEG": ".jpg", "BMP": ".bmp", "TIFF": ".tiff",
    "VRML": ".wrl", "PV": ".pvz",
}


def export_file(client: CreosonClient, args: dict, format_: str | None = None) -> dict:
    format_ = format_ or args["format"]
    model = exact_name(args["model"])
    destination = _local_path(args["destination"])
    extension = EXPORT_EXTENSIONS[format_]
    if destination.suffix.lower() != extension:
        raise CreosonError(f"CREOSON uses the {extension} extension for {format_} exports.")
    if not destination.parent.is_dir():
        raise CreosonError("The export destination directory does not exist.")
    data = {"file": model, "filename": destination.name, "dirname": str(destination.parent)}
    if format_ == "PDF":
        function = "export_pdf"
        data["sheet_range"] = args.get("sheet_range", "all")
    elif format_ == "PDF3D":
        function = "export_3dpdf"
        for key in ("height", "width", "dpi", "sheet_range"):
            if key in args:
                data[key] = args[key]
    elif format_ in ("JPEG", "BMP", "TIFF"):
        function = "export_image"
        data = {"file": model, "filename": destination.name, "type": format_}
    else:
        function = "export_file"
        data["type"] = format_
        if format_ in ("STEP", "IGES"):
            data["geom_flags"] = args.get("geometry", "solids")

    with client.transaction:
        if destination.exists():
            raise CreosonError(f"Export destination already exists: {destination}")
        if function == "export_image":
            directory = client.call("creo", "pwd").get("dirname")
            if not directory or Path(directory).resolve() != destination.parent:
                raise CreosonError(
                    "CREOSON image export uses Creo's current working directory.", creo_directory=directory
                )
            loaded = client.call("file", "list", {"file": model}).get("files", [])
            if not any(isinstance(name, str) and name.casefold() == model.casefold() for name in loaded):
                raise CreosonError(f"Open and display {model} in Creo before exporting its image.")
        result = client.call("interface", function, data, write=True)
        reported = Path(result.get("dirname", destination.parent)) / result.get("filename", destination.name)
        if reported.resolve() != destination or not destination.is_file() or destination.stat().st_size == 0:
            raise CreosonError(
                "Export accepted. Could not verify a non-empty file at the requested destination.",
                write_accepted=True, requested_path=str(destination), reported_path=str(reported),
            )
        return {**result, "path": str(destination), "bytes": destination.stat().st_size, "file_verified": True}
