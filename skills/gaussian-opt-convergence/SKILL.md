---
id: gaussian-opt-convergence
name: 几何优化不收敛的处理
version: 1.0.0
category: 诊断
difficulty: core
task_kind: opt_freq
default_task: opt_freq
description: 优化报错 9999、NStep 超限、长时间震荡或优化后频率出虚频时，先判明是否真不收敛，再按代价从低到高调整优化设置并复核。
triggers:
  - 几何优化不收敛
  - Error termination request processed by link 9999
  - Optimization stopped. Number of steps exceeded
  - 优化跑了很久还在震荡
  - 优化完成但频率出现虚频
keywords:
  - opt
  - maxcycles
  - calcfc
  - calcall
  - recalc
  - gdiis
  - maxstep
  - notrust
  - int=ultrafine
requires_tools:
  - project_state
  - list_runs
  - read_run_file
  - read_log_summary
  - sync_run
  - parse_run
  - get_plan_input
  - set_plan_input
  - preview_plan
  - create_plan
  - add_structure
  - request_submission
required_inputs:
  - structure_id
  - method
  - basis
  - charge
  - multiplicity
acceptance:
  - 日志出现 Optimization completed，且最后一步四项收敛判据均低于默认阈值
  - 频率任务无虚频；若保留小虚频，必须说明来源与处理方式
  - 报告中写清是否改过优化关键词、收敛限或计算级别，以及最终几何证据行号
steps:
  - 读原始日志确认是步数超限、震荡、SCF 失败还是几何/对称性问题
  - 按 164 的推荐顺序逐级调整优化设置（先低成本项）
  - 用完整 GJF 原文走 set_plan_input 建立新修订并重新预检
  - 提交后读日志核对 Optimization completed 与四项收敛判据
sources:
  - id: 164
    title: 量子化学计算中帮助几何优化收敛的常用方法
    url: http://sobereva.com/164
  - id: 278
    title: Gaussian中几何优化收敛后Freq时出现NO或虚频的原因和解决方法
    url: http://sobereva.com/278
  - id: 61
    title: 解决SCF不收敛问题的方法
    url: http://sobereva.com/61
  - id: 404
    title: 在Gaussian中做限制性优化的方法
    url: http://sobereva.com/404
updated: 2026-11-21
---

# 几何优化不收敛的处理

## 什么时候用

用户报告或日志显示以下任一情况时启用本技能：

- 作业以 `Error termination request processed by link 9999.` 结束；
- 日志出现 `Optimization stopped. -- Number of steps exceeded, NStep= ...`；
- 优化跑了几百步仍在震荡（能量/受力/位移曲线来回波动），或耗时远超预期；
- 优化任务结束但后续频率任务出现 `NO` 或虚频，怀疑几何并未真正收敛到极小点。

## 不适用与转交

| 现象 | 转交技能 |
| --- | --- |
| 某一步 SCF 不收敛导致优化中断（日志有 `Convergence failure` / SCF 能量不降） | `gaussian-scf-convergence` |
| 只在加 SMD 溶剂模型时难收敛、频率出假虚频 | `gaussian-solvation` |
| 用户目标是找过渡态而不是极小点 | `gaussian-ts-search` |
| 虚频来自频率校正因子/热化学口径，而非几何 | `gaussian-freq-thermo` |
| 优化方向本身违背化学直觉（断错键、质子飞走） | 先查初始结构、电荷/多重度、泛函/基组，属于建模问题，不是收敛技巧问题 |

## 前置信息

1. `project_state` / `list_runs` 找到运行，确认 `run_id`、是否已 `sync_run`。
2. `read_run_file(run_id, role="log", start_line=1, max_lines=200)` 读日志开头，确认任务类型、route、电荷/多重度。
3. 读日志尾部与失败点附近，记录：
   - 失败原因（步数超限、SCF 失败、坐标错误、内存不足）；
   - 最后一步的 `Maximum Force` / `RMS Force` / `Maximum Displacement` / `RMS Displacement` 与默认收敛限的差距；
   - 能量曲线是否还有整体下降趋势（若还有趋势，先续算/加步数，而不是换关键词）。
