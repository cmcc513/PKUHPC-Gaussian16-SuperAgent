---
id: gaussian-scf-convergence
name: SCF不收敛的诊断与处理
version: 1.0.0
category: 诊断
difficulty: core
task_kind: ""
default_task: ""
description: 日志出现 Convergence failure、L502 或 SCF has not converged 时，先排除建模与输入错误，再按代价从低到高调整 SCF 设置，并判定能否放宽收敛限继续后续任务。
triggers:
  - SCF不收敛
  - Convergence failure -- run terminated
  - L502 报错
  - SCF Done 没出现
  - 能量和密度矩阵一直在震荡
  - SCF has not converged
keywords:
  - scf
  - scf=xqc
  - scf=vshift
  - guess=mix
  - scf=conver
  - novaracc
  - noincfock
  - stable
  - iop(7/127=-99)
  - iop(8/117=-99)
requires_tools:
  - project_state
  - list_runs
  - read_run_file
  - read_log_summary
  - parse_run
  - sync_run
  - add_structure
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
required_inputs:
  - 失败运行的 run_id 或日志片段
  - structure_id
  - method
  - basis
  - charge
  - multiplicity
  - 已尝试过的 SCF 关键词与结果
acceptance:
  - 最终日志中每个 SCF 都收敛到所设收敛限，有 SCF Done，且没有 Convergence failure 或 SCF has not converged 报错
  - 若用了 SCF=XQC/QC、SCF=conver 放宽收敛限或 IOp 关闭收敛检查，报告中写明关键词、理由与精度风险
  - 若任务含几何优化，最后一步 SCF 收敛且 Optimization completed；若含频率，结果未受 SCF 精度拖累
  - 修改后的方案已重新 preview_plan 通过，实际提交快照与用户批准的一致
steps:
  - 读原始日志定位失败模块，确认最后是否有 SCF Done，并用迭代表判断是震荡还是仍在下行
  - 先排除原子太近、结构严重变形、自旋多重度错误、基组/赝势或电荷写错等建模问题
  - 按 61 的代价顺序逐级调整 SCF 设置，每轮只改一个因素，需要 IOp 或降低收敛限时按 625 写完整 GJF
  - preview_plan → request_submission，复核时只认最终日志的 SCF 收敛证据并区分“预优化/定性结果”
sources:
  - id: 61
    title: 解决SCF不收敛问题的方法
    url: http://sobereva.com/61
  - id: 625
    title: 令Gaussian 16中SCF未收敛到默认收敛限也能继续做后续计算的方法
    url: http://sobereva.com/625
  - id: 474
    title: 详谈使用Gaussian做势能面扫描
    url: http://sobereva.com/474
updated: 2026-11-21
---

# SCF不收敛的诊断与处理

## 什么时候用

出现下列任一信号时启用本技能：

- 日志有 `Convergence failure -- run terminated.`、`Convergence criterion not met`，或 `Error termination via Lnk1e in ...l502.exe`；
- SCF 迭代到上限仍未出现 `SCF Done`，能量、`MaxDP`、`RMSDP` 来回震荡；
- Gaussian 16 在几何优化、频率、TDDFT、双杂化或后 HF 任务里报 `SCF has not converged.  Gradients and post-SCF results would be GARBAGE!!` 后中止；
- 用户想“把收敛限放宽一点先算出来”，问能不能继续做 opt/freq（625 的场景）。

默认策略：**先确认这是真 SCF 病，而不是结构/电荷/多重度/关键词写错**；确认后从几乎不增加耗时的关键词开始，一次只改一个因素，逐级加码。SCF 不收敛从来不是单一关键词能保证解决的（61 明确说明没有 100% 的做法）。

## 不适用与转交

| 现象 | 去向 |
| --- | --- |
| SCF 正常但优化步数超限、link 9999、震荡 | `gaussian-opt-convergence` |
| SCF 正常但频率有虚频、热化学口径问题 | `gaussian-freq-thermo` |
| 找 TS 本身失败（收敛到别的驻点、多虚频） | `gaussian-ts-search` |
| 因外电场过大、镧系小核赝势、大弥散基组导致难收敛 | 本技能处理 SCF 技巧；同时按 `gaussian-method-basis` / `gaussian-solvation` 核对级别选择是否合理 |
| 结构搭错（原子重叠、缺氢、断键未饱和）、电荷/多重度错 | 先修结构与电子态，这不是 SCF 技巧能救的 |
| Gaussian 环境、磁盘、内存、权限问题 | `gaussian-install-env`；不要把运行环境故障当 SCF 问题 |

