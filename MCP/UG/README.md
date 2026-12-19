# Siemens NX MCP (current repaired entry points)

This version connects a Codex stdio MCP server to a non-blocking .NET Remoting bridge inside NX 2412. `start_bridge.py` only loads the DLL and then returns, so NX does not remain stuck in a running journal. The old Python TCP journal bridge is retained only as a legacy reference.

## Install and register with Codex

```powershell
Set-Location "C:\path\to\CAD-Agent-Hub\MCP\UG"
.\install_codex.ps1
```

The script creates `.venv`, installs the SDK pinned in `requirements.txt`, builds the non-blocking remoting DLL/client, and registers a stdio server named `siemens-nx`. It refuses to overwrite an existing server with the same name.

## Start the bridge in NX

Recommended one-time auto-start installation:

```powershell
.\install_nx_autostart.ps1
```

The script deploys the DLL under this project's `nx_user\startup` and sets the current user's `UGII_USER_DIR` only when another customization root is not already configured. After all NX sessions are closed and NX is restarted, NX calls the DLL's `Startup()` automatically; Journal playback is no longer required. `uninstall_nx_autostart.ps1` safely removes only the matching environment setting and preserves the files.

Manual fallback:

1. Start NX 2412 and create or open a work `.prt` file.
2. Use **Tools → Journal → Play** (`Alt+F8`) and select `start_bridge.py`. The journal must finish quickly. If NX remains in "Work in Progress", stop it immediately; that indicates the legacy blocking bridge.
3. "Work in Progress" should disappear quickly. The service log is `%TEMP%\nx_mcp_remoting_server.log`; the endpoint is `http://127.0.0.1:48161/NXOpenSession`.
4. Run the read-only checks externally:

```powershell
.\.venv\Scripts\python.exe .\diagnose.py
.\.venv\Scripts\python.exe .\smoke.py
```

Run the mutating block check only when desired:

```powershell
.\.venv\Scripts\python.exe .\smoke.py --create-block
```

Stop the bridge by closing NX, or explicitly unload `NXMcPRemotingServer.dll` with **File → Utilities → Unload Shared Images**.

## MCP tools