4. 未经用户确认的关键词（泛函、基组、溶剂、收敛限）不得静默更改；改计算级别必须用户同意。

## 标准流程

### 第 0 步：判断是不是“真的”不收敛

Gaussian 默认几何优化收敛判据（四项同时满足）：

| 量 | 阈值（a.u.） |
| --- | --- |
| Maximum Force | < 4.5×10⁻⁴ |
| RMS Force | < 3.0×10⁻⁴ |
| Maximum Displacement | < 1.8×10⁻³ |
| RMS Displacement | < 1.2×10⁻³ |

另外，受力小于阈值 100 倍时，即使位移未达标也算收敛（柔性大分子常见）。

- 若日志显示 `Optimization completed`：已经收敛，不要再“修”。后续虚频问题按 `gaussian-freq-thermo` 处理。
- 若最后一步受力/位移仍远大于阈值且曲线无下降趋势：判定震荡，进入第 1 步。
- 若曲线仍在整体下降、只是步数用尽：优先续算（增加步数上限）或从最后一步几何重启，而不是显著改变优化策略。

### 第 1 步：按“代价从低到高”的推荐顺序处理震荡

这是给初学者的默认决策树（来自 164 的推荐顺序，已按 G16 现状调整）：

1. **DFT 积分精度**：G16 起 `int=ultrafine` 已是默认，先看 route 里是否被显式改成更低精度（如 `int=fine`）；
   若用户自己加了低精度设置，去掉或改为 `ultrafine`。
2. **溶剂模型**：若用了 SMD 做 `opt freq`，改用 `scrf=(pcm,solvent=...)`（IEFPCM）；没有溶剂必要则先气相优化。
3. **小体系**：`opt=calcall`（每步精确 Hessian；原文建议小体系——十几个原子量级——才值得，更大体系用 `recalc`）。
4. **一般体系**：`opt=recalc=3` 或 `opt=recalc=5`（G16 新关键词，每 n 步精确算一次 Hessian，兼顾成本）。
5. **大体系/弱相互作用/柔性分子优先**：`opt=gdiis`。
6. **仍震荡**：`opt=(gdiis,maxstep=3,notrust)`，maxstep 可在 3~5 之间试。
7. **确实不需要高精度结构**：`opt=loose`（最后手段；之后做频率更易出虚频，需在报告中说明）。

不要做的事：

- 只把 `maxcycles` 从 100 改成 500/1000 就重跑。多数情况下震荡早已发生，加步数只会浪费机时。
  只有当“初始结构离目标较远 + 小体系 + 曲线仍有下降趋势”时才值得加步数。
- 一次性叠加所有关键词。每轮只改一个因素，便于归因和向用户解释。
- 对明明已经收敛的结果反复重算。

### 第 2 步：从日志/几何层面处理

- **对称性假象**：初猜对称性过高而真实极小点不对称时，优化会卡住或收敛后出虚频。
  取初始结构人为扰动（例如某个二面角扭转几度）后重算；反之，若体系真的高对称且在逐渐变对称，
  可在建模软件中按最高点群对称化后重算，必要时 route 加 `symm=loose`。
- **坐标系问题**：出现坐标变换/二面角定义错误（例如四个原子共线导致二面角无法定义）时，
  route 加 `opt=cartesian`；团簇体系用笛卡尔坐标通常更稳。环状/单分子体系默认的冗余内坐标通常最好。
- **弱相互作用/氢键体系**：用 `opt=modredundant` 显式补键长项帮助收敛（见下文模板；本工作台
  `create_plan` 没有 `extra_modredundant` 入口，这类行只能连同完整 route 一起走 `set_plan_input`）。
  注意这只是优化辅助项，不影响最终能量。
