# CAD Agent Hub AutoCAD MCP

[简体中文](README.zh-CN.md)

This MCP targets full AutoCAD 2019–2027 on Windows x64. The Node.js stdio server sends requests through a local named pipe to the in-process plugin, which operates on the native DWG database on the AutoCAD main thread. Multiple AutoCAD releases can share one MCP server.

## Release and build selection

| AutoCAD | Series | Runtime | Build directory |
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

Choose the `10` build starting with AutoCAD **2025.1.4** and **2026.1.2**. Choose the `8` build for earlier updates of those two releases. [Autodesk runtime transition](https://help.autodesk.com/view/ACD/2025/ENU/?caas=sfdcarticles/sfdcarticles/AutoCAD-and-Toolsets-Requirements-for-products-affected-by-the-Microsoft-NET-10-transition.html)

## Setup

For the prebuilt archive, extract it to a local directory, run `npm ci --ignore-scripts`, and use the table to select the DLL in the steps below.

Node.js 20+ is required. Building from source also requires the .NET 10 SDK and access to NuGet. The build script uses the official Autodesk managed SDK packages and writes binaries under `outputs/autocad-builds-*`.

```powershell
Set-Location MCP\AutoCAD
npm ci --ignore-scripts
.\build-matrix.ps1
# Build only one release
.\build-matrix.ps1 -Year 2027
```

To build against an installed copy of AutoCAD, pass the release and its matching installation directory. For example, use `dotnet build .\plugin\AutoCAD.Agent.csproj -c Release -p:AutoCADVersion=2024 -p:AutoCADDir="D:\Autodesk\AutoCAD 2024"`. For 2025 or 2026, select `-p:AutoCADRuntime=8` or `-p:AutoCADRuntime=10` as appropriate.

1. Open a test drawing in AutoCAD. Run `NETLOAD` and select `AutoCAD.Agent.dll` from the directory in the table. If prompted, verify the DLL path and load it using the existing AutoCAD trust settings.
2. Run `CADAGENTSTATUS` in AutoCAD. The command reports the named pipe, such as `CadAgentHub.AutoCAD.v1.12345`, whose suffix is the process PID.
3. Register the server from the `MCP\AutoCAD` directory and reopen the Codex session.

```powershell
$server = (Resolve-Path .\src\server.mjs).Path
codex mcp add autocad -- node $server
codex mcp list
```

For other MCP clients, use stdio with command `node` and the absolute path to `src\server.mjs` as the argument. DWG copies go to this module's `outputs` directory by default. Set `AUTOCAD_MCP_OUTPUT_DIR` in the MCP server environment to use another absolute local directory.

## Tools

| Tool | Purpose |
| --- | --- |
| `autocad_instances` | List PIDs that have loaded the local bridge |
| `autocad_status` | Read the target PID, active drawing ID, AutoCAD version, insertion units, and read-only state |
| `autocad_inspect` | Read ModelSpace entities by handle, or page through entities with optional layer filtering and listing |
| `autocad_draw` | Add native lines, circles, lightweight polylines, and aligned dimensions in one transaction, creating layers as requested |
| `autocad_save_copy` | Save a separate DWG without overwriting a file or changing the active drawing's location |

Use the PID and current `drawing_id` returned by `autocad_status` for subsequent calls. Drawing inputs use WCS XY coordinates in ModelSpace and use the drawing's units. Inspect the returned handles to verify native geometry and measurements before saving.

> In a new metric drawing, draw a 120 × 80 mm plate and four Ø10 mm holes. Place the centers 15 mm from the adjacent edges. Put the outline and holes on separate layers and add 120 mm and 80 mm aligned dimensions. Read back the entities to verify the dimensions, hole positions, and diameters, then save a copy called mounting-plate.dwg.

## Verification

```powershell
npm test
.\test\core-console.ps1 -Year 2024
# With the matching AutoCAD release installed
.\test\core-console.ps1 -Year 2027
npm run test:live -- 12345
```

The Core Console test copies a metric template into an isolated profile and uses the selected AutoCAD engine to verify MCP, drawing, rollback, overwrite protection, and reopening the saved DWG. For AutoCAD 2025 or 2026, pass `-Runtime 8` or `-Runtime 10` as appropriate. A matrix build confirms SDK compilation. Run the host test on each installed release to confirm runtime behavior. For the desktop test, load the plugin in the target process and open a blank metric test drawing before passing its PID. The desktop test leaves the created entities available for visual inspection.

This release covers additive 2D drafting, ModelSpace inspection, and exporting a DWG copy. Geometry and measurements are returned for the four supported drawing entity types.