## 前置信息

1. `project_state` / `list_runs` 找到失败运行，`sync_run` 后读日志。
2. `read_run_file(run_id, role="log", start_line=1, max_lines=120)` 确认 route：方法、基组、`SCF=`、`int=`、`guess=`、溶剂、`#p` 是否还在（61 强调必须用 `#P` 才能看到每一轮 `Delta-E`、`MaxDP`、`RMSDP`；本工作台 route 默认是 `#p`，但要确认没被改成 `#`）。
3. 读失败点前后：最后一次 `SCF Done` 与能量、迭代轮数、收敛限提示、失败模块（L502/L508/L701/L801）、失败发生在单点还是优化的第几步、是否伴随 `SCF has not converged`。
4. `read_log_summary` / `parse_run` 先拿索引（SCF 收敛标志、能量序列、行号），但交付前必须回原始日志核对。
5. 问用户：任务的最终目的（单点、opt、freq、TDDFT、后 HF）、机时预算、能不能换级别或换初猜；用户若要求“先算出来再说”，先按第 4 步说明风险，不能默认答应。
6. 做建模核查（61 的检查表）：原子间距离是否过近、结构是否严重偏离平衡、是否缺氢/截断键未饱和、过渡金属体系的自旋多重度是否符合实际基态、是否写了 `gen` 却没给赝势、自定义基组是否漏原子、净电荷是否合理、外电场是否过大。

## 标准流程

### 第 0 步：定位失败类型，别把问题认错

- `Convergence failure -- run terminated.` + `Error termination via Lnk1e in ...l502.exe`：典型 SCF 未收敛（61）。另外 61 提到从 G16 B.01 起有的情形只提示 `Convergence criterion not met` 而不中断；但涉及导数或后 SCF 的任务会因 625 的收敛精度检查报错中止。无论日志怎么写，**只要最终没达到收敛限，就不能把能量当结果**。
- 报 `SCF has not converged.  Gradients and post-SCF results would be GARBAGE!!`：这是 G16 的收敛精度检查，因为 SCF 没到默认收敛限（`conver=8`）而拒绝继续算导数/后 SCF（625），见第 4 步。
- 失败模块是 `l701`/`l801` 且提示 SCF 未收敛：同样是 625 的检查，不是积分或内存坏。
- SCF 正常但几何优化失败：转 `gaussian-opt-convergence`，不要在这里调 SCF 关键词。
- 看迭代表判断类型：能量稳步下降但步数用尽 → 才考虑加迭代上限；锯齿状震荡 → 展宽/能级移动/阻尼类；随机式波动 → 积分精度、积分格点、波函数初猜；后期突然跳到另一个能量 → 可能是波函数落到另一个电子态（经验判断，需用 `stable`/`stable=opt` 验证，61/625 未直接覆盖此情形）。

### 第 1 步：先排除建模与输入错误（成本最低）

按 61 列的常见根因逐条核对，命中任何一条先修结构/输入，不要加 SCF 关键词硬压：

1. 某些原子间距离太近；
2. 结构相对真实结构严重变形，电子结构诡异；
3. 结构本身异想天开（缺氢、簇模型截断键未饱和等）；
4. 过渡金属配合物自旋多重度设得不符合实际基态（非基态往往更难收敛）；
5. 关键词硬伤：赝势基组只写 `gen` 没给赝势、自定义基组漏元素、电荷根本不对；
6. 外电场过大（过大的电场甚至会让电子脱离体系，根本不可能收敛）。

### 第 2 步：低代价关键词（每轮只改一个，走 set_plan_input 改 route）

以下均来自 61，顺序大致就是推荐优先级：

