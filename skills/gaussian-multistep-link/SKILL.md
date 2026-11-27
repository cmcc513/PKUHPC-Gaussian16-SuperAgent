---
id: gaussian-multistep-link
name: 多步任务与Link
version: 1.0.0
category: 输入
difficulty: advanced
task_kind: ""
default_task: ""
description: 用 Link1 把多个 Gaussian 任务串成一个输入时，正确写每段 Link0/route/几何传递、安全使用 IOp，并逐段复核结果。
triggers:
  - 一个输入里跑多步
  - --Link1-- 怎么写
  - geom=check/guess=read
  - IOp 怎么用
  - 多步任务日志怎么读
  - IRC/SCAN 每点波函数
keywords:
  - Link1
  - Link0
  - IOp
  - geom=check
  - guess=read
  - chk
  - nonstd
  - IRCsplit
  - SCANsplit
requires_tools:
  - project_state
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - list_runs
  - sync_run
  - parse_run
  - read_run_file
  - read_log_summary
required_inputs:
  - structure_id
  - method
  - basis
  - charge
  - multiplicity
  - 各 Link 的任务与级别（是否变化）
  - 是否需要 IOp 或 IRC/SCAN 每点波函数
acceptance:
  - Link1 段数与顺序符合用户方案，每段都有完整 Link0、route、title、电荷多重度与几何来源
  - 每段日志都出现 Normal termination，并记录证据行号；失败段已定位
  - chk 文件在段间按预期传递；报告写明使用多步/IOp 的理由与风险
  - 多步结果用 read_run_file 逐段读取，未把结果页的局部数据当成全部
steps:
  - 先判断是否真的需要多步，能用独立作业解决的优先拆分
  - 设计 Link 链：每段任务/级别、几何与波函数来源、%chk 传递
  - 用 set_plan_input 写完整多步 GJF 并自检空行与段结构
  - preview_plan 后 request_submission，由用户本人批准
  - sync 后用 read_run_file 逐段读日志，核对每段终止状态与数据
sources:
  - id: 57
    title: Gaussian的Link、IOp与非标准计算路径
    url: http://sobereva.com/57
  - id: 93
    title: Gaussian中有用的IOp一览
    url: http://sobereva.com/93
  - id: 30
    title: 察看Gaussian全部IOp的方法
    url: http://sobereva.com/30
  - id: 85
    title: 自写Link生成Gaussian的IRC任务中每个点的波函数文件
    url: http://sobereva.com/85
  - id: 199
    title: 产生Gaussian的IRC和SCAN任务每个点的波函数文件的工具：IRCsplit和SCANsplit
    url: http://sobereva.com/199
updated: 2026-11-21
---

# 多步任务与Link

## 什么时候用

- 用户要在一个 GJF 里连续做多步任务：`opt freq` → 高精度单点、`opt` → `td`/`nmr`、多级别组合等，而工作台表单只能生成单任务；需要 `geom=check` / `guess=read` 在同一次运行内传递几何或波函数；
- 需要 IOp 微调或自定义计算路径（`nonstd`）；
- 需要 IRC/扫描每个点的波函数文件做后续分析；
- 已有日志是 `--Link1--` 多段输出，用户问"结果页怎么只显示一部分""怎么逐段读"。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 单任务能完成 | 不写多步；表单直接建方案最简单、结果页也完整 |
| 多步只是"想省一次建模" | 优先拆成独立作业：几何从日志导出成新结构再建方案，失败不连环、审批清晰（工作台不支持跨运行 chk，但结构可以导出） |
| 显式/隐式溶剂选择、scrf 配置 | `gaussian-solvation` |
| 多余关键词、GJF 分段格式、5d/6d、格点 | `gaussian-input-hygiene` |
| 只要某个 IOp 的优化收敛效果 | 先按 `gaussian-opt-convergence` 的优化关键词处理；有对应关键词时不要用 IOp |
| 编译/修改 Gaussian 的 Link 源码 | 本工作台不编译 Gaussian；按文章 85 只能由用户在自己环境做 |
| 跨运行 %chk 续算 | 工作台每次运行独立目录、不支持；只能通过多 Link 在同一次运行内传递 |

## 前置信息

