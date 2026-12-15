# SolidWorks Agent MCP

## 0.7 native engineering drawing module (3D → 2D `.SLDDRW`)

新增完整的 **SolidWorks 2D 工程图自动出图模块**（14 个 MCP 工具 + 独立出图 Skill [solidworks-engineering-drawing](../../skills/solidworks-engineering-drawing/SKILL.md)）：
- 模板自动发现（`.drwdot` / `.slddrt` / `.sldbomtbt`）、多页图纸管理（`add` / `activate` / `setup` / `rename` / `delete`）、GB/ISO 第一视角与 ANSI 第三视角切换；
- 自动图幅与 GB/T 14690 标准比例计算、标准三视图 + 着色等轴测图、投影视图、辅助视图、钣金展开图（`flat_pattern`）、全剖/阶梯剖/局部深度剖视图、局部放大视图、以及视图位姿/比例/显示样式调整；
- 自动导入模型尺寸（Model Items）并自动排列、自动补齐总长宽高外形尺寸、孔中心符号线与中心线、尺寸前缀/后缀/双边/对称/极限/配合公差（如 `H7`/`±0.05`）；
- 工程注释（内置机加工/钣金/装配/铸造国标技术要求预设）、表面粗糙度符号、形位公差（GD&T）框格、基准符号、标题栏自定义属性自动联动（自动写入模型重量与材料）；
- 装配体 BOM 明细表（含单元格全量回读）、自动球标与磁力线排布、通用参数表（如齿轮参数表）、修订表、孔表；
- 一键全自动出图总控工具 `solidworks_generate_engineering_drawing` 与无弹窗多页批量导出 `solidworks_export_drawing`（`PDF` / `DWG` / `DXF` / `BMP`）。

## 0.6 drawing workflow and reusable modeling rules

新增[PDF工程图证据流程](../DrawingModeling/README.md)、[配置模板](examples/codex-config.example.toml)、
[建模Skill](../../skills/solidworks-cad-agent/SKILL.md)和[识图Skill](../../skills/solidworks-drawing-modeling/SKILL.md)。
图的稳定name与中文display_name分离，引用统一映射并返回name_map；使用metadata.tree_language或
SOLIDWORKS_FEATURE_LANGUAGE配置默认语言。独立编辑仍需查询实际原生特征名/完整尺寸名。
支持固定三点参考面、模型坐标草图与两截面切除放样；固定面不冒充尺寸关联面。
新增solidworks_review_feature_graph离线复核，返回geometry_verified=false；有限斜切侧边界、
放样对应和圆角/倒角交界仍需要实际局部截面证据。
参阅[通用规范](docs/modeling-guidelines.zh-CN.md)与[验证及兼容边界](docs/hardening-and-validation.zh-CN.md)。
MCP启动项属于TOML，Skill正文位于独立SKILL.md；Windows写入器检查UTF-8/LF实际字节，避免CRCRLF。


## 0.5 integrity patch

Existing-document mutations now require a `document_token`. Inspect the active
document, then call `solidworks_bind_document(title, expected_path)` and pass the
returned token to each write. New/create/open tools return their own binding.
A title, path, configuration or COM object change causes the write to be refused.
Duplicate open titles cannot be activated by guessing. Graph execution checks the
active document between feature steps.

```json
{"title":"part.SLDPRT","expected_path":"<output-directory>/part.SLDPRT"}
```

Then, for example:

```json
{"dimension_name":"D1@CylinderBoss","value":30,"unit":"mm","document_token":"TOKEN_FROM_BIND","request_id":"unique-edit-id"}
```

Changes in this local patch:

- SaveAs3 integer error codes are interpreted correctly. Existing outputs are
  refused by default. `save_active` and `export_active` accept `overwrite=true`
  explicitly; retained copies in `.swmcp-backups` allow recovery. Partial saves are
  removed/restored on reported failure. This is not an atomic CAD/filesystem transaction.
- Rebuild, actual features/errors, positive solid volume and body count are
  checked before saving. Block/cylinder/tube generators also verify analytic volume.
- Dimension setters check the native status and read back the requested value.
- Mutation IDs bind the public operation, parameters and document token. A SQLite
  journal preserves success/failure/unknown outcomes across MCP restarts. Query
  `solidworks_operation_result(request_id)` after timeouts; COM is not cancelled.
- Failed incremental edits cannot be replayed and block further writes. Inspect
  the model before `bind_document(..., acknowledge_partial_changes=true)`.
  Undo groups are visible; automatic rollback is deliberately not claimed because
  not every SolidWorks API action is undoable. Sketch replacement creates the
  new geometry before deleting the old segments.
- STA admission is atomic; busy shutdown is rejected; hot reload is retired.
  Patched processes share an OS file lock. Other automation and the human UI do
  not participate in that cooperative lock.
