# PKUHPC-Gaussian16-SuperAgent

<img src="src/pkuhpc_g16/resources/icons/app-256.png" alt="应用图标" width="96" align="right">


北大超算 · Gaussian 16 智能工作台。面向学生的中文桌面软件：把一个化学问题变成可复核的 Gaussian 16 计算，并在本机查看、比较和导出结果。

> 本软件不包含 Gaussian 程序本体。Gaussian 16 是商业软件，需由课题组或学校提供合法许可；本仓库只提供安装编排、输入生成、作业提交与日志解析。

## 已实现的范围

| 里程碑 | 状态 | 说明 |
| --- | --- | --- |
| M1 桌面与认证 | ✅ 真实 + 离线 | 六选项卡深色主窗口、密码 + 六位手机令牌原生窗口；登录成功可选记住密码，后续只需令牌；已在未名二号用真实账号完成登录 |
| M2 单作业闭环 | ✅ 真实 + 离线 | 未名二号真实单点：SFTP 上传、Slurm 提交 `17417544`、正常终止、能量解析与科学检查通过；离线安装/验证仍通过 |
| M3 研究任务与恢复 | ✅ 离线 | 双构象 opt+freq、日志证据行号、ΔG 比较、虚频/未收敛/同构象/回执丢失/断线续传；左侧批次与一次提交；真实 opt+freq/批次待测 |
| M4 Agent 与扩展 | 🟡 DeepSeek 已真实联调，其他 API 待联调 | 多会话管理、模型/思考强度、上下文窗口与压缩、面板状态读取与跳转、结构化工具结果、四个模型适配器、Tavily/Brave + **DeepSeek 官方搜索**、Crossref、离线规则助手；DeepSeek 模型/工具调用/官方搜索已真实通过，OpenAI/Anthropic/Gemini 与 Tavily/Brave 待联调 |
| M5 Windows 发布 | 🟡 旧包可运行，本轮未重建 | 上一轮 PyInstaller 一文件夹包 + ZIP 已验证；2026-11-21 源码改动按用户要求暂未打包；Inno Setup 脚本就绪但本机未安装 `iscc` |

构建规格见 `../Calculation/超算-Gaussian工作台-Coding-Agent构建规格.md`（工作区外）。逐项对照见 [docs/规格对照.md](docs/规格对照.md)，验收记录见 [docs/验收记录.md](docs/验收记录.md)。

## 真实联调状态

2026-11-20 已在北大未名二号完成首轮真实联调（账号 <学号>）：

- 密码 + 手机 OTP 登录成功，主机指纹已核对；
- 远端测试工作区固定为 `~/super-agent-test`，测试作业和 Gaussian 运行目录都在其中；
- 调度器自检作业 `17415145` 完成；
- 水分子单点作业 `17417544` 正常终止，SCF 能量 `-76.4087309161 Eh`，重新解析后科学检查通过。

联调中发现并修复的真实差异：未名二号默认分区 `C064M0256G`、禁用 `sbatch --mem`、`g16.profile` 与 `set -u` 冲突、Gaussian 输入末尾空行、真实 Link1/Mulliken 日志解析、SQLite 跨线程访问。细节见 [docs/验收记录.md](docs/验收记录.md)。

## 快速开始（Windows）

```powershell
cd "C:\Users\davidhuang\Documents\Zhu Group\Robot\PKUHPC-Gaussian16-SuperAgent"
python -m pip install -e ".[dev,chem]"
python -m pkuhpc_g16
```

首次启动会自动创建并打开离线示例项目“正丁烷构象比较（示例）”：两套已解析的 Gaussian 日志、能量、自由能、证据行号和一份 Markdown 报告，无需网络。

已构建的免 Python 目录包：

```powershell
.\dist\PKUHPC-Gaussian16-SuperAgent\PKUHPC-Gaussian16-SuperAgent.exe
```