1. `project_state` 确认结构、已有方案/运行；`structure_id` 与电荷/多重度必须已有明确来源。
2. 用户要的**每一步任务**：每段做什么（opt/freq/单点/td/nmr）、每段方法/基组/溶剂是否变化。
3. 每段的**几何来源**：重新给坐标、内部传递（`geom=check`），还是继续用同一坐标。
4. 每段的**波函数来源**：是否需要 `guess=read`（例如 `opt` 后做 `td`/后 HF）。
5. 是否真的需要 IOp：先确认有没有对应的正规关键词（93）。**有对应关键词时不要用 IOp**，例如 `pop=full` 不要写成 `IOp(6/7=3)`（93、331）。
6. 是否真的需要每点波函数：用途、需要哪些点、文件数量与保存位置（199、85）；机时是各段之和，多步提交前用 `walltime` 覆盖全部段。

## 标准流程

### 第 0 步：先判断多步是否必要

- **优先拆分**：多数"opt 后做高精度单点/溶剂单点"并不需要多步——把优化后的坐标整理成新结构，分别建方案即可，结果页、报告、审批都更清楚。
- **必须多步的情形**：同一次运行内要读上一步的波函数（`guess=read`，如 `opt freq` 后做 `td`、后 HF）；用户明确要求一个输入跑完；要做 IOp/非标准路径；要做 IRC/SCAN 每点波函数。
- **代价**：多步把多个任务绑在一次运行里，中间任一段失败后续都不执行（57 中 L9999 扫尾结束整个任务），排错和复用都更难。要在批准时明确告诉用户。

### 第 1 步：设计 Link 链与传递关系

Gaussian 由多个 Link 组成，任务靠 Link 间调用完成（57）；`--Link1--` 是在同一个输入文件里开始下一段任务的输入语法——**57 只讲 Link/IOp/非标准路径，并未给出多步输入示例**，多步的段结构与空行要按 Gaussian 手册核对、交付前逐行自检。设计时逐项定好：

- **段数**：Link1 数量 = 任务段数 − 1。
- **每段 Link0**：`%chk`、`%nprocshared`、`%mem` 必须每段各自写全，不能只写在第一段。
- **每段 route**：以 `#` 开头单行；任务关键词按该段目的写；方法/基组可以在不同段变化。
- **每段 title 与电荷/多重度**：每段都要有，不能因为"和上一段一样"就省略。
- **几何/波函数来源**：`geom=check` 从本段 `%chk` 读几何，`guess=read` 读初猜波函数；都要求 `%chk` 与产生数据的那段一致。
- **chk 传递链**：全程用同一个 `%chk`；任一段换了名字，后面 `geom=check`/`guess=read` 就会读不到或读错（也会出现 chk 被覆盖）。
- **机时**：`walltime` 覆盖全部段；`nproc`/`mem` 每段一致且不超调度申请。

### 第 2 步：IOp 的用法与风险

**机制（57）**：route 由 L1 解析成"非标准路径"——一行行 `yy/选项=值,.../调用哪些 Link;`；IOp 是各 Link 的内部选项，用 `IOp(层/选项=值,...)` 修改，同一层（同一 overlay）的 Link 共享同一组 IOp。没被列出的选项用默认值；给某个 Link 传它没有的选项等于没传。输入文件开头部分（`#T` 精简输出时除外）能看到解析后的路径，`testrt.exe` 也能直接查。

**查全部 IOp（30）**：官方列表不全，最可靠是看 Gaussian 安装目录里 Link 源码（`.F` 文件头部注释）：把 `*.F` 改名成 `*.txt` 后按 `IOp(7)` 这类字符串搜索，注意 `6/` 这类前缀代表调用 `l6??` 层；Linux 版还可看对应 `.hlp` 文件、用 `ghelp` 程序查。93 也提醒：IOp 以 Gaussian 版本为依据，版本不同可能变化。

**常用 IOp（93，仅举例；能用关键词就用关键词）**：

