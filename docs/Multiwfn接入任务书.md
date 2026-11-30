# 任务书：本地 Multiwfn 波函数分析接入

| 项目 | 内容 |
| --- | --- |
| 面向读者 | coding agent（实施者）／评审人 |
| 状态 | 已评审，可开工（v1.1） |
| 日期 | 2026-11-30（同日修订） |
| 适用范围 | PKUHPC-Gaussian16-SuperAgent（下称"工作台"） |
| 前置事实核实 | 已按 Multiwfn 2026.11.29 bin 包与源码逐条核对，见第 1 节 |

---

## 0. 一句话目标

让工作台把「集群上算完的 Gaussian 作业」变成「本机 Multiwfn 能分析的波函数」再变成「对话里能看的轨道图、QTAIM 拓扑、原子电荷」，**手动操作与 Agent 调用两条路径共用同一套服务层方法**，且 Multiwfn 缺失时给出统一的、可执行的提示。

---

## 1. 已核实的事实（不要重新调研，直接采信）

### 1.1 Multiwfn 运行环境

| 事实 | 证据 |
| --- | --- |
| 可执行文件 `Multiwfn.exe`（约 38.9 MB），同目录必须有 `libiomp5md.dll`（MKL 走静态链接，只需这一个运行库） | `Multiwfn_2026.11.29_bin_Win64/` |
| 版本号形如 `Version 2026.11.29 (release date is the same as version name)`，启动横幅固定 | 源码 `Multiwfn.f90` 启动段 |
| 命令行：`Multiwfn.exe <输入文件> [-set <settings.ini>] [-silent]`；输入文件必须是**第一个**参数 | `Multiwfn.f90` 参数解析、`util.f90` 的 `testarg` / `getarg_str` |
| `-silent` 关闭计算后自动弹出的 Dislin 图窗/GUI，批处理必加 | 源码 `isilent` 分支 |
| `-set` 后取**下一个 argv** 作为 settings 路径，所以路径含空格安全（前提：用 list 传参，不过 shell） | `util.f90::getarg_str` |
| 未指定 `-set` 时，settings.ini 只从**当前工作目录**或 `Multiwfnpath` 环境变量找 | 源码 `loadsetting` |
| 部分键对批处理至关重要：`isilent`、`nthreads`、`iaddprefix`、`iwfntmptype`、`ompstacksize` | 包内 `settings.ini` |
| **退出码不可信**：Fortran 程序出错也常返回 0，错误路径还会打印 `Press ENTER button` 并阻塞读 stdin | 源码中大量 `read(*,*)` 兜底 |
| 菜单脚本靠 stdin 喂数字，主菜单 `q` 才优雅退出 | `Multiwfn.f90` 主循环 |

### 1.2 许可证（必须遵守）

`Multiwfn_2026.11.29_bin_Win64/LICENSE.txt`：

- 学术与商业使用均免费，允许自由分发原始版本；
- 若要随商业软件分发或售卖修改版，需原作者同意；
- **任何使用都必须引用两篇原文**（J. Comput. Chem. 33, 580 (2012)；J. Chem. Phys. 161, 082503 (2024)），且要求写在正文而非补充材料。

→ 产品决策：**不随包分发**（用户已定），设置页需展示许可证摘要与引用要求。

### 1.3 可用于测试的真实波函数

bin 包的 `examples/` 里有现成 fchk：`benzene.fch`、`H2O.fch`、`oxirane.fchk`、`CH3Cl.fchk`、`Re2Cl82-.fchk` 等。
→ 黄金测试**不需要**真的跑 Gaussian，但也不要把这些文件复制进仓库（属于第三方发行包），测试时从用户配置的 Multiwfn 目录读取，读不到就 skip。

### 1.4 两处现存代码的事实（务必修正，否则功能必然失败）

1. **`%chk` 文件名不一致**：`service.py:300` 构建输入时用的是 `chk_name=f"{slug}-{short_id}"`，而 `service.py:917` 的 `sync(include_chk=True)` 却去下载写死的 `"input.chk"`。这个分支目前等于失效。
   → 必须**从 run 本地的 `input.gjf` 里解析 `%chk=`** 得到真实文件名，不能硬编码。
2. **`formchk` 默认产物是 `.fch` 不是 `.fchk`**（Gaussian 的约定）。
   → 远端命令必须显式给输出名：`formchk input.chk input.fchk`。

### 1.5 已核实的菜单入口（只用于写菜谱，不要展示给模型）