1. 明尼苏达系列泛函（M06、M06-2X 等）：积分格点用 `int=ultrafine`（G16 已默认）；先检查 route 是否被降成 `int=fine`。
2. 基组含弥散函数时不收敛：`SCF=NoVarAcc`，避免程序初期自动降低积分精度（61）。
3. `int=acc2e=12` 提高积分精度（G16 已默认），对大量弥散函数的大体系更可能奏效。
4. `SCF=noincfock` 关闭 Incremental Fock；大量弥散函数的中大体系可三管齐下：`SCF(novaracc,noincfock) int=acc2e=12`。
5. `SCF=vshift=x`：提升虚轨道能量，x 一般 300~500（Vshift=n 表示提升 n×0.001 hartree，61 第 3.3 节）；只影响收敛过程、不影响最终能量与轨道能级；HOMO-LUMO 能隙小、含过渡金属体系值得试。
6. `SCF=noDIIS`：极个别情况下 DIIS 反而导致不收敛，可尝试关闭。阻尼方面，Gaussian 在迭代初期默认就会使用动态阻尼（61 第 3.1 节），这是默认行为、不是需要用户额外打开的关键词，通常不必手动干预。
7. `SCF=Fermi`：温度展宽/分数占据，默认关闭，可与 DIIS、阻尼合用（61）。
8. `SCF=maxcyc=N`（等价 `scfcyc=N`）：仅当迭代趋势逐渐减小、预感继续迭代能收敛时才有意义；61 强调 **>99% 情况下把 N 设大是白费机时**，唯一常见例外是用小核赝势的镧系/锕系配合物。
9. `SCF=conver=N`：密度矩阵 RMS 收敛限 1E−N，最大密度变化与能量收敛限 1E(−N+2)；单点 HF/半经验/CASSCF/DFT（双杂化除外）可放宽到 `conver=6`；**几何优化、振动分析不建议降低**。注意 Gaussian 初期常自动降精度算积分，此时 `conver=N` 实际不生效，要同时写 `novaracc`；G16 里放宽后做 opt/freq 等任务还必须按 625 加 IOp，见第 4 步。

### 第 3 步：初猜、电子态与几何（注意本工作台的 chk 边界）

61 推荐的手段还有：

- `guess=huckel`（扩展 Hückel）、`guess=INDO`、`guess=core` 切换初猜；默认是 Harris 泛函 DFT 初猜；
- 轻微改变几何（缩短/伸长键长、改键角）后得到收敛波函数再作初猜；
- 开壳层体系：先试非限制性 U，`RO` 比 U 难收敛得多（61）；也可先算闭壳层离子或少电子态；
- 溶剂下不收敛：换其它溶剂、气相或其它溶剂模型，用其收敛波函数作初猜；
- 换泛函：61 的经验是含过渡金属体系里 HF 成分越高的泛函通常越容易收敛，且 M06-2X 难收敛时可先试 B3LYP、再用其收敛波函数作初猜；这是统计经验、与具体体系有关，不能当普适规则（61）；
- 换小基组/去掉弥散：小基组更容易收敛，可用于给大基组提供初猜；基组差太远（如 STO-3G 对 def2-TZVP）意义不大；
- 破坏对称性初猜：`guess=mix`，必要时配 `stable=opt` 检测并优化到更稳定波函数（474 的对称破缺计算示例；弛豫扫描/断键类问题常用）。

**工作台边界（必须如实告诉用户）**：上述“用某级别收敛的波函数作初猜”依赖 `%chk`。本工作台每次运行在远端独立目录，**不支持跨运行 `%chk` 续算**，因此不能直接 `guess=read` 旧运行的结果。可选路径只有两条：

1. 把低级别任务和目标任务写成同一个多步 Link1 输入（同一运行内 `%chk` 可读），走 `set_plan_input` 写完整 GJF，并让用户确认 `%chk` 路径与命名；这属于高级写法，必须在报告中说明；
2. 放弃读波函数，改用不依赖旧 chk 的方案（`guess=mix`、`stable=opt`、`vshift`、`Fermi`、换 U/换泛函等）。

绝不能声称“读取了上一轮波函数”而实际没读。

### 第 4 步：高风险手段与 G16 收敛限覆盖（只在必要时）

- `SCF=XQC`：G16 用 `MaxConventionalCycles=N` 控制常规迭代多少轮不收敛才转 QC，N 默认 32（61）。
- `SCF=QC`：61 强烈不建议轻易使用——每轮耗时数倍、可能收敛到不稳定的波函数（建议同时 `stable`），仍可能报 L508 失败，等于白花时间。用之前必须把前面的低成本方法都认真试过。
- `stable` / `stable=opt`：检查（并优化）波函数稳定性；用 QC 时建议加（61），对称破缺场景常用（474）。
- 625 的关键：G16 对几何优化、频率等导数任务，以及 TDDFT、双杂化、后 HF 等会经过 Link 701/801 的任务，若 SCF 没达到默认收敛限就报错中止。可用 **官方 IOp 手册未记载**的 `IOp(7/127=-99)`（Link 701 任务）和 `IOp(8/117=-99)`（Link 801 任务）关闭检查；任何比 −100 更正的值都可以。示例：`# B3LYP/6-31G* SCF=conver=6 opt IOp(7/127=-99)`；若要让收敛限真实生效还要 `novaracc`，写成 `SCF(conver=6,novaracc)`。
- 625 的使用纪律：`SCF=conver=6` 的优化**只能当预优化**，最终结构必须在默认收敛限下重算；文章只声明对其用过的 G16 A.03/B.01/C.01 适用，将来版本不一定；且这些 IOp 没有任何官方文档，属于非常规手段。
- `IOp(5/13=1)`：61 附录专门批判的做法，等于对不收敛视而不见，**不要用**，也不要在报告里推荐。

