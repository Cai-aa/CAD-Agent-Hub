---
name: nx-assembly-engineering-drawing
description: Generate production-grade Siemens NX complex assembly engineering drawings with native Exploded Views, automatic ISO/GB metric sheet sizing and scaling, orthographic + isometric + section + detail views, Parts List / BOM tables, collision-free Auto Balloons, overall and key fit dimensions, layout overlap verification, and PDF export via nx-mcp v0.23.0+.
---

# Siemens NX Complex Assembly Engineering Drawing Agent (`nx-mcp` v0.23.0+)

Use this Skill when producing native 2D engineering drawings for multi-component assemblies (or complex parts) inside a live Siemens NX session through `siemens-nx` (`MCP/UG` v0.23.0+).

## 1. Standard Assembly Drawing Workflow

1. **Inspect Assembly Tree & Component Occurrences**:
   - Call `ping` and `inspect_assembly` first to read exact component `name`, `display_name`, `journal_id`, prototype parts, and assembly hierarchy.
2. **One-Click or Step-by-Step Drawing Composition**:
   - **One-Click Full Pipeline (`generate_assembly_engineering_drawing`)**:
     - Leave `size="auto"` and `scale="auto"` unless the user specifies an exact paper size (`A4`–`A0`) or ISO 5455 / GB/T 14690 ratio (`1:1`, `1:2`, `1:2.5`, `1:5`, `1:10`).
     - Pass structured `explosion_moves` (e.g. upper cover `+Z`, end covers `±Y`/`±X`, shafts/bearings staggered along axis) or omit `explosion_moves` for NX interference-aware auto-explode.
     - Enable `include_orthographic=True`, `include_exploded_view=True` (and optional `include_isometric=True`, `include_section_view=True`, `include_detail_view=True`), `include_parts_list=True`, `include_auto_balloons=True`, `include_overall_dimensions=True`, and `fit_dimensions=[...]` (e.g. shaft center distances `±0.02`, bearing bore fits `H7/g6` or `H7/k6`).
   - **Step-by-Step Refinement**:
     - `create_exploded_view` / `activate_exploded_view` -> `create_drawing_sheet` -> `create_base_drawing_view` + `create_projected_view` -> `create_section_drawing_view` -> `create_detail_drawing_view` -> `place_exploded_drawing_view(hide_in_other_views=True)` -> `create_drawing_parts_list` -> `create_drawing_auto_balloons` -> `create_assembly_drawing_dimensions`.
3. **Mandatory Collision Audit & PDF Verification**:
   - Always check `inspect_drawing_sheet` (`layout_audit.collision_free == true` and `auto_balloons.collision_free == true`), confirming orthographic views remain unexploded while the exploded isometric view displays displaced components and synchronized item balloons.
   - Export reviewable PDF sheets to the workspace via `export_drawing_pdf` (`overwrite=False` by default).

## 2. One-Line Copyable Prompt Examples

- **中文（复杂装配体全套工程图：爆炸图 + 三视图/剖视/局部放大 + BOM 明细表 + 自动球标 + 外形与配合尺寸 + PDF）**：
  `请先检查当前 NX 装配体结构，调用 generate_assembly_engineering_drawing 生成国标第一视角复杂装配工程图：创建分层爆炸视图并放置在图纸右上区（保持正交三视图为未爆炸装配状态），自动匹配图幅与标准比例排布主/俯/左三视图、A-A 剖视图与 B 局部放大图，在标题栏上方生成 BOM 明细表并围绕爆炸视图排布防碰撞自动球标，标注总长/总宽/总高外形尺寸及关键配合尺寸（如轴承位 H7/g6 与轴距 ±0.02），确认 layout_audit 无重叠后导出 assembly_drawing.pdf。`
- **English (Exploded + Multi-View + Section/Detail + BOM + Auto Balloons + Fit Dimensions + PDF)**:
  `Inspect the active Siemens NX assembly and run generate_assembly_engineering_drawing with GB/ISO first-angle projection, auto sheet sizing and standard scale: create and place an exploded isometric view alongside unexploded Front/Top/Left orthographic, Section A-A, and Detail B views, add a Parts List (BOM) table above the title block with collision-free circular Auto Balloons on the exploded view, place overall envelope and key mating fit dimensions (H7/g6, +/-0.02), verify zero layout overlaps via inspect_drawing_sheet, and export assembly_drawing.pdf.`
