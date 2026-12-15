from __future__ import annotations

import json
import uuid
from typing import Any
try:
    # MCP SDK 2.x promotes the high-level server and exceptions to mcp.server.
    from mcp.server import MCPServer as MCPApplication
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # pragma: no cover - exercised only with MCP SDK 1.x
    # MCP SDK 1.x exposed the same decorator-based API as FastMCP.
    from mcp.server.fastmcp import FastMCP as MCPApplication
    from mcp.server.fastmcp.exceptions import ToolError

from .safety import SafetyError, expected_document
from .contracts import ContractError
from .executor import SolidWorksExecutor
from .feature_graph import compile_feature_graph
from .modeling_rules import review_feature_graph

mcp = MCPApplication(
    "SolidWorks Agent MCP",
    instructions=(
        "Use Chinese display_name with stable graph IDs; use name_map for subsequent edits. "
        "Review complex intersections with solidworks_review_feature_graph; offline review is not CAD verification. "
        "Inspect the active document, then bind its exact title/path with solidworks_bind_document. "
        "Pass the returned document_token to every existing-model write. New part/assembly/drawing tools return their own token. "
        "For 3D-to-2D engineering drawings (.SLDDRW), prefer solidworks_generate_engineering_drawing for one-click GB/ISO drawing packages "
        "(auto paper/scale, 3-views + iso, optional section/detail views, model items, centerlines, notes, title block, BOM + balloons, PDF/DWG/BMP export), "
        "or compose step-by-step with solidworks_create_drawing, solidworks_add_drawing_views, solidworks_add_section_view, solidworks_add_detail_view, "
        "solidworks_insert_model_items, solidworks_add_drawing_dimensions_and_marks, solidworks_add_drawing_annotation, solidworks_insert_drawing_table, and solidworks_export_drawing. "
        "Never retry a failed or timed-out mutation under a new ID without inspecting its outcome. "
        "Use solidworks_operation_result after a timeout. Saves refuse overwrite unless explicitly requested. "
        "Partial failures block writes until inspected and explicitly acknowledged on rebind. Runtime reload is disabled."
    ),
)
executor = SolidWorksExecutor()


def _request_id(request_id: str | None) -> str:
    return request_id.strip() if request_id and request_id.strip() else str(uuid.uuid4())


def _failure(operation: str, exc: Exception):
    raise ToolError(
        json.dumps(
            {
                "operation": operation,
                "error": {
                    "code": getattr(exc, "code", type(exc).__name__),
                    "message": str(exc),
                    "recoverable": False,
                    **getattr(exc, "details", {}),
                },
            },
            ensure_ascii=False,
        )
    ) from exc


def _result(
    operation: str, fn: Any, document_token: str | None = None
) -> dict[str, Any]:
    try:
        with expected_document(document_token):
            return {"operation": operation, "result": fn()}
    except SafetyError as exc:
        return _failure(operation, exc)
    except (ContractError, RuntimeError, TimeoutError) as exc:
        return _failure(operation, exc)
    except Exception as exc:
        return _failure(operation, exc)


@mcp.tool()
def solidworks_health_check() -> dict[str, Any]:
    """Check templates and MCP executor state without launching SolidWorks."""
    return executor.health_check()


@mcp.tool()
def solidworks_operation_status() -> dict[str, Any]:
    """Return connection, busy time and queue state without entering the COM queue."""
    return executor.operation_status()


@mcp.tool()
def solidworks_connect(start_if_missing: bool = False) -> dict[str, Any]:
    """Attach to the existing SolidWorks instance; opt in to starting a new one only when needed."""
    return _result("connect", lambda: executor.connect(start_if_missing))


@mcp.tool()
def solidworks_list_documents(request_id: str | None = None) -> dict[str, Any]:
    """List open SolidWorks documents, paths, types, dirty state, and the active document."""
    return _result("list_documents", lambda: executor.list_documents(_request_id(request_id)))