| IOp | 含义 | 使用建议 |
| --- | --- | --- |
| `IOp(1/7=N)` | 优化收敛限：力 RMS = N×10⁻⁶，最大受力 1.5N×10⁻⁶，RMS 位移 4N×10⁻⁶ bohr，最大位移 6N×10⁻⁶ bohr | 一般用 `opt` 收敛关键词更直观 |
| `IOp(1/8=N)` | 初始置信半径 N×0.01 bohr/弧度，默认 30 | 等价 `opt=maxstep`，须配 `notrust` |
| `IOp(1/9=x)` | 置信半径处理：1 不更新、2 每步更新 | 对应 `NoTrustUpdate`/`TrustUpdate` |
| `IOp(1/11=x)` | =1 相当于 `noeigentest`，=2 相当于 `eigentest` | 用关键词 |
| `IOp(1/111=N)`、`IOp(1/112=N)` | 温度 N/1000 K、压力 N/1000 atm | 有 `temperature`/`pressure` 关键词，不要用 IOp |
| `IOp(2/15=x)` | 对称性处理细节，`nosymm` 相当于 1 | 别把 `nosymm` 写成 IOp |
| `IOp(2/16=x)` | 优化中点群改变如何处理，默认 3 | 一般不动 |
| `IOp(3/124=4)` | 去掉自带色散校正 | 用色散关键词，一般不动 |
| `IOp(5/13=1)` | SCF 不收敛仍继续执行 | **禁止使用**，先解决 SCF 不收敛（331） |
| `IOp(6/7=3)` | 输出全部分子轨道，等价 `pop=full` | 有 `pop=full` 关键词，别写 IOp |
| `IOp(6/80=1)` | 输出 Lowdin 电荷、Mayer 键级 | 需要时写，注意输出量 |
| `IOp(99/6=100)` | 输出 `.wfn`；`=1100` 用自然轨道 | 波函数导出；结合 `IOp(99/18=N)` 控制虚轨道 |
| `IOp(99/13=x)` | 本次 L9999 是否整个任务结束：1 是、2 否、3 回 Link 1 | 与多步/自定义路径相关，改动要慎重 |

**风险与默认策略**：

- 默认不写 IOp。有正规关键词的一律用关键词；缺少对应关键词且有明确文章依据时才用，并在 `notes`/报告中写清编号、含义、依据。
- IOp 随版本变化，写错可能不报错但改变程序行为；预检不校验 IOp。用户自己提供的 IOp 必须让用户确认来源。
- 禁止用 IOp 掩盖问题（典型 `IOp(5/13=1)`）。
- **自定义计算路径**（57 的 `nonstd`/`ExtraLinks` 等）：用于标准关键词做不到的事，例如在优化内循环每步调用一次布居分析、在 scan 每步做 AIM 分析。写法是把 `testrt` 解析出的非标准路径改写进 `# ... nonstd` 之后，或加 `skip=`、`ExtraLinks=yyxx`、`ExtraOverlays`。风险很高：跳转写错可能无限循环或跳过关键步骤，`%KJob`、`%Subst` 还会改变 Link 调用与执行文件来源。本工作台默认不做，除非用户明确要求并能给出具体写法依据。

### 第 3 步：IRC/SCAN 每点波函数（85、199）

**用途**：分析反应过程中电子结构随点数的变化（如键级、ELF 等实空间函数）。

**方案 A：提取坐标 + 批量单点（199，推荐）**

- IRCsplit / SCANsplit 从 IRC/SCAN 输出文件中提取每个点的坐标，生成一批单点输入；批量算完就得到每点的 `.wfn` 或 `.chk`。
- 模板单点文件要求：route 只定义理论方法和基组（可加帮助收敛的 `vshift` 之类），**不写 `%chk`**；坐标用 TS 结构的笛卡尔坐标；文件末尾空两行。
- 输出类型：输入 1 只产生 `.wfn`，2 只产生 `.chk`，3 两者都要；还要指定输出文件名前缀、提取前后方向各多少个点。
- 已知限制：**不要用 `geom=check`**（输出信息与平时不符，IRCsplit 无法处理）；用了 `rcfc` 时 TS 结构不出现在 IRC 输出中，对应 TS 点的 gjf 会是空的；SCANsplit 只支持刚性扫描。

**方案 B：自写 Link 每步输出（85，不建议在本工作台做）**

