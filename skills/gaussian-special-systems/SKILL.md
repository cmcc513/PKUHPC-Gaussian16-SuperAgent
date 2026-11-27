---
id: gaussian-special-systems
name: 重元素与开壳层体系
version: 1.0.0
category: 决策
difficulty: advanced
task_kind: ""
default_task: ""
description: 镧系/过渡金属配合物、双自由基、多参考、旋轨耦合与势能面交叉等特殊体系，提交前确认自旋态、电荷、赝势与能力边界，并判断何时转交专家。
triggers:
  - 镧系/稀土/锕系配合物
  - 过渡金属配合物
  - 多重度/自旋态怎么选
  - 双自由基/自旋极化单重态
  - 旋轨耦合 SOC
  - 势能面交叉/MECP
keywords:
  - multiplicity
  - UDFT
  - guess=mix
  - stable=opt
  - CASSCF
  - genecp
  - SDD
  - MWB
  - DKH2
  - SOC
  - MECP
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
  - compare_runs
required_inputs:
  - structure_id
  - charge
  - multiplicity 候选（每个候选自旋态）
  - 元素组成与配位数
  - 目标性质
  - 赝势/基组方案
acceptance:
  - 电荷、多重度、氧化态与自旋态已与用户逐项确认，并在报告中写明
  - 任务 Normal termination 且 SCF 收敛；镧系/锕系体系已检查波函数稳定性或说明未做原因
  - 赝势/基组的大核或小核、赝化电子数与计算目标匹配并写清
  - 报告明确写出近似与限制，以及工作台未完成、需外部工具或专家处理的部分
steps:
  - 判断体系类别与能力边界，列出必须向用户确认的电子态与结构信息
  - 与用户确认电荷、多重度/自旋态、配位数、赝势基组与成本后再建方案
  - 需要 genecp、混合基组、CASSCF、Link1 时走 get_plan_input/set_plan_input 写完整 GJF
  - preview_plan 预检后 request_submission，由用户批准；多自旋态分别建方案比较
  - 读日志核对终止、SCF、稳定性与自旋污染，写清近似和不能做的部分
sources:
  - id: 581
    title: 使用Gaussian做镧系金属配合物的量子化学计算
    url: http://sobereva.com/581
  - id: 264
    title: CASSCF计算双自由基以及双自由基特征的计算
    url: http://sobereva.com/264
  - id: 411
    title: 使用Gaussian+PySOC在TDDFT下计算旋轨耦合矩阵元
    url: http://sobereva.com/411
  - id: 468
    title: 谈谈势能面交叉对激发态优化的影响
    url: http://sobereva.com/468
  - id: 156
    title: 在赝势下做波函数分析的一些说明
    url: http://sobereva.com/156
updated: 2026-11-21
---

# 重元素与开壳层体系

## 什么时候用

- 结构含过渡金属（尤其 3d 之后）、镧系、锕系或很重的元素，用户要算几何、能量、频率、性质；
- 开壳层体系：多重度大于 1、自由基、双自由基、自旋极化单重态、破缺对称性初猜；
- 用户要比较不同自旋态/氧化态的能量，或问“多重度该选几”；
- 需要赝势、混合基组、`genecp`、全电子相对论方案（DKH2/DKH4）；
- 用户提到 CASSCF、多参考、双自由基特征、旋轨耦合（SOC）、势能面交叉/MECP；
- 用了赝势之后还要做波函数分析（键级、AIM、ELF、电荷等）。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 普通闭壳层有机体系的 opt/freq/单点 | 按常规任务技能处理，本技能只在电子态/基组有疑问时介入 |
| 只是选泛函、基组或混合基组/赝势写法 | 转 `gaussian-method-basis` / `gaussian-basis-ecp` 技能 |
| 常规 TDDFT 垂直激发能、无交叉也无 SOC | 按 `gaussian-tddft` 技能处理 |
| 激发态优化中态顺序变化、疑有势能面交叉 | 先按本技能确认边界，再按 468 的思路检查；不能靠 `root` 保证跟踪 |
| 需要 CASSCF 活性空间设计/分析、SOC 矩阵元、MECP、GRRM/NEB | 工作台不能运行所需外部程序或无法保证质量，转交专家或用户本地处理 |
| 需要 Multiwfn/LOBA/EDF 等波函数分析 | 用户本地做，Agent 只能准备任务与读日志 |
| 元素或基组超出 Gaussian 定义 | 阻断，先解决基组/元素定义问题 |

