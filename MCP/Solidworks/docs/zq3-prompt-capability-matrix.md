# ZQ-3 prompt capability matrix / ZQ-3 提示词能力矩阵

This document maps the supplied ZQ-3 modeling prompt to reusable SolidWorks MCP
capabilities. It is an implementation audit, not an instruction to build the model.

本文把用户提供的 ZQ-3 建模提示词映射为通用 SolidWorks MCP 能力；它是实现审计，
不代表执行该模型。

| Prompt requirement / 提示词需求 | MCP coverage / MCP 覆盖 | Status / 状态 |
|---|---|---|
| MMGS document setup / MMGS 文档设置 | `solidworks_set_document_units` | Added / 已新增 |
| Named skeleton parameters / 骨架全局变量 | `solidworks_set_global_variables`, `solidworks_list_equations` | Added with readback / 已新增并回读 |
| Offset and angled planes, central axis / 偏移与角度基准面、中心轴 | Feature Graph `reference_plane_offset`, `reference_plane_angle`, `reference_axis` | Complete / 完成 |
| Native revolve, extrude, cut, shell, feature pattern / 原生旋转、拉伸、切除、抽壳、特征阵列 | Feature Graph plus `solidworks_add_shell` | Complete / 完成 |
| Configurations, materials, properties / 配置、材料、属性 | Existing configuration/material/property tools | Existing / 已有 |
| New assemblies and subassemblies / 新建总装与子装配体 | `solidworks_create_assembly` | Added / 已新增 |
| Insert repeated components / 插入重复组件 | `solidworks_insert_component` called repeatedly | Complete fallback / 完整回退 |
| Fixed, visible, suppressed, flexible component state / 固定、显示、抑制、柔性状态 | `solidworks_set_component_state` | Added with state readback / 已新增并回读 |
| Coincident, concentric, parallel, limit and hinge mates / 重合、同心、平行、限位与铰链配合 | `solidworks_add_mate` | Added / 已新增 |
| Degrees of freedom and constraint audit / 自由度与约束审计 | `solidworks_inspect_assembly` constrained-status readback | Added / 已新增 |
| Interference audit / 干涉检查 | `solidworks_check_interference` | Added / 已新增 |
| Basic body/component color / 基本零件与组件颜色 | `solidworks_set_visual_properties` | Added / 已新增 |
| Animation study and staged translation/rotation / 动画研究与分时平移、旋转 | `solidworks_create_motion_study`, `solidworks_add_distance_motor` | Added; Motion capability required / 已新增，需 Motion 能力 |
| Screenshots and rebuild evidence / 截图与重建证据 | Existing capture/rebuild inspection tools | Existing / 已有 |
| True decals and split-line face markings / 真实贴花与分割线面标记 | Not exposed; use color/property/annotation fallback | Explicit boundary / 明确边界 |
| Advanced keyframe curves/function builder / 高级关键帧曲线与函数生成器 | Timed distance motor only | Explicit boundary / 明确边界 |

## Safety and determinism / 安全与确定性

- Mutations use exact document, feature, component, or selection names; persistent
  reference tokens are used for shell face selection.
- 写操作使用精确文档、特征、组件或选择名称；抽壳删除面使用持久引用令牌。
- Every stateful operation performs structured validation and returns readback or
  an auditable result. Saving remains explicit through `solidworks_save_active`.
- 每个有状态操作都进行结构化校验并返回回读或可审计结果；保存仍需显式调用
  `solidworks_save_active`。
- Motion features depend on the installed SOLIDWORKS edition/add-in. The MCP reports
  a recoverable error if Motion feature data is unavailable.
- 运动特征依赖已安装的 SOLIDWORKS 版本/插件；不可用时 MCP 返回可恢复错误。
