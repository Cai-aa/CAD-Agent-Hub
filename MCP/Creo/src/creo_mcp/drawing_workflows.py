"""Sheet layout, projection, symbols and drawing model association."""

from math import isclose, isfinite

from .catalog import BOOLEAN, DRAWING, INDEX, MODEL, NUMBER, POSITIVE, STRING, binding, schema
from .creoson import CreosonError
from .operations import _local_path, exact_name
from .workflow import array, field, match_name, read_after_write, records, require_match, run_batch, unique_names

POINT = {"type": "array", "minItems": 2, "maxItems": 2, "items": NUMBER}
LAYOUT = schema({"view": STRING, "at": POINT})


def _target(args):
    return {"drawing": exact_name(args["drawing"])}


def _point(coordinates):
    if not all(isfinite(value) for value in coordinates):
        raise CreosonError("Use finite drawing coordinates.")
    return dict(zip(("x", "y"), coordinates))


def _same_point(reply, expected):
    location = reply.get("location", reply.get("point", reply))
    if not isinstance(location, dict):
        return False
    return all(type(location.get(axis)) in (int, float) and isclose(location[axis], value, abs_tol=1e-5)
               for axis, value in expected.items())


def _sheets(client, target):
    count = field(client.call("drawing", "get_num_sheets", target), "num_sheets", (int,))
    if count < 1:
        raise CreosonError("Creo returned an invalid drawing sheet count.")
    return count


def _sheet_target(client, args):
    target = _target(args)
    if args["sheet"] > _sheets(client, target):
        raise CreosonError(f"Sheet {args['sheet']} does not exist in {target['drawing']}.")
    return {**target, "sheet": args["sheet"]}


def _views(client, target):
    return records(client.call("drawing", "list_view_details", target), "views")


def _find_view(views, name):
    matches = [item for item in views if match_name(item.get("name"), name)]
    if len(matches) > 1:
        raise CreosonError(f"Drawing view {name} is ambiguous.")
    return next(iter(matches), None)


def inspect_sheet(client, args):
    with client.transaction:
        target = _sheet_target(client, args)
        drawing = _target(args)
        current = field(client.call("drawing", "get_cur_sheet", drawing), "sheet", (int,))
        size = field(client.call("drawing", "get_sheet_size", target), "size", (str, dict))
        scale = field(client.call("drawing", "get_sheet_scale", target), "scale", (int, float))
        format_data = client.call("drawing", "get_sheet_format", target)
        views = [item for item in _views(client, drawing) if item.get("sheet") == target["sheet"]]
    return {**target, "active": current == target["sheet"], "size": size, "scale": scale,
            "format": {key: format_data[key] for key in ("file", "common_name") if key in format_data},
            "views": views}


def add_sheet(client, args):
    target = _target(args)
    with client.transaction:
        before = _sheets(client, target)
        if "expected_sheets" in args and args["expected_sheets"] != before:
            raise CreosonError("The drawing sheet count changed since review.", observed=before)
        position = args.get("insert_at", before + 1)
        if position > before + 1:
            raise CreosonError("The insertion position is beyond the end of the drawing.")
        client.call("drawing", "add_sheet", {**target, "position": position}, write=True)
        after = read_after_write(lambda: _sheets(client, target))
        require_match(after == before + 1, "The drawing did not gain exactly one sheet.", observed=after)
    return {**target, "inserted_sheet": position, "sheet_count": after, "verified": True}


def select_sheet(client, args):
    with client.transaction:
        target = _sheet_target(client, args)
        client.call("drawing", "select_sheet", target, write=True)
        sheet = read_after_write(lambda: field(client.call("drawing", "get_cur_sheet", _target(args)), "sheet", (int,)))
        require_match(sheet == target["sheet"], "Creo did not select the requested drawing sheet.", observed=sheet)
    return {**target, "verified": True}


def update_sheet_scale(client, args):
    scale = args["scale"]
    if not isfinite(scale):
        raise CreosonError("Use a finite drawing scale.")
    with client.transaction:
        target = _sheet_target(client, args)
        if "model" in args:
            target["model"] = exact_name(args["model"])
        def read():
            return field(client.call("drawing", "get_sheet_scale", target), "scale", (int, float))
        previous = read()
        if "expected_scale" in args and not isclose(previous, args["expected_scale"]):
            raise CreosonError("The sheet scale changed since review.", observed=previous)
        if not isclose(previous, scale):
            client.call("drawing", "scale_sheet", {**target, "scale": scale}, write=True)
            actual = read_after_write(read)
            require_match(isclose(actual, scale), "The readback sheet scale differs.", observed=actual)
        else:
            actual = previous
    return {**target, "previous_scale": previous, "scale": actual, "verified": True}


