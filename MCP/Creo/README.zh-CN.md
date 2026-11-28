# Creo Parametric MCP

[English](README.md)

0.4.1 内置 **177 个工具**，包括 2 个 MCP 诊断工具、42 个 CREOSON 核心工具、126 个 CREOSON 扩展和 7 个 Windchill 工具。可通过同一个 MCP 入口接入多个 Creo Toolkit 后端。[本机验证记录](docs/validation.md)

## 安装与连接

在本目录用 PowerShell 和 Python 3.10 或更新版本运行。

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -e .
& .\.venv\Scripts\creo-agent-mcp.exe --help
```

启动 CREOSON 时，使用与目标 Creo 版本匹配的 Java Free 组件和 Java。默认连接 `http://127.0.0.1:9056/creoson`，可传 `--creoson-url` 更改本地回环端口。仅使用原生建模后端时，可独立部署 Toolkit MCP。

把以下条目加入 Codex MCP 配置，按实际安装位置替换绝对路径。

```toml
[mcp_servers.creo]
command = 'C:\path\to\CAD-Agent-Hub\MCP\Creo\.venv\Scripts\creo-agent-mcp.exe'
args = ['--creo-version', '13']
```

把 `--creo-version` 改成实际连接的 Creo 主版本。再生、插入装配组件、抑制和恢复特征使用该设置。连接 Creo 7 及以上时，MCP 会在当前 CREOSON 会话首次执行这些操作之前发送版本号。如果重启了 CREOSON，重新连接 MCP 客户端可获取新的 CREOSON 会话。

## 工具覆盖

| 任务 | 可用操作 |
| --- | --- |
| 会话与模型文件 | 连接状态、工具清单、已加载模型、活动模型、工作目录、模型版本、打开错误、打开、激活、保存、备份 |
| 几何与模型数据 | 特征、尺寸、参数、关系式、单位、质量属性、包围盒、面、边、材料、图层和视图 |
| 参数改型 | 修改尺寸和参数并回读，按 ID 抑制或恢复特征，再生模型 |
| 装配和变型 | 组件层级与变换、按坐标系约束插入组件、简化表示、族表实例和数据行 |
| 工程图 | 由模板创建工程图、放置一般视图，读取图纸页、引用模型和视图，导出 PDF |
| 文件交换 | 导入 STEP、IGES、Neutral 或 Creo View 成为导入几何，导出 STEP、IGES、DXF、Neutral 及模型图像 |
| CREOSON 扩展 | `creo_creoson_api_*` 覆盖材料和单位制管理、特征与族表维护、关系式、图纸页和投影视图、标注与符号、装配、扩展文件交换、Creo 会话管理和 Windchill 工作区 |
| Windchill WRS | `creo_windchill_*` 支持搜索零件、读取零件和关联文档、读取多层 BOM、打开本地关联 Creo 模型、导出 STEP 和依赖检查 |

先调用 `creo_mcp_status`、`creo_mcp_capabilities` 和 `creo_creoson_active_model`。改尺寸时，先用 `creo_creoson_dimensions` 读出旧值，再把它作为 `expected_value` 传给 `creo_creoson_set_dimension`。随后再生并检查结果，确认后调用 `creo_creoson_save_model`。导出工具会检查目标路径有非空文件。模型图像导出到 Creo 当前工作目录，扩展名用 CREOSON 的约定，例如 `.stp`、`.igs` 和 `.jpg`。写入返回 `write_outcome: unknown` 时，先回读 Creo 状态再决定是否重试。

### 合并后的 CREOSON 工具

打开、保存、再生、特征和尺寸查询、参数改型、装配及导出等操作使用核心工具名。原有顶层参数继续走核心工具的校验流程。需要批量或其他 CREOSON 专用选项时，单独传 `creoson_options`，其内部字段和回包沿用 CREOSON 接口。高级模式的回包可能省略核心工具额外提供的写后读回或文件验证。

