---
id: gaussian-irc
name: IRC与反应路径验证
version: 1.0.0
category: 任务
difficulty: advanced
task_kind: irc
default_task: irc
description: 过渡态找到后用 IRC 验证两侧是否连通预期的反应物与产物，并决定 maxpoints、stepsize、算法以及是否需要只跑单侧。
triggers:
  - 走 IRC
  - IRC 验证过渡态
  - 反应路径
  - Maximum number of corrector steps exceded
  - IRC 只跑了一侧/路径太短
  - IRC 端点不是极小点
keywords:
  - irc
  - calcfc
  - maxpoints
  - stepsize
  - lqa
  - gs2
  - hpc
  - forward
  - reverse
  - recalc
  - 反应路径
requires_tools:
  - project_state
  - get_panel_state
  - add_structure
  - create_plan
  - preview_plan
  - get_plan_input
  - set_plan_input
  - request_submission
  - list_runs
  - sync_run
  - parse_run
  - read_log_summary
  - read_run_file
required_inputs:
  - structure_id
  - method
  - basis
  - charge
  - multiplicity
  - 过渡态运行的 run_id
  - 预期的反应物与产物结构
acceptance:
  - IRC 任务出现 Normal termination
  - 两个方向都产生了路径，或说明只跑 forward/reverse 单侧的理由
  - 端点结构经几何优化后落到预期的反应物与产物极小点
  - TS 虚频振动方向与 IRC 起始移动方向一致，且 IRC 与 TS 计算级别严格相同
steps:
  - 核对 TS 运行已 Optimization completed、恰好 1 个虚频且级别明确
  - 从 TS 日志取最终坐标，add_structure 后建 task_kind=irc 方案并保持级别一致
  - 预检并请求提交，向用户说明点数、机时与只跑单侧的条件
  - 读日志核对两侧点数、能量趋势、端点结构并决定是否加大 maxpoints
  - 把端点导出做 opt freq，确认落到预期极小点后报告
sources:
  - id: 400
    title: 在Gaussian中计算IRC的方法和常见问题
    url: http://sobereva.com/400
  - id: 44
    title: 过渡态、反应路径的计算方法及相关问题
    url: http://sobereva.com/44
  - id: 199
    title: 产生Gaussian的IRC和SCAN任务每个点的波函数文件的工具：IRCsplit和SCANsplit
    url: http://sobereva.com/199
  - id: 285
    title: 将Gaussian的IRC任务输出转换为.xyz轨迹文件的工具：GauIRC2xyz
    url: http://sobereva.com/285
updated: 2026-11-21
---

# IRC与反应路径验证

## 什么时候用

- 过渡态优化完成后，用户问“这个 TS 对不对 / 反应路径是什么 / 两头连到哪”；
- 需要用 IRC 确认 TS 连接的确实是预期的反应物与产物极小点；
- 用户要近似反应物/产物结构、要反应能量曲线、要判断反应是否一步完成；
- 已有 IRC 任务失败、只走了一侧、路径太短、端点结构不像极小点，需要重跑或换设置。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 还没得到并验证过 TS（无虚频或虚频不对） | 先转 `gaussian-ts-search` 技能 |
| 只是想看某个键长/二面角变化，不需要反应路径 | 按 `gaussian-scan` 技能做限制性扫描；柔性扫描与 IRC 概念不同，不能互相替代（400） |
| 想知道端点极小点的热化学/自由能 | 端点优化后按频率与热化学技能处理（可参考 `gaussian-freq-thermo`） |
| 需要 IRC 每点的波函数、键级、ELF 演化 | 需用 IRCsplit/Multiwfn 等外部工具（199），工作台不能运行 |
| 需要 IRC 轨迹动画、几何变量随反应坐标的图 | 需用 GauIRC2xyz + VMD 等本地工具（285），工作台只给日志 |
| 多参考、激发态、势能面交叉体系的路径 | 转 `gaussian-special-systems` 技能或专家 |
| downhill 路径（IRC 功能的特殊用法） | 不在本技能范围，本技能来源不含该用法，需另行查阅专门资料 |

## 前置信息