| 能力 | 入口 | 产物 |
| --- | --- | --- |
| 多轨道 cube | 主菜单 `200` → `3`（"Generate cube file for multiple orbital wavefunctions"） | `orb000013.cub` 之类，或合并版 `orbital.cub` |
| QTAIM 拓扑 | 主菜单 `2` → `2`（核位置）→ `3`（原子对中点）→ `4`（三原子中心）→ `-4`→`4` 存 `CPs.txt`；`-5`→`9` 存 `bpcp.txt` | `CPs.txt`、`bpcp.txt` |
| 原子电荷 | 主菜单 `7`（Population analysis） | 屏幕输出；子菜单选项**待录制确认** |

---

## 2. 范围

### 2.1 本次要做

1. 三流程：**formchk 并下载 fchk**、**本地 Multiwfn 分析**、**设置与能力门禁**；每条都有手动与 Agent 两条路径。
2. 首发三条分析菜谱：**分子轨道 cube**、**QTAIM 拓扑**、**原子电荷**。
3. 本机执行器（子进程 + 命令脚本 + 产物校验 + 超时兜底）。
4. 输入双通道：**来自运行**（自动 formchk + 下载）与**本地任意 fchk**（直接引用、不复制、记录 SHA256）。
5. 结果页新增「波函数分析」**子页**（与概要/振动/热化学/比较/报告预览并列），不使用模态对话框。
6. 结果呈现：轨道等值面用 3Dmol 交互渲染并出 PNG；QTAIM/电荷出结构化表。
7. 未启用 Multiwfn 时的统一提示与降级行为。
8. 全离线测试 + 打包适配 + 文档。

### 2.2 本次不做（明确禁止提前实现）

- 不做远端/Slurm 上的 Multiwfn 调用（只在本机跑）。
- 不做 ESP/IGMH/AdNDP/DOS 等其它菜谱（架构要留扩展位，但不要实现）。
- 不做 NBO 分析（NBO 是 Gaussian + NBO 程序的事，本次不碰）。
- 不把 Multiwfn.exe / DLL / examples 打进安装包。
- 不允许模型传入任意菜单号（v1 只认已注册菜谱）。

---

## 3. 三条用户流程（验收视角）

### F1　formchk 并下载 fchk（任务监控）

- **手动**：任务监控页选中一个已结束的运行 → 点工具栏「formchk 并下载 fchk」→ 远端 formchk → SFTP 下载 → 状态行显示"已下载 input.fchk（xx MB）"，该运行的详情里显示 fchk 路径与大小。
- **Agent**：`prepare_fchk(run_id=...)` → 返回 `data.fchk_path`、`data.size`、`data.sha256`。
- **不做二次确认**：不设体积阈值、不弹确认框；下载中显示进度与已传字节，完成后在状态行与结果里标明文件大小。
- **前置条件**：运行已终态；输入里有 `%chk=`；集群上 Gaussian 可用（复用环境激活）。
- **失败要说清**：无 `%chk`（"该作业没有写 chk 文件，需重算并保留 %chk"）／formchk 报错（附远端 stderr）／磁盘不足。

### F2　本地 Multiwfn 分析（结果与报告）

- **手动**：结果与报告页切到「波函数分析」子页 → 沿用左侧选中运行（或点「选择本地 fchk…」）→ 选"分子轨道 / QTAIM / 原子电荷" → 填参数 → 运行 → 图与表就地展示，可导出。
- **Agent**：`multiwfn_orbitals` / `multiwfn_qtaim` / `multiwfn_charges`；需要原文时 `multiwfn_read_output`。
- **前置条件**：该 run 已有 fchk（F1 完成），或用户／模型显式给了本地 fchk 路径。
- **本地 fchk 通道**：`fchk_path` 与 `run_id` 二选一；本地文件**只引用不复制**，登记绝对路径 + SHA256，每次分析前校验存在与哈希。
- **结果要可复现**：每次调用落一条 `multiwfn_calls` 记录（菜谱 id、版本、参数、输入哈希、stdout 路径）。

### F3　设置与能力门禁

- 设置页新增「外部程序」页：启用开关、exe 路径（含浏览）、"测试"按钮、"打开官网"链接、线程数、许可证与引用摘要。
- 未启用/未配置/路径无效/缺 DLL 时，**任何入口**（监控页按钮、结果页子页、Agent 工具）都给出同一句：

  > 未找到 Multiwfn，请从官网下载并设置路径

  并在下一句给出可操作下一步（"打开 连接与设置 → 外部程序" / 官网地址）。

---

## 4. 架构与新增文件

```
ui（监控页按钮 / 结果页「波函数分析」子页 / 设置页）
        │   （手动路径）
        ▼
multiwfn/service.py  ── 门禁、编排、留痕、并发
        │                     ▲
        │                     │（Agent 路径：agent/tools.py 复用同一方法）
        ├─ fchk.py            从 run 取 chk 名 → 远端 formchk → 下载
        ├─ locator.py         exe 探测、DLL 检查、版本探针、缓存
        ├─ recipe.py          菜谱加载/校验/参数渲染
        ├─ runner.py          子进程、命令脚本、超时、产物与关键字校验
        └─ artifacts.py       cube 命名映射、文本解析、结构化结果
```

