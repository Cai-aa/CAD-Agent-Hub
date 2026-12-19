---
name: nx-cam-toolpath
description: Automate Siemens NX CAM setup, cutting tools (end mill, ball mill, bull-nose, drill), milling and drilling operations (Cavity Mill, Planar/Face Mill, Fixed Contour, Drilling), verified toolpath generation, and guarded NC G-code (.nc/.tap) post-processing via nx-mcp v0.23.0+.
---

# Siemens NX CAM Toolpath Agent (`nx-mcp` v0.23.0+)

Use this Skill when programming CNC milling and hole-making toolpaths in a live Siemens NX session through `siemens-nx` (`MCP/UG` v0.23.0+).

## 1. Mandatory 4-Stage CAM Pipeline

1. **Inspect Geometry & Initialize Non-Template CAM Context**:
   - Call `ping`, `get_part_summary`, and `inspect_work_part_geometry` first to read solid body indices and XYZ stock bounds.
   - Call `initialize_cam_setup(template_name="mill_planar", switch_to_manufacturing=True)` followed by `create_cam_milling_context(origin=[...], part_body_indices=[0], fixture_offset=1, blank_offset=2.0)`.
   - Always parent operations under the non-template groups returned by `create_cam_milling_context` (`MCP_PROGRAM`, `MCP_METHOD`, `MCP_WORKPIECE`) so NX never skips template parents.
2. **Create Parameterized Cutting Tools (`create_cam_cutting_tool`)**:
   - Define explicit `tool_number`, `diameter`, `flute_length`, and `overall_length` (`flute_length <= overall_length`):
     - Roughing flat end mill: `tool_type="end_mill"`
     - Semi-finish / finish ball mill: `tool_type="ball_mill"` (auto `corner_radius = diameter / 2`)
     - Corner-radius cutter: `tool_type="bull_nose"` (`0 < corner_radius < diameter / 2`)
     - Hole-making twist/spot drill: `tool_type="drill"` (`tip_angle_deg=118.0`) or `tool_type="spot_drill"` (`tip_angle_deg=90.0`)
3. **Create & Configure Machining Operations (`create_cam_standard_operation`)**:
   - Build operations in shop-floor sequence:
     - Top facing / planar milling: `operation_type="planar_mill"`, `depth_per_cut=1.0..2.0`, `stepover_percent=65`
     - 3D pocket / cavity roughing: `operation_type="cavity_mill"`, `depth_per_cut=2.0`, `stepover_percent=50`, `cut_pattern="follow_part"`, `part_stock=0.3`, `floor_stock=0.2`
     - 3D surface finishing: `operation_type="fixed_contour"` (or `"zlevel_profile"`), `stepover_percent=12..18`, `part_stock=0.0`
     - Hole making: `operation_type="drilling"`, `auto_detect_holes=True` (or `hole_face_selectors`), `peck_depth=3.0`, `total_depth=...`
   - Always pass explicit `spindle_rpm` and `cut_feed` so feed inheritance is disabled deterministically.
4. **Generate, Verify & Post-Process**:
   - Call `generate_cam_toolpath(backend="auto")` and verify `validation_passed == true`, then inspect cutting lengths & cycle times via `inspect_cam_operations`.
   - Export neutral cutter locations via `export_cam_clsf` or check installed posts via `list_cam_postprocessors`.
   - Only when `NX_MCP_ENABLE_POSTPROCESS=1` is enabled and all toolpaths report `path_exists == true`, call `postprocess_cam_program_locked(file_name="part_op10.nc", machine_type="MILL_3_AXIS", confirmation="I_HAVE_VERIFIED_MACHINE_KINEMATICS_AND_POST")` and audit the generated `.nc`/`.tap` output via `inspect_cam_nc_output`. Always remind the user that NC output requires independent dry-run / machine verification before shop-floor execution.

## 2. One-Line Copyable Prompt Examples

- **中文（三轴粗精铣 + 自动找孔啄钻 + NC 后处理）**：
  `请检查当前 NX 零件包围盒，初始化 G54 加工坐标系与 2mm 毛坯余量，创建 T1 Ø12 平底铣刀、T2 Ø6 球头刀和 T3 Ø8 钻头，依次建立型腔铣开粗（每刀切深 2mm、步距 50%、侧壁余量 0.3mm、底面余量 0.2mm、S6000 F1200）、固定轮廓铣精加工（步距 15%、零余量、S8000 F900）及 Ø8 自动找孔啄钻（每次啄深 3mm、S2200 F240），生成并回读刀路长度与加工时间，核验无误后输出 part_machining.nc 并检查 G/M 代码摘要。`
- **English (Roughing + Contour Finishing + Peck Drilling + G-Code Audit)**:
  `Inspect the active Siemens NX work part, initialize CAM setup with G54 MCS and 2mm AutoBlock stock, create T01 D12 end mill, T02 D6 ball mill, and T03 D8 drill via create_cam_cutting_tool, configure Cavity Mill roughing (2mm cut depth, 50% stepover, 0.3mm part stock), Fixed Contour finishing (15% stepover, 0 stock), and auto-detected D8 Peck Drilling (3mm peck) via create_cam_standard_operation, generate & inspect toolpaths, and post-process to part_machining.nc with G-code readback.`