1. `project_state` / `get_panel_state` / `list_runs` 找到 TS 运行并 `sync_run`；`read_log_summary` 确认 `Normal termination`、`Optimization completed`，并核对频率段恰好 1 个虚频（虚频数值记下来）。
2. 从 TS 日志读出最终几何：`read_run_file(run_id, role="log", ...)` 读最后一个 `Standard orientation` 或 `Input orientation` 块，按原子顺序整理成 XYZ。
3. 与用户确认预期的反应物与产物（结构或至少分子式/成键方式），否则即使 IRC 跑通也无法判断连通性是否正确。
4. 确认 TS 方案的全部计算设定：方法、基组、溶剂模型与溶剂名、色散校正、`int` 精度、电荷、多重度。**IRC 必须与 TS 严格一致**——400 明确要求任何影响势能面的设定都相同，例如 TS 用了 `int=ultrafine scrf=(smd,solvent=ethanol)`，IRC 也必须写同样的设定，否则相当于在两个不同的势能面上找工作路径，结果出错或无意义。
5. 与用户确认目标：只验证 TS 连通性、还是要近似端点结构、还是要发表质量的完整平滑曲线；目标决定 `maxpoints`/`stepsize` 的取法。
6. 说明机时：IRC 每个点都要算能量和梯度；工作台模板为 `maxpoints=20`（Gaussian 默认是 10），1+2×20=41 个点只是步数上限（遇到 `PES minimum detected` 会提前结束），再加初始 `calcfc` 的 Hessian。耗时按每点能量+梯度的成本估算，加大 `maxpoints` 或 `calcall` 会成倍增加。

## 标准流程

**步骤 1：审 TS 结果——IRC 出问题多半是 TS 没定准**

- 400 指出：IRC 刚走几步就正常结束、或两侧曲线完全相同，绝大多数是 TS 定位精度不够、初始结构不在 IRC 极大点上。
- 检查 TS：是否 `Optimization completed`、是否恰好 1 个虚频、虚频方向是否对应目标反应坐标。
- 若 TS 可疑，先改进 TS 而不是调 IRC：TS 优化用 `tight` 收敛限（DFT 同时配 `int=ultrafine`），仍不行用 `calcall` 或 `recalc=3`。但 `tight`、`calcall`、`recalc` 是 **TS 侧**的改进手段，不能原样复制到 IRC（400 明确反对在 IRC 里写 `tight`）：IRC 只需与 TS 保持影响势能面的设定一致（见下一步），`calcall`/`recalc` 只在 IRC 校正步失败时作为独立对策。

**步骤 2：把 TS 结构搬进 IRC 方案**

1. `add_structure(name="TS for IRC", xyz_text=TS 几何, charge, multiplicity)`，得到新的 `structure_id`。
2. `create_plan(name, structure_id, task_kind="irc", method, basis, charge, multiplicity, solvent, solvent_model, dispersion, nproc, mem, partition, walltime, title)`；route 由程序生成为 `irc=(calcfc,maxpoints=20,stepsize=10)`。
3. `get_plan_input(plan_id)` 逐项比对 TS 方案：方法/基组/溶剂/色散/`int=ultrafine`/电荷/多重度必须一致；若 TS 为改进定位用过 `tight`、`calcall`、`recalc=3`，**IRC 不照抄**（`tight` 绝不能带入 IRC），`calcall`/`recalc` 只在 IRC 校正步失败时单独加。
4. 本工作台每次运行在远端独立目录，**不支持跨运行用 `geom=check`/`rcfc` 读 TS 的 chk**，所以只能重新贴 TS 坐标并让程序用 `calcfc` 重算初始 Hessian；这也是模板自带 `calcfc` 的原因。
5. `preview_plan(plan_id)`，确认无阻断项后 `request_submission(plan_id)`，由用户本人批准提交。

**步骤 3：判断模板默认 `maxpoints=20, stepsize=10` 够不够**

400 给出的规则：`maxpoints` 是每个方向的步数（默认 10），`stepsize` 默认 10，正值的单位是 0.01 Bohr，所以 `maxpoints × stepsize` 就是每侧最大路径长度；`stepsize` 越小越准越光滑，越大越容易褶皱并让 HPC 校正步不收敛。