新增/修改文件清单：

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `src/pkuhpc_g16/multiwfn/__init__.py` | 新增 | 包入口 |
| `src/pkuhpc_g16/multiwfn/locator.py` | 新增 | 探测与可用性 |
| `src/pkuhpc_g16/multiwfn/recipe.py` | 新增 | 菜谱模型与渲染 |
| `src/pkuhpc_g16/multiwfn/runner.py` | 新增 | 执行器 |
| `src/pkuhpc_g16/multiwfn/artifacts.py` | 新增 | 解析与命名 |
| `src/pkuhpc_g16/multiwfn/service.py` | 新增 | 对外唯一入口 |
| `src/pkuhpc_g16/multiwfn/fchk.py` | 新增 | formchk + 下载 |
| `src/pkuhpc_g16/resources/multiwfn/recipes/*.json` | 新增 | 菜谱 |
| `src/pkuhpc_g16/ui/wavefunction_panel.py` | 新增 | 结果页「波函数分析」子页面板 |
| `src/pkuhpc_g16/ui/settings_tab.py` | 修改 | 加「外部程序」页 |
| `src/pkuhpc_g16/ui/monitor_tab.py` | 修改 | 加 F1 按钮 |
| `src/pkuhpc_g16/ui/results_tab.py` | 修改 | 在现有 `self.tabs` 里挂「波函数分析」页 |
| `src/pkuhpc_g16/ui/viewer.py` + `resources/viewer/index.html` | 修改 | 抽出可内嵌的 `ViewerWidget`，增等值面渲染 |
| `src/pkuhpc_g16/workflows/service.py` | 修改 | `prepare_fchk`、修正 chk 名解析、fchk 登记 |
| `src/pkuhpc_g16/settings.py` | 修改 | `MultiwfnConfig` + 序列化 |
| `src/pkuhpc_g16/storage/migrations/008_multiwfn.sql` | 新增 | v8 |
| `src/pkuhpc_g16/agent/tools.py` | 修改 | 6 个工具 |
| `src/pkuhpc_g16/agent/prompts.py` | 修改 | 更新"不要假装执行 Multiwfn"的旧规则 |
| `skills/manifest.json` + `skills/multiwfn-*/SKILL.md` | 新增 | 2–3 个技能 |
| `scripts/multiwfn_record.py` | 新增 | 菜谱录制器（开发工具，不进安装包） |
| `tests/test_multiwfn_*.py`（4–5 个） | 新增 | 见第 9 节 |
| `README.md`、`docs/架构.md`、`docs/使用说明.md`、`docs/规格对照.md` | 修改 | 文档 |

---

## 5. 数据模型（迁移 v8）

```sql
-- 008_multiwfn.sql
CREATE TABLE multiwfn_calls (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  run_id TEXT NOT NULL DEFAULT '',
  recipe_id TEXT NOT NULL,
  recipe_version INTEGER NOT NULL DEFAULT 1,
  multiwfn_version TEXT NOT NULL DEFAULT '',
  workdir TEXT NOT NULL DEFAULT '',
  params_json TEXT NOT NULL DEFAULT '{}',
  input_relpath TEXT NOT NULL DEFAULT '',   -- 项目内相对路径，或本地 fchk 的绝对路径
  input_sha256 TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'running',   -- running|ok|failed|timeout
  stdout_relpath TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  error TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_multiwfn_calls_run ON multiwfn_calls(run_id);
```

- 文件登记复用现有 `files` 表，新增 role：`fchk`、`cube`、`figure`、`multiwfn_log`。
- **外部 fchk 不复制进项目**：`multiwfn_calls.input_relpath` 存绝对路径并记 SHA256；分析前校验文件存在与哈希，文件被移动/修改时要求用户重新指定，不许静默改用别的文件。
- 解析出的数值同时写 `observations`（`quantity` 形如 `multiwfn.mayer_bond_order`、`multiwfn.qtaim.rho_bcp`），保持与 Gaussian 解析同构。
- `PRAGMA user_version` 升到 8，按现有迁移方式追加，不改旧表。

---

## 6. 里程碑与任务清单

> 约定：每个任务都带「验收」，做不完不要勾。全部改动必须 `python -m pytest -q` 全绿。

### M0　设置与能力门禁（P0，其它任务的依赖）