## 前置信息

提交前必须逐项和用户确认，缺项就停下问，不静默猜：

1. 先 `project_state` / `get_panel_state` / `list_runs` 确认已有结构、方案与运行；再逐原子核对元素组成与配位数：配位数/配体是否完整会直接改变自旋态与能量。
2. 电荷与氧化态：例如镧系常见三价，但也有二价、四价等少见价态；不能用“默认三价”糊弄。
3. 多重度/自旋态：列出所有可能候选（如镧系 4f 体系可能单重态、三重态、五重态），说明每个候选的电子排布依据；由用户确认要算哪些。
4. 结构来源与处理：实验晶体结构需说明是否删去抗衡离子/游离溶剂分子、是否给配位水加氢。581 的例子就是从 CSD 结构删掉三个氯离子和两个未配位水，再给配位水加氢。
5. 计算目标：几何优化、能量比较、热化学、激发态、波函数分析——目标决定用大核还是小核赝势、要不要全电子相对论。
6. 基组/赝势方案：是否用 SDD、def2、SARC、x2c，是否需要 `genecp`，赝化电子数是多少。
7. 溶剂/色散/积分格点：是否隐式溶剂、是否加 D3(BJ)、用 `int=fine` 还是 `ultrafine`；同类比较必须一致。
8. 机时：大核与小核赝势、全电子相对论、`stable=opt`、CASSCF 的成本差距很大，必须先告知用户再提交。

## 标准流程

**步骤 1：先划清 Agent 的能力边界**

| Agent 能做 | Agent 不能做 |
| --- | --- |
| 把结构/体系描述写成完整 GJF：`genecp`、混合基组、开壳层 `guess=mix`、`stable=opt`、Link1 多步等，经 `set_plan_input` 生成新修订 | 运行 PySOC/MolSOC、ORCA、xtb、Multiwfn、sobMECP、IRCsplit/GauIRC2xyz 等外部程序 |
| `create_plan`/`preview_plan` 建方案与预检，`request_submission` 请求人工批准，`sync_run`/`parse_run`/`read_log_summary` 读结果 | 计算旋轨耦合矩阵元、搜索 MECP、做 NTO/LOBA/EDF 等波函数分析、生成 SOC 所需 rwf |
| 比较不同多重度/自旋态方案的能量、SCF 收敛、`<S**2>`、稳定性输出 | 自动判断某个多重度/氧化态/活性空间在科学上一定正确 |
| 按 264 的建议准备破缺对称性初猜（`guess=mix`/UDFT），按 581 的建议加 `stable=opt` | 从工作台运行目录取 rwf/GBW 等中间文件；工作台只同步日志类文件 |
| 设计 CASSCF 输入框架（完整 route + 结构），提交后读终止与能量 | 设计/验证 CASSCF 活性空间、自动挑轨道；`guess=read`/`alter` 依赖 chk，跨运行不可用 |

**必须阻断、不提交**的情形：

1. 开壳层或金属配合物的电荷、多重度、氧化态、配位数未与用户确认；
2. 电荷与多重度的电子数奇偶矛盾（`preview_plan` 会阻断，不得绕过）；
3. 用户要求 SOC/MECP/多参考分析等超出 Gaussian 与工作台能力的计算，且拒绝转交或本地处理；
4. 结构含未知元素或所用基组/赝势对元素无定义，且用户无法提供定义；
5. 结构来源不明、配体缺失、氢未加，用户不愿核对；
6. CASSCF 活性空间没有可信依据（应由专家确定）。

建议用户找导师/专家的情形：多个近简并自旋态难以区分、锕系体系、强电子相关、需要 SOC 或 MECP、需要设计 CASSCF 活性空间、计算结果与实验长期对不上。

**步骤 2：选泛函、相对论方案与赝势基组（以 581 的镧系流程为范本）**