### 第 5 步：在工作台落实修改

1. `get_plan_input(plan_id)` 取完整 GJF；
2. 只改 route 行（保留 `%nprocshared`、`%mem`、`%chk`、电荷/多重度、坐标与末尾空行），例如把 `opt=(maxcycles=100)` 后面加上 `SCF(novaracc,noincfock)`；**不要用 `extra_route` 再叠一个 `SCF=`**；
3. `set_plan_input(plan_id, input_text=..., notes="... 依据 sobereva 61")` 生成新修订，记下新 plan_id；
4. `preview_plan(新 plan_id)` 确认无阻断（预检不会检查 SCF 收敛，这个判断只能自己做）；
5. 把风险点明确告诉用户后 `request_submission`，由用户本人批准。

### 第 6 步：复核（不能只看 Normal termination）

`sync_run` → `parse_run` / `read_log_summary`：

- 每个任务步骤都有正常 `SCF Done`，最后一次 SCF 收敛；迭代末段可回原始日志确认 `Delta-E`/`MaxDP`/`RMSDP`；
- 无 `Convergence failure`、无 `SCF has not converged`、无 L502/L508；
- 若任务含优化：`Optimization completed`；若含频率：无因 SCF 造成的异常；
- 若这一轮用了放宽收敛限、QC/XQC 或 IOp 覆盖，结果只能按“预优化/定性”交付，并给出后续在默认收敛限下重算的方案；
- 与历史结果比较时，只有收敛限、方法、基组、溶剂等全部一致才可比。

**必须阻断交付的情况**（宁可回报“不能交付”，也不要给数字）：

- 最终日志的 SCF 没收敛到所设收敛限（哪怕日志以 `Normal termination` 结束）；
- 用了 625 的 IOp 覆盖或 `SCF=conver` 放宽，但没有在报告里标注、也没有安排默认收敛限下的重算；
- 频率任务伴随 SCF 未收敛，或虚频与能量明显不可信；
- 用户明确要求“先算出来再说”、不接受预优化标注却要正式结果。

## 输入与关键词模板

按顺序尝试的 route 片段（以 opt 任务为例，其他任务替换任务关键词；一次只加一个因素）：

```text
#p B3LYP/6-31G(d) opt=(maxcycles=100) SCF(novaracc,noincfock) int=acc2e=12
#p B3LYP/6-31G(d) opt=(maxcycles=100) SCF=vshift=300
#p B3LYP/6-31G(d) opt=(maxcycles=100) SCF=noDIIS
#p B3LYP/6-31G(d) opt=(maxcycles=100) SCF=Fermi
#p B3LYP/6-31G(d) opt=(maxcycles=100) SCF=maxcyc=200
#p B3LYP/6-31G(d) opt=(maxcycles=100) SCF=XQC
```

初猜与稳定性（单点任务；opt/freq 里同样适用）：

```text
#p B3LYP/6-31G(d) guess=huckel
#p B3LYP/6-31G(d) guess=mix stable=opt
#p UB3LYP/6-31G(d) guess=mix stable=opt
```

G16 收敛限覆盖（625，仅预优化/定性用；正式结果必须在默认收敛限下重算）：

```text
#p B3LYP/6-31G(d) opt=(maxcycles=100) SCF(conver=6,novaracc) IOp(7/127=-99)
#p B3LYP/6-31G(d) TD(nstates=10,root=1) SCF(conver=6,novaracc) IOp(8/117=-99)
```

## 验收清单

