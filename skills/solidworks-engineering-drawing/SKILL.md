---
name: solidworks-engineering-drawing
description: Generate production-grade native SolidWorks 2D engineering drawings (.SLDDRW) from 3D parts (.SLDPRT) and assemblies (.SLDASM), including GB/ISO or ANSI sheets, 3-views, isometric, section/detail/flat-pattern views, automatic dimensions/tolerances/centerlines, GD&T, surface finish, technical notes, title blocks, BOM tables, auto-balloons, and batch PDF/DWG/DXF/BMP export.
---

# SolidWorks Engineering Drawing Agent (3D → 2D `.SLDDRW`)

本 Skill 面向 **由三维模型自动生成二维工程图（`.SLDDRW` + PDF/DWG/DXF）** 的机械设计日常出图场景，基于 SolidWorks Agent MCP v0.7.0+。
（注：从已有 2D PDF 工程图逆向重建 3D 模型请使用 `solidworks-drawing-modeling`。）

## 1. 标准出图决策矩阵

| 场景 | 推荐视图组合 | 标注与表格重点 | 推荐入口 |
| --- | --- | --- | --- |
| 常规机加工件 / 支架 / 块体 | 三视图（第一视角 GB）+ 着色等轴测图；有内孔/腔体时加全剖视图 `A-A` | 模型尺寸 + 总长宽高外形尺寸 + 孔中心符号/中心线 + `machining` 技术要求 + 表面粗糙度 + 标题栏 | `solidworks_generate_engineering_drawing` |
| 轴类 / 法兰 / 齿轮回转体 | 主视图 + 左视图（端面）+ 局部放大图（键槽/齿形/退刀槽）+ 等轴测图 | 中心线 + 孔/轴配合公差（如 `H7`/`k6`）+ 同轴度/圆跳动形位公差 + `general` 齿轮参数表 | 一键出图 + `solidworks_add_detail_view` + `solidworks_add_drawing_annotation(gdt)` + `solidworks_insert_drawing_table(general)` |
| 钣金件 | 折弯三视图 + 等轴测图 + 第 2 页展开图（`flat_pattern`） | 展开总外形尺寸 + 折弯注释 + `sheet_metal` 技术要求 | `solidworks_manage_sheet(add)` + `solidworks_add_drawing_views(layout_mode="flat_pattern")` |
| 装配体 | 主视图 + 俯视图 + 左视图 + 着色等轴测图 +（可选）排除标准件的装配剖视图 | 外形安装尺寸 + BOM 明细表（`top_level_only` 或 `parts_only`）+ 磁力线自动球标 + `assembly` 技术要求 | `solidworks_generate_engineering_drawing(include_bom=True, include_balloons=True)` |

## 2. 强制工程规范（GB/ISO 默认）

1. **先查模板、不猜路径**：调用 `solidworks_list_drawing_templates` 确认本机 `.drwdot`（`gb_a0`~`gb_a4p`）与 `.sldbomtbt`（`gb-bom-material.sldbomtbt` / `bom-standard.sldbomtbt`）实际路径。
2. **标准图幅与比例**：优先国标第一视角（`projection="first_angle"`）和 GB/T 14690 标准比例（`1:1`、`1:2`、`1:2.5`、`1:5`、`2:1` 等）；未指定图幅时传 `paper_size="auto"` 自动匹配。
3. **Document Token 安全绑定**：
   - `solidworks_create_drawing` 和 `solidworks_generate_engineering_drawing` 会返回新建图纸的 `document_token`；
   - 后续所有图纸编辑、插视图、加标注、插 BOM、导出均必须传入该 `document_token`，且每个逻辑写入使用唯一 `request_id`。
4. **严禁盲目覆盖已有交付物**：默认 `overwrite=false`，仅在用户明确要求覆盖时传 `overwrite=true`。
5. **标题栏与重量联动**：使用 `solidworks_add_drawing_annotation(annotation_type="title_block", title_block_fields={...})` 自动填充代号、名称、材料、比例、日期及从 3D 模型自动读取的真实重量（`kg`）。
6. **必须回读 + 视觉自检**：
   - 调用 `solidworks_inspect_drawing` 检查每页视图数量、所有视图 `outline_mm` 是否相互重叠或压住右下角标题栏（GB 标题栏约 `180 × 56 mm`）、尺寸数量和 BOM 表行列内容；
   - 若发现视图重叠或比例偏大/偏小，使用 `solidworks_edit_drawing_view` 微调坐标/比例或 `solidworks_manage_sheet(action="setup")` 调整图幅比例；
   - 通过 `solidworks_export_drawing(..., formats=["pdf", "dwg", "bmp"])` 同步输出高分辨率 BMP 预览图并人工/视觉复核清晰度后，再汇报交付完成。

## 3. 核心工具速查

- **模板与检视**：`solidworks_list_drawing_templates`、`solidworks_inspect_drawing`
- **一键全自动出图**：`solidworks_generate_engineering_drawing`
- **新建与多页管理**：`solidworks_create_drawing`、`solidworks_manage_sheet`（`add` / `activate` / `setup` / `rename` / `delete`）
- **视图创建与调整**：`solidworks_add_drawing_views`（`standard_3view` / `standard_3view_iso` / `single` / `projected` / `auxiliary` / `flat_pattern`）、`solidworks_add_section_view`、`solidworks_add_detail_view`、`solidworks_edit_drawing_view`
- **尺寸与中心线**：`solidworks_insert_model_items`、`solidworks_add_drawing_dimensions_and_marks`（中心符号/中心线/自动外形总尺寸/公差与配合）
- **符号与标题栏**：`solidworks_add_drawing_annotation`（`note` / `surface_finish` / `gdt` / `datum_tag` / `title_block`）
- **表格与球标**：`solidworks_insert_drawing_table`（`bom` / `auto_balloons` / `general` / `revision` / `hole_table`）
- **批量导出**：`solidworks_export_drawing`（支持多页无弹窗 `pdf`、`dwg`、`dxf`、`bmp`）

## 4. 典型调用示例

### 示例 A：一键输出机加工零件全套工程图（含剖视图 + PDF/DWG/BMP）
```json
{
  "source_model_path": "E:/models/bracket.SLDPRT",
  "output_drawing_path": "E:/models/bracket.SLDDRW",
  "paper_size": "auto",
  "projection": "first_angle",
  "layout_mode": "standard_3view_iso",
  "include_section_view": true,
  "section_orientation": "vertical",
  "insert_model_items": true,
  "add_overall_dimensions": true,
  "add_centerlines": true,
  "add_center_marks": true,
  "note_preset": "machining",
  "surface_finish_roughness": "Ra 3.2",
  "title_block_fields": {
    "drawing_no": "BRK-001",
    "part_name": "电机安装支架",
    "designer": "EngiAxis"
  },
  "export_formats": ["pdf", "dwg", "bmp"]
}
```

### 示例 B：一键输出装配图（三视图 + 等轴测 + BOM 明细表 + 自动球标 + PDF/DWG）
```json
{
  "source_model_path": "E:/models/gripper.SLDASM",
  "output_drawing_path": "E:/models/gripper.SLDDRW",
  "paper_size": "A3",
  "projection": "first_angle",
  "include_bom": true,
  "bom_type": "top_level_only",
  "include_balloons": true,
  "balloon_layout": "square",
  "note_preset": "assembly",
  "export_formats": ["pdf", "dwg", "bmp"]
}
```