@mcp.tool()
def solidworks_activate_document(
    title: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Activate one already-open SolidWorks document by its exact title."""
    return _result(
        "activate_document",
        lambda: executor.activate_document(_request_id(request_id), title),
    )


@mcp.tool()
def solidworks_get_bounding_box(
    include_hidden: bool = True,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Return the active part or assembly bounding box in millimetres."""
    return _result(
        "get_bounding_box",
        lambda: executor.get_bounding_box(_request_id(request_id), include_hidden),
    )


@mcp.tool()
def solidworks_get_mass_properties(request_id: str | None = None) -> dict[str, Any]:
    """Return mass, volume, area, density, centre of mass, and principal moments when available."""
    return _result(
        "get_mass_properties",
        lambda: executor.get_mass_properties(_request_id(request_id)),
    )


@mcp.tool()
def solidworks_rebuild_diagnostics(
    perform_rebuild: bool = False,
    full_rebuild: bool = False,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Inspect rebuild/dirty state, optionally performing a normal or full rebuild first."""
    return _result(
        "rebuild_diagnostics",
        lambda: executor.rebuild_diagnostics(
            _request_id(request_id),
            perform_rebuild,
            full_rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_capture_view(
    output_path: str,
    width: int = 1600,
    height: int = 900,
    fit_view: bool = True,
    overwrite: bool = False,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Capture the active SolidWorks model view to a BMP evidence file."""
    return _result(
        "capture_view",
        lambda: executor.capture_view(
            _request_id(request_id),
            output_path,
            width,
            height,
            fit_view,
            overwrite,
        ),
    )


@mcp.tool()
def solidworks_list_configurations(request_id: str | None = None) -> dict[str, Any]:
    """List configurations in the active document and identify the active one."""
    return _result(
        "list_configurations",
        lambda: executor.list_configurations(_request_id(request_id)),
    )


@mcp.tool()
def solidworks_activate_configuration(
    configuration_name: str,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Activate an existing configuration by exact name without saving the document."""
    return _result(
        "activate_configuration",
        lambda: executor.activate_configuration(
            _request_id(request_id), configuration_name
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_create_configuration(
    configuration_name: str,
    comment: str = "",
    alternate_name: str = "",
    activate: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Create a non-derived configuration, optionally making it active; saving remains explicit."""
    return _result(
        "create_configuration",
        lambda: executor.create_configuration(
            _request_id(request_id),
            configuration_name,
            comment,
            alternate_name,
            activate,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_get_custom_properties(
    configuration_name: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Read document-level properties, or one exact configuration's properties when named."""
    return _result(
        "get_custom_properties",
        lambda: executor.get_custom_properties(_request_id(request_id), configuration_name),
    )


@mcp.tool()
def solidworks_set_custom_properties(
    properties: dict[str, Any],
    configuration_name: str | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Upsert validated text, numeric, or boolean custom properties without saving the document."""
    return _result(
        "set_custom_properties",
        lambda: executor.set_custom_properties(
            _request_id(request_id),
            properties,
            configuration_name,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_list_material_databases(request_id: str | None = None) -> dict[str, Any]:
    """List material database paths configured in the connected SolidWorks instance."""
    return _result(
        "list_material_databases",
        lambda: executor.list_material_databases(_request_id(request_id)),
    )


@mcp.tool()
def solidworks_get_material(
    configuration_name: str | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Read the material assigned to the active or named part configuration."""
    return _result(
        "get_material",
        lambda: executor.get_material(_request_id(request_id), configuration_name),
    )


@mcp.tool()
def solidworks_assign_material(
    database_path: str,
    material_name: str,
    configuration_name: str | None = None,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Assign a material from an existing .sldmat database to one part configuration."""
    return _result(
        "assign_material",
        lambda: executor.assign_material(
            _request_id(request_id),
            database_path,
            material_name,
            configuration_name,
            rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_reload_runtime() -> dict[str, Any]:
    """Retired endpoint: restart the idle MCP process to load new code."""
    return _failure(
        "reload_runtime",
        SafetyError(
            "RELOAD_DISABLED",
            "Runtime reload is disabled. Restart the MCP after the current operation has finished.",
        ),
    )


@mcp.tool()
def solidworks_create_part(title: str = "Part", request_id: str | None = None) -> dict[str, Any]:
    """Create a part from the configured .prtdot template. Reusing request_id is safe."""
    return _result("new_part", lambda: executor.new_part(_request_id(request_id), title))


@mcp.tool()
def solidworks_open_document(path: str, request_id: str | None = None) -> dict[str, Any]:
    """Open a native document or import a STEP/STP file as a part document."""
    return _result("open_document", lambda: executor.open_document(_request_id(request_id), path))


@mcp.tool()
def solidworks_save_active(
    path: str | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Save active document, optionally to a specified SolidWorks document path."""
    return _result(
        "save",
        lambda: executor.save_active(_request_id(request_id), path, overwrite),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_export_active(
    path: str,
    request_id: str | None = None,
    document_token: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Export active document as STEP, IGES, STL, PDF, DXF, or DWG."""
    return _result(
        "export",
        lambda: executor.export_active(_request_id(request_id), path, overwrite),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_create_spur_gear(
    output_path: str,
    tooth_count: int = 20,
    module_mm: float = 2.0,
    thickness_mm: float = 10.0,
    bore_diameter_mm: float = 10.0,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create, save and report a straight-tooth conceptual spur gear with a central bore.

    This is an explicit non-involute concept model; use a verified standards-based
    gear compiler for manufactured power-transmission geometry.
    """
    return _result("create_spur_gear", lambda: executor.create_spur_gear(
        _request_id(request_id), output_path, tooth_count, module_mm, thickness_mm, bore_diameter_mm
    ))


@mcp.tool()
def solidworks_execute_feature_graph(
    feature_graph: dict[str, Any],
    output_path: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Execute a validated native SolidWorks Feature Graph and save a .sldprt.

    Supported native features include sketches with lines/circles/arcs/splines,
    boss extrusions and revolves, cut extrusions, reference axes, circular
    patterns, edge fillets and edge chamfers. Arbitrary Python, VBA and raw COM
    calls are intentionally not accepted.
    """
    return _result(
        "execute_feature_graph",
        lambda: executor.execute_feature_graph(_request_id(request_id), feature_graph, output_path),
    )


@mcp.tool()
def solidworks_create_sphere(
    output_path: str,
    diameter_mm: float = 50.0,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create a native sphere using a construction centerline and 360-degree revolve."""
    return _result(
        "create_sphere",
        lambda: executor.create_sphere(_request_id(request_id), output_path, diameter_mm),
    )


@mcp.tool()
def solidworks_create_involute_spur_gear(
    output_path: str,
    tooth_count: int = 20,
    module_mm: float = 2.0,
    pressure_angle_deg: float = 20.0,
    thickness_mm: float = 10.0,
    bore_diameter_mm: float = 10.0,
    root_fillet_mm: float = 0.45,
    tip_chamfer_mm: float = 0.25,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create a native, editable involute spur gear with named SolidWorks features.

    The part is built as GearBlank -> InvoluteToothSketch -> ToothBoss ->
    ToothCircularPattern -> BoreCut -> RootFillet -> TipChamfer and is saved
    directly as a native .sldprt without STEP import.
    """
    return _result(
        "create_involute_spur_gear",
        lambda: executor.create_involute_spur_gear(
            _request_id(request_id),
            output_path,
            tooth_count,
            module_mm,
            pressure_angle_deg,
            thickness_mm,
            bore_diameter_mm,
            root_fillet_mm,
            tip_chamfer_mm,
        ),
    )


@mcp.tool()
def solidworks_create_two_stage_reducer(
    output_path: str,
    module_mm: float = 2.0,
    pressure_angle_deg: float = 20.0,
    stage1_teeth: tuple[int, int] = (20, 40),
    stage2_teeth: tuple[int, int] = (20, 60),
    gear_thickness_mm: float = 10.0,
    axial_gap_mm: float = 8.0,
    bore_diameters_mm: tuple[float, float, float] = (10.0, 12.0, 14.0),
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create a native two-stage parallel-shaft involute gear reducer.

    Four editable gears are arranged on three keyed shafts. The intermediate
    driven gear and pinion share one axis, with the second stage placed on an
    offset plane for a compact compound-gear layout.
    """
    return _result(
        "create_two_stage_reducer",
        lambda: executor.create_two_stage_reducer(
            _request_id(request_id),
            output_path,
            module_mm=module_mm,
            pressure_angle_deg=pressure_angle_deg,
            stage1_teeth=stage1_teeth,
            stage2_teeth=stage2_teeth,
            gear_thickness_mm=gear_thickness_mm,
            axial_gap_mm=axial_gap_mm,
            bore_diameters_mm=bore_diameters_mm,
        ),
    )


@mcp.tool()
def solidworks_create_output_shaft_from_dwg(
    output_path: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create the native output shaft defined by 输出轴零件图.DWG."""
    return _result(
        "create_output_shaft_from_dwg",
        lambda: executor.create_output_shaft_from_dwg(
            _request_id(request_id),
            output_path,
        ),
    )


@mcp.tool()
def solidworks_inspect_active(request_id: str | None = None, include_features: bool = False) -> dict[str, Any]:
    """Return active metadata; request the bounded feature tree only when it is needed."""
    return _result("inspect", lambda: executor.inspect_active(_request_id(request_id), include_features))


@mcp.tool()
def solidworks_set_dimension(
    dimension_name: str,
    value: float,
    unit: str = "mm",
    configuration: str = "this",
    configuration_names: list[str] | None = None,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Set one existing dimension in-place without recreating or saving the model.

    Use a fully qualified SolidWorks dimension name such as D1@Boss-Extrude1.
    Units: mm, cm, m, in, deg, or rad. Configuration: this, all, or specific.
    """
    return _result(
        "set_dimension",
        lambda: executor.set_dimension(
            _request_id(request_id),
            dimension_name,
            value,
            unit,
            configuration,
            configuration_names,
            rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_set_feature_parameter(
    feature_name: str,
    parameter_name: str,
    value: float,
    unit: str = "mm",
    configuration: str = "this",
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Replace one named feature parameter, for example D1 on Boss-Extrude1."""
    return _result(
        "set_feature_parameter",
        lambda: executor.set_feature_parameter(
            _request_id(request_id),
            feature_name,
            parameter_name,
            value,
            unit,
            configuration,
            rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_edit_sketch(
    sketch_name: str,
    entities: list[dict[str, Any]],
    mode: str = "append",
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Append to or replace an existing sketch with lines, circles, arcs, splines, or polylines."""
    return _result(
        "edit_sketch",
        lambda: executor.edit_sketch(
            _request_id(request_id), sketch_name, entities, mode, rebuild
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_delete_feature(
    feature_name: str,
    delete_children: bool = False,
    delete_absorbed: bool = False,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Delete one existing feature, optionally including child or absorbed features."""
    return _result(
        "delete_feature",
        lambda: executor.delete_feature(
            _request_id(request_id),
            feature_name,
            delete_children,
            delete_absorbed,
            rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_rollback(
    location: str,
    feature_name: str | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Move the rollback bar to end, previous, before a feature, or after a feature."""
    return _result(
        "rollback",
        lambda: executor.rollback(_request_id(request_id), location, feature_name),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_inspect_relations(
    include_topology: bool = True,
    include_persistent_references: bool = True,
    limit: int = 200,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Return feature parents/children, sketch segment counts, faces and edges.

    Persistent reference tokens can be passed to solidworks_select_references or
    solidworks_add_edge_feature in a later call.
    """
    return _result(
        "inspect_relations",
        lambda: executor.inspect_relations(
            _request_id(request_id),
            include_topology,
            include_persistent_references,
            limit,
        ),
    )


@mcp.tool()
def solidworks_select_references(
    reference_tokens: list[str],
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Select faces or edges returned by solidworks_inspect_relations."""
    return _result(
        "select_references",
        lambda: executor.select_references(_request_id(request_id), reference_tokens),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_edge_feature(
    kind: str,
    feature_name: str,
    reference_tokens: list[str],
    size_mm: float,
    angle_deg: float = 45.0,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Add a fillet or chamfer to persistent edge references without rebuilding the part."""
    return _result(
        "add_edge_feature",
        lambda: executor.add_edge_feature(
            _request_id(request_id),
            kind,
            feature_name,
            reference_tokens,
            size_mm,
            angle_deg,
            rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_lookup_api(interface: str, member: str, request_id: str | None = None) -> dict[str, Any]:
    """Read an exact COM declaration from the running SolidWorks version's installed type libraries.

    Accepts interface members such as IFeature.GetErrorCode2 and enum constants such as
    swMateType_e.swMateDISTANCE. Returns declarations and versioned Help URLs without invoking the member.
    """
    return _result("lookup_api", lambda: executor.lookup_api(_request_id(request_id), interface, member))


@mcp.tool()
def solidworks_create_assembly(title: str = "Assembly", request_id: str | None = None) -> dict[str, Any]:
    """Create an empty assembly from the configured .asmdot template."""
    return _result("new_assembly", lambda: executor.new_assembly(_request_id(request_id), title))


@mcp.tool()
def solidworks_set_document_units(
    unit_system: str = "MMGS",
    decimal_places: int = 3,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Set the active document to the validated MMGS display preset."""
    return _result(
        "set_document_units",
        lambda: executor.set_document_units(_request_id(request_id), unit_system, decimal_places),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_list_equations(request_id: str | None = None) -> dict[str, Any]:
    """List document equations and identify global variables."""
    return _result("list_equations", lambda: executor.list_equations(_request_id(request_id)))


@mcp.tool()
def solidworks_set_global_variables(
    variables: list[dict[str, Any]],
    configuration: str = "all",
    configuration_names: list[str] | None = None,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Create or update named numeric global variables with configuration scope and readback."""
    return _result(
        "set_global_variables",
        lambda: executor.set_global_variables(
            _request_id(request_id), variables, configuration, configuration_names, rebuild
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_shell(
    feature_name: str,
    reference_tokens: list[str],
    thickness_mm: float,
    outward: bool = False,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Shell the active part, removing faces selected by persistent reference tokens."""
    return _result(
        "add_shell",
        lambda: executor.add_shell(
            _request_id(request_id), feature_name, reference_tokens, thickness_mm, outward, rebuild
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_inspect_assembly(request_id: str | None = None) -> dict[str, Any]:
    """List components with suppression, visibility, flexibility, and constraint state."""
    return _result("inspect_assembly", lambda: executor.inspect_assembly(_request_id(request_id)))


@mcp.tool()
def solidworks_list_mates(limit: int = 100, request_id: str | None = None) -> dict[str, Any]:
    """Read the active assembly's own mates, suppression, feature errors, and referenced components."""
    return _result("list_mates", lambda: executor.list_mates(_request_id(request_id), limit))


@mcp.tool()
def solidworks_list_component_faces(
    component_name: str,
    surface_type: str = "all",
    limit: int = 100,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Find faces on an exact part instance. Pass the returned mate_reference to add_mate.

    Surface filters: all, plane, cylinder. References belong to the active assembly configuration.
    """
    return _result(
        "list_component_faces",
        lambda: executor.list_component_faces(_request_id(request_id), component_name, surface_type, limit),
    )


@mcp.tool()
def solidworks_insert_component(
    path: str,
    configuration: str | None = None,
    position_mm: list[float] | None = None,
    fixed: bool = False,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Insert an existing native part or subassembly, then constrain it with mate tools."""
    return _result(
        "insert_component",
        lambda: executor.insert_component(
            _request_id(request_id), path, configuration, position_mm, fixed
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_set_component_state(
    component_name: str,
    fixed: bool | None = None,
    visible: bool | None = None,
    suppression: str | None = None,
    solving: str | None = None,
    referenced_configuration: str | None = None,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Update one exact component's fixed, visible, suppression, flexible, or configuration state."""
    return _result(
        "set_component_state",
        lambda: executor.set_component_state(
            _request_id(request_id),
            component_name,
            fixed=fixed,
            visible=visible,
            suppression=suppression,
            solving=solving,
            referenced_configuration=referenced_configuration,
            rebuild=rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_mate(
    mate_type: str,
    references: list[dict[str, Any]],
    mate_name: str | None = None,
    alignment: str = "closest",
    flip: bool = False,
    distance_mm: float = 0.0,
    lower_limit_mm: float | None = None,
    upper_limit_mm: float | None = None,
    angle_deg: float = 0.0,
    lower_limit_deg: float | None = None,
    upper_limit_deg: float | None = None,
    lock_rotation: bool = False,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Create a standard, limit-distance, limit-angle, lock, or hinge mate.

    Each reference accepts name + entity_type, or a mate_reference returned by
    solidworks_list_component_faces for the same assembly. An optional mark defaults to 1.
    """
    return _result(
        "add_mate",
        lambda: executor.add_mate(
            _request_id(request_id),
            mate_type,
            references,
            mate_name=mate_name,
            alignment=alignment,
            flip=flip,
            distance_mm=distance_mm,
            lower_limit_mm=lower_limit_mm,
            upper_limit_mm=upper_limit_mm,
            angle_deg=angle_deg,
            lower_limit_deg=lower_limit_deg,
            upper_limit_deg=upper_limit_deg,
            lock_rotation=lock_rotation,
            rebuild=rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_check_interference(
    treat_coincidence_as_interference: bool = False,
    ignore_hidden_bodies: bool = True,
    include_multibody_part_interferences: bool = True,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Report assembly interferences with component names, volumes, and result completeness."""
    return _result(
        "check_interference",
        lambda: executor.check_interference(
            _request_id(request_id),
            treat_coincidence_as_interference=treat_coincidence_as_interference,
            ignore_hidden_bodies=ignore_hidden_bodies,
            include_multibody_part_interferences=include_multibody_part_interferences,
        ),
    )


@mcp.tool()
def solidworks_set_visual_properties(
    rgb: list[int],
    component_name: str | None = None,
    transparency: float = 0.0,
    shininess: float = 0.35,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Set basic document or component color, transparency, and shininess with readback."""
    return _result(
        "set_visual_properties",
        lambda: executor.set_visual_properties(
            _request_id(request_id),
            rgb,
            component_name,
            transparency=transparency,
            shininess=shininess,
            rebuild=rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_list_motion_studies(request_id: str | None = None) -> dict[str, Any]:
    """List motion studies, types, duration, active state, and feature counts."""
    return _result(
        "list_motion_studies", lambda: executor.list_motion_studies(_request_id(request_id))
    )


@mcp.tool()
def solidworks_create_motion_study(
    study_name: str,
    study_type: str = "animation",
    duration_seconds: float = 5.0,
    activate: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Create and configure an Animation, Basic Motion, or Motion Analysis study."""
    return _result(
        "create_motion_study",
        lambda: executor.create_motion_study(
            _request_id(request_id), study_name, study_type, duration_seconds, activate
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_distance_motor(
    study_name: str,
    motor_type: str,
    direction_reference: dict[str, Any],
    displacement: float,
    start_time_seconds: float,
    duration_seconds: float,
    motor_name: str | None = None,
    reverse_direction: bool = False,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Add a timed linear or rotary distance motor to an existing motion study."""
    return _result(
        "add_distance_motor",
        lambda: executor.add_distance_motor(
            _request_id(request_id),
            study_name,
            motor_type,
            direction_reference,
            displacement,
            start_time_seconds,
            duration_seconds,
            motor_name,
            reverse_direction,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_stepped_shaft_with_keyway(
    axis_name: str = "GearAxis",
    bore_diameter_mm: float = 10.0,
    radial_clearance_mm: float = 0.1,
    gear_thickness_mm: float = 10.0,
    shoulder_diameter_mm: float = 14.0,
    shoulder_length_mm: float = 5.0,
    fit_extension_mm: float = 5.0,
    end_diameter_mm: float = 8.0,
    end_length_mm: float = 10.0,
    keyway_width_mm: float = 3.0,
    keyway_depth_mm: float = 1.6,
    rebuild: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Add a separate coaxial stepped shaft with an axial keyway to the active gear part."""
    return _result(
        "add_stepped_shaft_with_keyway",
        lambda: executor.add_stepped_shaft_with_keyway(
            _request_id(request_id),
            axis_name=axis_name,
            bore_diameter_mm=bore_diameter_mm,
            radial_clearance_mm=radial_clearance_mm,
            gear_thickness_mm=gear_thickness_mm,
            shoulder_diameter_mm=shoulder_diameter_mm,
            shoulder_length_mm=shoulder_length_mm,
            fit_extension_mm=fit_extension_mm,
            end_diameter_mm=end_diameter_mm,
            end_length_mm=end_length_mm,
            keyway_width_mm=keyway_width_mm,
            keyway_depth_mm=keyway_depth_mm,
            rebuild=rebuild,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_create_parametric_part(
    part_type: str,
    parameters: dict[str, Any],
    output_path: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create a common native parametric part.

    Supported part types: block, cylinder, tube, flange, and stepped_shaft.
    """
    return _result(
        "create_parametric_part",
        lambda: executor.create_parametric_part(
            _request_id(request_id), part_type, parameters, output_path
        ),
    )


@mcp.tool()
def solidworks_compile_feature_graph(feature_graph: dict[str, Any]) -> dict[str, Any]:
    """Validate CAD-neutral Feature Graph IR and return a deterministic, auditable build plan."""
    def compile_and_review():
        plan=compile_feature_graph(feature_graph)
        return {"version":"1.0","plan":plan,"planning_review":review_feature_graph(feature_graph,plan)}
    return _result("compile_feature_graph", compile_and_review)


@mcp.tool()
def solidworks_review_feature_graph(feature_graph: dict[str, Any]) -> dict[str, Any]:
    """Offline name/reference, plane and intersection-risk review; does not certify CAD geometry."""
    return _result("review_feature_graph",lambda:review_feature_graph(feature_graph))


def main() -> None:
    mcp.run(transport="stdio")


@mcp.tool()
def solidworks_bind_document(
    title: str,
    expected_path: str | None = None,
    acknowledge_partial_changes: bool = False,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Bind the exact active document; pass the returned token to each existing-model write."""
    return _result(
        "bind_document",
        lambda: executor.bind_document(
            _request_id(request_id), title, expected_path, acknowledge_partial_changes
        ),
    )


@mcp.tool()
def solidworks_operation_result(request_id: str) -> dict[str, Any]:
    """Read durable RUNNING/SUCCEEDED/FAILED/UNKNOWN outcome without entering COM."""
    return _result(
        "operation_result", lambda: executor.session.operation_result(request_id)
    )


# ----------------------------------------------------------------------
# Engineering Drawing Tools (.SLDDRW)
# ----------------------------------------------------------------------


@mcp.tool()
def solidworks_list_drawing_templates() -> dict[str, Any]:
    """Discover local SolidWorks .drwdot drawing templates, .slddrt sheet formats, and .sldbomtbt BOM templates."""
    return _result("list_drawing_templates", lambda: executor.list_drawing_templates())


@mcp.tool()
def solidworks_create_drawing(
    paper_size: str = "A3",
    template_path: str | None = None,
    projection: str = "first_angle",
    scale_numerator: float = 1.0,
    scale_denominator: float = 1.0,
    sheet_name: str | None = None,
    custom_width_mm: float | None = None,
    custom_height_mm: float | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Create a new native SolidWorks drawing (.SLDDRW), configure GB/ISO or ANSI sheet properties, and bind its token."""
    return _result(
        "create_drawing",
        lambda: executor.create_drawing(
            _request_id(request_id),
            paper_size=paper_size,
            template_path=template_path,
            projection=projection,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
            sheet_name=sheet_name,
            custom_width_mm=custom_width_mm,
            custom_height_mm=custom_height_mm,
        ),
    )


@mcp.tool()
def solidworks_inspect_drawing(
    include_dimensions: bool = True,
    include_notes: bool = True,
    include_tables: bool = True,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Inspect the active drawing's sheets, views (positions/outlines/scales/styles), dimensions, notes, and tables."""
    return _result(
        "inspect_drawing",
        lambda: executor.inspect_drawing(
            _request_id(request_id),
            include_dimensions=include_dimensions,
            include_notes=include_notes,
            include_tables=include_tables,
        ),
    )


@mcp.tool()
def solidworks_manage_sheet(
    action: str,
    sheet_name: str | None = None,
    new_name: str | None = None,
    paper_size: str = "A3",
    scale_numerator: float = 1.0,
    scale_denominator: float = 1.0,
    projection: str = "first_angle",
    custom_width_mm: float | None = None,
    custom_height_mm: float | None = None,
    sheet_format_path: str | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Manage sheets in the active drawing: action in add, activate, setup, rename, or delete."""
    return _result(
        "manage_sheet",
        lambda: executor.manage_sheet(
            _request_id(request_id),
            action,
            sheet_name=sheet_name,
            new_name=new_name,
            paper_size=paper_size,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
            projection=projection,
            custom_width_mm=custom_width_mm,
            custom_height_mm=custom_height_mm,
            sheet_format_path=sheet_format_path,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_drawing_views(
    model_path: str | None = None,
    layout_mode: str = "standard_3view_iso",
    view_orientation: str = "front",
    parent_view_name: str | None = None,
    projection_direction: str = "right",
    position_mm: list[float] | None = None,
    configuration: str | None = None,
    display_mode: str = "hidden_lines_removed",
    iso_display_mode: str = "shaded_with_edges",
    tangent_edges: str = "visible",
    scale_numerator: float | None = None,
    scale_denominator: float | None = None,
    flat_pattern_hide_bend_lines: bool = False,
    flip_view: bool = False,
    include_bom_clearance: bool = False,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Place drawing views: standard_3view, standard_3view_iso, single, projected, auxiliary, or sheet-metal flat_pattern."""
    return _result(
        "add_drawing_views",
        lambda: executor.add_drawing_views(
            _request_id(request_id),
            model_path=model_path,
            layout_mode=layout_mode,
            view_orientation=view_orientation,
            parent_view_name=parent_view_name,
            projection_direction=projection_direction,
            position_mm=position_mm,
            configuration=configuration,
            display_mode=display_mode,
            iso_display_mode=iso_display_mode,
            tangent_edges=tangent_edges,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
            flat_pattern_hide_bend_lines=flat_pattern_hide_bend_lines,
            flip_view=flip_view,
            include_bom_clearance=include_bom_clearance,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_section_view(
    parent_view_name: str,
    cut_orientation: str = "vertical",
    cut_offset_mm: float = 0.0,
    cut_points_mm: list[list[float]] | None = None,
    label: str = "A",
    flip_direction: bool = False,
    not_aligned: bool = False,
    exclude_fasteners: bool = True,
    excluded_components: list[str] | None = None,
    section_depth_mm: float = 0.0,
    position_mm: list[float] | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Create a vertical, horizontal, stepped offset, or partial-depth section view from an existing drawing view."""
    return _result(
        "add_section_view",
        lambda: executor.add_section_view(
            _request_id(request_id),
            parent_view_name,
            cut_orientation=cut_orientation,
            cut_offset_mm=cut_offset_mm,
            cut_points_mm=cut_points_mm,
            label=label,
            flip_direction=flip_direction,
            not_aligned=not_aligned,
            exclude_fasteners=exclude_fasteners,
            excluded_components=excluded_components,
            section_depth_mm=section_depth_mm,
            position_mm=position_mm,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_detail_view(
    parent_view_name: str,
    radius_mm: float = 15.0,
    center_offset_mm: list[float] | None = None,
    circle_center_mm: list[float] | None = None,
    scale_numerator: float = 2.0,
    scale_denominator: float = 1.0,
    label: str = "B",
    position_mm: list[float] | None = None,
    full_outline: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Create a magnified circular detail view from an existing drawing view."""
    return _result(
        "add_detail_view",
        lambda: executor.add_detail_view(
            _request_id(request_id),
            parent_view_name,
            radius_mm=radius_mm,
            center_offset_mm=center_offset_mm,
            circle_center_mm=circle_center_mm,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
            label=label,
            position_mm=position_mm,
            full_outline=full_outline,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_edit_drawing_view(
    view_name: str,
    position_mm: list[float] | None = None,
    scale_numerator: float | None = None,
    scale_denominator: float | None = None,
    use_sheet_scale: bool | None = None,
    display_mode: str | None = None,
    tangent_edges: str | None = None,
    configuration: str | None = None,
    visible: bool | None = None,
    angle_deg: float | None = None,
    rename_to: str | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Move, rescale, restyle, rotate, hide/show, or rename an existing drawing view."""
    return _result(
        "edit_drawing_view",
        lambda: executor.edit_drawing_view(
            _request_id(request_id),
            view_name,
            position_mm=position_mm,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
            use_sheet_scale=use_sheet_scale,
            display_mode=display_mode,
            tangent_edges=tangent_edges,
            configuration=configuration,
            visible=visible,
            angle_deg=angle_deg,
            rename_to=rename_to,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_insert_model_items(
    view_name: str | None = None,
    include_marked_dimensions: bool = True,
    include_unmarked_dimensions: bool = False,
    include_hole_callouts: bool = True,
    include_hole_wizard_dimensions: bool = True,
    include_datums: bool = True,
    include_gdt: bool = True,
    include_surface_finish: bool = True,
    eliminate_duplicates: bool = True,
    hidden_feature_dims: bool = False,
    auto_arrange_dimensions: bool = True,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Import 3D model dimensions, hole callouts, datums, GD&T, and surface finish into drawing views and auto-arrange."""
    return _result(
        "insert_model_items",
        lambda: executor.insert_model_items(
            _request_id(request_id),
            view_name=view_name,
            include_marked_dimensions=include_marked_dimensions,
            include_unmarked_dimensions=include_unmarked_dimensions,
            include_hole_callouts=include_hole_callouts,
            include_hole_wizard_dimensions=include_hole_wizard_dimensions,
            include_datums=include_datums,
            include_gdt=include_gdt,
            include_surface_finish=include_surface_finish,
            eliminate_duplicates=eliminate_duplicates,
            hidden_feature_dims=hidden_feature_dims,
            auto_arrange_dimensions=auto_arrange_dimensions,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_drawing_dimensions_and_marks(
    view_name: str | None = None,
    add_center_marks: bool = True,
    add_centerlines: bool = True,
    extended_lines: bool = True,
    include_slots: bool = True,
    include_fillets: bool = False,
    add_overall_dimensions: bool = False,
    overall_offset_mm: float = 12.0,
    dimension_updates: list[dict[str, Any]] | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Insert center marks, centerlines, automatic overall bounding dimensions, and apply prefixes/suffixes/tolerances/fits."""
    return _result(
        "add_drawing_dimensions_and_marks",
        lambda: executor.add_drawing_dimensions_and_marks(
            _request_id(request_id),
            view_name=view_name,
            add_center_marks=add_center_marks,
            add_centerlines=add_centerlines,
            extended_lines=extended_lines,
            include_slots=include_slots,
            include_fillets=include_fillets,
            add_overall_dimensions=add_overall_dimensions,
            overall_offset_mm=overall_offset_mm,
            dimension_updates=dimension_updates,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_add_drawing_annotation(
    annotation_type: str,
    position_mm: list[float] | None = None,
    text: str | None = None,
    lines: list[str] | None = None,
    preset: str | None = None,
    angle_deg: float = 0.0,
    symbol_type: str = "machining_required",
    max_roughness: str = "Ra 3.2",
    min_roughness: str = "",
    production_method: str = "",
    lay_symbol: str = "none",
    gdt_symbol: str = "flatness",
    tolerance_value: str = "0.05",
    diameter_symbol: bool = False,
    material_condition: str = "",
    datum1: str = "",
    datum2: str = "",
    datum3: str = "",
    datum_label: str = "A",
    title_block_fields: dict[str, Any] | None = None,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Add engineering notes (with GB presets), surface finish, GD&T frames, datum tags, or populate title block properties."""
    return _result(
        "add_drawing_annotation",
        lambda: executor.add_drawing_annotation(
            _request_id(request_id),
            annotation_type,
            position_mm=position_mm,
            text=text,
            lines=lines,
            preset=preset,
            angle_deg=angle_deg,
            symbol_type=symbol_type,
            max_roughness=max_roughness,
            min_roughness=min_roughness,
            production_method=production_method,
            lay_symbol=lay_symbol,
            gdt_symbol=gdt_symbol,
            tolerance_value=tolerance_value,
            diameter_symbol=diameter_symbol,
            material_condition=material_condition,
            datum1=datum1,
            datum2=datum2,
            datum3=datum3,
            datum_label=datum_label,
            title_block_fields=title_block_fields,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_insert_drawing_table(
    table_type: str,
    view_name: str | None = None,
    bom_type: str = "top_level_only",
    anchor: str = "top_right",
    position_mm: list[float] | None = None,
    template_path: str | None = None,
    configuration: str | None = None,
    auto_balloons: bool = False,
    balloon_layout: str = "square",
    balloon_style: str = "circular",
    ignore_multiple: bool = True,
    insert_magnetic_line: bool = True,
    title: str | None = None,
    headers: list[str] | None = None,
    rows: list[list[str]] | None = None,
    hole_tag_start: str = "A",
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Insert BOM table + auto-balloons, standalone auto_balloons, general parameter table, revision table, or hole table."""
    return _result(
        "insert_drawing_table",
        lambda: executor.insert_drawing_table(
            _request_id(request_id),
            table_type,
            view_name=view_name,
            bom_type=bom_type,
            anchor=anchor,
            position_mm=position_mm,
            template_path=template_path,
            configuration=configuration,
            auto_balloons=auto_balloons,
            balloon_layout=balloon_layout,
            balloon_style=balloon_style,
            ignore_multiple=ignore_multiple,
            insert_magnetic_line=insert_magnetic_line,
            title=title,
            headers=headers,
            rows=rows,
            hole_tag_start=hole_tag_start,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_export_drawing(
    output_base_path: str,
    formats: list[str] | None = None,
    sheets_mode: str = "all",
    sheet_names: list[str] | None = None,
    overwrite: bool = False,
    preview_width: int = 1920,
    preview_height: int = 1080,
    request_id: str | None = None,
    document_token: str | None = None,
) -> dict[str, Any]:
    """Export the active drawing in batch to PDF (multi-sheet, no popup), DWG, DXF, and/or BMP preview image."""
    sheets_arg: str | list[str] = sheet_names if sheet_names else sheets_mode
    return _result(
        "export_drawing",
        lambda: executor.export_drawing(
            _request_id(request_id),
            output_base_path,
            formats=formats,
            sheets=sheets_arg,
            overwrite=overwrite,
            preview_width=preview_width,
            preview_height=preview_height,
        ),
        document_token=document_token,
    )


@mcp.tool()
def solidworks_generate_engineering_drawing(
    output_drawing_path: str,
    source_model_path: str | None = None,
    paper_size: str = "auto",
    template_path: str | None = None,
    projection: str = "first_angle",
    scale_numerator: float | None = None,
    scale_denominator: float | None = None,
    layout_mode: str = "standard_3view_iso",
    configuration: str | None = None,
    display_mode: str = "hidden_lines_removed",
    iso_display_mode: str = "shaded_with_edges",
    include_section_view: bool = False,
    section_orientation: str = "vertical",
    section_label: str = "A",
    detail_views: list[dict[str, Any]] | None = None,
    insert_model_items: bool = True,
    add_overall_dimensions: bool = True,
    add_centerlines: bool = True,
    add_center_marks: bool = True,
    technical_notes: list[str] | None = None,
    note_preset: str | None = "auto",
    surface_finish_roughness: str | None = None,
    title_block_fields: dict[str, Any] | None = None,
    include_bom: bool | None = None,
    bom_type: str = "top_level_only",
    bom_template_path: str | None = None,
    include_balloons: bool | None = None,
    balloon_layout: str = "square",
    export_formats: list[str] | None = None,
    overwrite: bool = False,
    request_id: str | None = None,
) -> dict[str, Any]:
    """One-click engineering drawing generator from a 3D .SLDPRT/.SLDASM: auto paper/scale, 3-views+iso, section/detail, dims/marks, notes/title block, BOM+balloons, and PDF/DWG/DXF/BMP export."""
    return _result(
        "generate_engineering_drawing",
        lambda: executor.generate_engineering_drawing(
            _request_id(request_id),
            output_drawing_path,
            source_model_path=source_model_path,
            paper_size=paper_size,
            template_path=template_path,
            projection=projection,
            scale_numerator=scale_numerator,
            scale_denominator=scale_denominator,
            layout_mode=layout_mode,
            configuration=configuration,
            display_mode=display_mode,
            iso_display_mode=iso_display_mode,
            include_section_view=include_section_view,
            section_orientation=section_orientation,
            section_label=section_label,
            detail_views=detail_views,
            insert_model_items_flag=insert_model_items,
            add_overall_dimensions=add_overall_dimensions,
            add_centerlines=add_centerlines,
            add_center_marks=add_center_marks,
            technical_notes=technical_notes,
            note_preset=note_preset,
            surface_finish_roughness=surface_finish_roughness,
            title_block_fields=title_block_fields,
            include_bom=include_bom,
            bom_type=bom_type,
            bom_template_path=bom_template_path,
            include_balloons=include_balloons,
            balloon_layout=balloon_layout,
            export_formats=export_formats,
            overwrite=overwrite,
        ),
    )


if __name__ == "__main__":
    main()