- 泛函：581 认为 PBE0（Gaussian 关键词写 `PBE1PBE`；直接写 `PBE0` 在 G16 中实际是 PBE0-DH 双杂化）值得优先考虑，BP86、TPSS、TPSSh 等过渡金属常用泛函也可尝试；B3LYP 对镧系不是上佳选择。泛函最终由用户确认。
- 相对论：镧系/锕系相对论效应显著，必须考虑。Gaussian 没有相对论哈密顿的解析导数，所以**几何优化与振动分析一般应基于赝势**；全电子 DKH2/DKH4 适合做高精度单点与性质（581）。
- 赝势（以 SDD/Stuttgart 为例，581）：
  - 小核赝势保留次价层乃至更内层电子，581 认为更稳妥、普适，但 SCF 极难收敛、耗时高，适合优化后的单点、激发态/性质、波函数分析、配位情况明显变化的过程；注意 156 对镧系/锕系 DFT 有相反观察（认为小核/全电子有时还不如大核），实际以 581 的 Ho 例子和目标性质为准，必要时做大小核对照；
  - 大核赝势把 f 电子等一起赝化，SCF 明显更容易、更快，但精度与可移植性差，不适合研究配位键形成/断裂、异构化等过程，且必须自己正确判断价态；
  - Gaussian 对 Ho 内置 MWB28（小核，28 内核电子）、MWB56（大核，给 Ho(III)）、MWB57（大核，给 Ho(II)）等；MHF 系列未考虑相对论效应，不可用。
- 赝势基组：DFT 精度要求不高时用 Stuttgart 标配基组；更好可用 def2-TZVP/def2-QZVP（对应 MWB28 小核）。581 指出当时最新的 G16 C.01 仍未内置镧系/锕系的 def/def2，需从 BSE/Turbomole 库拷贝后用 `genecp` 输入。
- 4f 电子处理决定多重度：大核下 4f 被赝化，例中 Ho(III) 只剩 8 个价电子、闭壳层，因此按单重态算；小核下 10 个 4f 电子显式处理，高自旋为五重态（581）。换赝势必须重新确定多重度，不能沿用。
- 主族/过渡金属的赝势大小核判断可参考 156：Lanl2 对过渡金属是小核；SBKJC 对主族是大核、对过渡金属是小核；def2 从 Rb 起实际是结合 Stuttgart 小核赝势的赝势基组。156 的结论只针对波函数分析——做波函数分析时应尽量用小核赝势；不要把它扩大成“所有任务都该用小核”。

**步骤 3：确定多重度/自旋态与波函数稳定性（提交前核心）**

- 按元素电子组态与配体场列出候选多重度；拿不准就把候选都算一遍比能量（581）。581 指出比较不同自旋态时不必等 SCF 完全收敛到默认限，能量收敛到约 0.00001 a.u. 就足以看出高低；但 G16 对未达默认 tight 收敛的结果不给做导数任务、TDDFT 和稳定性测试，所以“能比较”不等于“能继续做后续”。
- 开壳层 UDFT：多重度大于 1 时 Gaussian 自动用非限制性波函数；双自由基这类单重态必须用 U 前缀泛函加 `guess=mix` 得到对称破缺解，否则会收敛到闭壳层（264）。
- `<S**2>` 检查：与 S(S+1) 比较。581 的例子中五重态 `<S**2>` 为 6.0037，接近理想值 6.0，说明自旋极化很弱。264 强调 UHF/UDFT 出现自旋污染是正常的，`<S**2>` 偏差大不代表能量不合理，不能据此否定 UDFT 结果。双自由基特征 y 的定量计算需要额外的 UNO（`pop=NO`，如 `#P UHF/6-31G* guess=mix pop=NO`）或 CASSCF 任务；UNO 占据数就是日志 `Eigenvalues` 行的数值，可用 `read_run_file` 读取，再由 `T=(n_HOMO−n_LUMO)/2` 代入 264 的 y 表达式，但哪两条 UNO 对应 HOMO/LUMO 需要用户确认。
- 稳定性：581 强烈建议镧系/锕系配合物用 `stable=opt`——先检测 SCF 波函数是否稳定，不稳定则自动优化到稳定波函数；该过程很耗时也可能不收敛，但没有它可能拿到不稳定波函数和错误的能量。
- 比较不同多重度方案：因为 `compare_runs` 会把电荷/多重度不同判为不可比，这里应直接用 `read_log_summary` 读每个方案的 SCF 能量手工对比，并在报告中说明电子态不同。

