# CAD-Agent-Hub Creo MCP

[English](README.md)

通过同一个 MCP 检查、编辑和装配 Creo 模型，并交付经过验证的 CAD 文件。工具名、建模步骤和结果字段由 CAD-Agent-Hub 定义。已安装的 Creo 连接负责底层操作。

## 安装与连接

在 PowerShell 中进入 `MCP/Creo` 目录，使用 Python 3.10 或更新版本。

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e .
& .\.venv\Scripts\creo-agent-mcp.exe --help
```

使用会话工具前启动 Creo 和 CREOSON 服务。默认地址为 `http://127.0.0.1:9056/creoson`。将版本参数设置为本机 Creo 主版本，供再生、装配插入和特征状态修改使用。

```toml
[mcp_servers.creo]
command = 'C:\CAD\CAD-Agent-Hub\MCP\Creo\.venv\Scripts\creo-agent-mcp.exe'
args = ['--creo-version', '13']
```

使用原生建模时，为本机已安装且匹配 Creo SDK 版本的 Toolkit 连接准备启动 JSON。它包含 `command`、`args`，也可按需设置 `cwd`、`env`。将示例路径替换为本机路径。

```toml
args = ['--creo-version', '13', '--provider', 'modeling=C:\CAD\creo-toolkit.json']
```

可重复使用 `--provider` 接入不同的连接能力。配置变更后重启 MCP 客户端。先通过 `creo_session_capabilities` 查看已启用的工作流，再用 `creo_session_health` 检查连接，或用 `creo_session_active_model` 确认当前模型。

## 常用操作

| 任务 | 工具和用法 |
| --- | --- |
| 审查实体模型 | `creo_inspect_model_summary` 汇总模型身份、单位和包络。设置 `include_mass` 可同时读取质量属性。也可以单独查看特征、尺寸、曲面、边、参数和关系式。 |
| 修改尺寸 | 通过 `creo_inspect_dimensions` 读取旧值，将其作为 `expected_value` 传给 `creo_edit_dimension`，再生并保存指定文件。参数修改和特征状态变更也会返回回读证据。 |
| 查看装配或放置零件 | `creo_assembly_tree` 返回组件路径，供 `creo_assembly_transform` 查询变换。`creo_assembly_insert` 按两侧坐标系定位组件。 |
| 准备工程图 | 从模板创建工程图、放置常规视图、检查图纸与视图，并通过 `creo_exchange_pdf` 交付 PDF。 |
| 交换文件 | `creo_exchange_import` 创建导入几何。`creo_exchange_model` 验证指定位置的 STEP、IGES、DXF 或 Neutral 文件。模型图片输出到 Creo 工作目录。 |
| 批量改型 | `creo_edit_dimension_batch` 和 `creo_edit_parameter_batch` 写入前检查全部目标和旧值。启用再生时，再生完成后重新读回。中途失败会报告已完成的项目。 |
| 工程图编排 | `creo_drawing_project_views` 从同一父视图创建多个投影视图。图纸页还可单独插入、切换、改比例和应用格式。 |
| 材料和族表 | `creo_material_assign` 分配并核对实际材质。`creo_family_compare_instances` 比较实例，`creo_family_update_cells` 按列校验和更新。 |
| 装配检查 | `creo_assembly_place_constrained` 支持多个装配约束并读回发生项路径与变换。`creo_assembly_compare_quantities` 比较两个装配的明细数量。 |

指定模型时填入带扩展名的 Creo 文件名，例如 `housing.prt`。写操作返回 `write_outcome: unknown` 时，先回读模型再决定是否重试。

## 原生建模与交付

用 `creo_build_submit` 按建模顺序提交步骤。下例创建 30 × 12 × 4 mm 的板件，拉伸步骤引用前面定义的轮廓。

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

轮廓支持矩形、圆和线段。建模步骤包括实体拉伸、切除、圆孔、旋转、放样、扫掠、圆角、倒角、环形阵列、钣金首壁和法兰。切除和圆孔沿轮廓平面的负法向切入，用平面偏移指定入口面。原生装配和钣金文档可通过 `creo_build_start_document` 创建。

