# CAD Agent Hub AutoCAD MCP

[简体中文](README.zh-CN.md)

Draw and inspect native DWG entities in AutoCAD 2024 from Codex and other MCP clients. A Node.js stdio server calls an in-process .NET Framework 4.8 plugin over a Windows named pipe restricted to the local Windows user. The plugin executes CAD database work on AutoCAD's main thread.

## Setup

Requires Windows x64, full AutoCAD 2024, Node.js 20+, a .NET SDK to build the project, and the .NET Framework 4.8 Developer Pack.

```powershell
Set-Location MCP\AutoCAD
npm ci --ignore-scripts
dotnet build .\plugin\AutoCAD.Agent.csproj -c Release
```

For a different installation directory, pass `-p:AutoCADDir="D:\Autodesk\AutoCAD 2024"` to the build.

1. Open a test drawing in AutoCAD. Run `NETLOAD` and select `plugin\bin\Release\net48\AutoCAD.Agent.dll`. If prompted, verify the built DLL path and load it using your existing AutoCAD trust settings.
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
.\test\core-console.ps1
npm run test:live -- 12345
```

The Core Console test copies a metric template into an isolated profile and uses the actual AutoCAD 2024 engine to verify MCP, drawing, rollback, overwrite protection, and reopening the saved DWG. For the desktop test, load the plugin in the target process and open a blank metric test drawing before passing its PID. The desktop test leaves the created entities available for visual inspection.

This release covers additive 2D drafting, ModelSpace inspection, and exporting a DWG copy. Geometry and measurements are returned for the four supported drawing entity types.
