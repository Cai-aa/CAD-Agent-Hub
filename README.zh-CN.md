# CAD Agent Hub

面向 Windows 的 CAD/CAE 智能体项目集合，包含 MCP Server、桌面应用桥接、工程 Skill 和可复现的参数化建模示例。

English documentation: [README.md](README.md)

## 包含内容

| 路径 | 用途 |
| --- | --- |
| [`MCP/AutoCAD`](MCP/AutoCAD) | AutoCAD 2024 MCP Server 与原生 DWG 绘图桥 |
| [`MCP/CATIA`](MCP/CATIA) | CATIA V5 建模与原生 Analysis MCP Server |
| [`MCP/Solidworks`](MCP/Solidworks) | 有状态的 SolidWorks 建模、装配与原生工程图（`.SLDDRW`）MCP Server |
| [`MCP/UG`](MCP/UG) | Siemens NX/UG MCP Server 与 NX 内桥接程序 |
| [`MCP/EPLAN`](MCP/EPLAN) | EPLAN 2.9 原生审查 MCP、C# Add-in 与受限工作站绘图扩展 |
| [`skills/eplan-native-design`](skills/eplan-native-design) | PLC 盒、公共端、端子和原生连线设计与复核 Skill |
| [`fusion_electronics_write_bridge`](fusion_electronics_write_bridge) | Fusion Electronics 本地写入桥 |
| [`skills/ansys-structural-workbench`](skills/ansys-structural-workbench) | 带质量门禁的 ANSYS Workbench 结构分析 Skill |
| [`models`](models) | 可复现的 build123d/cadpy 建模源码示例 |
| [`fusion_starship_v3_builder.py`](fusion_starship_v3_builder.py) | Autodesk Fusion 参数化建模示例 |

每个 MCP 子目录都提供独立的安装和验证说明。这些集成需要相应的商业 CAD 软件，并且通常要求 MCP 与 CAD 软件在同一 Windows 用户和同一权限级别下运行。

## 仓库边界

本仓库只保留源码、测试、Schema、可移植配置示例和文档。不会上传本机工作区、求解任务、缓存、日志、依赖副本、截图或生成的 CAD 二进制文件。文档中的 `C:\path\to\CAD-Agent-Hub` 等示例路径需要替换为实际克隆路径。

## 验证原则

连接真实 CAD 会话前，请先执行各 MCP 项目文档中的单元测试。COM/API 调用成功不等于模型、网格、工程图或仿真结果正确，仍需在原生软件中检查模型树、参数和生成产物。

## SolidWorks MCP integrity and drawing modeling

- [Native SolidWorks MCP and configuration](MCP/Solidworks/README.md)
- [PDF drawing evidence pipeline](MCP/DrawingModeling/README.md)
- [CAD 建模 Skill](skills/solidworks-cad-agent/SKILL.md)、[3D→2D 工程图出图 Skill](skills/solidworks-engineering-drawing/SKILL.md) 与 [2D PDF 识图重建 Skill](skills/solidworks-drawing-modeling/SKILL.md)
- [Chinese feature trees, geometry rules and validation](MCP/Solidworks/docs/modeling-guidelines.zh-CN.md)