**步骤 4：写输入——表单能填什么、什么时候必须 `set_plan_input`**

- 表单限制：`method`/`basis` 不能含空格；`gen`/`genecp`、混合基组、`%rwf`、`--Link1--` 多步、`CAS(...)` 等表单覆盖不了的写法，必须 `get_plan_input` 取原文 → 改完整 GJF → `set_plan_input` 生成新 `plan_id`。
- 提交前必须 `preview_plan`；改动后旧批准失效，重新 `request_submission` 由用户批准。

模板 A：镧系配合物常用“大核赝势 + opt freq”（按 581 的例子整理，元素与基组按用户体系替换）：

```text
%chk=lanth_optfreq
#p PBE1PBE/genecp em=gd3bj int=fine opt freq

lanthanide complex, large-core ECP

3 1
<坐标>

C O H
6-31G*
****
Ho
MWB56
****

Ho
MWB56
```

基组区先写配体元素行与基组，用 `****` 分隔元素组，最后再用 `****` 结束基组区；空行之后是赝势区（元素行 + 赝势名）。

模板 B：小核赝势单点 + 波函数稳定性（581 的做法：优化用大核，再用 `add_structure` 导入优化后的几何新建小核单点方案，显式处理 4f）：

```text
%chk=lanth_sp
#p PBE1PBE/genecp em=gd3bj int=fine stable=opt

single point on optimized structure

3 5
<坐标>

C O H
6-311G*
****
Ho
SDD
****

Ho
SDD
```

模板 C：破缺对称性开壳层单重态（264 的双自由基做法）：

```text
%chk=diradical
#p UB3LYP/6-31G(d) guess=mix int=ultrafine

diradical singlet, broken-symmetry guess

0 1
<坐标>
```

模板 D：全电子标量相对论单点（581 的 DKH4 做法）：route 写 `#p PBE1PBE/gen em=gd3bj int(DKHSO,fine) stable=opt`，基组从 BSE 拷贝后用 `gen` 输入。

模板 E：CASSCF 注意点（264）——CASSCF 表单不支持，必须 `set_plan_input`；双自由基至少 CAS(2,2)，需要把两个单电子轨道放进活性空间。264 的流程是先 UHF/6-31G(d) 加 `guess=mix` 得到对称破缺波函数，再 `CAS(2,2,UNO)/6-31G(d) guess=read`；由于本工作台不支持跨运行读 chk，只能把两步写成同一输入内的 Link1 多步任务（按 `gaussian-multistep-link` 技能处理），或由用户本地完成。CASSCF 成本高、活性空间需要专家确认，提交前必须让用户明确同意。

**步骤 5：提交后读日志（含能力边界声明）**

- `parse_run`/`read_log_summary`：先确认 `Normal termination`；再看 `SCF Done` 是否出现、优化是否 `Optimization completed`、频率虚频个数。
- 镧系/锕系 SCF 普遍难收敛：581 的例子跑了 74 轮，一百多轮也常见，可加 `SCF=maxcyc=200`。若只是单点能量且在最后阶段微小震荡，才考虑 `SCF=conver=6` 放宽两个数量级；G16 下 SCF 达不到默认 tight 时不能做导数任务、TDDFT、稳定性测试，不能靠放宽收敛限硬上后续计算。
- `stable=opt` 输出检查：出现 `The wavefunction is stable under the perturbations considered.` 才算稳定；若出现 `The wavefunction has an internal instability.` 且最终未稳定，必须在报告中说明，不能把该能量当最终结论。
- 记录 `<S**2>` 并与理论值比较；记录最终能量、几何、是否有虚频。
- 多自旋态比较时，列出每个方案的电子态、能量、SCF 收敛情况与稳定性，明确说“哪个更低、差多少、是否足以区分”。
- 报告必须以“近似与限制”收尾：泛函、赝势大小核与赝化电子数、未含 SOC/多参考、单点与优化级别不同、UDFT 自旋污染、未做的稳定性测试等。