- Session and inspection: `ping`, `get_part_summary`, `inspect_work_part_geometry`, `inspect_body_topology`, `resolve_topology`, `inspect_feature`, `rebuild_work_part`, `save_work_part`. Topology readback includes stable IDs and geometry fallbacks, so callers do not need to persist NX face/edge list indices.
- Parts and parameters: `create_part`, `create_block`, `set_feature_expression`.
- Native sketches: `create_parametric_sketch`, `inspect_sketch` (lines, rectangles, circles, arcs, constraints, and driving dimensions).
- Shape features: `extrude_sketch`, `revolve_sketch`, `sweep_sketch`, `loft_sketches` (solid or sheet output).
- Detail features: `create_cylindrical_hole`, `boolean_bodies`, `linear_pattern_feature`, `mirror_feature`, `fillet_edges`, `chamfer_edges`, `shell_body`.
- Exchange: `export_exchange` and `import_exchange` for workspace-scoped STEP AP203/AP214/AP242 and Parasolid `.x_t`/`.x_b` files.
- Assemblies: `add_component`, `move_component`, `add_assembly_constraint`, `inspect_assembly`, and `inspect_assembly_constraints`; persistent fix/touch/fit/concentric/distance/parallel/perpendicular/angle/align-lock constraints include solver-status readback. Version 0.21 adds native `create_exploded_view`, `create_exploded_animation`, `control_exploded_animation`, and `inspect_exploded_content` tools. Version 0.22 extends Animation Designer steps with rotation-only motion and named solution selection. Version 0.23 adds `activate_exploded_view` for showing/hiding explosions on modeling or drafting views.
- Surfaces: `extract_face_surface`, `offset_surface`, `trim_sheet_body`, and `sew_sheet_bodies` with indexed topology input and result-body readback.
- Sheet metal: `create_sheet_metal_tab`, `create_sheet_metal_flange`, `create_sheet_metal_bend`, `create_flat_pattern`, and `export_flat_pattern_dxf`; the standalone bend tool accepts a stable target-face selector and a bend-line sketch.
- Drafting & complex assembly engineering drawings (0.23): `create_drawing_sheet`, `create_base_drawing_view`, `create_projected_view`, `place_exploded_drawing_view`, `create_section_drawing_view`, `create_detail_drawing_view`, `create_drawing_parts_list`, `create_drawing_auto_balloons`, `create_assembly_drawing_dimensions`, `create_drafting_note`, `create_drawing_linear_dimension`, `inspect_drawing_annotations`, `inspect_drawing_sheet`, `export_drawing_pdf`, and one-click `generate_assembly_engineering_drawing` (auto metric sheet sizing A4–A0, standard ISO/GB scaling, non-overlapping orthographic + isometric + section/detail + exploded views, Parts List/BOM grouping, circular/divided-circle `IdSymbol` auto-balloons, associative overall & fit dimensions, collision audit, and workspace PDF export).
- CAM foundation & toolpath suite (0.23): `get_cam_capabilities`, `initialize_cam_setup`, `create_cam_milling_context`, `inspect_cam_setup`, `define_cam_mcs`, `define_cam_workpiece`, `create_cam_mill_tool`, `create_cam_cutting_tool` (end mill, ball mill, bull-nose, face mill, chamfer mill, drill, spot drill), `create_cam_operation`, `create_cam_standard_operation` (release-aware `cavity_mill`, `planar_mill`, `fixed_contour`, `zlevel_profile`, `drilling`, `peck_drilling` with cut levels, stepover mm/% tool, stock allowance, spindle RPM, and feeds), `set_cam_operation_geometry`, `configure_cam_milling_operation`, `generate_cam_toolpath`, `inspect_cam_operations`, `inspect_cam_operation_details`, `list_cam_postprocessors`, `inspect_cam_nc_output`, and workspace-scoped `export_cam_clsf`. The milling context creates actual non-template program/method/MCS/workpiece parents; face milling and cavity milling accept stable geometry, explicit stock bodies, spindle speed, and feeds. Version 0.20 adds fixture/check-body assignment plus explicit cutter, shank, and multi-section holder parameters. Operation subtypes are validated against the templates reported by the live NX release instead of assuming legacy template names.
- Machine build and simulation: `inspect_machine_source_profile` inspects a locally aliased machine `.prt` without displaying it, and `inspect_machine_kinematic_plan` converts an external definition into a path-redacted NX build plan. Version 0.19 materializes the official NX Classic BC template, binds grouped OEM geometry, retargets all 25 template junctions to OEM absolute coordinates, applies six-axis limits, and verifies the controller channel and five-axis milling chain. Live NX 2412 readback proved X/Y/Z/S/B/C, 31 components, 25 junctions, `TNC_640`, and `Z-Y-X-B-C`. `export_machine_kit_from_reference` avoids the NX 2412 `MachineKitBuilder` 580055 post-generation defect by using an NX-exported reference kit as the valid container, replacing its graphics with the saved OEM model, and removing private metadata. If NX rejects a repeated reference export, overwrite mode may reuse only an already verified, complete, sanitized official container. `import_machine_kit_readback` imports only against temporary shadow library roots, verifies the global machine database is unchanged, opens the imported part non-display, and can run an OEM-defined initial-position static clearance analysis.
- Version 0.20 closes the CAM-to-machine gap. `bind_isolated_machine_kit_to_cam` imports the generated MTK into a persistent workspace shadow library, repeats NX readback/static-collision validation, and mounts it into the current CAM setup without changing the global machine database. `inspect_machine_simulation_readiness` now checks X/Y/Z/B/C limit records, generated paths, parameterized cutter/shank/holder geometry, part, stock, and optional fixture geometry. Protected simulation uses an NX-AppDomain .NET runtime so `start_machine_simulation_with_collision_stop`, `inspect_active_machine_simulation`, and `stop_active_machine_simulation` share one real NX control panel across separate MCP calls. Collision, machine-collision, axis-limit, holder, tool/part, tool/IPW, rapid-through-IPW stops, and fine material removal are forced on.
- Version 0.20.1 resolves the OEM machine-reference location into the Classic BC template machine-zero frame before retargeting junctions. MTK export can keep a classified library reference while assigning a unique `graphics_file_name`, preventing NX's loaded-part-name cache from reopening stale machine geometry. Same-libref `reload_existing` validates the isolated import and static collision pairs before unloading the current machine; `restore_machine_build_recovery_part` returns safely to the original CAM part after Machine Tool Builder work.
- Version 0.21 creates saved NX-native assembly explosions (`NXOpen.Assemblies.Explosion`) and Animation Designer movements (`NXOpen.AnimationDesigner.AnimatedExplode`). Movement vectors, distances, component occurrences, step timing, and native-object readback are explicit; playback uses the NX application and timeline commands instead of screen coordinates.
- Version 0.22 lets each Animation Designer step combine translation with full `spin`/`revolutions` and a residual `angle` in degrees. A caller may provide `solution_name` to create or reuse an isolated native solution, which keeps gear-motion timelines separate from service exploded animations.
- Locked NC output: `postprocess_cam_program_locked` is disabled unless `NX_MCP_ENABLE_POSTPROCESS=1` is set and the caller supplies the exact verification confirmation (`I_HAVE_VERIFIED_MACHINE_KINEMATICS_AND_POST`). Version 0.23 adds `list_cam_postprocessors`, structured G/M-word & axis-bound `gcode_summary` readback, and `inspect_cam_nc_output` for `.nc`/`.tap`/`.mpf`/`.ptp` verification. Output remains explicitly marked non-certified and requires independent machine simulation, dry run, and operator approval.
- Specialized/helper: `create_involute_gear`; `run_python` for NXOpen gaps when explicitly enabled.

