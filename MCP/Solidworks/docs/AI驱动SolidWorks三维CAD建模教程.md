---
title: AI Agent 驱动 SolidWorks 三维 CAD 建模教程
date: 2026-09-06
tags:
  - SolidWorks
  - MCP
  - AI-CAD
  - Codex
---

# AI Agent 驱动 SolidWorks 三维 CAD 建模教程

> 从自然语言需求、MCP 安装和实机连接，到原生特征建模、参数修改与证据化验收。
>
> 本文以 [CAD-Agent-Hub / MCP / Solidworks](https://github.com/Cai-aa/CAD-Agent-Hub/tree/main/MCP/Solidworks) 的公开 `main` 分支 v0.4.0 为复现基线；实机复核环境为 Windows + SOLIDWORKS 2025（Revision 33.3.0），复核日期为 2026-09-06。

## 0. 这篇教程最终要交付什么

这套方法的目标不是让 AI 生成一张“看起来像 CAD”的图片，也不是只生成一段未经执行的宏，而是让 AI 通过 MCP 驱动真实 SolidWorks，交付：

1. 可继续编辑的原生 `.SLDPRT` 文件；
2. 有清晰命名的草图、拉伸、切除、阵列、圆角等原生特征；
3. 重建状态、包围盒、体积/质量属性、特征树等机器可读证据；
4. 必要的界面截图，以及成功项、失败项和未验证项清单；
5. 如需 STEP、IGES 或 STL，再单独执行并核验导出，而不是把“调用过导出命令”当成成功。

本文包含两个案例：

- 主案例：4 mm 板厚的 NEMA17 电机 L 型安装支架；
- 副案例：模数 2、24 齿的渐开线直齿轮。

其中，支架案例走通了“需求参数化 → Feature Graph 编译 → SolidWorks 原生特征执行 → 重建 → 数值读回 → 保存”的完整闭环。齿轮案例用于演示专用高层工具与几何公式的结合。

## 1. 先理解工作方式：AI 不是在“代替鼠标”

```mermaid
flowchart LR
    A[自然语言任务书] --> B[Codex / AI Agent]
    B --> C[SolidWorks MCP 工具]
    C --> D[串行化 COM 执行器]
    D --> E[SolidWorks 原生草图与特征]
    E --> F[SLDPRT 文件]
    E --> G[重建/包围盒/体积/特征树]
    G --> H{验收门}
    H -->|通过| I[明确保存与可选导出]
    H -->|未通过| J[定位最小失败步骤并修复]
    J --> C
```

这里有两个容易混淆的“成功”：

- **工具调用成功**：MCP 返回了结果，说明命令被接收；
- **工程验收成功**：模型在 SolidWorks 中重建无错误，尺寸、特征、包围盒和保存路径都符合任务书。

只有第二种成功，才能作为交付结论。

## 2. 环境准备

### 2.1 必要条件

- Windows 10/11；
- 已安装并可正常启动 SolidWorks；
- Python 3.10 或更高版本；
- Git；
- Codex CLI、Codex Desktop，或其他支持 STDIO MCP 的客户端；
- SolidWorks 零件模板 `.prtdot` 的绝对路径；
- Codex/MCP 进程与 SolidWorks 运行在同一 Windows 用户会话中，且权限级别一致。

建议先关闭 SolidWorks 中所有模态弹窗，例如许可提示、缺少加载项提示、另存为确认框。COM 自动化被弹窗阻塞时，反复重试通常只会让队列更乱。

### 2.2 路径约定

下面的命令只使用占位符。请按自己的机器替换，不要照抄作者电脑的私人路径。

```text
<CAD_AGENT_HUB>       CAD-Agent-Hub 仓库根目录
<SOLIDWORKS_MCP>      <CAD_AGENT_HUB>\MCP\Solidworks
<PART_TEMPLATE>       SolidWorks 零件模板的绝对路径
<OUTPUT_DIR>          模型与证据输出目录
```

常见的模板位置类似：

```text
C:\ProgramData\SolidWorks\SOLIDWORKS 2025\templates\gb_part.prtdot
```

但请以本机实际文件为准。

## 3. 让 AI 帮你完成安装与配置

如果希望把环境准备也交给 AI，可以直接复制下面的提示词：

```text
请在 Windows 上为我安装并验证 CAD-Agent-Hub 的 SolidWorks MCP：

仓库：
https://github.com/Cai-aa/CAD-Agent-Hub/tree/main/MCP/Solidworks

要求：
1. 先检查 Git、Python 版本、SolidWorks 安装、零件模板路径和当前目录。
2. 如果当前仓库有未提交修改，不要 reset、clean、checkout 覆盖或强行 pull；改用新的目录克隆，或只在我批准的目录工作。
3. 在 MCP/Solidworks 下创建独立虚拟环境并执行 editable install。
4. 运行 compileall 和仓库测试；必须分别报告通过数、失败数和失败名称。
5. 使用绝对 Python 路径把服务器注册为 solidworks-agent。
6. 配置 SOLIDWORKS_PART_TEMPLATE、SOLIDWORKS_VISIBLE=true，并给长操作保留合理超时。
7. 先执行不启动 SolidWorks 的 health check，再连接现有实例；只有不存在实例时才允许 start_if_missing=true。
8. 做一个最小实机闭环：创建简单原生零件、重建、读取包围盒、保存到 <OUTPUT_DIR>。
9. 最终用表格列出：安装、测试、MCP 注册、COM 连接、模型重建、数值读回、原生文件、可选中性格式导出，各项分别是 PASS、FAIL 或 NOT VERIFIED。
10. 不要把单元测试通过当成 SolidWorks 实机验证，也不要把截图当成几何尺寸证明。
```

### 3.1 手工安装命令

如果你更喜欢手动执行，可在 PowerShell 中运行：

```powershell
git clone https://github.com/Cai-aa/CAD-Agent-Hub.git
Set-Location '<CAD_AGENT_HUB>\MCP\Solidworks'

py -3.11 -m venv .venv
$swPython = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $swPython -m pip install --upgrade pip
& $swPython -m pip install -e .

& $swPython -m compileall -q src tests
& $swPython -m unittest discover -s tests -v

codex mcp add solidworks-agent -- $swPython -m solidworks_mcp.server
codex mcp list
```

公开 v0.4.0 的 Python 入口是：

```text
python -m solidworks_mcp.server
```

### 3.2 直接写 Codex 配置

Codex 的用户级 MCP 配置位于 `~/.codex/config.toml`。Windows 中的 `~` 指当前用户目录。示例：

```toml
[mcp_servers.solidworks-agent]
command = "D:\\Tools\\CAD-Agent-Hub\\MCP\\Solidworks\\.venv\\Scripts\\python.exe"
args = ["-m", "solidworks_mcp.server"]
cwd = "D:\\Tools\\CAD-Agent-Hub\\MCP\\Solidworks"
startup_timeout_sec = 30
tool_timeout_sec = 360

[mcp_servers.solidworks-agent.env]
SOLIDWORKS_PART_TEMPLATE = "C:\\ProgramData\\SolidWorks\\SOLIDWORKS 2025\\templates\\gb_part.prtdot"
SOLIDWORKS_VISIBLE = "true"
```

保存配置后重启或刷新客户端，再运行 `codex mcp list`；在支持的 Codex 界面中也可用 `/mcp` 查看连接状态。CLI、IDE 和桌面端共享同一份 Codex MCP 配置，具体以 [OpenAI 官方 MCP 配置文档](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) 为准。

## 4. 第一次连接 SolidWorks：先跑最小闭环

不要一上来就做几十个特征的复杂零件。先复制下面这段提示词：

```text
请通过 solidworks-agent 做一次最小、可核验的实机连接测试：

1. 调用 solidworks_health_check，报告模板是否存在、执行器是否存活。
2. 调用 solidworks_connect，优先连接已有 SolidWorks；不存在时再 start_if_missing=true。
3. 调用 solidworks_list_documents，报告当前打开文档和 dirty 状态。
4. 在 <OUTPUT_DIR> 创建一个 40 mm × 30 mm × 10 mm 的原生 block 零件。
5. 执行完整重建，读取包围盒；期望约为 40 × 30 × 10 mm。
6. 明确保存为 <OUTPUT_DIR>\mcp_smoke_block.SLDPRT。
7. 再次读取文档路径、重建状态和包围盒。
8. 如果任一步失败，停止后续写入，保留原始错误并说明失败层级：配置、连接、模板、建模、重建、读回或保存。
```

合格的报告至少应包含：

| 检查项 | 不能只看到 | 应看到的证据 |
|---|---|---|
| MCP 健康 | 工具出现在列表中 | 模板存在、执行器存活 |
| SolidWorks 连接 | 软件窗口打开 | 产品版本、进程/文档读回 |
| 几何创建 | 一张截图 | 原生特征和约 40×30×10 mm 包围盒 |
| 保存 | “保存成功”一句话 | 精确 `.SLDPRT` 路径及文件存在 |
| 导出 | 调用了 export | 目标文件存在，且可重新打开或被解析 |

## 5. 公开 v0.4.0 能做什么

常用工具可以分成五组：

| 能力 | 典型工具 | 用途 |
|---|---|---|
| 连接与队列 | `solidworks_health_check`、`solidworks_connect`、`solidworks_operation_status` | 检查模板、连接实例、识别忙状态 |
| 文档生命周期 | `solidworks_list_documents`、`solidworks_activate_document`、`solidworks_open_document`、`solidworks_save_active`、`solidworks_export_active` | 打开、激活、保存和导出 |
| 建模 | `solidworks_create_parametric_part`、`solidworks_compile_feature_graph`、`solidworks_execute_feature_graph`、`solidworks_create_involute_spur_gear` | 创建常见参数化零件或执行原生特征图 |
| 增量修改 | `solidworks_set_dimension`、`solidworks_set_feature_parameter`、`solidworks_edit_sketch`、`solidworks_add_edge_feature` | 修改现有模型而非整体重建 |
| 检查与取证 | `solidworks_inspect_active`、`solidworks_inspect_relations`、`solidworks_rebuild_diagnostics`、`solidworks_get_bounding_box`、`solidworks_get_mass_properties`、`solidworks_capture_view` | 建立可审计的验收证据 |

高层参数化零件目前包括 block、cylinder、tube、flange 和 stepped shaft。复杂零件更适合先编译 Feature Graph，再执行受约束的原生草图/特征序列。

> 本文故意不把本地开发分支里的装配、配合或 Motion Study 功能写成公开稳定能力。读者应以自己检出的公开 README、版本号和实际工具列表为准。

## 6. 一条高质量建模提示词应包含什么

最有效的提示词不是“帮我画个支架”，而是一份小型工程任务书：

1. **对象与用途**：零件是什么，服务什么接口；
2. **单位与坐标系**：全部使用 mm/deg，并定义 X/Y/Z；
3. **关键参数**：总体尺寸、孔径、孔距、厚度、圆角等；
4. **特征意图**：哪些应是拉伸、切除、阵列、加强筋；
5. **命名要求**：为后续 AI 修改保留稳定的特征名；
6. **保存规则**：绝对输出路径、是否允许覆盖、何时保存；
7. **验收条件**：重建、包围盒、体积、特征树、截图；
8. **失败策略**：停止、读回、缩小失败范围，不盲目重试；
9. **工程边界**：哪些尺寸来自图纸，哪些只是明确假设。

下面用一个可直接复现的案例说明。

## 7. 主案例：NEMA17 电机 L 型安装支架

### 7.1 任务参数

| 项目 | 参数 |
|---|---:|
| 总宽度 X | 60 mm |
| 总高度 Y | 55 mm |
| 底板深度 Z | 50 mm |
| 壁厚/底板厚度 | 4 mm |
| 电机中心孔 | Ø23 mm |
| NEMA17 安装孔 | 4 × Ø3.4 mm |
| 安装孔中心距 | 31 × 31 mm |
| 底板固定孔 | 4 × Ø5.5 mm |
| 加强筋 | 左右各一块，4 mm 厚，20 × 20 mm 直角三角形 |

本教程采用如下坐标约定：

- X：支架宽度，关于 `X=0` 对称；
- Y：从底板上表面向上；
- Z：从电机安装面向底板前端，模型位于 `Z≤0`；
- 电机轴线位于安装面中央，即 `X=0，Y=27.5 mm`。

NEMA17 的 31 mm 孔距和孔径应在正式生产前与具体电机厂商图纸复核；这里把它们作为教程输入，而不是通用认证结论。

### 7.2 可直接复制的完整建模提示词

```text
请使用 solidworks-agent 在真实 SolidWorks 中创建一个可编辑的原生 NEMA17 L 型电机安装支架，并完成证据化验收。

一、输出与安全
- 输出文件：<OUTPUT_DIR>\NEMA17_L_Bracket_4mm.SLDPRT
- 若目标已存在，不得覆盖；先报告并让我确认，或生成带时间戳的新文件名。
- 全部几何输入使用 mm，角度使用 deg。
- 不允许执行任意 Python/VBA/raw COM；使用受约束的 SolidWorks MCP 工具。

二、坐标与主体
- X 为宽度方向，模型关于 X=0 对称，总宽 60。
- Y 向上，总高度 55。
- Z 从后部电机安装面向底板前缘取负，总深度 50。
- 用 4 mm 厚的 L 形截面拉伸 60 mm，形成一个连续实体；竖板厚 4，底板厚 4。
- 主体特征命名为 L_Bracket_Base，轮廓草图命名为 L_Profile_Sketch。

三、竖板电机孔
- 电机轴线位于 X=0、Y=27.5。
- 中心避让孔 Ø23。
- 4 个安装孔 Ø3.4，孔心相对电机轴线为 X=±15.5、Y=±15.5，即 31×31 孔距。
- 使用一个命名草图 Motor_Mount_Holes_Sketch 和一个贯穿全部的切除特征 Motor_Mount_Holes。
- 切除方向必须由实际草图平面与实体方向决定；不要假定盲目反向。若切除失败，先检查平面、法向与轮廓闭合状态。

四、底板固定孔
- 创建 4 个 Ø5.5 贯穿孔，左右对称。
- 沿 X 的孔心为 ±22；沿 Z 距后壁外表面 12 mm 和 40 mm。
- 在保证孔完全落在底板且不与加强筋冲突的前提下建模。
- 草图命名 Base_Fixing_Holes_Sketch，切除命名 Base_Fixing_Holes。

五、加强筋
- 左右各创建一块 4 mm 厚的直角三角形加强筋，腿长 20×20。
- 加强筋连接竖板与底板，关于 X=0 对称，不能形成游离实体。
- 左右分别使用明确命名的草图和特征；如需偏置定位，再创建并命名对应基准面。名称中包含 Left/Right 和 Reinforcement_Rib。

六、执行策略
1. 先把完整 Feature Graph 交给 solidworks_compile_feature_graph，只编译、不创建几何。
2. 如果编译有错误，修正规格后重新编译，不得绕过 schema。
3. 编译通过后调用 solidworks_execute_feature_graph。
4. 每次失败只修改最小失败步骤；保留原错误、变更内容和重试结果。
5. 完成后执行 full rebuild，再读取 active document、特征树、relations、bounding box 和 mass properties。
6. 明确保存 `.SLDPRT`，再读回当前文档路径。
7. 另存 STEP 是可选验收项；只有文件存在且能重新打开/解析时才标记 PASS，否则标记 FAIL 或 NOT VERIFIED，不影响原生 SLDPRT 的独立结论。

七、验收条件
- 重建无错误，needs_rebuild=false。
- 包围盒约为 60×55×50 mm。
- 特征树中能看到主体、电机孔、底板孔和左右加强筋，不允许只有 Imported/Body 特征。
- 对未指定材料，只报告几何体积；不得把默认密度对应的质量当成工程质量。
- 保存一张 fit-view 截图作为辅助证据，但截图不能代替尺寸读回。
- 最终输出 PASS/FAIL/NOT VERIFIED 表格，以及全部实际输出路径。
```

### 7.3 推荐的执行节奏

复杂模型不要一口气执行到最后。推荐顺序为：

```text
健康检查
→ 连接/文档枚举
→ Feature Graph 编译
→ L 形主体
→ 电机孔
→ 底板孔
→ 左加强筋
→ 右加强筋
→ 完整重建
→ 包围盒/体积/特征树
→ 保存原生文件
→ 可选导出
```

每经过一个高风险节点，例如“在非默认平面上切除”或“加强筋与主体合并”，都应先读回状态再继续。这样即使后一步失败，也不需要把整件零件推倒重来。

### 7.4 本教程实机得到的结果

下图是 MCP 通过 SolidWorks 2025 实机打开并再次捕获的模型视图。图中可见被选中的基准面，这是界面状态，不作为验收数值。

![SolidWorks 实机中的 NEMA17 L 型支架](solidworks_tutorial_assets/nema17_l_bracket_live.png)

实机读回结果：

| 验收项 | 实际结果 | 状态 |
|---|---|---|
| 原生文件 | `NEMA17_L_Bracket_4mm.SLDPRT`，文件存在且可重新打开 | PASS |
| 完整重建 | 完成；重建前后 `needs_rebuild=false` | PASS |
| 包围盒 | min `[-30, 0, -50]`，max `[30, 55, 0]` mm，即 `60×55×50 mm` | PASS |
| 几何体积 | `23,652.6975 mm³` | PASS |
| 特征树 | 读到主体、电机孔、底板孔、左右加强筋；含系统特征共 30 项 | PASS |
| 截图 | SolidWorks 模型视图已保存 | PASS（辅助证据） |
| 材料/工程质量 | 未指定正式材料；SolidWorks 返回的是默认密度 | NOT VERIFIED |
| STEP 导出 | 本次宿主的 SaveAs COM 调用发生类型不匹配，未生成合格 STEP | FAIL |

这个体积还可以做一次独立的几何交叉检查：

```text
L 形主体体积
= 60×55×4 + 60×50×4 - 60×4×4
= 24,240 mm³

减去孔体积
= π×(23/2)²×4
 + 4×π×(3.4/2)²×4
 + 4×π×(5.5/2)²×4

加上两块三角加强筋
= 2×(20×20÷2×4)

理论结果 ≈ 23,652.70 mm³
```

它与 SolidWorks 的体积读回一致。这个交叉检查比“肉眼看起来像支架”更有说服力。

已读回的主要用户特征包括：

```text
BracketWidthPlane
L_Profile_Sketch
L_Bracket_Base
Motor_Mount_Holes_Sketch
Motor_Mount_Holes
Base_Fixing_Holes_Sketch
Base_Fixing_Holes
Left_Rib_Plane
Left_Rib_Sketch
Left_Reinforcement_Rib
Right_Rib_Sketch
Right_Reinforcement_Rib
```

请注意：STEP 失败不会反向抹掉 `.SLDPRT` 已通过的事实，但也绝不能写成“STEP 已交付”。两种格式必须分别验收。

## 8. 副案例：渐开线直齿轮

### 8.1 参数与理论尺寸

| 参数 | 数值 |
|---|---:|
| 模数 `m` | 2 mm |
| 齿数 `z` | 24 |
| 压力角 `α` | 20° |
| 齿宽 | 10 mm |
| 中心孔 | Ø10 mm |

由此得到：

```text
分度圆直径 d  = m×z               = 48 mm
齿顶圆直径 da = m×(z+2)           = 52 mm
基圆直径 db   = d×cos(20°)        ≈ 45.105 mm
标准全齿高齿根圆 df = m×(z-2.5)   = 43 mm
```

### 8.2 可直接复制的提示词

```text
请使用 solidworks_create_involute_spur_gear 在真实 SolidWorks 中创建一个原生、可编辑的直齿轮：

- module_mm = 2
- tooth_count = 24
- pressure_angle_deg = 20
- thickness_mm = 10
- bore_diameter_mm = 10
- output_path = <OUTPUT_DIR>\spur_gear_m2_z24.SLDPRT

要求：
1. 不得调用旧版 solidworks_create_spur_gear 概念直边齿工具。
2. 完成后 full rebuild，并读取文档路径、特征树、包围盒和体积。
3. 包围盒 X/Y 应接近齿顶圆 52 mm，Z 应为 10 mm。
4. 检查 GearBlank、GearAxis、InvoluteToothSketch、ToothBoss、ToothCircularPattern、BoreSketch、BoreCut 是否实际存在。
5. RootFillet 和 TipChamfer 只有在特征树中确实存在且重建正常时才能标记成功；如果晚绑定 COM 宿主不支持，就明确写“安全跳过”。
6. 报告齿形的实际表达方式。若使用 sampled polyline，只能称为渐开线采样近似，不得称为制造级解析齿形。
7. 保存原生 SLDPRT，并用 PASS/FAIL/NOT VERIFIED 表格交付。
```

### 8.3 实机结果

![SolidWorks 实机中的模数 2、24 齿直齿轮](solidworks_tutorial_assets/spur_gear_m2_z24_live.png)

| 验收项 | 实际结果 | 状态 |
|---|---|---|
| 原生文件 | `spur_gear_m2_z24.SLDPRT` 可打开 | PASS |
| 完整重建 | 完成；`needs_rebuild=false` | PASS |
| 包围盒 | `52×52×10 mm` | PASS |
| 几何体积 | `16,966.6248 mm³` | PASS |
| 主体特征 | `GearBlank → InvoluteToothSketch → ToothBoss → ToothCircularPattern → BoreCut` | PASS |
| 齿形表达 | 每侧 16 点的 sampled polyline 近似渐开线 | PASS，但属于近似表达 |
| RootFillet / TipChamfer | 本次文件特征树中不存在 | NOT VERIFIED / 安全跳过 |
| 制造级齿轮认证 | 未执行 ISO/AGMA 校核、刀具修形、侧隙及接触验证 | NOT VERIFIED |

这个案例说明：AI 可以生成结构清楚、可编辑的原生齿轮特征，但“渐开线模型能重建”并不等于“已经满足制造和传动设计标准”。用于正式传动前，仍需齿轮工程师核对材料、热处理、变位、齿根过渡、精度等级、侧隙和强度。

## 9. 用自然语言修改已有 SolidWorks 模型

创建模型只是第一步。MCP 更实用的价值，是在保留特征历史的前提下做增量修改。

例如：

```text
请打开 <OUTPUT_DIR>\example.SLDPRT 并做一次可回滚的参数修改：

1. 先读取并报告精确文档标题、路径、激活配置、dirty 状态和特征树。
2. 找到 Boss-Extrude1 的完整尺寸名，不要凭屏幕位置选择。
3. 如果完整尺寸名为 D1@Boss-Extrude1，则调用 solidworks_set_dimension，
   把数值从当前值修改为 25 mm；configuration=this，rebuild=true。
4. 读回该尺寸的新值，并执行完整重建。
5. 对比修改前后的包围盒和体积。
6. 在我确认前不要覆盖源文件；另存为 <OUTPUT_DIR>\example_25mm.SLDPRT。
7. 若尺寸名不存在，停止并报告候选名称，不得用屏幕坐标猜选。
```

稳定性优先级建议如下：

```text
特征参数
> 完整限定尺寸名（例如 D1@Boss-Extrude1）
> 持久化 reference token
> 几何条件搜索
> 屏幕坐标
```

屏幕坐标会受窗口大小、缩放、视角和模型状态影响，应该只作为最后手段。

## 10. 常见问题与处理办法

### 10.1 `No registered SolidWorks instance`

先确认 SolidWorks 已由同一 Windows 用户启动，且 Codex 与 SolidWorks 权限级别一致。优先使用 `start_if_missing=false` 连接已有实例；确认确实不存在后，再允许 `start_if_missing=true`。

### 10.2 SolidWorks 已启动，但 COM 长时间无响应

查看是否有模态弹窗、许可对话框或加载项提示。先人工处理弹窗，再用 `solidworks_operation_status` 查看忙时长与队列，不要同时发多条重试。

### 10.3 找不到 `.prtdot` 模板

在 SolidWorks 中确认默认模板，或搜索本机 `.prtdot` 文件，然后把绝对路径写入 `SOLIDWORKS_PART_TEMPLATE`。模板不存在时，应在健康检查阶段直接失败，而不是建模到一半才报错。

### 10.4 草图建立成功，但拉伸/切除失败

重点检查：

- 草图轮廓是否闭合；
- 草图所在平面是否正确；
- 拉伸或切除方向是否进入实体；
- 单位是否被重复换算；
- 特征是否生成了多个游离实体；
- 父特征是否真的已经重建完成。

最稳妥的修复方式是保留已通过的步骤，只改失败节点的平面、方向或轮廓。

### 10.5 STEP/IGES 导出失败

把原生保存和中性格式导出分成两个验收项：

```text
SLDPRT：文件存在 + SolidWorks 可重新打开 + 重建/特征读回
STEP：文件存在 + 大小合理 + 可重新导入或由独立解析器读取
```

如果 SaveAs 返回 COM 类型不匹配、错误码不明确或没有生成文件，STEP 就是 FAIL。可以修复桥接器兼容性，或在 SolidWorks GUI 中人工导出后再独立验证，但不要把 `.SLDPRT` 重命名为 `.step`。

### 10.6 质量看起来明显不对

先检查是否已经为当前配置指定真实材料。未指定材料时，SolidWorks 可能以默认密度计算质量；这种质量只能用于排查几何，不能作为工程交付。体积通常更适合作为无材料模型的几何验收值。

### 10.7 圆角或倒角被跳过

晚绑定 COM 环境下，某些选择或特征接口可能不稳定。必须检查特征树，不能因为请求参数里写了 `root_fillet_mm` 就声称圆角存在。主几何正确但修饰特征缺失时，可以把主体标记 PASS，把圆角/倒角单独标记 NOT VERIFIED。

## 11. 工程边界：AI 能做什么，不能独立承诺什么

### AI + SolidWorks MCP 可以有效完成

- 将明确的尺寸任务书转换成原生草图和特征；
- 批量生成常见参数化零件；
- 在精确特征名/尺寸名基础上修改模型；
- 读取重建状态、包围盒、体积、材料、配置和特征关系；
- 保存原生文档并生成过程证据；
- 对重复建模、教学演示和早期方案迭代提速。

### 它不能独立承诺

- 结构强度、疲劳寿命、振动、热变形已经满足要求；
- 公差链、GD&T、配合、加工余量已经正确；
- 齿轮已满足 ISO/AGMA 精度、接触和强度标准；
- NEMA17 接口适配所有厂商电机；
- 一个 API 成功返回就等于最终文件正确；
- 截图或轮廓外观可以替代数值与特征验收。

### 必须由谁复核

- 机械设计工程师：载荷、材料、壁厚、圆角、连接和可制造性；
- 工艺/供应商：刀具可达性、折弯/机加工艺、表面处理和公差；
- 齿轮工程师：齿形、修形、侧隙、精度、强度和润滑；
- 最终责任人：图纸、BOM、版本、签审与生产放行。

## 12. 推荐的交付清单

每次让 AI 建模结束时，要求它交付下面这张表：

| 项目 | 最低证据 |
|---|---|
| 输入任务书 | 尺寸、单位、坐标系、假设和未决项 |
| MCP/宿主 | MCP 版本、SolidWorks 版本、连接状态 |
| 原生模型 | `.SLDPRT`/`.SLDASM` 的绝对路径与存在性 |
| 特征结构 | 关键特征名及父子关系 |
| 重建 | 重建动作、错误/警告、`needs_rebuild` |
| 数值 | 包围盒、体积；有真实材料时才使用质量 |
| 视觉 | Fit View 截图，仅作辅助 |
| 中性格式 | 分别验证 STEP/IGES/STL，不与原生文件混写 |
| 失败项 | 原始错误、影响范围、是否阻塞交付 |
| 人工复核 | 制造、强度、公差、标准接口的责任人 |

最后可以直接给 AI 这一句：

```text
不要只告诉我“模型已完成”。请把每个交付项标为 PASS、FAIL 或 NOT VERIFIED，并为每个 PASS 给出可复查证据；任何没有读回或重新打开验证的结果都不得标为 PASS。
```

## 13. 参考资料

- [CAD-Agent-Hub：SolidWorks MCP](https://github.com/Cai-aa/CAD-Agent-Hub/tree/main/MCP/Solidworks)
- [OpenAI：在 Codex 中配置 MCP](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)

---

如果把这套流程压缩成一句话，就是：**先把自然语言写成可验收的参数任务书，再让 AI 创建原生特征，最后用 SolidWorks 自己读回的事实完成验收。**