**步骤 6：超出能力的部分如何转交**

- SOC 矩阵元（411）：Gaussian 本身只支持 MCSCF 下的 SOC，TDDFT 下的 SOC 需借助 PySOC+MolSOC 或 ORCA 等外部程序，且需要 Gaussian 的 rwf、特定关键词（`6d 10f nosymm gfinput`）与本地运行环境；411 本身也认为 PySOC 使用价值有限、更推荐 ORCA。工作台既不能运行这些程序，也拿不到 rwf，因此只能帮用户准备 TDDFT 任务（还要修改成 `td=(50-50,nstates=x)` 等），并明确说明 SOC 必须由用户本地或专家完成。
- 激发态势能面交叉（468）：Gaussian 的 `root=i` 优化的是初始结构下第 i 个透热态，但中途经过交叉区域时 state-tracking 可能失败，实际可能走到别的绝热态极小点；建议 `nstates` 比目标态大（如 i+2 或更多），必要时用小步长 `opt(maxstep=3,notrust)` 减小误跟踪概率，但都不是保证。判断最终优化的是哪个态需要 NTO 分析（工作台外）。468 讨论的是激发态之间的交叉，不涉及自旋态之间的 MECP；自旋态交叉/MECP 搜索需要专门工具，工作台没有，转交专家。
- 波函数分析（156）：赝势下做基于密度的分析应尽量用小核赝势；wfx 的 EDF 字段可补回内核密度，Multiwfn 会自动利用，但 EDF 只影响密度类分析（密度、梯度、拉普拉斯、RDG），不影响 ELF、自旋密度、静电势、Mayer 键级、Mulliken。工作台只给日志，不给 fch/wfn/wfx，故这些分析必须用户本地做。

## 输入与关键词模板

- 开壳层体系永远先确定 `charge` 与 `multiplicity`；`multiplicity=1` 但需要破缺对称性时，必须在 route 中同时体现 U 前缀泛函与 `guess=mix`。
- `genecp`、混合基组、`stable=opt`、`int(DKHSO,...)`、CASSCF、Link1 都走 `set_plan_input` 写完整 GJF；不要试图用 `extra_route` 拼出这些结构。
- 频率任务建议与优化同级：大核赝势做 `opt freq`，小核赝势做单点；不要拿小核单点能量直接与大核优化结构混着比较不同自旋态。
- 同一批比较（不同多重度、不同泛函）必须保证基组、赝势、色散、溶剂、积分格点一致；`compare_runs` 会因电子态不同判为不可比，这是正常的。

## 验收清单

- [ ] 电荷、多重度、氧化态、配位数已与用户逐项确认，报告中有明确记录。
- [ ] 赝势/基组写清大核还是小核、赝化多少电子、为什么选它（几何/单点/性质/波函数分析目的不同）。
- [ ] 日志 `Normal termination`；`SCF Done` 出现且收敛（有证据行号）；优化任务 `Optimization completed`。
- [ ] 镧系/锕系：`stable=opt` 已检查或明确说明未做；`<S**2>` 已记录并与理论值对照。
- [ ] 报告写明近似与限制（泛函、赝势、未含 SOC/多参考、UDFT 自旋污染、单点与优化级别差异）。
- [ ] 属于工作台能力外的部分（CASSCF 分析、SOC、MECP、Multiwfn 波函数分析）已明确声明未做并给出转交建议。

## 常见失败与诊断