| 目的 | 建议（400） | 对工作台模板的处理 |
| --- | --- | --- |
| 只验证 TS 找没找对、看连通趋势 | maxpoints 默认即可，stepsize 可放大到 15–20，并建议加 LQA 避免 HPC 校正步不收敛 | 默认 20/10 通常够用；想走长一点可改 `stepsize=15` 或 `20`，需要时加 `lqa` |
| 需要近似的反应物/产物结构 | maxpoints 设 50 甚至更大 | `set_plan_input` 改为 `maxpoints=50`，必要时再加大 |
| 要发表质量的完整平滑曲线 | stepsize 5、maxpoints 200；不够再 calcall 或 recalc=3/5 | `set_plan_input` 改 route，成本高，必须先与用户确认机时 |
| HPC 校正步报错 | 减小 stepsize（如 5）、用 LQA、calcall/recalc、GS2 | 见“常见失败与诊断” |
| 只需看一侧路径（例如另一侧已有独立证据） | 用 `forward` 或 `reverse` 只跑所需方向 | `set_plan_input` 在 `irc=(...)` 内加 `forward`/`reverse`，报告写明理由 |

- 判断“跑得够不够”的依据（400）：能量 vs 反应坐标曲线两端是否趋于水平。端点受力接近 0 只能作为启发式辅助线索，不能当作“端点已是极小点”的判据——400 明确说 IRC 端点几乎不可能恰好落在极小点，必须再优化。Agent 侧看日志每点能量趋势与端点结构是否已接近目标极小点。
- 400 指出增大 `maxpoints` 增加耗时，增大 `stepsize` 降低精度并增加校正步失败风险，两者不能同时随便放大。

**步骤 4：修改设置（工作台写法）**

1. `get_plan_input(plan_id)` 取完整 GJF；
2. 只改 route 行里 `irc=(...)` 的内容（其余 `%nprocshared`、`%mem`、`%chk`、电荷/多重度、坐标、末尾空行保留）；
3. `set_plan_input(plan_id, input_text=..., notes="...")` 生成**新 plan_id**，旧批准失效；
4. `preview_plan(新 plan_id)` → `request_submission(新 plan_id)`。

常用变体（按 400 的建议）：

```text
irc=(calcfc,maxpoints=50,stepsize=10)    # 想走到更接近端点
irc=(calcfc,maxpoints=20,stepsize=15)    # 只验证 TS，想在不增点数时走长些
irc=(calcfc,maxpoints=20,stepsize=5)     # HPC 校正步不收敛时减小步长
irc=(calcfc,lqa,maxpoints=20,stepsize=10) # 用 LQA 避开校正步不收敛
irc=(calcfc,gs2,maxpoints=20,stepsize=10) # 更贵但更稳、更准
irc=(calcfc,recalc=3,maxpoints=20,stepsize=10) # 每 3 步重算 Hessian
irc=(calcfc,maxpoints=20,stepsize=10,forward)  # 只跑一个方向
```

- 只跑一侧：Gaussian 只知道“两个方向”，哪边是反应物、哪边是产物只有研究者知道（400）；需要明确方向时用 `forward`/`reverse`，必要时再用 `phase` 定义正/逆方向。只在用户确认“只需要看一侧”时才省略另一侧，并在报告中说明。
- 不要加 `cartesian`：400 明确指出那得到的是 MEP（笛卡尔坐标下的极小能量路径），不再是 IRC；除非用户明确要 MEP。
- 不要用 `tight`：400 说 IRC 的 `tight` 是收紧校正步收敛限，本来默认就容易不收敛，收紧只会让报错概率大增。
- 不要用 `maxcyc=N` 硬加校正步迭代上限：400 强烈不建议，几乎解决不了问题。
- `restart` 依赖同一 `%chk` 续算；工作台每次运行独立目录，无法用 restart 接着上一次 IRC 跑，只能加大 `maxpoints` 重跑。

**步骤 5：读结果并判断连通性**