## Native exploded views and animations (0.22)

Call `inspect_assembly` first and use an occurrence's exact `name`, `display_name`, or `journal_id` as each component ID. A deterministic static exploded view accepts movement groups:

```json
{
  "name": "SERVICE_EXPLODED_VIEW",
  "moves": [
    {
      "name": "cover_lift",
      "component_ids": ["UPPER_COVER"],
      "direction": [0, 1, 0],
      "distance": 190
    },
    {
      "name": "end_covers",
      "component_ids": ["INPUT_END_COVER", "OUTPUT_END_COVER"],
      "direction": [0, 0, 1],
      "distance": 85
    }
  ],
  "replace_existing": true,
  "show": true,
  "save": true
}
```

Pass that object to `create_exploded_view`. Omit `moves` to use NX auto-explode for all components, or pass `component_ids` to auto-explode only selected occurrences.

For an approximately nine-second staged sequence, call `create_exploded_animation` with an exact timeline. A component may occur in more than one step:

```json
{
  "animation_name": "GEARBOX_9S",
  "steps": [
    {"name": "cover", "component_ids": ["UPPER_COVER"], "start_time": 0.3, "duration": 1.4, "direction": [0, 1, 0], "distance": 190},
    {"name": "covers", "component_ids": ["INPUT_END_COVER", "OUTPUT_END_COVER"], "start_time": 1.6, "duration": 1.4, "direction": [0, 0, 1], "distance": 85},
    {"name": "shafts", "component_ids": ["INPUT_SHAFT", "INTERMEDIATE_SHAFT", "OUTPUT_SHAFT"], "start_time": 3.0, "duration": 3.0, "direction": [1, 0, 0], "distance": 125},
    {"name": "gears", "component_ids": ["INPUT_GEAR", "OUTPUT_GEAR"], "start_time": 6.0, "duration": 3.0, "direction": [0, 1, 0], "distance": 70}
  ],
  "show_flow_lines": true,
  "replace_existing": true,
  "save": true
}
```