| 日志/现象 | 可能原因 | 处理 |
| --- | --- | --- |
| SCF 跑几十到上百轮才收敛 | 镧系 f 轨道近简并、过渡金属 d 轨道近简并 | `SCF=maxcyc=200`；核对多重度；换初猜/泛函；必要时按 581 用高 HF 成分泛函先收敛再读初猜（本工作台需 Link1） |
| `Convergence failure` | SCF 不收敛 | 按 `gaussian-scf-convergence` 技能处理；检查电荷/多重度；降低体系难度 |
| G16 不给做导数/TDDFT/stable | SCF 未达默认 tight | 先解决 SCF；`SCF=conver=6` 只适合纯单点能量，不能用于后续任务（581） |
| `stable=opt` 报 internal instability 后仍不稳定 | 波函数不稳定/初猜差 | 报告必须说明；换泛函或初猜；不要直接使用该能量 |
| 不同多重度能量差很小 | 近简并自旋态 | 提高计算级别/换方法；不要贸然下结论，建议专家 |
| 换了赝势后多重度“不对” | 大核把 4f 等赝化，价电子数变了 | 按新赝势重新定义多重度；大小核结果不能混比 |
| `genecp` 报错 | 基组区/赝势区顺序或空行不对、元素缺定义 | `preview_plan` 不校验 genecp 格式，必须按模板人工核对 `****` 分隔与空行；错误只能等 Gaussian 运行时报出，届时读日志定位 |
| 开壳层单重态收敛成闭壳层 | 未加 `guess=mix` 或未用 U 前缀泛函 | 改用 UB3LYP 等 + `guess=mix`；读 `<S**2>` 验证 |
| `<S**2>` 明显偏离 S(S+1) | UDFT 自旋污染，双自由基体系常见 | 正常现象，不据此否定能量（264）；定量可用 UNO（`pop=NO`，占据数在日志中可读）或 CASSCF（`set_plan_input`），HOMO/LUMO 对应需用户确认 |
| 用户要 SOC 矩阵元 | Gaussian TDDFT 无 SOC；PySOC 要 rwf+本地环境 | 说明边界；建议用户用 ORCA 本地计算（411） |
| 用户要 MECP/势能面交叉搜索 | 工作台无相应工具（需 sobMECP 等外部程序） | 转交专家/用户本地；激发态优化按 `gaussian-tddft` 技能，交叉问题按 468 检查态跟踪 |
| 激发态优化后态变了 | 势能面交叉 + state-tracking 失败（468） | 增大 `nstates`、复核 `root` 与最终态特征；NTO 分析在本地做 |

## 向用户报告的口径

1. **结论与建模要点**：体系是什么、电荷/多重度/氧化态/配位数、用的是大核还是小核赝势。
2. **证据**：`run_id`、`Normal termination` 行号、`SCF Done`、`Optimization completed`、`<S**2>`、稳定性检查结果、能量。
3. **方法与近似**：泛函、基组/赝势、相对论方案、是否 `stable=opt`、是否 UDFT/破缺对称性、单点与优化级别是否不同。
4. **不能做的部分**：明确列出 SOC、MECP、CASSCF 活性空间分析、Multiwfn 波函数分析等未做项及原因。
5. **下一步/转交**：需要专家或用户本地工具时给出具体建议；机时与风险（大核 vs 小核、`stable=opt` 很贵）。

示例口径：

> 已按你确认的 Ho(III)、五重态、小核 SDD 赝势完成单点（`run_id=…`，日志第 N 行 `Normal termination`）。SCF 用了 74 轮收敛，`stable=opt` 最终输出波函数稳定，`<S**2>=6.00`，与五重态理论值一致。几何优化用的是大核 MWB56 赝势（4f 已赝化、单重态），因此两步的多重度不同是正常的，不能直接拿两种赝势的能量相比。未做旋轨耦合与波函数分析（工作台无相应工具），若需要建议在本机用 ORCA/Multiwfn 处理。

## 来源与延伸阅读

- [581 使用Gaussian做镧系金属配合物的量子化学计算](http://sobereva.com/581)（Sobereva，2021-01）
- [264 CASSCF计算双自由基以及双自由基特征的计算](http://sobereva.com/264)（Sobereva，2014-11）
- [411 使用Gaussian+PySOC在TDDFT下计算旋轨耦合矩阵元](http://sobereva.com/411)（Sobereva，最后更新 2019-03）
- [468 谈谈势能面交叉对激发态优化的影响](http://sobereva.com/468)（Sobereva，2019-03）
- [156 在赝势下做波函数分析的一些说明](http://sobereva.com/156)（Sobereva，最后更新 2019-06）

411 提到的 PySOC/MolSOC、468 提到的 SDNTO 与 sobMECP、156/581 提到的 Multiwfn 都是第三方或本地工具，本工作台不能运行；本技能只描述能力边界与输入准备。

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
