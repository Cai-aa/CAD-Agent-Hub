# Creo Parametric MCP

[中文说明](README.zh-CN.md)

Version 0.4.1 has **177 built-in tools**, including 2 MCP diagnostics, 42 core CREOSON tools, 126 additional CREOSON tools, and 7 Windchill tools. The same MCP entry point can also connect to multiple Creo Toolkit providers. [Local validation record](docs/validation.md)

## Install and run

In PowerShell, from this directory, use Python 3.10 or newer.

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e .
& .\.venv\Scripts\creo-agent-mcp.exe --help
```

Start CREOSON with the Java Free API and Java runtime appropriate for the installed Creo release. The default endpoint is `http://127.0.0.1:9056/creoson`. Set `--creoson-url` for another loopback port. CREOSON is optional when using only native tools.

Example Codex configuration. Replace the executable path with the absolute path on your machine.

```toml
[mcp_servers.creo]
command = 'C:\path\to\CAD-Agent-Hub\MCP\Creo\.venv\Scripts\creo-agent-mcp.exe'
args = ['--creo-version', '13']
```

Set `--creo-version` to the major version of the connected Creo installation. Regeneration, component insertion, and suppression or resumption use this setting. With Creo 7 and later, the MCP sends the version to CREOSON once per session before the first affected operation. If CREOSON restarts, reconnect the MCP client to obtain a fresh CREOSON session.

## Tool groups

| Task | Available operations |
| --- | --- |
| Session and models | Connection and tool discovery, model list, active model, working directory, model info, opening errors, open, activate, save, backup |
| Geometry and model data | Features, dimensions, parameters, relations, units, mass properties, bounding box, surfaces, edges, materials, layers, and views |
| Parameter-driven changes | Set dimensions and parameters with readback, suppress or resume a feature by ID, regenerate |
| Assembly and variants | Component hierarchy and transforms, CSYS-constrained insertion, simplified representations, Family Table instances and rows |
| Drawings | Create from a template, place a general view, read referenced models, views and sheets, export PDF |
| Exchange | Import STEP, IGES, Neutral, or Creo View as imported geometry. Export STEP, IGES, DXF, Neutral, or a model image |
| Extended CREOSON | `creo_creoson_api_*` covers materials and unit systems, feature and Family Table maintenance, relations, drawing sheets and projected views, notes and symbols, assembly, additional exchanges, Creo session management, and Windchill workspaces |
| Windchill WRS | `creo_windchill_*` searches parts, reads part details, linked documents and multi-level BOMs, opens associated local Creo models, exports STEP, and checks dependencies |

Start with `creo_mcp_status`, `creo_mcp_capabilities`, and `creo_creoson_active_model`. For a dimension change, read `creo_creoson_dimensions` and pass the observed value as `expected_value` to `creo_creoson_set_dimension`. Regenerate and inspect the result before calling `creo_creoson_save_model`. Export tools verify a non-empty output file at the requested path. Use Creo's current working directory for model images and CREOSON's export extensions, such as `.stp`, `.igs`, and `.jpg`. For a write with `write_outcome: unknown`, inspect Creo before deciding whether to retry.

### Consolidated CREOSON tools

Use the core names for model open, save, regeneration, feature and dimension queries, edits, assembly, and export. Standard arguments retain the core tool's checks. Pass `creoson_options` by itself for batch options or other fields specific to the CREOSON endpoint. That mode returns the CREOSON response, which may omit the standard mode's additional readback or file verification.

For example, call `creo_creoson_dimensions` with `{"creoson_options":{"file":"plate.prt","names":["d0","d1"]}}` to filter by a list. The advanced feature-state input takes either `creoson_options.suppress` or `creoson_options.resume`. `creo_mcp_capabilities` reports all 26 names and their replacements under `creoson_merged_aliases`. The aliases still accept their original arguments and are omitted from tool discovery.

## Native modeling

Toolkit providers require a matching Creo SDK and licenses. Give each provider a separate stdio launch JSON that points to its installed program and working directory.

```json
{
  "command": "C:/CAD/CreoToolkit/bin/provider.exe",
  "args": [],
  "cwd": "C:/CAD/CreoToolkit"
}
```

Add this argument array to the Codex configuration.

```toml
args = ['--creo-version', '13', '--provider', 'modeling=C:\CAD\creo-toolkit.json']
```

Repeat `--provider` to add a backend. Its tools use the `creo_<provider>_` prefix. `--native-config` accepts one provider with its original tool names. `creo_mcp_capabilities` lists the tools found and provider status. Use the backend's session check to confirm live Creo connectivity before modeling. Verify changes by inspecting features and checking the save/reopen result.

## Windchill configuration

Set `CREO_WINDCHILL_ODATA_URL` in the server process environment to the site's HTTPS OData root, for example `https://windchill.example/Windchill/servlet/odata`. Authenticate with `CREO_WINDCHILL_TOKEN` or with both `CREO_WINDCHILL_USER` and `CREO_WINDCHILL_PASSWORD`. The CREOSON Windchill workspace authorization tool also uses the user and password environment variables.

Search by business number or name, then pass the returned WTPart object ID to retrieve details, BOMs, or documents. The combined tools also take a local directory containing the native Creo files. They match the associated `RelatedCADDoc.FileName` and accept `cad_document_oid` to choose between multiple matches. Dependency analysis returns the Windchill structure and model-level results, including individual local read failures. [PTC Product Management domain](https://support.ptc.com/help/windchill_rest_services/r2.7/en/windchill_rest_services/prodmgmtdomain.html)

## Compatibility

| Creo release | CREOSON inspection | Native Toolkit |
| --- | --- | --- |
| 3–8 | Legacy target. Match the CREOSON build and Java runtime to the release. | Evaluate an adapter on a matching SDK when a required legacy release is available. |
| 9–12 | Main target for cross-version inspection. | Use the provider's tested operations and exact build matrix. |
| 13.x | CREOSON 3.0.2 declares Creo 13 Java 25 support. Validate the exact datecode. | Validate SDK build, session attach, native feature creation, and save/reopen separately. |
| Later releases | The same MCP entry point can be evaluated with an updated backend. | A current SDK and live operation results are needed. |

The stdio suite uses simulated backends to check representative reads, writes and readback, version negotiation, file verification, and native tool forwarding. Live validation records the Creo build, the session connection, the operations exercised, and save/reopen results for native writes.

[PTC Toolkit documentation](https://www.ptc.com/en/support/help/creo_toolkit)