1. 把返回的 `job_key` 传给 `creo_build_job`，确认作业状态、回读标记 `verified_reopen` 和几何测量。
2. 用返回的 `model_key` 调用 `creo_build_review` 查看已保存的快照。再次编辑该模型时，提交快照中的 `revision`。
3. 用 `creo_build_deliver` 将已验证的模型复制到指定的新 `.prt` 或 `.asm` 绝对路径，并取得文件大小与 SHA-256。

0.6 支持圆弧轮廓、偏置基准面、两平面定轴、线性阵列、原生孔与沉孔、抽壳、拔模和钣金展平相关步骤。引用现有几何前，用 `creo_build_reference_index` 从保存模型的当前版本查询面、边、基准或特征 ID。使用 `creo_assembly_insert_snapshot` 时，传入已保存零件的模型键和目标装配的版本。

0.7 新增以下建模步骤，可在同一份 `creo_build_submit` 计划中使用。

| 任务 | 步骤 |
| --- | --- |
| 创建基准和加强结构 | `datum_points`、`datum_frame`、`reinforcing_rib` |
| 编辑或复制几何 | `mirror_geometry` 镜像整件或指定面组，`duplicate_geometry` 复制并变换同零件内的主体或面组 |
| 创建与编辑面组 | `fill_profile`、`offset_surface`、`trim_surface`、`join_surfaces`、`project_curve_to_surface` |
| 创建与编辑实体 | `thicken_surface`、`enclose_solid`、`combine_bodies`。拉伸可通过 `separate_body` 新增带几何的主体。 |
| 修改已有版本 | `remove_features` 按已知特征 ID 删除。默认不自动包含下游依赖。 |
| 放置用户定义特征 | 用 `creo_build_scan_library` 扫描本地 `.gph`，通过 `creo_build_library_prompts` 读取提示与变量，再提交 `place_library_feature`。 |

用 `creo_build_reference_index` 的 `bodies`、`surface_sets` 和 `feature_items` 分组读取引用。同一计划可用 `surface_step` 引用前面的平面填充。修剪、偏移、合并等操作完成后，先读取保存版本的 `quilt_id`，再继续编辑该面组。

可用原生会话连接时，`creo_inspect_active_geometry` 从 Creo 当前模型回读。实机检查范围见[验证记录](docs/validation.md)。

## 扩展建模和交付流程

| 工作流 | 主要入口 |
|---|---|
| 高级草图和孔 | `creo_build_submit` 支持椭圆、样条、NURBS、构造线、显式尺寸和约束。原生钻孔支持通孔、沉头和按孔表选型的内螺纹。用 `creo_sketch_replace_curves` 更新既有草图，用 `creo_feature_group_range`、`creo_feature_move_in_tree` 管理特征树。 |
| 翼型和曲面 | `creo_airfoil_add_section`、`creo_airfoil_update_section`、`creo_airfoil_build_blade` 处理对称翼型。曲面放样、边界填充、面组圆角、接缝检查和曲率采样通过 `creo_surface_*` 调用。 |
| 骨架和钣金 | `creo_sheet_create_planar_base`、`creo_sheet_resize_planar_base` 建立和调整矩形首壁。有进程内连接时，`creo_sheet_drive_from_layout` 关联骨架尺寸，`creo_sheet_flip_base_wall` 调整壁的材料侧，`creo_skeleton_extend_face_outline` 建立内缩或外扩实体。进程内连接的这三项写操作会回收本次涉及的旧版模型文件，调用时以 `recycle_previous_versions: true` 明确选择该版本处理方式。 |
| 装配 | `creo_assembly_insert_batch` 在同一个已检版本上提交多个组件。另有发生项约束更新、移除、着色，以及 `creo_assembly_capture_layout` 与 `creo_assembly_rebuild_layout`。重建需要显式映射源组件与几何引用。 |
| 工程图 | 从 `creo_drawing_start_native` 创建管理图纸，再放置常规视图、投影视图、表格和模型尺寸。表格可逐格修改。会话工程图还有图纸页、视图及模型关联的删除工具。 |
| 改型与文件 | `creo_variant_review_plan`、`creo_variant_apply_plan` 核对多个模型的旧尺寸、参数或组件状态，再统一改型、再生和验证。用 `creo_document_review_copy_source`、`creo_document_create_editable_copy` 从现有模型建立独立工作副本。 |
| 交换 | `creo_exchange_model` 同时接受 VRML 和 Creo View。另有 3D PDF、打印绘图文件、Pro/PROGRAM 导入导出和 Mapkey 操作。用 `creo_build_export_native_result` 提交原生 STL 或装配包导出，用 `creo_build_deliver_export` 获取验证后的文件。 |