- 自己改/写 Link 让每一步直接输出波函数文件，避免重算单点；需要完整编译 Gaussian、修改 `AllDun`/`WrtWfn`，再用 `nonstd` 把新 Link 插到 SCF 之后（或 `ExtraLinks`）。
- IRC 每个点实际是限制性优化，会输出多步波函数，需要按日志中 `Delta-x Convergence Met` / `NOT` 分拣，只保留收敛步；代码改坏时特殊情况下输出的波函数可能不正确。
- 不在工作台自动做：工作台不编译 Gaussian、无法保证版本与二进制一致。用户坚持要时，只能说明这是其本地环境的操作，工作台只负责指导。

**代价**：每个点一个波函数文件，文件数随提取点数增加；先和用户确认点数与保存位置，再决定是否值得做、是否减少提取范围。

### 第 4 步：在工作台落地

1. 表单不支持多步：用 `get_plan_input` 取当前 GJF 作底稿，按上述结构写完整多步 GJF，再 `set_plan_input(plan_id, input_text=..., notes="...")`；生成**新 plan_id**，旧批准失效。
2. 手写多段时 Link0 由自己负责：每段 `%chk` 用同一个文件名（远端工作目录内相对名），`%nprocshared`/`%mem` 每段一致且不超调度申请。
3. `--Link1--` 必须单独一行，位置在上一段坐标后的空行之后；其后按"Link0 → route → 空行 → title → 空行 → 电荷/多重度 → 坐标或 `geom=check`"组织。多步输入对空行极敏感，交付前逐行核对。
4. `preview_plan` 只拦结构性错误（电荷/多重度奇偶、route 单行、nproc/mem 等），**不校验 Link 段结构与 IOp 正确性**；多步写法的正确性由 Agent 自检并请用户在批准时知情。
5. `request_submission` 交用户本人批准；在批准说明里写清总机时（各段之和）、段数与每段任务。
6. 结果读取：解析器按 Link 分段，但**结果页只对应部分数据**；用 `read_run_file(run_id, role="log", ...)` 分页逐段读，结合日志里的 `Enter Link`/`Leave Link` 提示与 `Normal termination` 定位每段（57 指出可用 Enter/Leave Link 验证调用顺序）。
7. 远端独立目录运行，不支持跨运行 `%chk`；多 Link 内部可以共用同一个 `%chk`，但不要写本地绝对路径。

### 第 5 步：逐段复核

- 数 `Normal termination` 出现次数是否等于段数，逐段记录行号；
- 数 `--Link1--` 在输入中的数量是否正确；
- 检查每段 route 回显的方法/基组/溶剂与方案一致；
- `geom=check`/`guess=read` 所在段：`NAtoms` 与结构一致，说明确实读到了几何/波函数；
- 中间段失败时，后续段不会执行：把失败段错误信息转述给用户，不要拿最后一段的"看似正常"数据交差。

## 输入与关键词模板

两段式多步输入骨架（第一段 `opt freq`，第二段用 chk 里几何做高精度单点）：

```text
%chk=multi.chk
%nprocshared=8
%mem=16GB
#p B3LYP/6-31G(d) opt freq

Step 1: opt freq

0 1
...坐标...

--Link1--
%chk=multi.chk
%nprocshared=8
%mem=16GB
#p M06-2X/def2TZVP geom=check guess=read

Step 2: single point on optimized geometry

0 1
```

需要 `guess=read` 的同一次运行任务（例：优化后用上一步波函数做 TD）：

```text
%chk=multi.chk
#p B3LYP/6-31G(d) opt freq

Step 1

0 1
...坐标...

--Link1--
%chk=multi.chk
#p B3LYP/6-31G(d) td=(nstates=10,root=1) geom=check guess=read

Step 2

0 1
```

IOp 只能写在该段 route 行里（有对应关键词时不要写，93）：

```text
#p B3LYP/6-31G(d) opt freq IOp(6/80=1)     ← 需要 Mayer 键级时才加
```

## 验收清单

