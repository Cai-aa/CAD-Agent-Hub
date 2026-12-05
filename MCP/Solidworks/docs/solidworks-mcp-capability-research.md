# SolidWorks MCP 与 Skill 源码调研

调研日期为 2026 年 12 月 4 日。以本仓库的 `MCP/Solidworks` 为基线，重点检查装配体从建模、选取配合引用到验证和交付的流程。阅读公开项目的工具声明及对应实现，并用 SOLIDWORKS API 文档核对关键接口。外部项目提供能力参考，工具契约和代码基于本项目独立设计。

## 本项目基线

项目已能新建装配体，插入零件和子装配体，修改组件状态，添加标准、限位和铰链配合，检查组件约束与干涉。组件查询已经返回实例名、引用配置、平移和旋转矩阵。`solidworks_add_mate` 使用装配体中的选择名称、实体类型和选择标记。零件侧另有持久面、边引用用于选择、倒角、圆角和抽壳。见 [装配体实现](../src/solidworks_mcp/assembly.py)、[MCP 工具声明](../src/solidworks_mcp/server.py)。

## 已读源码

| 项目 | 源码里值得关注的做法 | 对本项目的价值 |
| --- | --- | --- |
| soheil-mp/solidworks-mcp | 逐个遍历 `MateGroup` 下的配合及文件夹，回读关联实体和组件，并分页返回。添加配合后分别核对返回的配合类型、错误和几何意图。移动组件时读取实际位姿，对超出容差的情况尝试恢复。 [配合创建检查](https://github.com/soheil-mp/solidworks-mcp/blob/main/src/SolidWorksMcp.Core/Services/AssemblyService.cs#L535-L593) · [配合枚举](https://github.com/soheil-mp/solidworks-mcp/blob/main/src/SolidWorksMcp.Core/Services/AssemblyService.cs#L1584-L1664) · [组件移动](https://github.com/soheil-mp/solidworks-mcp/blob/main/src/SolidWorksMcp.Core/Services/AssemblyService.cs#L949-L1006) | 补上逐条配合回读，随后为受约束移动和问题恢复提供依据。 |
| 0xFFD/solidworks-mcp | 按组件列出面和边，返回几何描述。以装配坐标查询组件实体时，先转换到组件局部坐标，再检查最近面或边的距离。测量工具调用 SOLIDWORKS Measure。 [几何枚举](https://github.com/0xFFD/solidworks-mcp/blob/main/src/solidworks_mcp/tools_inspect.py#L62-L119) · [引用解析](https://github.com/0xFFD/solidworks-mcp/blob/main/src/solidworks_mcp/geometry.py#L278-L296) · [测量](https://github.com/0xFFD/solidworks-mcp/blob/main/src/solidworks_mcp/tools_inspect.py#L414-L442) | 让 MCP 能用实际几何选配合面，并在添加配合后测量间隙、距离或角度。 |
| kbedrich/solidworks-agent Skill | 装配脚本读取平面和圆柱面的几何参数，干涉检查核对计数与结果明细。工程图脚本在引用模型的视图插入 BOM，检查脚本逐单元格读回表格。证据模块记录交付文件的大小、时间和 SHA-256。 [装配几何](https://github.com/kbedrich/solidworks-agent/blob/main/skills/solidworks/scripts/sw_assembly.py#L211-L255) · [干涉检查](https://github.com/kbedrich/solidworks-agent/blob/main/skills/solidworks/scripts/sw_assembly.py#L393-L435) · [工程图 BOM](https://github.com/kbedrich/solidworks-agent/blob/main/skills/solidworks/scripts/sw_drawing.py#L112-L135) · [表格回读](https://github.com/kbedrich/solidworks-agent/blob/main/skills/solidworks/scripts/sw_inspect.py#L226-L239) · [证据模块](https://github.com/kbedrich/solidworks-agent/blob/main/skills/solidworks/scripts/sw_evidence.py#L65-L85) | 提高干涉报告的可信度。工程图完成后能核对具体视图、表格内容与导出文件。 |

## 补充优先级

本次实现 `solidworks_list_mates` 和 `solidworks_list_component_faces`，并让 `solidworks_add_mate` 接受后者返回的 `mate_reference`。配合读取范围是当前装配体自身的配合。几何查询支持按具体零件实例筛选平面和圆柱面。传入持久引用时核对装配体、活动配置、引用解析状态和组件实例。边、基准、按坐标筛选及干涉结果完整性作为后续工作。

### P0 装配配合回读与几何引用

1. **逐条配合回读。** 以活动装配体和活动配置为查询边界，返回配合名称、类型、抑制状态、对齐、错误与警告、参与的组件实例和实体类型。允许从装配基准面一侧返回空组件。针对抑制或未解析组件，保留已读信息并报告不可用字段。核对普通配合、配合文件夹、重名来源零件的不同实例，以及零件和装配基准面的配合。 [IMate2 接口](https://help.solidworks.com/2025/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IMate2.html) · [IFeature.GetErrorCode2](https://help.solidworks.com/2025/English/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IFeature~GetErrorCode2.html)
2. **查询组件几何并接入现有配合工具。** 按精确组件实例路径查询面、边和基准，优先支持装配常用的平面、圆柱和直线或圆边。明确坐标系，对存在多个候选项的查询返回候选和距离。复用本项目持久引用方式，使用装配上下文中生成的实体引用，并在选择前校验文档、实例和配置。确保同一个零件被插入两次时可以分别选择。 [IComponent2.GetCorrespondingEntity](https://help.solidworks.com/2025/English/api/sldworksapi/SOLIDWORKS.Interop.sldworks~SOLIDWORKS.Interop.sldworks.IComponent2~GetCorrespondingEntity.html) · [持久引用 ID](https://help.solidworks.com/2025/English/api/sldworksapiprogguide/overview/Persistent_Reference_IDs.htm)
3. **完善干涉回读。** 现有工具已返回干涉对和体积。检查 COM 统计数与明细数是否一致，显式返回读取不完整的记录。用两件已知重叠和两件明确分离的装配用例验证，区分“零干涉”和“检查结果未取得”。 [Skill 中的干涉明细校验](https://github.com/kbedrich/solidworks-agent/blob/main/skills/solidworks/scripts/sw_assembly.py#L393-L435)

### P1 测量、位姿写入与 BOM

| 能力 | 本项目的实现切入点 |
| --- | --- |
| 装配体实体测量 | 用 P0 的实体引用选择两项对象，返回可用的最小距离、同轴性或夹角，并声明坐标系。用确定尺寸的平面和圆柱对核对单位与结果。 [0xFFD 测量源码](https://github.com/0xFFD/solidworks-mcp/blob/main/src/solidworks_mcp/tools_inspect.py#L414-L442) |
| 组件位姿求解 | 现有工具已读平移和旋转，补充结构化位姿写入。区分初始摆放和约束求解，输出目标位姿、求解后的实际值、残差和恢复状态。用未约束、固定和仅允许沿一轴运动的组件验证。 [soheil-mp 位姿写入验证](https://github.com/soheil-mp/solidworks-mcp/blob/main/src/SolidWorksMcp.Core/Services/AssemblyService.cs#L949-L1006) |
| 装配体 BOM | 先提供按活动配置读取的 JSON 结果，确定同零件异配置、排除项、虚拟件及子装配的语义。有了稳定规则再增加 CSV。区分从组件树聚合得到的明细与工程图原生 BOM。以同一配置的原生 BOM 逐行核对。 [公开 MCP 的 BOM 入口](https://github.com/soheil-mp/solidworks-mcp/blob/main/src/SolidWorksMcp.Server/Tools/AssemblyTools.cs#L185-L196) · [组件 BOM 排除 API](https://help.solidworks.com/2025/english/api/sldworksapi/SolidWorks.Interop.sldworks~SolidWorks.Interop.sldworks.IComponent2~GetExcludeFromBOM2.html) · [配置的子组件显示 API](https://help.solidworks.com/2025/English/api/sldworksapi/SOLIDWORKS.Interop.sldworks~SOLIDWORKS.Interop.sldworks.IConfiguration~ShowChildComponentsInBOM.html) |

### P2 工程图与装配编辑

- **工程图闭环。** 先支持通过配置的模板建图、生成标准视图、读取视图和引用配置。再接原生 BOM、气泡和 PDF 导出，用视图和表格读回核对。 [Skill 工程图源码](https://github.com/kbedrich/solidworks-agent/blob/main/skills/solidworks/scripts/sw_drawing.py#L13-L135) · [SOLIDWORKS 原生 BOM API 示例](https://help.solidworks.com/2025/English/api/sldworksapi/Insert_BOM_Table_Example_VB.htm)
- **装配编辑扩展。** 在配合和引用验证稳定后，加入组件替换、线性和圆周组件阵列，再支持齿轮、槽口或宽度配合。各工具应检查重建后的实例数、实体引用、参数读回和关联配合状态。 [组件替换和阵列入口](https://github.com/soheil-mp/solidworks-mcp/blob/main/src/SolidWorksMcp.Server/Tools/AssemblyTools.cs#L134-L183) · [宽度、槽口和齿轮配合实现](https://github.com/0xFFD/solidworks-mcp/blob/main/src/solidworks_mcp/tools_assembly.py#L96-L177)