- [ ] **T0.1** `settings.py` 新增 `@dataclass MultiwfnConfig`：`enabled: bool = False`、`exe_path: str = ""`、`nthreads: int = 4`、`quality: str = "medium"`、`timeout_s: int = 900`、`keep_workdir: bool = False`、`probe_cache: dict = {}`；接入 `AppSettings.to_dict/from_dict`，**旧 settings.json 无该键时必须正常加载**。
      *验收*：读写往返测试；旧配置副本加载不报错。
- [ ] **T0.2** `locator.py`：`probe(path) -> MultiwfnInfo(enabled, exe_path, version, dll_ok, error, user_text)`。检查顺序：启用 → 路径非空 → exe 存在 → 同目录 `libiomp5md.dll` 存在 → 用 `examples/H2O.fch` 的副本跑一次 `-silent` + stdin `q`，从横幅取版本。结果缓存到 `probe_cache`（key：exe 路径 + mtime）。
      *验收*：路径不存在 / 只有 exe 没 DLL / 正常 三种情况返回不同 `error` 码；探针超时 10 s。
- [ ] **T0.3** 门禁错误统一：`AppError` 新 `category="multiwfn_unavailable"`，`user_text` 固定为「未找到 Multiwfn，请从官网下载并设置路径」，`next_step` 指设置页。UI 捕获后 `QMessageBox`；工具返回 `ok=False` 且 `data={"requires_setup": true}`。
      *验收*：三个入口文案逐字一致（测试断言字符串常量，不写字面量副本）。
- [ ] **T0.4** 设置页新增「外部程序」页（第 8 个 tab）：启用勾选、路径行编辑 + 浏览、测试按钮（显示版本/DLL/线程）、官网链接、许可证与引用摘要、`nthreads` 与 `quality` 默认值。改动即存。
      *验收*：勾选后重启仍在；测试按钮对无效路径给出红字说明；`test_ui_smoke` 不因新 tab 失败。

### M1　formchk 与 fchk 下载（P0）

- [ ] **T1.1** 修正 chk 名解析：新增 `gaussian/gjf.py` 或 `service.py` 内的 `chk_name_of(input_text) -> str`，正则取 `%chk=`；`sync(include_chk=True)` 与新的 `prepare_fchk` 都用它。
      *验收*：自定义输入无 `%chk` → 明确报错；默认输入 → 得到 `slug-shortid.chk`；单测覆盖两种。
- [ ] **T1.2** `WorkflowService.prepare_fchk(run, *, force=False, on_progress=None) -> FileRecord`：
      1. 校验终态、`job_id`、`%chk`；
      2. 复用 Gaussian 环境激活命令（`GaussianEnvironment.activation_command()`）；
      3. 远端 `cd <remote_dir> && formchk <chk> input.fchk`（**显式输出名**）；失败时把远端 stderr 原文带回；
      4. `stat` 取大小并回传进度（**不设阈值、不二次确认**）；
      5. `files.download_file` 下载到 `run.local_dir/input.fchk`，边下边通过 `on_progress` 回报已传字节，`upsert_file(run.id, "fchk", ...)`；
      6. 幂等：已存在且 sha256 一致 → 直接返回，`force=True` 才重下。
      *验收*：虚拟集群上成功；重复调用不重下；无网/无 formchk 的错误文案可直接执行；下载期间 UI 不冻结。
- [ ] **T1.3** 监控页工具栏加「formchk 并下载 fchk」（`monitor_tab.py` 工具条，紧随「同步并解析」）：选中终态运行才可用；执行中用状态行显示"正在 formchk…／正在下载 xx.x MB"；完成弹窗给路径与大小。
      *验收*：未选中/未终态时按钮禁用；下载中不阻塞界面；完成后运行目录里确实有 fchk。
- [ ] **T1.4** Agent 工具 `prepare_fchk(run_id, force=False)`，复用 T1.2（同协程，不阻塞事件循环）。
      *验收*：工具返回 `fchk_path` 与 `size`；未启用 Multiwfn **不影响**本工具（它只需要 Gaussian）。
- [ ] **T1.5** 本地 fchk 通道：`multiwfn/service.py::resolve_input(*, run_id=None, fchk_path=None) -> FchkInput`。
      - 二者必须给其一；同时给时以 `fchk_path` 为准并回一句提示；
      - 校验：存在、是普通文件、非空、扩展名白名单（`.fchk` `.fch` `.molden` `.wfn` `.wfx`）；
      - 流式分块计算 SHA256（不许一次性读进内存），返回 `FchkInput(path, sha256, size, source, run_id)`；
      - **不复制**文件到项目目录。
      *验收*：路径不存在／是目录／扩展名不符 三种情况错误文案不同；300 MB 文件哈希计算内存平稳；同一文件第二次分析因哈希一致直接复用。