def apply_sheet_format(client, args):
    source = _local_path(args["format_file"])
    if not source.is_file() or source.suffix.lower() != ".frm":
        raise CreosonError("Choose an existing .frm drawing format file.")
    with client.transaction:
        target = _sheet_target(client, args)
        client.call("drawing", "set_sheet_format", {**target, "dirname": str(source.parent),
                    "file": source.name}, write=True)
        actual = read_after_write(lambda: client.call("drawing", "get_sheet_format", target))
        require_match(match_name(actual.get("file"), source.name) or match_name(actual.get("common_name"), source.stem),
                      "The sheet format read back differs.", observed=actual)
    return {**target, "format": source.name, "verified": True}


def project_views(client, args):
    drawing = _target(args)
    parent = exact_name(args["parent"])
    views = args["projections"]
    names = unique_names(item["view"] for item in views)
    points = [_point(item["at"]) for item in views]
    with client.transaction:
        target = _sheet_target(client, args)
        existing = _views(client, drawing)
        base = _find_view(existing, parent)
        if base is None or base.get("sheet") != target["sheet"]:
            raise CreosonError("The parent view must exist on the requested sheet.")
        if any(_find_view(existing, name) is not None for name in names):
            raise CreosonError("Every projected view needs an unused drawing view name.")
        def create(entry):
            name, position = entry
            client.call("drawing", "create_proj_view", {**target, "parent_view": parent, "view": name,
                        "point": position}, write=True)
            actual = read_after_write(lambda: _find_view(_views(client, drawing), name))
            require_match(actual is not None and actual.get("sheet") == target["sheet"],
                          "The projected view was not found on the requested sheet.", view=name)
            return actual
        created = run_batch(zip(names, points), create)
    return {**target, "parent": parent, "projections": created, "verified": True}


def inspect_view(client, args):
    drawing = _target(args)
    name = exact_name(args["view"])
    with client.transaction:
        view = _find_view(_views(client, drawing), name)
        if view is None:
            raise CreosonError(f"View {name} was not found.")
        bounds = client.call("drawing", "view_bound_box", {**drawing, "view": name})
    return {**drawing, "view": view, "bounds": bounds}


def move_view(client, args):
    target = {**_target(args), "view": exact_name(args["view"])}
    point = _point(args["at"])
    with client.transaction:
        if _find_view(_views(client, _target(args)), target["view"]) is None:
            raise CreosonError("Identify a view that exists on the drawing.")
        client.call("drawing", "set_view_loc", {**target, "point": point, "relative": False}, write=True)
        actual = read_after_write(lambda: client.call("drawing", "get_view_loc", target))
        require_match(_same_point(actual, point), "Creo placed the view at a different point.", observed=actual)
    return {**target, "position": point, "verified": True}


def scale_view(client, args):
    target = {**_target(args), "view": exact_name(args["view"])}
    scale = args["scale"]
    if not isfinite(scale):
        raise CreosonError("Use a finite drawing scale.")
    with client.transaction:
        def read():
            return field(client.call("drawing", "get_view_scale", target), "scale", (int, float))
        before = read()
        if not isclose(before, scale):
            client.call("drawing", "scale_view", {**target, "scale": scale}, write=True)
            actual = read_after_write(read)
            require_match(isclose(actual, scale), "The readback view scale differs.", observed=actual)
        else:
            actual = before
    return {**target, "previous_scale": before, "scale": actual, "verified": True}


def rename_view(client, args):
    drawing = _target(args)
    source, name = unique_names([args["view"], args["new_label"]])
    with client.transaction:
        existing = _views(client, drawing)
        view = _find_view(existing, source)
        if view is None or _find_view(existing, name) is not None:
            raise CreosonError("Choose an existing view and an unused view name.")
        client.call("drawing", "rename_view", {**drawing, "view": source, "new_view": name}, write=True)
        updated = read_after_write(lambda: _views(client, drawing))
        actual = _find_view(updated, name)
        require_match(actual is not None and actual.get("sheet") == view.get("sheet")
                      and _find_view(updated, source) is None, "The drawing view rename did not verify.")
    return {**drawing, "previous_label": source, "view": actual, "verified": True}