- [ ] Link1 段数/顺序与用户确认的方案一致；每段 Link0、route、title、电荷/多重度、几何来源齐全。
- [ ] `%chk` 在段间按预期传递（同名、相对路径），`geom=check`/`guess=read` 段确实读到了数据。
- [ ] 每段日志都有 `Normal termination`，证据行号已记录；失败段已定位并说明原因。
- [ ] 所有 IOp 都有明确依据且能用关键词替代的已替代；没有 `IOp(5/13=1)` 这类掩盖问题的写法。
- [ ] 报告写明为什么用多步/IOp、总机时、以及中间段失败会连锁的风险。
- [ ] 若产出每点波函数：提取范围/点数/文件名规则与用户确认，未把结果页的局部数据当全部。

## 常见失败与诊断

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 第二段内容被当成坐标/报错 | 缺 `--Link1--`，或分隔符写错位置 | 按骨架重排；`--Link1--` 单独一行且位置正确 |
| `--Link1--` 后报缺少 route/关键字 | 该段忘写 Link0 或 route | 每段都按完整 GJF 段写全 |
| `geom=check` 读不到几何或报错 | 该段 `%chk` 与产生几何的段不一致；chk 被覆盖 | 全程同一 `%chk`，检查段序 |
| 标题/电荷行错位导致读错体系 | 某段少空行、漏 title 或电荷/多重度 | 逐段核对空行与行数 |
| 中间段 SCF/优化失败，后面全没跑 | 多步是串行执行，失败即终止 | 读日志定位失败段，按对应技能修；不要从最后一段找原因 |
| 日志出现异常但不报错、结果不可信 | IOp 与该 Gaussian 版本不符或写错层/选项 | 删掉 IOp 用正规关键词重算；确需时查 30/93 核实 |
| 计算被莫名中断、未到 L9999 | `%KJob`/`%Subst` 或自定义路径跳转写错 | 去掉这些设置，回到标准路径 |
| 自定义路径无限循环或漏算关键步骤 | `nonstd` 跳转标签/次数写错 | 放弃自定义路径；或按 57 的示例逐行核对 `(...)` 跳转 |
| IRCsplit 无法处理输出 | IRC 任务用了 `geom=check` | 重跑不带 `geom=check` 的 IRC（199） |
| IRC 的 TS 点 gjf 为空 | 用了 `rcfc`，TS 结构没出现在 IRC 输出中 | 手动补 TS 结构文件（199） |
| 每点波函数文件数量爆炸/占用过大 | IRC 限制性优化有多步输出；提取点数过多 | 按 `Delta-x Convergence Met/NOT` 过滤；减少提取点数（85、199） |

## 向用户报告的口径

1. **结论**：这个任务是否需要多步；实际用了几段、各段做什么；是否用 IOp/自定义路径。
2. **证据**：每段 `Normal termination` 与行号；Link1 数量；`geom=check`/`guess=read` 是否成功。
3. **做了什么**：完整 GJF 的段落结构、每段方法与基组、IOp 编号与依据；新 plan_id 与批准状态。
4. **风险**：中间段失败会连锁；IOp 版本敏感；多步结果页只显示部分数据；每点波函数占空间和同步时间。
5. **下一步**：若某段失败，指出该段属于哪类问题（SCF/优化/输入），转对应技能；若用户只是想要某一步的结果，建议拆成独立作业。

示例口径：

> 这个任务需要两段：第 1 段 B3LYP/6-31G(d) 做 opt freq，第 2 段 M06-2X/def2TZVP 用 geom=check
> 在优化几何上算单点，省一次建模。两段用同一个 %chk，共 1 个 --Link1--。多步输入对空行很敏感，
> 我已逐行自检并预检通过（新 plan_id=…），需要你批准；预计机时为两段之和，若第 1 段失败第 2 段不会执行。

## 来源与延伸阅读

- [57 Gaussian的Link、IOp与非标准计算路径](http://sobereva.com/57)（Sobereva，2010-03）
- [93 Gaussian中有用的IOp一览](http://sobereva.com/93)（Sobereva，最后更新 2020-11）
- [30 察看Gaussian全部IOp的方法](http://sobereva.com/30)（Sobereva，最后更新 2010-07）
- [85 自写Link生成Gaussian的IRC任务中每个点的波函数文件](http://sobereva.com/85)（Sobereva，2011-04）
- [199 产生Gaussian的IRC和SCAN任务每个点的波函数文件的工具：IRCsplit和SCANsplit](http://sobereva.com/199)（Sobereva，最后更新 2019-03）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