### M2　本地执行器（P0，本次最重的活）

- [ ] **T2.1** 工作目录策略：`%LOCALAPPDATA%\PKUHPC-Gaussian16-SuperAgent\multiwfn\<call_id>\`（纯 ASCII、短路径）。fchk 用 `os.link` 硬链接为 `input.fchk`，失败退回复制并在成功后删除副本。产物复制回 `<project>/multiwfn/<call_id>/`。
      *验收*：含中文名的项目路径下仍可跑；硬链接失败自动降级；结束后临时目录无残留 fchk。
- [ ] **T2.2** 每次生成独立 `settings.ini`：以安装目录 settings.ini 为模板（不改原件），覆写 `isilent= 1`、`nthreads= <配置>`、`iaddprefix= 1`、`iwfntmptype= 2`、`ompstacksize= <配置，默认沿用>`；`gaupath`/`formchkpath`/`cubegenpath` 清空（避免误调本机 Gaussian）。
      *验收*：模板缺键时补写；生成的 settings.ini 逐键可断言；用户安装目录 mtime 不变。
- [ ] **T2.3** `runner.run(recipe, params, workdir)`：
      - 参数用 **list**：`[exe, "input.fchk", "-set", "settings.ini", "-silent"]`；
      - `stdout` 直接重定向到 `stdout.log`（**不要走管道**，避免大输出阻塞），`stderr=STDOUT`；
      - `creationflags = CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS`；
      - 命令文件末尾固定追加若干空行 + `q`（兜住 `Press ENTER` 挂起）；
      - 超时 `recipe.timeout_s`（默认 900）→ `terminate()` → 5 s 后 `kill()`。
      *验收*：模拟"卡在 ENTER"的假程序能被超时杀掉；不弹窗；CPU 优先级低于普通进程。
- [ ] **T2.4** 三重校验 + 可诊断错误：退出码 + 产物 glob 非空 + stdout 关键字（必须出现 `recipe.expect` 中每条；出现 `Error:` / `cannot be found` / `failed` 即失败）。失败时错误对象带 `stdout` 尾部 40 行与 `workdir`。
      *验收*：人为删产物 / 人为注入错误串，两种情况都判失败且文案不同。
- [ ] **T2.5** 解码与清洗：utf-8 → cp936 → latin-1 依次回退；剥离 ANSI 转义。
      *验收*：含 GBK 错误信息与颜色码的样本能正确解码。
- [ ] **T2.6** 并发：进程内 `asyncio.Lock`（单飞），工具层 `await asyncio.to_thread(...)`，事件循环不被阻塞。
      *验收*：同时发起两次调用，第二次排队；期间 UI 定时器与 SSH 心跳不卡。

### M3　菜谱（P0）

- [ ] **T3.1** `recipe.py`：JSON 模型 + 校验（必填字段、参数类型、`multiwfn_version_min` 语义）；`render_stdin(params)` 产出 `list[str]`。
      *验收*：非法菜谱加载即报错；渲染结果可快照测试。
- [ ] **T3.2** 录制器 `scripts/multiwfn_record.py`（**先做这个，再做菜谱**）：用真实 exe 交互式跑一次，把提示与应答逐条记下，生成菜谱骨架 + fixture。理由：源码能给入口，给不了运行时到底追问几次。
      *验收*：能在本机对 `examples/benzene.fch` 录出 R1 草稿。
- [ ] **T3.3** 菜谱 `orbitals.cube.json`（**已核实**）：

      ```text
      200                 # Other functions (Part 2)
      3                   # Generate cube file for multiple orbital wavefunctions
      {orbitals}          # 例：13,15-17 或 HOMO-1,HOMO,LUMO
      {quality}           # 1 低 / 2 中 / 3 高
      1                   # 每轨道单独 cube（split=true）
      q
      ```

      产物 `orb*.cub`；expect `has been exported to`。`quality` 映射 1/2/3；`quality=4`（自定义间距）**v1 不支持**，直接拒绝并提示。
- [ ] **T3.4** 菜谱 `qtaim.topology.json`（入口已核实，**搜索时的追问需录制确认**）：

      ```text
      2      # Topology analysis
      2      # 从核位置搜 CP
      3      # 从原子对中点搜（BCP）
      4      # 从三原子中心搜（RCP）
      -4     # CP 管理
      4      # 导出 CPs.txt
      0
      -5     # 路径管理
      9      # 导出 bpcp.txt
      0
      -10    # 回主菜单
      q
      ```

      产物 `CPs.txt`、`bpcp.txt`。若 2/3/4 之后存在追问，必须由录制器补齐并在菜谱注释里写明依据。
- [ ] **T3.5** 菜谱 `charges.population.json`：入口主菜单 `7`，**子菜单选项 TBD**。允许以 `draft: true` 先合并入库，但加载与调用必须被拒绝（"该分析尚未启用"）；录制确认后改 `draft: false` 才上线。
      *验收*：`draft` 菜谱不可被工具调用，也不会出现在 UI 选项里。
- [ ] **T3.6** 版本约束：菜谱声明 `multiwfn_version_min`；探测到的版本低于要求时，调用前置失败并提示升级 Multiwfn，而不是跑出错误结果。

### M4　产物解析与渲染（P1）

- [ ] **T4.1** cube 命名映射：从 stdout 的 `Orbital   13 has been exported to orb000013.cub` 建立 索引→语义名（`HOMO`、`LUMO`、`HOMO-1`…），语义名由 fchk 里电子数/轨道占据推算；原始 `orb*.cub` 保留。
      *验收*：苯的 21 个轨道场景映射正确；无法映射时退化为 `orb-013`。
- [ ] **T4.2** 3Dmol 等值面：`viewer/index.html` 增 `showVolume(cubeText, iso, posColor, negColor)`（`addVolumetric(..., "cube", ...)` + `addIsosurface`，先 `removeAllShapes` 清理）；`ui/viewer.py` 的 `ViewerWidget` 增对应方法；`pngURI()` 出 PNG 用于对话与报告。
      *验收*：子页里能旋转轨道；正负相位两色；PNG 非空白且尺寸合理。
- [ ] **T4.3** 文本解析：`CPs.txt`/`bpcp.txt` → `list[dict]`（类型 (3,-1)/(3,+1)/(3,+3)、涉及原子、ρ、∇²ρ、ε、路径长度等）；电荷表 → `list[dict(atom, element, charge)]`。解析器带 `parser_version`，格式不符时返回原始文本 + 明确"解析失败"，**不许猜**。
      *验收*：解析器有 fixture 单测；无法解析时不产生假数值。
- [ ] **T4.4** 结果落库：写 `multiwfn_calls.result_json` 与 `observations`（QTAIM BCP 的 ρ/ε、电荷、HOMO/LUMO 能量与 gap）。
      *验收*：`project_state` 能读到这些数值；重开项目仍可见。

### M5　Agent 工具（P1）

- [ ] **T5.1** `tools.py` 注册 6 个工具（全部 `self._add`，handler 内部 `await asyncio.to_thread`）：
      | 工具 | 入参 | 出参要点 |
      | --- | --- | --- |
      | `multiwfn_status` | — | enabled/version/dll/线程/官网网址 |
      | `prepare_fchk` | `run_id`, `force` | `fchk_path`, `size`, `sha256` |
      | `multiwfn_orbitals` | `run_id` \| `fchk_path`（二选一）, `orbitals`(默认 HOMO/LUMO), `quality`, `iso` | cube 列表、`images`、HOMO/LUMO 能量与 gap |
      | `multiwfn_qtaim` | `run_id` \| `fchk_path` | CP 表、BCP 摘要、`images` |
      | `multiwfn_charges` | `run_id` \| `fchk_path`, `scheme` | 电荷表、总电荷自检结果 |
      | `multiwfn_read_output` | `call_id`, `start_line`, `max_lines` | 分页原文 + 行号 |
      *验收*：未启用时全部返回固定文案 + `requires_setup`；参数缺 run 且缺 fchk_path 时给明确错误。
- [ ] **T5.2** 授权：这些工具是**本机计算、无远端副作用**，`manual` 模式下不需要交接卡、**不做二次确认**；但 `prepare_fchk` 可能下载大文件，提示词要求模型在发起前用一句话说明"将下载约 xx MB 的 fchk 到本地"（信息告知，不阻断）。
      *验收*：`test_autonomy.py` 补充断言，确认不会生成交接卡也不会阻塞。
- [ ] **T5.3** 数值不变量（在工具内执行，失败即报错，不给结论）：
      1. cube 头原子数/坐标与该 run 的结构一致；
      2. Orbitals 的 HOMO/LUMO 能量与 `parse_run` 的轨道特征值一致（容差 1e-4 Ha）；
      3. 电荷求和 = 体系总电荷（±0.001）；
      4. QTAIM 的 (3,-3) CP 数量 = 原子数。
      *验收*：人为篡改 fchk（换一个分子）时，第 1/2 条必然触发。

### M6　UI（P1）

> 形态：结果页内**第 6 个子页**，与「概要 / 振动 / 热化学 / 比较 / 报告预览」并列，不做模态对话框。

- [ ] **T6.1** 挂载子页：`ResultsTab._build` 里已有 `self.tabs = QTabWidget()`（`results_tab.py:66-82`），在「报告预览」之后 `addTab(self.wavefunction, "波函数分析")`；`_show_selected()` 把当前选中运行推给面板。
      *验收*：五个旧页行为不变；`test_ui_smoke`、`test_ui_design_layout` 不回归；多选时面板取第一个并提示"波函数分析只处理单个运行"。
- [ ] **T6.2** `ui/wavefunction_panel.py::WavefunctionPanel(QWidget)` 布局：
      - **第一行**：fchk 状态标签（`未下载` / `已就绪 input.fchk · 12.3 MB` / `外部文件 xxx.fchk · 已校验`）+「formchk 并下载 fchk」+「选择本地 fchk…」；
      - **第二行**：分析类型 `QComboBox`（分子轨道 / QTAIM 拓扑 / 原子电荷）+ 参数区 `QStackedWidget`（轨道：轨道列表输入框 + 质量档下拉 + 等值面数值；QTAIM：无参数，显示说明；电荷：scheme 下拉）；
      - **主体**：`QSplitter` —— 左为可内嵌的 `ViewerWidget`（3Dmol），右为 `QTableWidget`（QTAIM 的 CP 表 / 电荷表；轨道模式隐藏表格、给轨道能量与 gap 摘要）；
      - **底部**：`运行` / `取消` / `导出 PNG` / `导出 CSV` / `在对话中解释` + 状态行。
      运行走 `bridge.submit`，运行中按钮置忙、可取消（取消=终止子进程）。
      *验收*：三种分析都能在子页内出结果；切换分析类型不丢失已选 fchk；运行中切走再切回不会重复启动。
- [ ] **T6.3** 历史回看：面板顶部给一个"第 N 次调用"下拉，数据来自 `multiwfn_calls`（按 `run_id` 过滤，倒序）；选中即重新渲染该次的图与表。切换运行则重置为最新一次。
      *验收*：重开项目后历史调用仍可回看（图来自项目内文件，不依赖临时目录）。
- [ ] **T6.4** viewer 重构：`ui/viewer.py` 抽出 `ViewerWidget(QWidget)`，提供 `show_molecule(xyz)`、`show_volume(cube_text, iso, pos_color, neg_color)`、`export_png()`；`StructureViewerDialog` 改为组合它，原有行为与测试不变。
      *验收*：`test_ui_*` 里与结构查看相关的断言全绿；对话框与子页共用同一套渲染代码（reviewer 检查无复制粘贴）。
- [ ] **T6.5** 未启用时：子页**仍可进入**，但「运行」按钮点击弹统一提示（T0.3 文案），参数区显示"未启用 Multiwfn"占位说明；不要隐藏整个子页或按钮。
      *验收*：未启用状态下三个入口（监控页按钮、子页运行、Agent 工具）文案逐字一致。
- [ ] **T6.6** 主题与布局：沿用 `ui/theme.py`，深色下无白块；1024×768 下子页不纵向溢出；图与表都有最小尺寸约束，不挤压状态行。
      *验收*：截图对照既有页面风格；缩放窗口到最小尺寸无控件重叠。

### M7　测试与虚拟集群（P0，随各里程碑提交）

- [ ] **T7.1** fake exe：`tests/fixtures/multiwfn/fake_multiwfn.py`（或 `.cmd`），能读 argv 与 stdin、按场景输出 banner/成功标记/错误串/卡死，用于 runner 单测。
- [ ] **T7.2** `virtual.py` 的简化 shell 增加 `formchk` 内建：把 `input.chk` 生成为最小可用 fchk 文本，让 `prepare_fchk` 全链路离线可测。
- [ ] **T7.3** 单测：recipes 校验与渲染、stdin 序列快照、runner 三重校验、超时杀进程、解码回退、artifacts 解析（fixture 文本）。
- [ ] **T7.4** UI 测试：设置页开关持久化、按钮禁用态、未配置统一文案、子页切换与运行不崩。
- [ ] **T7.5** 真机 smoke（不进 CI）：`scripts/multiwfn_smoke.py`，用用户配置的 exe + `examples/benzene.fch` 跑三条菜谱，打印耗时与产物。README 写明它需要真实 Multiwfn。

---

## 7. 校验规则（硬性，写进代码）

| 规则 | 失败时 |
| --- | --- |
| 退出码为 0 **且** 产物存在非空 **且** expect 关键字齐全 | 判失败，附 stdout 尾部 |
| stdout 出现 `Error:`/`cannot be found`/`failed` | 判失败 |
| HOMO/LUMO 能量与日志一致（1e-4 Ha） | 判"分析对象不匹配"，不给数值 |
| 电荷求和 = 总电荷（±0.001） | 判失败 |
| (3,-3) CP 数 = 原子数 | 判失败（QTAIM 没收敛） |
| 生成的 settings.ini 与会话记录哈希一致 | 判失败（配置被篡改） |

---

## 8. 禁止事项（reviewer 必查）

1. 不许 `shell=True`，不许字符串拼命令；一律 list 传参。
2. 不许把 Multiwfn.exe / DLL / examples 打进 `dist/`。
3. 不许修改用户 Multiwfn 安装目录里的 `settings.ini`（只读模板）。
4. 不许硬编码 `"input.chk"`；必须解析 `%chk=`。
5. 不许用退出码判断成功。
6. 不许把菜谱数字放进提示词或让模型传任意 stdin。
7. 不许在 asyncio 事件循环里同步阻塞（必须 `to_thread` 或 `create_subprocess_exec`）。
8. 不许在未启用 Multiwfn 时静默降级、假装完成或凭空生成图像。
9. 不许把 fchk 复制进项目目录当默认行为（来自运行的落 `run.local_dir`；外部 fchk 只引用、只记 SHA256；工作目录用完即清）。
10. 不许在菜谱未录制验证前上线（`draft: true` 一律拒绝调用）。
11. 不许为「波函数分析」新建模态对话框或独立窗口；必须是结果页内的子页。

---

## 9. 建议实施顺序（PR 切分）

| PR | 内容 | 可独立验收 |
| --- | --- | --- |
| PR1 | T0.1–T0.4 + T7.4 设置页与门禁 | 未启用时三入口文案统一 |
| PR2 | T1.1–T1.5 + T7.2 formchk 下载与本地 fchk 引用 | 虚拟集群上能下到 fchk；本地 fchk 能登记并校验 |
| PR3 | T2.1–T2.6 + T7.1 执行器（不含菜谱） | 假 exe 全场景通过 |
| PR4 | T3.1–T3.3 + T4.1–T4.2 轨道链路打通 | 真机能出轨道图 |
| PR5 | T3.4–T3.5 + T4.3–T4.4 QTAIM/电荷 | 表格与不变量校验通过 |
| PR6 | T5.1–T5.3 工具层 + T6.1–T6.6 波函数分析子页 | 手动与 Agent 双路径都通，子页可用 |
| PR7 | 提示词、技能、文档、打包、smoke | 全量测试 + 打包自检 |

---

## 10. 交付物与完成定义（DoD）

- [ ] 三条流程手动可用，且 Agent 工具全部可用；两条路径走同一服务层方法（reviewer 检查无重复实现）。
- [ ] 「波函数分析」是结果页内的**子页**（与概要/振动/热化学/比较/报告预览并列），不是模态对话框。
- [ ] 三种分析都同时支持 `run_id` 与 `fchk_path` 两种输入；外部 fchk 不被复制进项目。
- [ ] 全链路无体积确认框、无阈值拦截。
- [ ] `python -m pytest -q` 全绿，新增测试 ≥ 25 项，全部离线（不依赖 Multiwfn 与集群）。
- [ ] 打包后 `resources/multiwfn/recipes/*.json` 存在；`pyproject.toml` 的 package-data 与 PyInstaller spec 同步更新。
- [ ] 未启用时，监控页按钮、结果页子页、Agent 工具给同一句提示。
- [ ] 每次调用有 `multiwfn_calls` 记录，含版本、菜谱、输入哈希、stdout 路径。
- [ ] 文档更新：README（能力表 + "Multiwfn 需自行下载并引用"）、`docs/架构.md`（新增一节）、`docs/使用说明.md`（操作步骤 + 常见错误）、`docs/规格对照.md`（新增条目）。
- [ ] 提示词第 31 行的旧规则改为：Multiwfn 已可在本机执行，但**只有在设置里启用后才可调用**；未启用时按 F3 话术回答，不得假装执行。

---

## 11. 已确认决策（v1.1 定稿）

| # | 决策 | 落点 |
| --- | --- | --- |
| 1 | **不做** fchk 体积二次确认，**不设阈值**，下载即下 | T1.2 / T1.4 / T5.2 / §3 F1 |
| 2 | 结果页加「波函数分析」**子页**，不用对话框 | M6（T6.1–T6.6） |
| 3 | 电荷菜谱允许以 `draft` 先合并，录制完成后启用 | T3.5 |
| 4 | 支持指定**本地任意 fchk** 直接分析（引用而非复制） | T1.5 / T5.1 / T6.2 |

遗留待定（不阻塞开工，由 T3.2 录制器定稿）：

- QTAIM 菜谱中 `2/3/4` 三种搜索模式的实际追问序列；
- 电荷菜谱（主菜单 `7`）的子菜单编号。