def link_model(client, args):
    target = _target(args)
    model = exact_name(args["model"])
    def linked():
        data = client.call("drawing", "list_models", target).get("files", [])
        if not isinstance(data, list):
            raise CreosonError("Creo did not return a drawing model list.")
        return any(match_name(entry.get("file") if isinstance(entry, dict) else entry, model) for entry in data)
    with client.transaction:
        if not linked():
            client.call("drawing", "add_model", {**target, "model": model}, write=True)
            require_match(read_after_write(linked), "The drawing did not link the requested model.")
        if args.get("make_current"):
            client.call("drawing", "set_cur_model", {**target, "model": model}, write=True)
            active = read_after_write(lambda: client.call("drawing", "get_cur_model", target))
            require_match(match_name(active.get("model", active.get("file")), model),
                          "The linked model is not current.", observed=active)
    return {**target, "model": model, "linked": True, "made_current": args.get("make_current", False)}


def symbols_on_sheet(client, args):
    with client.transaction:
        target = _sheet_target(client, args)
        entries = records(client.call("drawing", "list_symbols", target), "symbols")
    return {**target, "symbols": entries}


def place_symbol(client, args):
    symbol = exact_name(args["symbol"])
    point = _point(args["at"])
    with client.transaction:
        target = _sheet_target(client, args)
        before = symbols_on_sheet(client, args)["symbols"]
        known_ids = {item.get("id") for item in before}
        if "definition_file" in args:
            source = _local_path(args["definition_file"])
            if not source.is_file() or source.suffix.lower() != ".sym" or not match_name(source.stem, symbol):
                raise CreosonError("Provide an existing .sym file matching the symbol name.")
            client.call("drawing", "load_symbol_def", {**_target(args), "symbol_file": source.name,
                        "symbol_dir": str(source.parent)}, write=True)
        client.call("drawing", "create_symbol", {**target, "symbol_file": symbol, "point": point}, write=True)
        after = read_after_write(lambda: symbols_on_sheet(client, args)["symbols"])
        new = [item for item in after if item.get("id") is not None and item["id"] not in known_ids]
        require_match(len(new) == 1, "Could not verify one new drawing symbol instance.", observed=new)
    return {**target, "symbol": new[0], "verified": True}


SHEET = {**DRAWING, "sheet": INDEX}
VIEW = {**DRAWING, "view": STRING}
TOOLS = {entry.tool.name: entry for entry in (
    binding("drawing_inspect_sheet", "Review the format, scale, active state and views of a drawing sheet.",
            inspect_sheet, SHEET),
    binding("drawing_insert_sheet", "Insert a sheet at a chosen position and verify the resulting count.",
            add_sheet, {**DRAWING, "insert_at": INDEX, "expected_sheets": INDEX}, required=("drawing",), writes=True),
    binding("drawing_activate_sheet", "Select one numbered drawing sheet and verify it is active.",
            select_sheet, SHEET, writes=True),
    binding("drawing_update_sheet_scale", "Change the scale for a sheet or model and verify the readback.",
            update_sheet_scale, {**SHEET, **MODEL, "scale": POSITIVE, "expected_scale": POSITIVE},
            required=("drawing", "sheet", "scale"), writes=True),
    binding("drawing_apply_sheet_format", "Apply an existing Creo format file to a sheet and verify its identity.",
            apply_sheet_format, {**SHEET, "format_file": STRING}, writes=True),
    binding("drawing_project_views", "Lay out several views from one parent view, with per-view creation evidence.",
            project_views, {**SHEET, "parent": STRING, "projections": array(LAYOUT, maximum=12)}, writes=True),
    binding("drawing_inspect_view", "Read drawing layout metadata and bounds for one named view.", inspect_view, VIEW),
    binding("drawing_place_view", "Move one named view to an absolute sheet point and verify where it landed.",
            move_view, {**VIEW, "at": POINT}, writes=True),
    binding("drawing_resize_view", "Change one named drawing view's scale and verify the result.",
            scale_view, {**VIEW, "scale": POSITIVE}, writes=True),
    binding("drawing_relabel_view", "Rename a drawing view and verify its new label on the original sheet.",
            rename_view, {**VIEW, "new_label": STRING}, writes=True),
    binding("drawing_link_model", "Add a model reference to a drawing and optionally make it the current model.",
            link_model, {**DRAWING, **MODEL, "make_current": BOOLEAN}, required=("drawing", "model"), writes=True),
    binding("drawing_review_symbols", "List symbol instances and their IDs on a named drawing sheet.",
            symbols_on_sheet, SHEET),
    binding("drawing_place_symbol", "Place a Creo symbol on a sheet and verify the new symbol instance.",
            place_symbol, {**SHEET, "symbol": STRING, "at": POINT, "definition_file": STRING},
            required=("drawing", "sheet", "symbol", "at"), writes=True),
)}