- **重启结构**：若优化已大幅接近极小点但步数用尽，取日志中能量/受力最低的几何重新优化，
  比“换方法从头算”更省。本工作台每次运行在独立远端目录，**不能直接用 `geom=check/readfc` 续算旧 chk**；
  正确做法是用 `read_run_file` 读出最后一个 `Standard orientation`/`Input orientation` 块的坐标，
  整理成 XYZ 后用 `add_structure` 建新结构，再 `create_plan`；核对原子顺序、电荷、多重度。
- **初始结构不合理**：若优化朝明显错误方向走（断键、质子转移、配体脱落），先修结构/电子态/建模，
  不要用收敛技巧硬压。

### 第 3 步：在工作台里落实修改

程序表单生成的 route 已含 `opt=(maxcycles=100)` 等任务关键词。要改优化关键词时**不要**在
`extra_route` 里再写一个 `opt=`（route 会出现重复 `opt` 关键字，行为不可控）。正确做法：

1. `get_plan_input(plan_id)` 取完整 GJF 原文；
2. 只改 route 行中 `opt=(...)` 部分（保留 `%nprocshared`、`%mem`、`%chk`、电荷/多重度、坐标与末尾空行）；
3. `set_plan_input(plan_id, input_text=..., notes="opt=gdiis 帮助收敛（sobereva 164）")` 生成新修订，
   记下**新的 plan_id**；
4. `preview_plan(新 plan_id)`，确认无阻断项（尤其电荷/多重度与结构一致、nproc/mem 未超限）；
5. `request_submission(新 plan_id)` 交给用户本人批准；旧方案的批准已失效，绝不能复用旧快照。

若只是提高步数上限，可保留 `task_kind=opt_freq` 并只把 `maxcycles=100` 改为更大值（例如 200~300），
其余不变。

### 第 4 步：复核

`sync_run` → `parse_run` → `read_log_summary`，逐条核对：

- `Normal termination`；
- `Optimization completed`，四项收敛判据在日志中均达标（记录证据行号）；
- 频率任务：虚频个数为 0（或按 `gaussian-freq-thermo` 的规则解释小虚频）；
- 最终能量与上一轮相比合理（同级别下变化小；若改了方法/基组则不可直接比）。

## 输入与关键词模板

推荐按顺序尝试的 route 片段（其余部分沿用当前方案；一次只改一个因素）：

```text
#p B3LYP/6-31G(d) opt=(maxcycles=200) freq int=ultrafine
#p B3LYP/6-31G(d) opt=(calcall,maxcycles=200) freq int=ultrafine
#p B3LYP/6-31G(d) opt=(recalc=3,maxcycles=200) freq int=ultrafine
#p B3LYP/6-31G(d) opt=(gdiis,maxcycles=200) freq int=ultrafine
#p B3LYP/6-31G(d) opt=(gdiis,maxstep=3,notrust,maxcycles=200) freq int=ultrafine
#p B3LYP/6-31G(d) opt=cartesian freq int=ultrafine
```

找过渡态时不要套用本技能的极小点关键词（应使用 `opt=(ts,calcfc,noeigentest)`，见 ts 技能）。

弱相互作用/氢键体系补冗余坐标帮助收敛：route 用 `opt=modredundant`，坐标区之后空一行写原子对：

```text
3 7
12 14
8 22
```

注意区分：裸原子对 `3 7` 是**添加**冗余坐标（帮助收敛，不冻结）；写成 `B 3 7 F` 才是**冻结**该键长
（限制性优化，会改变极小点定义，虚频和能量解释都不同，必须经用户确认）。本工作台 `create_plan`
没有 `extra_modredundant` 入口，所以这类行必须用 `get_plan_input` 取原文、把 ModRedundant 行插到
坐标区之后、再用 `set_plan_input` 生成新修订（工作台会按原样保留完整 GJF）。

route 写法约束（本工作台）：

- `extra_route` 只能单行、不能含 `#`；
- 方法/基组不能带空格，特殊基组/方法用 `set_plan_input` 写完整 GJF；
- 改过 route 后必须重新 `preview_plan`；
- 输入末尾空行、`%chk` 等由工作台处理，手工改写时保留原有约定。

