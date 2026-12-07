# CAD Agent Hub AutoCAD MCP

[English](README.md)

让 Codex 等 MCP 客户端查询和绘制 Windows 版 AutoCAD 2024 的原生 DWG 图元。Node.js 提供 MCP stdio 接口，AutoCAD 进程内的 .NET Framework 4.8 插件经同一 Windows 用户的本机命名管道接收请求，在 AutoCAD 主线程读写数据库。

## 安装和启动

需要 Windows x64、完整版 AutoCAD 2024、Node.js 20+、支持构建项目的 .NET SDK 和 .NET Framework 4.8 开发包。从仓库根目录运行：

```powershell
Set-Location MCP\AutoCAD
npm ci --ignore-scripts
dotnet build .\plugin\AutoCAD.Agent.csproj -c Release
```

如果 AutoCAD 安装在其他位置，向构建命令传入 `-p:AutoCADDir="D:\Autodesk\AutoCAD 2024"`。

1. 在 AutoCAD 打开一张测试图纸，运行 `NETLOAD`，选择 `plugin\bin\Release\net48\AutoCAD.Agent.dll`。如 AutoCAD 提示受信任位置，在软件里核对本次构建的文件路径并按现有安全设置加载。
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
.\test\core-console.ps1
npm run test:live -- 12345
```

Core Console 测试会复制公制模板，在独立配置中调用真实 AutoCAD 2024 引擎，通过 MCP 验证事务回滚、几何、禁止同名覆盖及重新打开的 DWG。桌面测试需要传入加载插件的实际 PID，并在该实例里打开一张空白公制测试图。桌面测试会保留测试图元，便于人工检查。

第一版提供模型空间二维新增、查询和副本导出。现有复杂对象可按返回的实体类型与图层定位，详细参数回读覆盖当前支持的四类图元。