1. `sync_run` → `parse_run` → `read_log_summary`：确认 `Normal termination`；解析器会给终止状态与 SCF 能量序列，**IRC 每侧点数、提前结束原因与端点结构仍需 `read_run_file` 读原始日志核对**。
2. 统计两侧各有多少点、是否有一侧提前结束（`PES minimum detected` 表示程序认为已到极小点附近，属正常提前结束）。
3. 看能量 vs 反应坐标：两端是否趋平；反应坐标单位是 amu^1/2 Bohr（400），TS 处为 0。
4. 检查 TS 处曲线是否平滑、起点方向是否与虚频方向一致；TS 附近尖锐/不平滑通常还是 TS 精度或级别一致性问题。
5. 把两端结构导出：从日志读端点坐标 → `add_structure` → 建普通 `opt_freq` 方案（级别与 IRC 一致）→ 确认无虚频且结构就是预期的反应物/产物。400 明确说 IRC 端点几乎不可能恰好是极小点，必须再做几何优化。
6. 端点优化后落到别的极小点：先想是不是 TS 本来就连那里；再考虑优化步长太大/Hessian 不准（用 `notrust`、`calcall`、`recalc=x`），或把 IRC 跑更长使端点更接近极小点再优化（400）。
7. 若用户只有粗略需求，可只报告“连通性成立/不成立 + 端点近似结构 + 能量差”；不要声称端点就是精确极小点。

**步骤 6：进阶用途与工作台边界**

- 每点波函数/电子结构演化：用 IRCsplit 把 IRC 输出拆成一批单点任务，批量算完得到各点 wfn/chk，再用 Multiwfn 分析（199）。工作台不能运行 IRCsplit、Multiwfn，也不能批量提交这类任务；只能建议用户本地完成，并提醒保留 IRC 输出。
- IRC 轨迹转 xyz 供 VMD 看动画/画键长曲线：GauIRC2xyz（285），同样是本地工具。
- 波函数一致性：400 提到若 IRC 首个 SCF 能量与 TS 最后一步明显不同，可用 `guess=read` 读 TS 的 chk；本工作台不支持跨运行读 chk，必要时只能把 TS+IRC 合并成一个 Link1 多步任务（按 `gaussian-multistep-link` 技能用 `set_plan_input` 写完整 GJF，用户确认后提交），否则应在报告中说明该风险。
- 400 还提到 `rcfc` 可直接读先前 freq 的 Hessian，同样依赖同一 chk，本工作台跨运行不可用。

## 输入与关键词模板

默认 `task_kind=irc` 的完整 GJF 形态（工作台补 `%nprocshared`、`%mem`、末尾空行）：

```text
%chk=irc
#p B3LYP/6-31G(d) irc=(calcfc,maxpoints=20,stepsize=10) int=ultrafine

IRC from TS: <reaction name>

0 1
<TS 坐标，原子顺序与原 TS 方案一致>
```

- 方法、基组、溶剂、色散、`int` 精度、电荷、多重度必须与 TS 方案逐一相同（400）；带 SMD 时两边都要 `scrf=(smd,solvent=...)` 且溶剂名一致。
- 工作台 route 模板已含 `int=ultrafine`；若 TS 方案为省机时改成 `int=fine`，IRC 也要改成 `int=fine`。
- 只跑单方向时把 `forward` 或 `reverse` 加在 `irc=(...)` 内，例如 `irc=(calcfc,maxpoints=30,stepsize=10,reverse)`。
- 建议先按默认 20/10 跑一次看趋势，再按需用 `set_plan_input` 放大 `maxpoints`；不要一上来就 200/5，成本高且 HPC 更易报错。

## 验收清单

- [ ] IRC 任务 `Normal termination`，附证据行号。
- [ ] 默认两侧都有路径；若只跑 `forward`/`reverse` 单侧，报告写明原因（例如另一侧已由已知 TS 或另一任务覆盖）。
- [ ] 端点结构已导出并做 `opt_freq`：无虚频，且分别落到预期的反应物与产物极小点；附端点优化运行的证据。
- [ ] TS 的虚频方向与 IRC 起始移动方向一致（虚频数值与方向已核对）。
- [ ] IRC 与 TS 的计算级别严格一致；若改过 `maxpoints`/`stepsize`/算法/LQA/GS2，报告中写明原因与影响。
- [ ] 报告给出每侧点数（或提前结束原因）、能量曲线趋势、机时是否超出用户预期。

## 常见失败与诊断