## 验收清单

- [ ] 日志有 `Optimization completed`，且 `Maximum Force`、`RMS Force`、`Maximum Displacement`、
      `RMS Displacement` 四项达到默认阈值（或明确记录采用了更严/更松的收敛限），附行号。
- [ ] 任务为 `opt freq` 时，虚频数为 0；若有虚频，已按频率技能判定是软模式/真虚频/几何未收敛。
- [ ] 若改过计算级别、收敛限、溶剂模型或 Hessian 策略，在结果报告中明确写出（不能只写最终能量）。
- [ ] 重新预检无阻断问题，实际提交的快照与用户批准的快照一致。

## 常见失败与诊断

| 日志信号 | 可能原因 | 处理 |
| --- | --- | --- |
| `link 9999` + `NStep exceeded` | 步数上限 / 震荡 | 先看曲线趋势：有下降趋势→加 maxcycles；震荡→第 1 步决策树 |
| `Convergence failure -- run terminated` 且伴随 SCF 能量异常 | SCF 不收敛 | 转 `gaussian-scf-convergence` |
| `Error in internal coordinate system` / 坐标变换失败 | 冗余内坐标定义退化 | `opt=cartesian`，或重建初始结构 |
| 优化后 freq 出现多个虚频 | 几何未收敛/对称性假象/溶剂 SMD 噪声 | 收紧收敛限重优化；`opt freq` 改用 IEFPCM；检查是否错把 TS 当极小点 |
| 优化后 freq 仅 1 个很小的虚频（大小只是线索，699 示例 9.8i、27.3i cm⁻¹，普遍 <50 但无统一阈值） | 低频软模式/数值噪声/几何仍不精确 | 按 `gaussian-freq-thermo` 的原因分诊，不要只凭大小放过；不要盲目继续“优化到没有虚频” |
| 输出显示 `Optimization completed` 但受力看似未达标 | 可能触发了“受力 100 倍 + 位移”例外 | 以日志明确结论为准，必要时记录判据数值 |
| 大体系每步都很慢 | calcall/recalc 代价高 | 优先 gdiis/maxstep/notrust；只在必要时 recalc=5 |
| 加 SMD 后优化难收敛且频率假虚频 | SMD 势能面数值噪声 | 优化用 IEFPCM 或气相，单点再用 SMD |

## 向用户报告的口径

建议按下面顺序回复（简洁）：

1. **结论**：是否真不收敛，属于哪类（步数/震荡/SCF/几何）。
2. **证据**：日志行号 + 最后一步四项判据（或失败信息）。
3. **做了什么**：改了哪些关键词/结构，为什么选它（引用 sobereva 164 的建议顺序）。
4. **下一步**：新的作业号/方案号；预计机时；需要用户确认的计算级别变化。
5. **风险**：例如 `opt=loose` 会降低结构精度、可能引入虚频；`calcall` 很贵。

示例：

> 上一轮优化在第 100 步触发 link 9999，最后一步 Maximum Force=1.2×10⁻³、RMS Force=6.8×10⁻⁴，
> 能量曲线在最后 20 步来回波动（gaussian.log 第 812–835 行），判定为震荡而非“步数不够”。
> 按 sobereva 164 的顺序，先用 `opt=(gdiis,maxstep=3,notrust)` 重建方案（plan …），预检通过，
> 需要你批准后提交。若仍不收敛，下一步考虑 `recalc=3`，机时约为当前的 2–3 倍。

## 来源与延伸阅读

- [164 量子化学计算中帮助几何优化收敛的常用方法](http://sobereva.com/164)（Sobereva，最后更新 2025-12）
- [278 Gaussian中几何优化收敛后Freq时出现NO或虚频的原因和解决方法](http://sobereva.com/278)
- [61 解决SCF不收敛问题的方法](http://sobereva.com/61)
- [404 在Gaussian中做限制性优化的方法](http://sobereva.com/404)

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
