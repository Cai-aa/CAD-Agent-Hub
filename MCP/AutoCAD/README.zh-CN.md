# CAD Agent Hub AutoCAD MCP

[English](README.md)

这个 MCP 面向 Windows x64 的完整版 AutoCAD 2019–2027。Node.js 提供 MCP stdio 接口，AutoCAD 进程内插件通过本机命名管道接收请求，在 AutoCAD 主线程读写原生 DWG。多个年份可共用同一个 MCP 服务。

## 版本与构建目录

| AutoCAD | 系列 | 运行时 | 构建目录 |
| --- | --- | --- | --- |
| 2019 | R23.0 | .NET Framework 4.7 | `2019/framework` |
| 2020 | R23.1 | .NET Framework 4.7 | `2020/framework` |
| 2021 | R24.0 | .NET Framework 4.8 | `2021/framework` |
| 2022 | R24.1 | .NET Framework 4.8 | `2022/framework` |
| 2023 | R24.2 | .NET Framework 4.8 | `2023/framework` |
| 2024 | R24.3 | .NET Framework 4.8 | `2024/framework` |
| 2025 | R25.0 | .NET 8 / .NET 10 | `2025/8` / `2025/10` |
| 2026 | R25.1 | .NET 8 / .NET 10 | `2026/8` / `2026/10` |
| 2027 | R26.0 | .NET 10 | `2027/10` |

AutoCAD **2025.1.4** 和 **2026.1.2** 起改用 .NET 10。较早更新选择相应年份的 `8` 目录，从上述更新起选择 `10`。 [Autodesk 运行时更新说明](https://help.autodesk.com/view/ACD/2025/ENU/?caas=sfdcarticles/sfdcarticles/AutoCAD-and-Toolsets-Requirements-for-products-affected-by-the-Microsoft-NET-10-transition.html)

## 安装和启动

使用预编译包时，解压到本机目录，运行 `npm ci --ignore-scripts`，再按上表选择 DLL 并执行下方步骤。

需要 Node.js 20+。从源码构建另需 .NET 10 SDK 和访问 NuGet。构建脚本按年份下载 Autodesk 官方托管 SDK，产物在 `outputs/autocad-builds-*` 下。

```powershell
Set-Location MCP\AutoCAD
npm ci --ignore-scripts
.\build-matrix.ps1
# 只构建一个年份
.\build-matrix.ps1 -Year 2027
```

需用本机已安装的 SDK 时，可传入匹配年份和更新级别的 AutoCAD 安装目录。例如 `dotnet build .\plugin\AutoCAD.Agent.csproj -c Release -p:AutoCADVersion=2024 -p:AutoCADDir="D:\Autodesk\AutoCAD 2024"`。单独构建 2025 或 2026 时，可用 `-p:AutoCADRuntime=8` 或 `-p:AutoCADRuntime=10`。

1. 在 AutoCAD 打开测试图纸，运行 `NETLOAD`，选择上表对应目录中的 `AutoCAD.Agent.dll`。如出现加载提示，核对 DLL 路径并按软件现有安全设置加载。
2. 在 AutoCAD 运行 `CADAGENTSTATUS`。成功启动后，命令行会显示形如 `CadAgentHub.AutoCAD.v1.12345` 的管道名，末尾是进程 PID。
3. 从 `MCP\AutoCAD` 目录运行以下命令，将服务器加入 Codex。重新打开会话后即可调用工具。

```powershell
$server = (Resolve-Path .\src\server.mjs).Path
codex mcp add autocad -- node $server
codex mcp list
```

其他 MCP 客户端可配置 stdio 命令 `node`，参数为 `src\server.mjs` 的绝对路径。DWG 副本默认输出到本模块的 `outputs`，可通过 MCP 服务进程的 `AUTOCAD_MCP_OUTPUT_DIR` 设置为其他本机绝对目录。

## 工具

| 工具 | 用途 |
| --- | --- |
| `autocad_instances` | 列出已加载插件的本机进程 PID |
| `autocad_status` | 读取活动图纸 ID、AutoCAD 版本、插入单位和只读状态 |
| `autocad_inspect` | 按句柄查询模型空间实体，或分页和按图层查询，可一并读出图层列表 |
| `autocad_draw` | 在同一事务内绘制直线、圆、轻量多段线和对齐尺寸，可按需建层 |
| `autocad_save_copy` | 写到独立 DWG，保留当前文档路径和名称，已有同名文件时返回错误 |

在同开的多个实例中，先用 `autocad_instances` 找到 PID，再贯穿后续调用。绘图、查询与另存使用 `autocad_status` 返回的当前 `drawing_id`。绘图采用模型空间 WCS XY 坐标，坐标和半径采用图纸单位。读回会给出真实圆径、线长、多段线长度与闭合面积，以及对齐尺寸测量值。

可以对 Codex 输入：

> 在空白公制图纸的模型空间画 120 × 80 mm 安装板。四个孔为 Ø10 mm，孔心距相邻两边各 15 mm。外框和孔分层，添加 120 和 80 mm 对齐尺寸。绘图后按句柄回读外框、孔心、孔径和尺寸，核对通过后另存为 安装板.dwg。

## 验证

```powershell
npm test
.\test\core-console.ps1 -Year 2024
# 安装其他版本后，在对应版本上运行
.\test\core-console.ps1 -Year 2027
npm run test:live -- 12345
```

Core Console 测试会复制公制模板，在独立配置中调用所选版本的 AutoCAD 引擎，通过 MCP 验证事务回滚、几何、禁止同名覆盖及重新打开的 DWG。测试 AutoCAD 2025 或 2026 时，还需传入对应的 `-Runtime 8` 或 `-Runtime 10`。构建成功表示已对照对应 SDK 编译，宿主验证以该版本实际测试结果为准。桌面测试需要传入加载插件的实际 PID，并在该实例里打开一张空白公制测试图。桌面测试会保留测试图元，便于人工检查。

第一版提供模型空间二维新增、查询和副本导出。现有复杂对象可按返回的实体类型与图层定位，详细参数回读覆盖当前支持的四类图元。