- Non-finite geometry, invalid reference types and oversized feature/pattern
  inputs are rejected. Persistent edge/face references are scoped to saved documents.
- Single-document mode never automatically closes an existing user document.
- The non-involute conceptual gear execution endpoint is retired. Use the native
  involute tool; finishing and manufacturing validation remain separate concerns.
- This release pins MCP SDK 1.x (`>=1.27.1,<2`), the branch actually tested here.

Run the offline suite as documented below. For real CAD acceptance:

```powershell
python scripts/validate_integrity_live.py --output-dir C:\new\unique-test-directory
```

The script creates new native test parts and tests error refusal. Supply the
correct `SOLIDWORKS_PART_TEMPLATE` for your installation; it does not close user work.

面向 Codex、Claude、Cursor 等 MCP 客户端的本地 SolidWorks 交互建模服务器。

The server supports fast incremental edits on the active document as well as native parametric part creation.

```text
Skill / AI planner
  -> high-level part tool or incremental edit
  -> serialized STA COM executor
  -> native SolidWorks sketches and features
  -> dirty-feature rebuild; explicit save when requested
```

## 当前能力 / Capabilities

- 附着现有 SolidWorks，或显式启动新实例
- 新建、打开、保存和导出文档
- 原生二维草图：直线、圆、圆弧、样条、多段线
- 原生凸台拉伸、切除拉伸
- 两基准面交线参考轴
- 原生圆周阵列
- 基于方向、半径和 Z 高度的边线筛选
- 原生边线圆角和倒角
- Feature Graph 编译与事务执行
- 标准渐开线直齿圆柱齿轮事务
- 特征树命名、重建和保存结果检查
- 原位修改尺寸和单个特征参数
- 追加或替换已有草图
- 删除特征、移动回退棒
- 查询特征父子关系、面、边和草图关系
- 使用持久引用令牌继续选择面/边并添加圆角或倒角
- MMGS 文档单位、全局变量和角度基准面
- 按持久引用面创建原生抽壳特征
- 新建装配体、插入零件/子装配体、配置组件状态与柔性求解
- 标准/限位/铰链配合、约束状态检查和干涉检查
- 只读回查装配配合和引用，按组件实例查找平面或圆柱面，并将返回的面引用直接用于配合
- 文档/组件颜色，以及 Motion Study 和定时直线/旋转位移马达
- 高层参数化零件：方块、圆柱、管、法兰、阶梯轴
- 一键与分步原生工程图（`.SLDDRW`）：多页管理、三视图/等轴测/剖视/局部放大/钣金展开视图、模型尺寸与外形尺寸、中心线/中心符号、形位公差/粗糙度/基准/技术要求/标题栏联动、装配体 BOM 明细表与自动球标、通用参数表/修订表/孔表、多页无弹窗 PDF/DWG/DXF/BMP 批量导出

## 交互性能模式 / Interactive performance mode

0.5 默认使用交互模式：

- 不再关闭或遍历其他打开文档
- 不再默认执行完整特征树审计
- 使用 `EditRebuild3` 只重建脏特征，不再默认 `ForceRebuild3`
- 不再默认重绘和 Zoom to Fit
- 批量草图创建时启用 `AddToDB`、关闭即时显示和自动求解，结束后恢复
- 前一个 COM 操作仍在运行时，新操作立即返回 busy，不会继续堆积队列
- 尺寸、草图和特征编辑不自动保存；需要时显式调用 `solidworks_save_active`

如需旧版严格验证行为，可设置：

```powershell
$env:SOLIDWORKS_INTERACTIVE_MODE = 'false'
$env:SOLIDWORKS_SINGLE_DOCUMENT_MODE = 'true'
$env:SOLIDWORKS_VERIFY_FEATURE_TREE = 'true'
$env:SOLIDWORKS_REDRAW_AFTER_OPERATION = 'true'
```

## MCP 工具 / Tools