Playback requires separate MCP calls because NX must process the application switch before enabling its timeline controls:

1. `control_exploded_animation(action="activate")`
2. `control_exploded_animation(action="restart")`
3. `control_exploded_animation(action="play")`

Other actions are `pause`, `stop`, `goto_end`, `timeline`, and `deactivate`. `inspect_exploded_content` reads back saved static explosions, displaced component vectors, Animation Designer objects, motion-object membership, and step counts. The result remains natively playable from NX Animation Designer after the `.prt` is reopened.

Rotation-only steps use the same tool. `direction` is the signed rotation axis, `revolutions` (alias `spin`) is the number of full turns, and `angle` (alias `angle_degrees`) is the residual angle in degrees. This two-stage 4:1 by 4:1 example runs for ten seconds and preserves the opposite direction at each external gear mesh:

```json
{
  "animation_name": "GEAR_ROTATION_10S",
  "solution_name": "GEAR_ROTATION_SOLUTION",
  "steps": [
    {"name": "input", "component_ids": ["GEAR_1_INPUT"], "start_time": 0, "duration": 10, "revolutions": 4, "direction": [0, 0, 1]},
    {"name": "stage1", "component_ids": ["GEAR_2_STAGE1"], "start_time": 0, "duration": 10, "revolutions": 1, "direction": [0, 0, -1]},
    {"name": "stage2", "component_ids": ["GEAR_3_STAGE2"], "start_time": 0, "duration": 10, "revolutions": 1, "direction": [0, 0, -1]},
    {"name": "output", "component_ids": ["GEAR_4_OUTPUT"], "start_time": 0, "duration": 10, "angle": 90, "direction": [0, 0, 1]}
  ],
  "replace_existing": true,
  "save": true
}
```