| 日志/现象 | 可能原因 | 处理 |
| --- | --- | --- |
| `Maximum number of corrector steps exceded` | HPC 校正步不收敛 | 减小 `stepsize=5`；改 `lqa`；加 `calcall` 或 `recalc=3`；或改 `gs2`（400） |
| IRC 刚走几步就正常结束 | TS 定位不准、初始结构不在 IRC 极大点 | 按步骤 1 提高 TS 精度；确认级别一致；必要时把 `stepsize` 增大到 20–30 越过 TS |
| 两侧 IRC 曲线几乎相同 | TS 偏离或波函数不一致导致方向被拉回一侧 | 同上；400 还建议让 IRC 首个 SCF 与 TS 最后一步波函数一致（`guess=read`，本工作台需 Link1） |
| 路径太短、端点离极小点还远 | `maxpoints`/`stepsize` 不够 | 加大 `maxpoints`（如 50）后重跑，或先跑长再优化端点 |
| 端点优化后不是预期极小点 | TS 真连通那里，或优化步过大/Hessian 不准 | 跑更长 IRC 复核；端点优化用 `notrust`/`calcall`/`recalc=x`（400） |
| IRC 中途 `L502` | 走路径过程中 SCF 不收敛 | 减小 `stepsize`（相邻点更近、上一点波函数是更好初猜）；按 `gaussian-scf-convergence` 技能处理；首个 SCF 失败才考虑 `guess=read`（400） |
| SMD 下 IRC 几步就停 | SMD 数值噪声 | 优化与 IRC 都改用 IEFPCM 再试（400） |
| TS 附近曲线很尖/不平滑 | TS 精度不足或级别不一致 | 提高 TS 精度、GS2/`calcall`、核对 `int`/溶剂/色散完全一致（400） |
| 日志中间某个点能量突然掉下去 | 任务还没算完，输出不完整 | 等任务正常结束后再看（400），不要用未完成日志判断 |
| 加了 `tight` 后报错更多 | IRC 校正步收敛限被收紧 | 去掉 `tight`（400） |
| 想用 restart 接着跑 | 依赖同一 `%chk` | 工作台跨运行不可用；改大 `maxpoints` 重跑 |

## 向用户报告的口径

1. **结论**：IRC 是否连通预期的反应物与产物；是否跑完整；TS 是否得到确认。
2. **证据**：IRC `run_id`、`Normal termination` 行号、每侧点数、端点优化运行号、TS 虚频数值与方向。
3. **条件**：与 TS 相同的计算级别；`maxpoints`/`stepsize`/算法（HPC/LQA/GS2）；只跑单侧时说明理由。
4. **能量信息**：端点（或端点附近点）的相对能量/曲线形状；不要在没有端点优化和统一级别时给“反应热/势垒”的最终数字。
5. **下一步与限制**：端点优化/热化学；IRC 是 0 K 质量权重最小能量路径，高温或动力学控制过程不能只靠 IRC 解释（44）；每点波函数分析需用户本地工具（199/285）。

示例口径：

> 从 TS（`run_id=…`，唯一虚频 ××× cm⁻¹）出发的 IRC 已正常结束（日志第 N 行）：正向 20 点、反向 20 点，两端能量曲线趋平；把两端结构导出做 opt freq 后，分别落到目标产物与反应物（运行号 …），均无虚频，因此该 TS 连通性成立。IRC 与 TS 同为 PBE1PBE/def2-SVP（PBE0 的 Gaussian 关键词是 PBE1PBE）+ IEFPCM 水。注意 IRC 端点是路径上的固定步长点、不是极小点，报告中的端点能量来自其后优化任务。

## 来源与延伸阅读

- [400 在Gaussian中计算IRC的方法和常见问题](http://sobereva.com/400)（Sobereva，最后更新 2026-10）
- [44 过渡态、反应路径的计算方法及相关问题](http://sobereva.com/44)（Sobereva，最后更新 2019-02）
- [199 产生Gaussian的IRC和SCAN任务每个点的波函数文件的工具：IRCsplit和SCANsplit](http://sobereva.com/199)（Sobereva，最后更新 2019-03）
- [285 将Gaussian的IRC任务输出转换为.xyz轨迹文件的工具：GauIRC2xyz](http://sobereva.com/285)（Sobereva，最后更新 2023-08）

199/285 的工具（IRCsplit、SCANsplit、GauIRC2xyz）以及 Multiwfn、VMD 都是本地/第三方程序，本工作台不能运行，只能在报告中建议用户使用。

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