例如，按名称列表过滤尺寸时，调用 `creo_creoson_dimensions`，传入 `{"creoson_options":{"file":"plate.prt","names":["d0","d1"]}}`。特征状态高级模式使用 `creoson_options.suppress` 或 `creoson_options.resume`。`creo_mcp_capabilities` 的 `creoson_merged_aliases` 列出 26 个旧名及其替代入口。旧名仍接受原参数，公开工具清单只显示合并后的入口。

## 原生三维建模

Toolkit 后端需要对应版本的 Creo SDK 和许可。每个后端使用独立的 stdio 启动 JSON，指向本机已安装的程序和工作目录。

```json
{
  "command": "C:/CAD/CreoToolkit/bin/provider.exe",
  "args": [],
  "cwd": "C:/CAD/CreoToolkit"
}
```

将 Codex 配置中的 `args` 改为下列值。

```toml
args = ['--creo-version', '13', '--provider', 'modeling=C:\CAD\creo-toolkit.json']
```

`--provider` 可重复传入，工具以 `creo_<后端名>_` 开头。只接入一个后端且希望使用它的原始工具名时，可用 `--native-config`。`creo_mcp_capabilities` 显示实际发现的工具和后端状态。执行原生建模前，使用后端的会话检查工具确认 Creo 实机连接。完成后核对特征树和保存重载结果。

## Windchill 配置

启动 MCP 的进程可通过 `CREO_WINDCHILL_ODATA_URL` 指定站点的 HTTPS OData 根地址，例如 `https://windchill.example/Windchill/servlet/odata`。认证使用 `CREO_WINDCHILL_TOKEN`，或同时设置 `CREO_WINDCHILL_USER` 和 `CREO_WINDCHILL_PASSWORD`。CREOSON 的 Windchill 工作区授权也可以使用这两个用户凭据变量。

`creo_windchill_search_parts` 以名称或业务零件号搜索，零件详情、BOM 和文档查询使用返回的 WTPart 对象 ID。跨系统工具还需要指定包含已取到本地的原生 Creo 文件的目录，并通过 `RelatedCADDoc.FileName` 核对关联文件。如果有多个匹配，可用 `cad_document_oid` 选择。依赖检查返回 Windchill 结构和各本地 Creo 模型的参数、装配或族表信息，也会列出未能读取的模型。[PTC 产品管理域](https://support.ptc.com/help/windchill_rest_services/r2.7/en/windchill_rest_services/prodmgmtdomain.html)

## 跨版本目标和验收

| Creo 版本 | CREOSON 模型读取 | 原生 Toolkit |
| --- | --- | --- |
| 3–8 | 旧版覆盖目标，需选择兼容的 CREOSON 与 Java。 | 取得匹配 SDK 后按具体操作验证。 |
| 9–12 | 跨版本读取的主要目标。 | 以原生后端的具体版本、构建结果和已实测操作为准。 |
| 13.x | CREOSON 3.0.2 声明 Creo 13 的 Java 25 支持，具体小版本仍需实机读回。 | 分别确认 SDK 构建、会话接入、原生特征以及保存重载。 |
| 后续版本 | 后端可独立升级并复用 MCP 入口。 | 取得匹配 SDK 和实机结果后纳入兼容记录。 |

优先覆盖 **Creo 7、9、10、11、12 和 13.4.0.0**，再根据可获得的 Creo 安装和 SDK 扩展。每个版本记录 Creo 完整版本号、后端版本、连到的会话、验证过的工具。原生建模用同一块带孔板比对，检查创建、保存重开、尺寸修改和再生。

stdio 集成测试使用模拟后端，覆盖代表性读取、写入回读、版本配置、导出文件检查和原生工具转发。Creo 实机兼容性待按上述方式确认。

[PTC Toolkit 各版本文档](https://www.ptc.com/en/support/help/creo_toolkit)