- `solidworks_health_check`
- `solidworks_operation_status`
- `solidworks_operation_result`
- `solidworks_connect`
- `solidworks_lookup_api`
- `solidworks_list_drawing_templates`
- `solidworks_create_drawing`
- `solidworks_inspect_drawing`
- `solidworks_manage_sheet`
- `solidworks_add_drawing_views`
- `solidworks_add_section_view`
- `solidworks_add_detail_view`
- `solidworks_edit_drawing_view`
- `solidworks_insert_model_items`
- `solidworks_add_drawing_dimensions_and_marks`
- `solidworks_add_drawing_annotation`
- `solidworks_insert_drawing_table`
- `solidworks_export_drawing`
- `solidworks_generate_engineering_drawing`
- `solidworks_list_documents`
- `solidworks_activate_document`
- `solidworks_get_bounding_box`
- `solidworks_get_mass_properties`
- `solidworks_rebuild_diagnostics`
- `solidworks_capture_view`
- `solidworks_list_configurations`
- `solidworks_activate_configuration`
- `solidworks_create_configuration`
- `solidworks_get_custom_properties`
- `solidworks_set_custom_properties`
- `solidworks_list_material_databases`
- `solidworks_get_material`
- `solidworks_assign_material`
- `solidworks_create_part`
- `solidworks_create_assembly`
- `solidworks_set_document_units`
- `solidworks_list_equations`
- `solidworks_set_global_variables`
- `solidworks_open_document`
- `solidworks_bind_document`
- `solidworks_save_active`
- `solidworks_export_active`
- `solidworks_inspect_active`
- `solidworks_set_dimension`
- `solidworks_set_feature_parameter`
- `solidworks_edit_sketch`
- `solidworks_delete_feature`
- `solidworks_rollback`
- `solidworks_inspect_relations`
- `solidworks_select_references`
- `solidworks_add_edge_feature`
- `solidworks_add_shell`
- `solidworks_inspect_assembly`
- `solidworks_list_mates`
- `solidworks_list_component_faces`
- `solidworks_insert_component`
- `solidworks_set_component_state`
- `solidworks_add_mate`
- `solidworks_check_interference`
- `solidworks_set_visual_properties`
- `solidworks_list_motion_studies`
- `solidworks_create_motion_study`
- `solidworks_add_distance_motor`
- `solidworks_create_parametric_part`
- `solidworks_compile_feature_graph`
- `solidworks_review_feature_graph`
- `solidworks_execute_feature_graph`
- `solidworks_create_involute_spur_gear`
- `solidworks_create_spur_gear`（旧版概念直边齿轮，仅兼容保留）

## 装配配合 / Assembly mates

1. 用 `solidworks_inspect_assembly` 读取精确组件实例名，再用 `solidworks_list_component_faces` 查找候选面。`surface_type` 支持 `all`、`plane` 和 `cylinder`。持久面引用需要先保存装配体。
2. 将需要的 `mate_reference` 对象原样传入 `solidworks_add_mate` 的 `references`，并传入当前装配体绑定返回的 `document_token`。引用属于生成它的装配体和活动配置。
3. 用 `solidworks_list_mates` 回查当前装配体自身的配合、抑制状态、错误码和参与的组件。

Read the exact component instance names with `solidworks_inspect_assembly`, then query candidate faces with `solidworks_list_component_faces` in a saved assembly. Pass each returned `mate_reference` as an entry in `solidworks_add_mate.references` in the same assembly configuration, along with the assembly's bound `document_token`. Read back the mate with `solidworks_list_mates`.

`solidworks_check_interference` 会核对 SolidWorks 报告的总数、组件明细及体积。`result_status` 为 `complete` 时可使用 `interference_count`。`incomplete` 时该字段为 `null`，可在 `issues` 查看原因。工具保留可读的明细及取得的 `reported_interference_count`。

Use `interference_count` when `result_status` is `complete`. An `incomplete` result keeps readable rows and the reported count when available, and explains the missing evidence in `issues`.

## COM API 查询 / COM API lookup

启动 SolidWorks 后，调用 `solidworks_lookup_api` 并分别传入接口名和成员名，例如 `{"interface":"IFeature","member":"GetErrorCode2"}`。工具读取当前运行版本对应的本机类型库，返回参数方向、数据类型和官方帮助链接。也可查询枚举值，例如 `{"interface":"swMateType_e","member":"swMateDISTANCE"}`。

With SolidWorks running, pass the exact interface and member as separate fields. The tool reads the installed core, constants and motion type libraries for the running version. A `found` result confirms that the library declares the member. The query does not invoke the member.

## 模型检查与取证 / Model inspection and evidence

首批检查工具覆盖打开文档、包围盒、质量属性、重建状态和视图截图。读取工具不会保存或关闭用户文档；
`solidworks_activate_document` 只接受当前已打开文档的精确标题。

The inspection tools cover open documents, bounding boxes, mass properties,
rebuild state, and viewport evidence. Read operations do not save or close user
documents. `solidworks_activate_document` accepts only the exact title of an
already-open document.

读取当前零件或装配体包围盒：

```json
{
  "include_hidden": true
}
```

只读检查重建状态：

```json
{
  "perform_rebuild": false,
  "full_rebuild": false
}
```

保存当前模型视图；输出必须为 BMP，默认不会覆盖已有文件：

```json
{
  "output_path": "C:\\path\\to\\exports\\solidworks_view.bmp",
  "width": 1600,
  "height": 900,
  "fit_view": true,
  "overwrite": false
}
```

## 材料、配置与属性 / Materials, configurations, and properties

第二阶段工具支持列出、创建和切换配置，读取或批量写入文档级/配置级自定义属性，
以及从 SolidWorks 已配置的 `.sldmat` 数据库读取和分配材料。所有写操作只修改当前
内存文档，不会自动保存；确认结果后显式调用 `solidworks_save_active`。