- [ ] 最终日志每个 SCF 都收敛到所设收敛限，有 `SCF Done`，无 `Convergence failure` / `SCF has not converged`，报告附关键行号。
- [ ] 若用了 `SCF=conver` 放宽、`SCF=XQC/QC` 或 `IOp(7/127=-99)` / `IOp(8/117=-99)`，报告中写明关键词、理由、精度风险，并声明该结果是预优化/定性结果。
- [ ] 优化类任务：最后一步 SCF 收敛且 `Optimization completed`；频率类任务：无因 SCF 精度导致的异常。
- [ ] 修改过的方案重新 `preview_plan` 通过，实际提交快照与用户批准一致（旧 plan_id 与旧批准作废）。
- [ ] 没有用 `IOp(5/13=1)`；没有在对话里声称读取过未实际读取的 chk 波函数。

## 常见失败与诊断

| 日志信号 | 可能原因 | 处理 |
| --- | --- | --- |
| `Convergence failure -- run terminated.` + l502 | SCF 迭代到上限未收敛 | 按第 2 步顺序，先 `SCF(novaracc,noincfock)`、`vshift`、`Fermi`；不要先加大 maxcyc |
| 能量锯齿震荡、MaxDP 大幅摆动 | 轨道混合过量/近简并 | `vshift=300~500`、`SCF=Fermi`、`noDIIS`；检查多重度与对称性 |
| 能量随机式波动、后期才收敛不了 | 积分精度/格点/初猜 | `novaracc`、`noincfock`、`int=acc2e=12`；明尼苏达泛函查 `int=ultrafine` |
| 报 `SCF has not converged. Gradients and post-SCF results would be GARBAGE!!` | SCF 没到 `conver=8`，G16 拒绝算导数/后 SCF | 要么把 SCF 收敛到默认限，要么按 625 加 IOp 且只当预优化 |
| 日志有 `Convergence criterion not met` 但任务继续 | 版本差异或用了 IOp 覆盖 | 不能交付；回日志确认最后一次 SCF 是否真的达标 |
| 优化第一步就 SCF 失败 | 初始结构远离极小点、电子结构复杂 | 先 `SCF(conver=6,novaracc)+IOp(7/127=-99)` 粗优化，再回默认收敛限严格优化 |
| RO 计算死活不收敛 | 限制性开壳层比 U 难收敛得多 | 改 U（61）；确认多重度与自旋态 |
| 加弥散/大基组后难收敛 | 弥散函数与 Fock 构建近似 | 三管齐下或先小基组/去弥散，再作初猜（受 chk 边界限制时按第 3 步处理） |
| `SCF=QC` 跑了很久还报 L508 | QC 本身可能不收敛且很贵 | 不要反复尝试 QC；回到低成本方案或换方法/程序（61 第 18 条） |

## 向用户报告的口径

先结论、再依据、再下一步，示例：

> 这个作业在几何优化第 3 步 SCF 未收敛（gaussian.log 行 812 附近有 `Convergence failure -- run terminated.`，
> 最后一次 `SCF Done` 停在行 798，之后 128 轮能量锯齿震荡）。我按 61 的顺序加 `SCF=vshift=300` 重建了方案
> （plan …），预检通过，需要你批准后重跑。预检不会检查 SCF 收敛，这一项只能看新日志确认。
> 如果仍不收敛，下一步考虑 `SCF=Fermi` 或先粗优化再回默认收敛限——但若走后者，得到的只是预优化结构，
> 最终结果必须在默认 `conver=8` 下重算，这个风险需要你确认。

报告必须包含：

1. **诊断**：失败模块、发生位置（单点/第几步优化）、最后一次 SCF 状态与能量趋势；
2. **依据**：日志行号 + `Delta-E`/`MaxDP`/`RMSDP` 或报错原文（短引用即可）；
3. **做过什么**：按 61 加了哪些设置、为什么选它、哪一轮效果如何；
4. **收敛结论**：最终 SCF 是否达标；若用了 625 的 IOp 或放宽收敛限，明确标注“预优化/定性”，并给出重算方案；
5. **风险与下一步**：新 plan_id、预计机时、需要用户确认的级别/收敛限变化。

## 来源与延伸阅读

- [61 解决SCF不收敛问题的方法](http://sobereva.com/61)（Sobereva，最后更新 2025-03）
- [625 令Gaussian 16中SCF未收敛到默认收敛限也能继续做后续计算的方法](http://sobereva.com/625)（Sobereva，2021-11）
- [474 详谈使用Gaussian做势能面扫描](http://sobereva.com/474)（Sobereva，2019-04）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
