# CAD-Agent-Hub Creo MCP

[中文说明](README.zh-CN.md)

Inspect, edit and assemble Creo models, then deliver verified CAD files through a single MCP interface. The interface uses CAD-Agent-Hub tool names, modeling steps and result fields. The installed Creo connections supply the underlying operations.

## Install and connect

In PowerShell, from the `MCP/Creo` directory, use Python 3.10 or newer.

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e .
& .\.venv\Scripts\creo-agent-mcp.exe --help
```

For live session tools, start the CREOSON service and Creo. Its default local address is `http://127.0.0.1:9056/creoson`. Set the major version to the installed Creo release. Regeneration, assembly insertion and feature-state changes use this setting.

```toml
[mcp_servers.creo]
command = 'C:\CAD\CAD-Agent-Hub\MCP\Creo\.venv\Scripts\creo-agent-mcp.exe'
args = ['--creo-version', '13']
```

For native modeling, give the MCP a JSON launch profile for an installed Toolkit connection whose SDK matches your Creo version. A profile contains `command`, `args` and, if needed, `cwd` and `env`. Replace the paths with your own.

```toml
args = ['--creo-version', '13', '--provider', 'modeling=C:\CAD\creo-toolkit.json']
```

Repeat `--provider` to enable different connection capabilities. Restart the MCP client after changing the launch arguments. Use `creo_session_capabilities` to list the enabled workflows, `creo_session_health` to check the connection and `creo_session_active_model` to identify the active document.

## Model workflows

| Task | Starting point |
| --- | --- |
| Review a solid | `creo_inspect_model_summary` collects document identity, unit system and envelope. Set `include_mass` to add mass properties. Individual inspection tools cover features, dimensions, surfaces, edges, parameters and relations. |
| Revise a dimension | Read `creo_inspect_dimensions`, pass the observed value as `expected_value` to `creo_edit_dimension`, then regenerate and save the explicitly named document. Parameter and feature-state edits also return readback evidence. |
| Review or add components | `creo_assembly_tree` lists component paths. `creo_assembly_transform` uses those paths. `creo_assembly_insert` places a component by matched coordinate systems. |
| Prepare a drawing | Create a drawing from a template, place a general view, inspect sheets or views and deliver a PDF with `creo_exchange_pdf`. |
| Exchange files | `creo_exchange_import` creates imported geometry. `creo_exchange_model` verifies the requested STEP, IGES, DXF or Neutral file. Use the Creo working directory for image output. |
| Revise several values | `creo_edit_dimension_batch` and `creo_edit_parameter_batch` check all targets and expected values before writing. They report completed changes if work stops and read the values again when regeneration is requested. |
| Lay out a drawing | `creo_drawing_project_views` creates several projected views from a checked parent. Other tools manage sheet insertion, activation, formats and scale. |
| Review materials and variants | `creo_material_assign` verifies the assigned material. `creo_family_compare_instances` and `creo_family_update_cells` compare or revise selected family columns. |
| Verify assembly occurrences | `creo_assembly_place_constrained` accepts several constraints and reads back the new occurrence and its transform. `creo_assembly_compare_quantities` compares two assembly inventories. |

For named-document operations, include the Creo extension, for example `housing.prt`. If a write returns `write_outcome: unknown`, inspect the model before retrying.

## Build and deliver native geometry

Submit an ordered build with `creo_build_submit`. The following example creates a 30 × 12 × 4 mm plate. Its profile ID links the two steps.

```json
{
  "target": {"new_part": "sensor_plate"},
  "steps": [
    {"kind": "profile", "id": "footprint", "plane": "XY", "shapes": [
      {"kind": "rectangle", "corner_a_mm": [0, 0], "corner_b_mm": [30, 12]}
    ]},
    {"kind": "pad", "id": "plate", "profile": "footprint", "length_mm": 4}
  ],
  "acceptance": {"solid": true, "volume_mm3": 1440}
}
```

Profiles accept rectangles, circles and segments. Build steps include additive pads, subtractive pockets and bores, turns, blends, sweeps, rounds, bevels, radial repeats and first walls or flanges for sheet metal. A pocket or bore cuts against the profile plane's positive normal, so choose the profile offset for the intended entry face. Start an assembly or sheet metal document with `creo_build_start_document`.

1. Poll `creo_build_job` with the returned `job_key`. Check `state`, `verified_reopen` and the reported measurements.
2. Use `creo_build_review` with the returned `model_key` to see the last saved snapshot. Use that snapshot's `revision` when submitting more steps against the same model.
3. Use `creo_build_deliver` with the verified job key and a new absolute `.prt` or `.asm` path to copy the model. The result includes the byte count and SHA-256 digest.

Version 0.6 adds sketch arcs, offset planes, two-plane datum axes, linear patterns, drilled holes and counterbores, shells, drafts and sheet-metal bend state steps. Query saved features, edges, faces and datum IDs through `creo_build_reference_index` before selecting references. To insert a saved part into a managed assembly, use `creo_assembly_insert_snapshot` with the source model key and the target assembly revision.

Version 0.7 extends the ordered build contract.