The second-stage tools list, create, and activate configurations; read or batch
upsert document/configuration custom properties; and assign materials from an
existing SolidWorks `.sldmat` database. Mutations do not auto-save. Call
`solidworks_save_active` explicitly after verification.

创建并激活一个配置：

```json
{
  "configuration_name": "Inspection",
  "comment": "QA inspection state",
  "alternate_name": "INSPECT",
  "activate": true
}
```

批量写入文档级属性；传入 `configuration_name` 可改为配置级属性：

```json
{
  "properties": {
    "PartNumber": "SW-MCP-001",
    "Revision": 2,
    "Released": true
  }
}
```

材料分配使用 `solidworks_list_material_databases` 返回的精确数据库路径：

```json
{
  "database_path": "C:\\path\\to\\solidworks materials.sldmat",
  "material_name": "Plain Carbon Steel",
  "configuration_name": "Inspection",
  "rebuild": true
}
```

## 增量编辑示例 / Incremental editing

修改拉伸深度，不重新创建零件：

```json
{
  "dimension_name": "D1@Boss-Extrude1",
  "value": 35,
  "unit": "mm"
}
```

替换已有草图：

```json
{
  "sketch_name": "Sketch1",
  "mode": "replace",
  "entities": [
    {
      "kind": "polyline",
      "closed": true,
      "points": [[-30, -20], [30, -20], [30, 20], [-30, 20]]
    }
  ]
}
```

查询 `solidworks_inspect_relations` 后，可把返回的边 `reference_token` 传给
`solidworks_add_edge_feature`，在不重新定位几何的情况下添加圆角或倒角。

## 高层参数化零件 / High-level parts

```json
{
  "part_type": "flange",
  "output_path": "E:\\exports\\flange.sldprt",
  "parameters": {
    "outer_diameter_mm": 120,
    "bore_diameter_mm": 40,
    "thickness_mm": 12,
    "bolt_circle_diameter_mm": 90,
    "bolt_hole_diameter_mm": 10,
    "bolt_count": 6
  }
}
```

支持的 `part_type`：`block`、`cylinder`、`tube`、`flange`、`stepped_shaft`。

## 原生渐开线齿轮 / Native involute gear

```json
{
  "output_path": "E:\\exports\\gear_m2_z20.sldprt",
  "module_mm": 2,
  "tooth_count": 20,
  "pressure_angle_deg": 20,
  "thickness_mm": 10,
  "bore_diameter_mm": 10,
  "root_fillet_mm": 0.45,
  "tip_chamfer_mm": 0.25
}
```

生成的原生特征树：

```text
GearBlankSketch
GearBlank
GearAxis
InvoluteToothSketch
ToothBoss
ToothCircularPattern
BoreSketch
BoreCut
RootFillet
TipChamfer
```

齿面点由渐开线方程生成，通过 SolidWorks 原生草图样条连接；齿坯、阵列、孔、圆角和倒角都是独立可编辑特征，不经过 STEP 导入。

## Feature Graph

`solidworks_execute_feature_graph` 接受受约束的 JSON 图。完整 schema 位于 `schemas/feature-graph.schema.json`。

```json
{
  "version": "1.0",
  "features": [
    {"name": "Part", "kind": "new_part"},
    {
      "name": "CylinderSketch",
      "kind": "sketch",
      "plane": "Front Plane",
      "entities": [{"kind": "circle", "center": [0, 0], "radius_mm": 25}]
    },
    {
      "name": "CylinderBoss",
      "kind": "boss_extrude",
      "sketch": "CylinderSketch",
      "depth_mm": 50
    }
  ]
}
```

所有数值输入使用毫米和角度；执行层进入 SolidWorks API 前统一转换为米和弧度。

## 安装 / Install

本地 0.5 补丁固定使用已验证的 MCP Python SDK 1.x；不再宣称未验证的 SDK 2.x 兼容性。

使用已安装依赖的 Python 环境：

```powershell
$swPython = 'python'
& $swPython -m pip install -e .
```

注册到 Codex：

```powershell
codex mcp add solidworks-agent -- `
  'python' `
  '-m' 'solidworks_mcp.server'
```

SolidWorks 和 MCP 必须运行在相同 Windows 用户及相同权限级别。默认只附着现有实例；只有 `start_if_missing=true` 才会启动新的 SolidWorks。

## 验证 / Verification

```powershell
$swPython = 'python'
& $swPython -m compileall src tests
& $swPython -m unittest discover -s tests -v
```

单元测试验证契约、依赖引用、渐开线尺寸和预期特征树。新 COM 特征还必须在真实 SolidWorks 会话中创建 `.sldprt` 并检查特征树后，才视为完成实机验证。
