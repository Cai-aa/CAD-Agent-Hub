"""Public tool schemas and their mappings to documented CREOSON functions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from mcp import types

from . import operations
from .creoson import CreosonClient


STRING = {"type": "string", "minLength": 1}
BOOLEAN = {"type": "boolean"}
NUMBER = {"type": "number"}
POSITIVE = {"type": "number", "exclusiveMinimum": 0}
INDEX = {"type": "integer", "minimum": 1}
IDS = {"type": "array", "items": INDEX, "minItems": 1}
VALUE = {"type": ["string", "boolean", "integer", "number"]}
MODEL = {"model": {**STRING, "description": "Exact Creo model name including .prt, .asm, or .drw."}}
DRAWING = {"drawing": {**STRING, "description": "Exact Creo drawing name including .drw."}}
DIRECTORY = {**STRING, "description": "Absolute local directory."}
DESTINATION = {**STRING, "description": "Absolute local output filename, including extension."}


def choices(*values: str) -> dict:
    return {"type": "string", "enum": list(values)}


def schema(fields: dict, required: tuple[str, ...] | None = None) -> dict:
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields if required is None else required),
        "additionalProperties": False,
    }


@dataclass(frozen=True)
class Binding:
    tool: types.Tool
    execute: Callable[[CreosonClient, dict], dict]


def binding(name, description, execute, fields=None, *, required=None, writes=False) -> Binding:
    return Binding(
        types.Tool(
            name=f"creo_{name}",
            description=description,
            inputSchema=schema(fields or {}, required),
            annotations=types.ToolAnnotations(
                readOnlyHint=not writes, destructiveHint=True if writes else None, openWorldHint=False
            ),
        ),
        execute,
    )


def direct(
    name, description, endpoint, fields=None, *, required=None, writes=False,
    version_sensitive=False, rename=None, fixed=None,
) -> Binding:
    command, function = endpoint.split(":")
    rename = {"model": "file"} if rename is None else rename

    def execute(client, args):
        payload = {rename.get(key, key): value for key, value in args.items()}
        if writes:
            for key in ("file", "drawing", "model", "name", "view", "model_view"):
                if key in payload:
                    operations.exact_name(payload[key])
        payload.update(fixed or {})
        return client.call(
            command, function, payload or None, write=writes, version_sensitive=version_sensitive
        )

    return binding(name, description, execute, fields, required=required, writes=writes)


CATALOG = (
    direct("session_active_model", "Read the active Creo model.", "file:get_active"),
    direct("session_models", "List loaded models in the Creo session, optionally matching a pattern.",
           "file:list", {"pattern": STRING}, required=(), rename={"pattern": "file"}),
    direct("session_directory", "Read Creo's current working directory.", "creo:pwd"),
    direct("inspect_document", "Read model filename, directory, and revision.", "file:get_fileinfo", MODEL),
    binding("inspect_model_summary", "Collect identity, units and envelope for one named solid model. "
            "Request mass properties when preparing a design review or exchange.",
            operations.model_summary, {**MODEL, "include_mass": BOOLEAN}, required=("model",)),
    direct("inspect_accuracy", "Read the geometry accuracy setting of a named model.",
           "file:get_accuracy", MODEL),
    direct("inspect_open_errors", "Check for Creo errors while opening the model.", "file:open_errors", MODEL),
    binding("inspect_units", "Read native length and mass units.", operations.model_units, MODEL),
    direct("inspect_mass", "Read mass, volume, area, center of gravity and inertia in Creo model units.",
           "file:massprops", MODEL),
    direct("inspect_envelope", "Read the Creo model's axis-aligned bounding box in model units.",
           "geometry:bound_box", MODEL),
    direct("inspect_surfaces", "Enumerate model surfaces and their Creo IDs.", "geometry:get_surfaces", MODEL),
    direct("inspect_edges", "Enumerate edges on the given Creo surface IDs.", "geometry:get_edges",
           {**MODEL, "surface_ids": IDS}),
    direct("inspect_features", "List Creo features. Include IDs and component paths by setting paths.",
           "feature:list", {**MODEL, "name": STRING, "status": STRING, "type": STRING, "paths": BOOLEAN,
                            "inc_unnamed": BOOLEAN, "no_datum": BOOLEAN, "no_comp": BOOLEAN},
           required=("model",)),
    direct("inspect_dimensions", "Read model dimensions. Optionally filter by name pattern or dimension type.",
           "dimension:list", {**MODEL, "name": STRING,
                              "dim_type": choices("linear", "radial", "diameter", "angular")},
           required=("model",)),
    direct("inspect_parameters", "Read Creo model parameters, types and values.", "parameter:list",
           {**MODEL, "name": STRING}, required=("model",)),
    direct("inspect_relations", "Read model relations in Creo source order.", "file:relations_get", MODEL),
    direct("material_current", "Read the material assigned to the specified part.",
           "file:get_cur_material", MODEL),
    direct("material_list", "List materials loaded on a part.", "file:list_materials", MODEL),
    direct("assembly_tree", "Read the assembly component tree, with component paths and optional transforms.",
           "bom:get_paths", {**MODEL, "top_level": BOOLEAN, "get_transforms": BOOLEAN,
                             "skeletons": BOOLEAN, "get_simpreps": BOOLEAN}, required=("model",),
           fixed={"paths": True}),
    direct("assembly_transform", "Read a component transform relative to its root assembly.",
           "file:get_transform", {"assembly": STRING, "component_path": IDS, "csys": STRING},
           required=("assembly", "component_path"), rename={"assembly": "asm", "component_path": "path"}),
    direct("family_instances", "List the instances of a named Creo generic model.",
           "file:list_instances", MODEL),
    direct("family_row", "Read one Family Table instance row.", "familytable:get_row",
           {**MODEL, "instance": STRING}),
    direct("inspect_representations", "List a model's simplified representations.",
           "file:list_simp_reps", MODEL),
    direct("inspect_layers", "List Creo model layers and their status.", "layer:list", MODEL),
    direct("inspect_orientations", "List saved view orientations on the specified model.", "view:list", MODEL),
    direct("drawing_views", "Read drawing views, their sheet, position, scale, and model references.",
           "drawing:list_view_details", DRAWING),
    direct("drawing_models", "List models referenced by a Creo drawing.", "drawing:list_models", DRAWING),
    direct("drawing_sheets", "Read the drawing's sheet count.", "drawing:get_num_sheets", DRAWING),
    binding("document_open", "Open one Creo model from a directory or the session search path.",
            operations.open_model, {**MODEL, "directory": DIRECTORY, "generic": STRING, "activate": BOOLEAN},
            required=("model",), writes=True),
    direct("document_show", "Display and activate an explicitly named Creo model.", "file:display",
           MODEL, writes=True, fixed={"activate": True}),
    direct("edit_regenerate", "Regenerate an explicitly named Creo model without saving it.",
           "file:regenerate", MODEL, writes=True, version_sensitive=True),
    binding("edit_dimension", "Set one existing numeric dimension and read back the resulting value.",
            operations.set_dimension, {**MODEL, "name": STRING, "value": NUMBER, "expected_value": NUMBER},
            required=("model", "name", "value"), writes=True),
    binding("edit_parameter", "Set one parameter and read it back. Pass create_type to create a new one.",
            operations.set_parameter, {**MODEL, "name": STRING, "value": VALUE, "expected_value": VALUE,
                                       "create_type": choices("STRING", "INTEGER", "DOUBLE", "BOOL")},
            required=("model", "name", "value"), writes=True),
    binding("edit_feature_state", "Suppress or resume one feature by its Creo ID and read back its status.",
            operations.set_feature_state, {**MODEL, "feature_id": INDEX, "suppressed": BOOLEAN,
                                           "with_children": BOOLEAN},
            required=("model", "feature_id", "suppressed"), writes=True),
    direct("document_save", "Save the exact Creo model to its normal storage location.",
           "file:save", MODEL, writes=True),
    binding("document_backup", "Run Creo Backup for one model into an existing directory.",
            operations.backup_model, {**MODEL, "directory": DIRECTORY}, writes=True),
    binding("assembly_insert", "Insert a component using matching assembly and component coordinate systems.",
            operations.assemble_component, {"assembly": STRING, "component": STRING, "assembly_csys": STRING,
                                            "component_csys": STRING, "component_path": IDS,
                                            "directory": DIRECTORY},
            required=("assembly", "component", "assembly_csys", "component_csys"), writes=True),
    direct("drawing_create", "Create a native Creo drawing from an existing model and drawing template.",
           "drawing:create", {**MODEL, **DRAWING, "template": STRING, "scale": POSITIVE}, rename={},
           required=("model", "drawing", "template"), writes=True),
    direct("drawing_add_view", "Create a general drawing view at a sheet point in drawing units.",
           "drawing:create_gen_view",
           {**DRAWING, **MODEL, "view": STRING, "model_view": STRING, "sheet": INDEX,
            "point": schema({"x": NUMBER, "y": NUMBER}), "scale": POSITIVE},
           required=("drawing", "model", "view", "model_view", "point"), rename={}, writes=True),
    direct("document_orient", "Activate a saved view orientation for the named model.", "view:activate",
           {**MODEL, "name": STRING}, writes=True),
    binding("exchange_model", "Export STEP, IGES, DXF, Neutral, VRML or Creo View and verify the output file.",
            operations.export_file, {**MODEL, "destination": DESTINATION,
                                     "format": choices("STEP", "IGES", "DXF", "NEUTRAL", "VRML", "PV"),
                                     "geometry": choices("solids", "surfaces", "wireframe",
                                                         "wireframe_surfaces", "quilts", "default")},
            required=("model", "destination", "format"), writes=True),
    binding("exchange_pdf", "Export a drawing PDF and verify the output file.",
            partial(operations.export_file, format_="PDF"),
            {**MODEL, "destination": DESTINATION, "sheet_range": STRING},
            required=("model", "destination"), writes=True),
    binding("exchange_image", "Export a displayed model image into Creo's working directory and verify the file.",
            operations.export_file, {**MODEL, "destination": DESTINATION,
                                     "format": choices("JPEG", "BMP", "TIFF")}, writes=True),
    binding("exchange_import", "Import an exchange file into a Creo part or assembly as imported geometry.",
            operations.import_model, {"source": {**STRING, "description": "Absolute exchange file path."},
                                      "format": choices("STEP", "IGES", "NEUTRAL", "PV"),
                                      "new_name": STRING, "model_type": choices("prt", "asm")}, writes=True),
)

TOOLS = {entry.tool.name: entry for entry in CATALOG}