| Task | Steps |
| --- | --- |
| Create datums or reinforcement | `datum_points`, `datum_frame` and `reinforcing_rib` |
| Mirror or duplicate geometry | `mirror_geometry` mirrors a part or selected quilts. `duplicate_geometry` copies and transforms quilts or bodies in the same part. |
| Work with quilts | `fill_profile`, `offset_surface`, `trim_surface`, `join_surfaces` and `project_curve_to_surface` |
| Work with solids | `thicken_surface`, `enclose_solid` and `combine_bodies`. A pad can start a populated body with `separate_body`. |
| Delete reviewed features | `remove_features` uses saved feature IDs and the target model revision. Dependent features are included by explicit request. |
| Place a user-defined feature | Scan a local `.gph` with `creo_build_scan_library`, read inputs with `creo_build_library_prompts`, then submit `place_library_feature`. |

Query bodies, quilts and feature-owned items with `creo_build_reference_index`. Use `surface_step` to refer to a planar fill earlier in the same plan. After trimming, offsetting or joining quilts, read the resulting saved `quilt_id` before editing it again.

`creo_inspect_active_geometry` reads the active model directly when a live geometry connection is available. See the [validation record](docs/validation.md) for the operations verified on the local installation.

## Extended modeling and delivery

| Workflow | Main entry points |
|---|---|
| Advanced sketches and holes | `creo_build_submit` accepts ellipses, splines, NURBS, construction geometry, dimensions and constraints. Native hole steps support through depth, countersinks and hole-table threads. Use `creo_sketch_replace_curves` to edit existing sketch geometry and the feature group and move tools to organize the tree. |
| Airfoils and surfaces | `creo_airfoil_add_section`, `creo_airfoil_update_section` and `creo_airfoil_build_blade` handle symmetric airfoils. The `creo_surface_*` tools include lofts, boundary fills, quilt rounds, seam review and curvature sampling. |
| Skeletons and sheet metal | Create or resize rectangular base walls with `creo_sheet_create_planar_base` and `creo_sheet_resize_planar_base`. An in-process connection also supports driving a wall from skeleton dimensions, flipping a base wall or offsetting an outline. These three operations recycle older versions of their affected models when called with `recycle_previous_versions: true`. |
| Assemblies | Use `creo_assembly_insert_batch` for a revision-checked placement plan. Other tools update constraints, remove or color occurrences, and capture or rebuild assemblies. Supply explicit component and geometry mappings when rebuilding. |
| Drawings | Start a managed drawing with `creo_drawing_start_native`. Add general views, projected views, editable tables and shown model dimensions. Session drawing tools also remove sheets, views and model associations. |
| Variants and copies | `creo_variant_review_plan` and `creo_variant_apply_plan` check expected values and regenerate multi-model edits. `creo_document_review_copy_source` and `creo_document_create_editable_copy` create a separate working copy from a reviewed native file. |
| Exchange | The exchange tools include VRML, Creo View, 3D PDF, plot output, Pro/PROGRAM import and export, and Mapkey execution. Use `creo_build_export_native_result` and `creo_build_deliver_export` for native STL and verified assembly ZIP deliveries. |

Tool availability depends on the connected backends. Session window, layer, Family Table, annotation and workspace tools use CREOSON. Inspect native jobs with `creo_build_job`. Reconnect the MCP client and call `creo_session_capabilities` to see the active catalog.
On a fresh native connection, use `creo_inspect_native_connection` and wait for `connected: true` before submitting a build. See the [added tool catalog](docs/expanded-tools.md) for individual entries.

## Native assembly skeletons

Use `creo_assembly_create_skeleton` to create a standard skeleton in a named assembly loaded in the running Creo session. You can supply a loaded `.prt` template or create an empty skeleton. The helper reads the assembly back and verifies the Creo skeleton subtype. An existing skeleton with the requested name returns its verified state. A different existing skeleton causes the request to stop. Save the skeleton and assembly to persist the change.

Build with the matching PTC Pro/TOOLKIT SDK from an x64 PowerShell session with `cl.exe` available.

```powershell
& .\native\build-toolkit.ps1 -SdkRoot 'C:\PTC\Creo\Common Files\protoolkit' -CreoCommonFiles 'C:\PTC\Creo\Common Files'
```

An MCP running from the source tree detects the compiled helper in `build/native`. For a separately installed MCP, pass the executable's absolute path to `--toolkit-skeleton-helper`. Keep the generated JSON profile and local runtime libraries beside the executable. Use `creo_assembly_inspect_skeleton` on a loaded assembly to check its current skeleton. These tools require an attachable Creo session and a license supporting skeletons.

The current Toolkit helper also enables `creo_body_create_empty`, `creo_body_partition` and `creo_document_shrinkwrap` for models loaded in Creo. Body partition takes a datum plane or quilt. Shrinkwrap generates a separate part using a surface subset for a part source or a merged solid for an assembly source. Save the resulting live models to persist the changes.

## PLM setup

Set `CREO_WINDCHILL_ODATA_URL` to the site's HTTPS OData root in the MCP process environment. Use `CREO_WINDCHILL_TOKEN` or both `CREO_WINDCHILL_USER` and `CREO_WINDCHILL_PASSWORD`. Start with `creo_plm_search_parts` to find a part, then use its object ID to read part details, documents or a BOM. The combined Creo tools match the linked CAD filename to the local source file before opening or exporting it.

Workspace tools use the Windchill session already signed in through Creo. Start with `creo_workspace_review` before creating or selecting a workspace or auditing checkout status.

Use `creo_plm_list_cad_drawings` for compatible drawings and `creo_plm_export_creo_pdf` to open a matching drawing from a local directory and export its sheets. `creo_plm_stage_cad_content` saves primary files when the site offers a direct download. The compatible open and export tools can request the download with `download_if_missing`. Retrieve CAD models and dependencies whose site only supports workspace retrieval before using them in these workflows.