At least one of `distance`, `revolutions`/`spin`, or `angle` must be non-zero. Use occurrence IDs returned by `inspect_assembly`; the tool reads back each native step's selected components, duration, translation, spin, residual angle, and axis before reporting success.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe .\stdio_smoke.py
.\.venv\Scripts\python.exe .\stdio_live_e2e.py
```

For the workspace-scoped mutating end-to-end test:

```powershell
.\.venv\Scripts\python.exe .\stdio_live_e2e.py --mutate
```

To create and validate the default module 2, 20-tooth, 20-degree pressure-angle
involute gear through the real stdio MCP path:

```powershell
.\.venv\Scripts\python.exe .\stdio_live_e2e.py --create-gear involute_gear_m2_z20_pa20.prt
```

For the native sketch, constraint, dimension, and extrusion stage:

```powershell
.\.venv\Scripts\python.exe .\stdio_modeling_stage1.py
```

Additional live checks are provided by `stdio_modeling_stage2.py`,
`stdio_modeling_stage3.py`, and `stdio_exchange_stage5.py`.

Offline protocol, fake-NXOpen, and real stdio initialization can be automated. A complete desktop claim still requires a live `ping → part summary → create block` run inside NX.

## Security and limitations

- Keep the bridge bound to `127.0.0.1`.
- `run_python` is arbitrary code execution inside NX. Set `NX_MCP_ALLOW_EXECUTE=0` in the Codex server environment to disable it.
- The bundled MILL E 500 U profile contains public travel/axis/controller-family data only. It contains no vendor backup, serial/license data, private paths, PLC/network configuration, or proprietary postprocessor files.
- Toolpath generation is successful only when readback reports `validation_passed=true` and every operation reports `path_exists=true`. A created CAM operation or a successful builder validation alone is not proof of a usable toolpath.
- NX 2412 may return an empty high-level generation result in the non-blocking remoting callback. `generate_cam_toolpath(backend="auto")` therefore verifies every path and uses the licensed official `UF_PARAM_generate` entry point only for operations still missing a path; the response reports `fallback_used` and the backend per operation.
- Default CAM objects loaded from the operation template can themselves be template parents. Use `create_cam_milling_context` and its returned names; `create_cam_operation` rejects template parents by default so that NX cannot silently skip the operation.
- CLSF is neutral cutter-location output, not machine-ready NC. Keep postprocessing disabled until the exact machine kinematics and production post have been independently certified.
- Run `inspect_machine_simulation_readiness(machine_query="...", required_axes=["X","Y","Z","B","C"])`, then `bind_machine_tool_from_library(..., dry_run=true)`, before committing with `dry_run=false`. Replacing an existing machine additionally requires `replace_existing=true` and the exact confirmation `REPLACE_EXISTING_MACHINE_TOOL`. Binding does not save the part automatically.
- External machine sources must be configured behind an alias in the Git-ignored `config/machine_sources.local`; copy the structure from `config/machine_sources.example.json`. The MCP accepts the alias and redacts source paths. Run `inspect_machine_source_profile` first; if the `.prt` has no kinematics, run `inspect_machine_kinematic_plan` to validate the axis tree, limits, and grouped geometry. A valid build plan is not yet an installed NX Machine Kit or production certification.
- Machine building keeps source assets read-only, restricts generated parts and kits to the MCP workspace, defaults mutations to `dry_run=true`, and uses exact confirmations. `retarget_machine_junctions_from_profile` requires `RETARGET_MACHINE_JUNCTIONS`; reference-container MTK export requires `EXPORT_MACHINE_KIT`; isolated import requires `IMPORT_MACHINE_KIT_ISOLATED`; shadow CAM binding requires `BIND_ISOLATED_MACHINE_KIT_TO_CAM`. Version 0.19 rejects metadata-only archives, sanitizes kit metadata, and never registers the generated entry in the user's installed machine library. Static collision evaluation does not move an axis or start simulation. It parses the OEM collision matrix and clearance values instead of inventing broad component pairs, and returns per-object bounds plus penetration evidence for any real interference. The current isolated MTK readback evaluates both OEM pairs at the specified 2.5 mm clearance with zero hard/soft/touching results. Version 0.20 additionally requires CAM tooling/workpiece context before protected simulation can start. None of these checks is production certification; NC output still requires independent verification, dry run, and operator approval.
- External `.mch` plus grouped `.stl` assets can drive the NX component and X/Y/Z/B/C axis build. `.ctl/.ini/.vcproject/.VcTemplate` files are third-party controller/simulation assets, while `.tcl/.def/.pce/.psc/.pui/.tbc` files form a post stack. The latter two groups are reference-only: they are not embedded, automatically registered, enabled, or represented as production-qualified.
- `start_machine_simulation_with_collision_stop` is toolpath-driven verification, not TNC 640 controller-driven NC-code verification. Machine-code simulation still requires a matched and validated postprocessor, CSE/controller model, fixtures, and tool assemblies.
- The remoting DLL remains loaded until NX exits or it is explicitly unloaded. The journal itself does not remain occupied.
- Auto-start uses NX's supported `%UGII_USER_DIR%\startup` discovery. If another `UGII_USER_DIR` already exists, the installer refuses to overwrite it; merge customization roots through `UGII_CUSTOM_DIRECTORY_FILE` instead.
- Dedicated tools now cover the validated core listed above, but they do not expose every NX command. Non-planar surface trimming and broader drafting annotation types remain follow-up modules. Prefer stable IDs or geometry selectors (`normal`, `point_on_plane`, `direction`, `length`, `near_point`, and deterministic sorting) over persisted face/edge indices; when geometry itself changes, reacquire the stable reference from `inspect_body_topology`.