工具发现取决于已连接的后端。模型窗口、图层、族表、标注和工作区工具使用 CREOSON，原生作业通过 `creo_build_job` 检查提交、保存和重载状态。重新连接客户端后可通过 `creo_session_capabilities` 查看完整清单。
首次启动原生后端时，先调用 `creo_inspect_native_connection`，等 `connected` 为 `true` 后再提交建模作业。各入口与用途见[新增工具清单](docs/expanded-tools.md)。

## 原生装配骨架

`creo_assembly_create_skeleton` 在当前 Creo 会话中的指定总装配里创建标准骨架。可指定一个已经加载的 `.prt` 作为模板，或创建空骨架。工具会回读装配中的骨架并核对其 Creo 子类型。同名骨架会返回验证结果，已有异名骨架时会终止操作。创建完成后保存骨架及装配以提交此次修改。

使用匹配 Creo 版本的 PTC Pro/TOOLKIT SDK，在能调用 `cl.exe` 的 x64 PowerShell 中编译。

```powershell
& .\native\build-toolkit.ps1 -SdkRoot 'C:\PTC\Creo\Common Files\protoolkit' -CreoCommonFiles 'C:\PTC\Creo\Common Files'
```

源码目录中的 MCP 会从 `build/native` 发现编译结果。单独安装的 MCP 可用 `--toolkit-skeleton-helper` 传入生成的可执行文件绝对路径。将生成的 JSON 配置、本地运行库和可执行文件放在一起。用 `creo_assembly_inspect_skeleton` 检查指定的已加载装配。工具需要可连接的 Creo 会话及支持骨架的许可证。

新版 Toolkit 助手还为当前会话提供 `creo_body_create_empty`、`creo_body_partition` 和 `creo_document_shrinkwrap`。主体分割或修剪使用一个基准面或面组。收缩包络生成单独的零件，零件源使用曲面子集，装配源使用合并实体。操作结果先保存在 Creo 会话中，可按需要保存模型。

## PLM 配置

在 MCP 进程环境中将 `CREO_WINDCHILL_ODATA_URL` 配置为站点的 HTTPS OData 根地址。使用 `CREO_WINDCHILL_TOKEN`，或同时配置 `CREO_WINDCHILL_USER` 和 `CREO_WINDCHILL_PASSWORD`。通过 `creo_plm_search_parts` 查找零件，再用对象 ID 查询零件详情、关联文档或 BOM。跨系统工具依据关联的 CAD 文件名匹配本地文件，再执行打开或导出。

工作区工具使用 Creo 当前登录的 Windchill 会话。先用 `creo_workspace_review` 读取工作区，再按需创建、切换或检查指定文件的检出状态。

`creo_plm_list_cad_drawings` 从 CAD 文档读取关联工程图，`creo_plm_export_creo_pdf` 在指定本地目录加载工程图并导出 PDF。对站点提供直接主内容下载的文件，可用 `creo_plm_stage_cad_content` 准备文件，也可在对应的打开或导出工作流中使用 `download_if_missing`。只能通过 Creo 工作区取回的 CAD 文档及其依赖，需先在工作区取回。