> **首次运行**：程序在可执行文件清单里声明了 `requireAdministrator`，双击会立即弹出 UAC，请选择“是”。因为没有代码签名证书，Windows SmartScreen 可能提示“未知发布者”：按包内 `首次运行必读.txt` 先解除网络来源标记（右键 ZIP → 属性 → 勾选“解除锁定”，或已解压目录里 `Get-ChildItem -Recurse | Unblock-File`）通常就不再提示；点“更多信息 → 仍要运行”也可以。彻底消除需要代码签名证书（见下）。

该包已于 **2026-11-24** 重新构建，包含本仓库当前全部功能（深色主题与 Markdown、批次重构、终端与登录记忆、原始输入/输出、内置技能库、Copilot 式对话、任务命名、循环等待、绘图与过渡态几何工具等），并带应用图标、版本资源与 UAC 清单。重新构建：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
# 有代码签名证书时顺带签名（SmartScreen 只认签名与信誉）：
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1 -CertThumbprint <证书SHA1指纹>
```

图标由 `scripts/make_icon.py` 生成（`src/pkuhpc_g16/resources/icons/app.ico`，16/24/32/48/64/128/256 px），版本信息写在 `scripts/version_info.txt`。

同目录还有可分发的 `dist\PKUHPC-Gaussian16-SuperAgent-windows-x64.zip`（约 300 MB，含 19 个技能、随包文档与 `首次运行必读.txt`）。

**打包后自检**：不打开窗口，直接验证依赖、中文字体、技能库、输入生成与日志解析、绘图与结构渲染、几何工具与约束审计是否在冻结包里正常：

```powershell
.\dist\PKUHPC-Gaussian16-SuperAgent\PKUHPC-Gaussian16-SuperAgent.exe --selfcheck dist\selfcheck-report.txt
```

报告写入指定文件（省略参数时写到 EXE 同级目录的 `selfcheck.txt`），退出码 0 表示全部通过；`dist\selfcheck-report.txt` 是上一次构建的自检结果。注意打包版要求管理员权限，自检同样会先弹 UAC。

命令行验收（不启动 GUI，不需要超算账号）：

```powershell
python -m pkuhpc_g16.cli --demo water
python -m pkuhpc_g16.cli --demo butane
python -m pkuhpc_g16.cli --demo install
```

预期：

- `water`：作业号、`terminated: normal`、SCF 能量约 `-76.000000391 Eh`（模拟值）。
- `butane`：两个运行 `science: passed`，`delta_g_kcal` 约 `1.44`，日志证据行号。
- `install`：在虚拟集群的 `student` 账号下解压模拟安装包并通过水分子验证。

## 界面

1. **项目与 Agent 对话**：左侧会话列表支持搜索、新建、重命名、复制、清空、导出和删除；中间可选择模型、思考强度与运行权限（手动/全自动），查看上下文用量并压缩/清空上下文。输入框上方有“附件…”按钮，可添加文本/日志/GJF/图片/PDF，待发送的附件以清单形式列出（双击或“移除选中”删除）；发送后附件显示在置顶提问条里。支持视觉的模型（OpenAI / Anthropic / Gemini，或手动勾选“支持图片输入”的自定义端点）会直接读取图片；文本与 PDF 正文由 Agent 用 `list_attachments`/`read_attachment` 分页读取。对话区是 Copilot 式轮次视图：最新提问固定在顶部，下方只滚动当前轮的工具调用与回答，可在轮次下拉里回看历史、“回到最新”，或勾选“全部历史”平铺整段会话。Agent 回复按 Markdown 渲染；工具输出默认折叠成一行“已调用工具 · read_run_file（12,345 字符）”，点开才显示完整原文与结构化结果；调用进行时在输入框上方显示“正在调用工具：…”状态；一轮结束后若你正在向上翻看，右下角出现“运行完成，查看结果 ↓”气泡，点一下回到最新输出。Agent 会读取当前面板状态，可用 `get_panel_state` 和 `focus_panel` 联动设计、监控、结果页。
2. **设计计算**：导入 XYZ/SDF/GJF（或从 SMILES 生成），填写方法、基组、溶剂、核数、内存、分区、时限，点表单上方的**生成方案**得到 `input.gjf` 与 `run.sbatch` 预览。“问题与结构”“计算方法与资源”两块默认折叠，面积留给输入与脚本预览；展开时表单在自身滚动区内滚动，窗口不会被撑高。预览区提供**预检**、**加入到批次**和**查看三维结构**（按原始输入文本解析结构后在独立窗口中显示），并支持“编辑原始输入…”直接写扫描、限制性优化、gen/genecp、赝势、混合基组、Link1。左侧批次栏列出待提交实验，点击可在右侧查看，底部**提交批次**一次批准并提交。除提交批次外，这些操作 Agent 都能自行完成。
3. **任务监控**：任务名称、任务类型（从 `input.gjf` 实时识别）、作业号、排队原因、Gaussian 阶段、科学检查、时间戳；双击或右键可重命名任务，Agent 也能用 `rename_run` 改名；支持刷新、同步并解析、取消、比较、在对话中解释。
4. **文件与终端**：双栏 SFTP（本地/远端）、上传下载、传输状态、SSH PTY 终端；两侧都有固定的“↑ 上一级”按钮，空目录时不会消失。
5. **结果与报告**：最终结构、能量/自由能、振动表、热化学、比较表、Markdown/CSV 导出、打开原始日志。新增“查看输出分子结构”，在独立窗口中显示日志中的最终几何，并可导出 PNG 图片。
6. **连接与设置**：登录节点密码/OTP 登录、Gaussian 探测/安装/验证、大模型 API、搜索 API、模板与扩展。登录成功后可选保存密码到 Windows 凭据管理器，下次只需输入动态令牌；数据节点不再单独登录。

全部窗口使用统一的深色主题（黑底白字）；结构查看器与 3Dmol 页面也使用深色背景。

结构查看器使用随包的 3Dmol.js（`src/pkuhpc_g16/resources/viewer/`），支持旋转、缩放和距离/键角/二面角测量。

## Agent 工作台能力

- **集群切换**：默认集群是未名二号（`pku-wm2`，默认分区 `C064M0256G`）。顶栏“活动集群”下拉框随时切换，切换会断开当前集群、切到该集群的任务表并重新登录。
- **任务监控分表**：每个集群一张表，只显示该集群的运行；没登录的集群显示空表，不会把别的集群作业混进来。表里新增“机时费”列。
- **计算偏好**：单任务最大 CPU 核心数、节点类型（普通/胖节点）、QOS 三个偏好，Agent 面板与“连接与设置 → 超算连接”共用同一份设置并互相同步。设好后 Agent 新建方案自动遵守（核数上限、按节点类型选分区、写入 `--qos`），显式 `ignore_preference` 才能超出；设计页也有 QOS 字段并按偏好预填。
- **机时费与余额**：按未名二号/一号/生科一号公开价目估算机时费（`MAX(核数, ⌈内存/每核内存⌉) × 时长 × 单价`，保留 0.01 元），任务结束时自动记账并从限额扣除；可设置/取消/重置限额与低余额提醒阈值，余额不足时下次启动会弹窗提示充值。Agent 可用 `billing_status`、`compute_preferences` 读写这些设置。详见 [docs/使用说明.md](docs/使用说明.md) §3.5。
- **会话管理**：新建、切换、重命名、复制、清空消息、删除、导出 Markdown；标题搜索；草稿自动保存。
- **模型与思考强度**：每个会话独立保存模型和思考强度（自动/关闭/低/中/高/最高）。DeepSeek 使用官方 `thinking` 与 `reasoning_effort`，并保存/回传 `reasoning_content` 以支持思考模式下的工具调用。
- **上下文管理**：实时显示估算 tokens、模型窗口和预算；可设置每会话上下文上限、手动压缩较早消息、清空消息。上下文用到窗口的 50% 时自动压缩较早轮次（阈值可在“连接与设置 → Agent”调成 20%–95%），只保留摘要与最近完整轮次，工具调用和结果成组保留。
- **运行权限**：每个会话独立保存权限模式。**手动运行**（默认）下提交/批次/取消都要你在交接卡上确认，Agent 不会自行轮询作业，等你提示再继续；**全自动运行**下 Agent 可自行批准并提交方案与批次、自动确认取消（预检不通过仍会拒绝提交），提交后调用新工具 `wait_for_runs`（循环等待计算）在自己的回合里轮询作业状态，直到全部结束再同步、解析、比较并给出总结。等待由工具完成而不是应用定时器：进度实时显示在工具活动行，点“停止”随时中止等待（作业仍在超算上继续运行）。
- **面板联动**：主窗口把当前选项卡、设计表单、选中结构/方案/运行、文件路径和上下文用量放入只读快照。Agent 通过 `get_panel_state` 读取，用 `focus_panel` 切页/载入方案/选中运行；工具结果带 `[structured_result]`，`plan_id`、`snapshot_hash`、`run_id` 不会再丢失。
- **DeepSeek**：默认 1,000,000 tokens 上下文窗口；官方搜索 API（`POST /v1/tools/search`）支持 DeepSeek 官方、Tavily、Brave 三种搜索配置，DeepSeek 搜索可复用模型密钥。
- **工具输出折叠**：工具结果默认只显示一行“已调用工具 · 名称 + 字符数”，点开才展开原文与 `[structured_result]`；纯工具轮的空助手消息不再占位。调用过程中输入框上方显示“正在调用工具：…”，完成后显示“已调用工具：…”。
- **完成提示**：一轮回答结束时若你正在向上翻看，对话区右下角出现“运行完成，查看结果 ↓”气泡（未完成时是“有新输出，查看最新 ↓”），点一下回到最新；处于底部时不会打扰。
- **工具调用上限**：默认单轮最多 100 轮工具调用，可在“连接与设置 → Agent”调整（1–1000）；到达上限会追加一条提示而不是静默停止。
- **用户附件**：支持文本（txt/md/csv/log/gjf/inp/json…）、图片（png/jpg/webp/gif/bmp/tiff）与 PDF。附件随消息持久化到项目 `attachments/`，单文件上限 32 MB；PDF 正文用 pypdf 提取并在库中记录页数与字符数，Agent 用 `list_attachments`/`read_attachment` 分页阅读。图片在支持视觉的模型上以 base64 直接随请求发送（每条请求最多 4 张、单张 ≤ 8 MB），文本模型会收到“看不到图片”的明确提示，避免编造图像内容。
- **批次工具**：`list_batch`、`add_to_batch`、`remove_from_batch`、`clear_batch` 与设计页共享同一批次，批次变化通过服务工作流事件即时刷新左侧列表；`submit_batch` 生成一次批量交接，由用户本人确认。设计页上除“提交批次”外的操作（建结构/建方案/改表单/改原始输入/预检/增删批次/切页）Agent 都能自行完成。
- **原始输入/输出**：`get_plan_input` 读取完整 `input.gjf`，`set_plan_input` 用完整原文创建方案新修订，可直接表达扫描、ModRedundant、赝势、混合基组和 Link1；原文必须显式写 `%nprocshared` 与 `%mem`（与 Slurm 申请一致），缺失会被预检阻断。`read_run_file` 可分页读取原始 `gaussian.log`、Slurm stdout/stderr、输入与脚本，不再受结构化解析器覆盖范围限制。
- **交接卡**：方案/批次/取消的确认卡在批准或放弃后立即消失并记录到 `handoff_resolutions`；取消卡会真正调用取消流程；同一轮里被交接暂停的其余工具会补一条“未执行”占位结果，历史保持 API 兼容。
- **任务命名与类型**：提交时按方案名生成简短任务名称，类型从 `input.gjf` 的 route/ModRedundant 识别（单点、优化、优化 + 频率、频率、过渡态优化、IRC、TD-DFT、NMR、势能面扫描、限制性优化、Link1 多步）。用户和 Agent 都可用 `rename_run` 改名；界面不再出现“构象”字样。
- **过渡态几何工具**：`measure_geometry` 量指定键长/键角/二面角（原子编号 1 起算，与 ModRedundant 一致）并列出最近非键接触；`edit_geometry` 按内坐标直接改结构（bond/angle/dihedral 设目标值，translate/rotate 动片段），默认自动带着末端整个片段一起动（按键长识别，如整段甲基），原结构不变、每次生成新 structure_id；`interpolate_path` 在反应物与产物之间插值出 f=0.4/0.5/0.6 的早/中/晚初猜（产物先做刚体对齐，180° 旋转导致塌缩会明确警告）；`render_structure` 导出球棍 PNG（可高亮关键键、标原子号）并显示在对话里；`audit_constraints` 读日志里 ModRedundant 回显，逐行比对动作/原子/F 并用最终几何核对目标值，出现 ❌ 就说明约束没真正生效。
- **约束预检（消灭静默失效）**：`preview_plan` 对 `B 4 13 1.35 F` 这类“数值 + F”直接阻断（Gaussian 会丢弃该赋值，约束静默失效），对接近 180° 的冻结键角直接阻断（内坐标病态会 l103 崩溃，建议改用 `L`），冻结自由度超过 4 个给出警告。两条硬规则也写进了 `gaussian-ts-search` / `gaussian-scan` 技能与系统提示词。
- **预测—核对闭环**：TS/限制性优化提交前要求写预测卡（预期关键内坐标区间、预期虚频方向、预期 IRC 两端），结果回来用 `measure_geometry` / `audit_constraints` 逐项核对；技能里附“0 虚频 / 2 虚频 / 100 步震荡 / l103 / 约束回显被削”对应的失败信号表，每次只改一个变量重来。柔性扫描找 TS 初猜时先用 PM7 等半经验粗扫定位，再上 DFT + 大基组。
- **绘图（图片输出）**：`plot_chart` 用声明式参数直接出图（折线/散点/柱状/条形，支持多序列、颜色、图内标注、轴范围、图尺寸与 DPI），用于能量对比、构象自由能、UV-vis 模拟曲线、ΔHOMO/ΔLUMO 相关、频率谱等；图片保存到项目 `plots/`，并以卡片形式直接显示在对话里（点击用系统看图工具打开原图）。需要多面板排版或自己计算派生量时用 `run_python`：脚本在项目根目录的独立进程中运行（matplotlib 固定 Agg、限时 60 s 可调至 300 s、无网络、禁止导入 socket/subprocess/shutil 等与调用 `os.system`/删除文件），运行后自动收集新建的图片。图片路径随消息入库，重开项目仍能看到。可在“连接与设置 → Agent”关闭脚本执行（关闭后仍可用 `plot_chart`）。
- **内置技能库**：`skills/` 下 19 个技能随程序内置（17 个 Sobereva Gaussian 技能 + 2 个工作台自建的“用户附件阅读与引用”“计算结果配图”）。系统提示词只放一行式目录；模型用 `list_skills` 查看、`read_skill` 按需加载正文（可按二级标题分节），并按触发词自动提示候选技能。技能是流程与验收判据，不覆盖人工批准与日志证据规则。技能库明确两条硬规则：每个 `input.gjf` 必须写 `%nprocshared`/`%mem`；过渡态任务先做限制性优化（`opt=modredundant`）得到局域最优结构再上 `opt=TS`。
- 未配置模型密钥时仍使用本地规则助手；手动权限下所有提交仍需在方案卡或批次交接卡上人工批准。

## 真实超算使用流程

1. **连接与设置 → 超算连接**：选择集群（未名一号/生科一号/二号/教学二号），填写上机账号；首次连接会显示主机指纹，请与超算中心公布值核对。
2. 首次登录输入密码，随后同一窗口切换到“手机动态令牌”，输入 6 位数字（可粘贴，保留前导零）。登录成功后可选择保存密码；以后只需输入动态令牌。可随时在设置页清除已保存密码。
3. **Gaussian 环境**：先“探测”。能发现 module、课题组安装和用户目录安装；没有时选择本机 `g16.tbz` 一键安装（校验 SHA256 → 上传 → 解压 → `bsd/install` → 写环境文件），再“验证 Gaussian”提交水分子单点。
4. **设计计算**：选择结构、方法与资源，先预检；阻断问题必须解决。预检通过的方案自动加入左侧批次，底部“提交批次”一次批准并提交。
5. **任务监控 → 同步并解析**；在**结果与报告**中查看证据行号并导出报告。

登录、文件浏览、终端、上传下载和结果同步都只使用登录节点，不再建立数据节点连接。

> 登录节点没有互联网访问；安装包请先在本机下载，再通过“文件与终端”上传，或使用校内可访问地址。详见 [docs/Gaussian安装与验证.md](docs/Gaussian安装与验证.md)。

## 项目目录

```
PKUHPC-Gaussian16-SuperAgent/
├─ src/pkuhpc_g16/
│  ├─ domain/        数据模型、错误类型
│  ├─ storage/       SQLite 项目库、迁移、备份
│  ├─ remote/        AsyncSSH、OTP 认证、SFTP、PTY、虚拟集群
│  ├─ clusters/      Slurm 适配器与脚本模板
│  ├─ gaussian/      输入构建、预检、日志解析、比较、安装、模拟器
│  ├─ workflows/     预检→提交→监控→同步→解析→比较
│  ├─ agent/         工具注册、对话循环、内置技能库加载、附件入库与读取、绘图与脚本执行、几何工具、本地规则助手
│  ├─ providers/     OpenAI/Anthropic/Gemini/DeepSeek、DeepSeek 官方搜索/Tavily/Brave、Crossref
│  ├─ ui/            PySide6 六选项卡、认证窗口、3D 查看器
│  ├─ resources/     3Dmol.js、查看器页面、示例结构
│  ├─ sample.py      离线示例项目
│  ├─ report.py      Markdown/CSV 报告
│  ├─ cli.py         无界面验收
│  └─ app.py         GUI 入口
├─ skills/           18 个内置技能（SKILL.md + manifest.json，含附件阅读技能）
├─ tests/            214 个离线测试（认证、解析、虚拟集群、真实 SSH、安装、深色 UI、Markdown、Chat 轮次视图、工具折叠卡、交接卡、用户附件与图片输入、绘图与脚本沙箱、TS 几何与约束审计、原始输入/输出、任务命名与类型、技能库、设计页批次、终端、上下文、报告）
├─ docs/             架构、安装、联调、验收、使用说明
├─ scripts/          PyInstaller、Windows 构建、Inno Setup
└─ examples/         water / butane anti / butane gauche
```

每个项目目录包含：

```
<项目>/
├─ project.sqlite3     项目库（结构、方案、任务、运行、文件、观测、事件、对话、批准）
├─ structures/         原始结构
├─ runs/<run>/         input.gjf、run.sbatch、gaussian.log、slurm-*.out
├─ attachments/        聊天附件（文本/图片/PDF 原文件）
├─ reports/            导出的 Markdown/CSV
├─ exports/            下载与导出
└─ tmp/                暂存
```

## 数据、安全与凭据

- 手机动态令牌始终只在认证内存与控件中存在；用户明确选择“记住密码”后，SSH 密码保存在 Windows 凭据管理器，不会写入项目库、日志、对话、导出或崩溃报告。设置页可随时清除。
- 大模型与搜索 API 密钥保存在 Windows 凭据管理器（`keyring`）；项目库只保存配置 ID。无凭据后端时回退到 DPAPI 加密文件。
- 日志与错误信息经过脱敏（`domain/errors.py`）。
- 远端写操作限定在 `~/pkuhpc/<项目 UUID>/<运行 UUID>`；Agent 的远端读取工具也只允许该前缀。
- 同一快照的重复提交复用同一提交意图，不会重复交作业。

## 测试

```powershell
python -m pytest -q
$env:QT_QPA_PLATFORM="offscreen"; python -m pytest tests/test_ui_auth.py tests/test_ui_auth_flow.py tests/test_ui_theme.py tests/test_ui_design_batch.py tests/test_ui_files_terminal.py -q
```

虚拟集群说明见 [docs/虚拟集群与离线测试.md](docs/虚拟集群与离线测试.md)。虚拟集群中的能量由确定性模拟器产生，**只用于软件验收，不能用于科研结论**。

## 已知限制（需回校联调）

- 未名二号已真实验证登录、分区、用户目录 Gaussian 单点与科学检查；**默认集群已改为未名二号**。未名一号已实测登录与 Gaussian 探测，但其调度器**不接受 `#SBATCH --mem`**（内存随申请核心数分配），`dist/` 中的包会在首次提交时自动关掉 `--mem` 并重试——真实 opt+freq 在未名一号上仍需重跑一次确认。未名一号/生科一号/教学二号仍需按 [docs/联调清单.md](docs/联调清单.md) 确认。
- 机时费是**本地按公开价目估算**（`billing.py`，价目见 <https://hpc.pku.edu.cn/guide_6.html>），与平台正式账单可能有差异；调度器没有返回运行时长的任务不计费；未名教学二号与本地虚拟集群没有公开价目，只累计不计价。
- 真实 opt+freq、频率/热化学、断线恢复和批次提交仍需继续验收；批次与终端已有虚拟集群/离屏 UI 测试。
- DeepSeek `deepseek-flash` 的 1M 上下文配置、思考强度、工具调用和官方搜索已用真实密钥验证；OpenAI/Anthropic/Gemini 与 Tavily/Brave 尚无真实密钥联调，断流、限流、权限错误路径已按接口实现但未逐一验收。
- 上传大体积 `g16.tbz` 的吞吐取决于校园网；当前按 4 MiB 分块并支持断点续传。
- 过渡态、IRC、扫描、TD-DFT 已能生成输入与解析结果，但科学验收流程以单点、opt+freq、构象比较为主。
- `dist/` 中的 Windows 包已于 2026-11-24 重建：应用图标、版本资源（产品名/公司/版本）、`requireAdministrator` 清单均已生效（`asInvoker` 不再出现），包内附 `首次运行必读.txt`。数据库迁移脚本（`pkuhpc_g16/storage/migrations/*.sql`）必须随包分发（`scripts/pkuhpc_g16.spec` 的 `datas` 已登记）：旧包缺少这些文件时，首次启动或新建项目会报 `[Errno 2] ... 001_init.sql`，换成当前包即可。**没有代码签名证书**，SmartScreen 仍可能提示“未知发布者”，需购买证书后用 `-CertThumbprint` 重新打包才能彻底消除；尚未在无 Python 的干净 Windows 机器上验证；Inno Setup 安装包未构建（本机未安装 `iscc.exe`）。
- 打包版里 `plot_chart` / `render_structure` 直接可用（matplotlib 已随包），但 `run_python` 需要外部 Python：设置环境变量 `PKUHPC_PYTHON` 指向一个装了 matplotlib 的解释器，或让 PATH 上有 `python`；都没有时工具会明确报错并建议改用 `plot_chart`。

## 参考资料

- 北大超算使用指南、连接、Slurm 与 Gaussian 页面（见 `docs/联调清单.md`）。
- sobereva，《Gaussian 的安装方法及运行时的相关问题》，<http://sobereva.com/439>
- Gaussian 热化学白皮书，<https://gaussian.com/wp-content/uploads/dl/thermo.pdf>
- cclib 数据与单位，<https://cclib.github.io/data.html>
- 3Dmol.js，<https://www.3dmol.org/doc/>
- AsyncSSH 客户端认证 API，<https://asyncssh.readthedocs.io/en/stable/api.html>
- 构建时参考了工作区中的两个 DeepSeek Harness 插件（`gaussian16-input` 与 `gaussian16-log`，未随本仓库分发）；关键日志样本已裁剪放入 `tests/fixtures/gaussian16-log/`。

## 免责声明

本项目与北京大学、Gaussian, Inc.、DeepSeek 无隶属关系。使用学校超算和 Gaussian 时须遵守学校与许可协议；请勿提交、分发或公开受许可限制的安装介质。
