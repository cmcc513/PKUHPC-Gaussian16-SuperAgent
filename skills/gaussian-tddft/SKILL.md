---
id: gaussian-tddft
name: TD-DFT激发态
version: 1.0.0
category: 任务
difficulty: core
task_kind: td
default_task: td
description: 用 TD-DFT 算垂直激发、吸收/荧光/磷光与激发态优化：按激发类型选泛函基组、改 nstates/root、判读激发能与振子强度并诊断 CT 态和根追踪问题。
triggers:
  - 算紫外可见吸收光谱 / UV-Vis
  - TDDFT 激发能
  - 荧光或磷光发射能
  - 激发态几何优化
  - 振子强度与跃迁指认
  - 电荷转移（CT）激发态
keywords:
  - td
  - nstates
  - root
  - triplet
  - 50-50
  - DEmin
  - IOp(9/40=4)
  - CAM-B3LYP
  - wB97XD
  - M06-2X
requires_tools:
  - project_state
  - get_panel_state
  - add_structure
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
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
  - 计算目标（垂直吸收 / 荧光 / 磷光 / 激发态优化或频率）
  - nstates 与 root
  - solvent 与 solvent_model
acceptance:
  - 日志正常终止，且 Excited State 行数等于 nstates（50-50 时 2×nstates）、覆盖到 root 指定的态
  - 激发能全为正值；态的编号与自旋用跃迁系数和 <S**2> 佐证
  - 报告写清泛函/基组/nstates/root/溶剂模型，以及激发能是垂直吸收、垂直发射还是绝热激发能
  - 若做了激发态优化：Optimization completed，且首末步被跟踪态的能量与主要跃迁一致或已说明态交换
steps:
  - 先明确要算吸收、荧光、磷光还是激发态优化，据此确定几何来源和 route 组合
  - 按体系与激发类型选泛函/基组，确认 nstates 与 root 并写进方案
  - 用 create_plan 建 td 方案；改 nstates/root 或加 opt/freq 时走 get_plan_input→set_plan_input
  - preview_plan 通过后 request_submission，等用户本人批准
  - 运行后 sync_run，用 read_run_file 读 Excited State 行与振子强度，核对能量和态身份
sources:
  - id: 314
    title: Gaussian中用TDDFT计算激发态和吸收、荧光、磷光光谱的方法
    url: http://sobereva.com/314
  - id: 265
    title: 乱谈激发态的计算方法
    url: http://sobereva.com/265
  - id: 321
    title: CIS、TDDFT计算的CT激发能随CT距离的渐进行为的总结
    url: http://sobereva.com/321
  - id: 348
    title: 在Gaussian中对不同能量区间分批计算激发态
    url: http://sobereva.com/348
  - id: 467
    title: 简化用了IOp(9/40=x)的Gaussian的CIS/TDDFT任务的输出文件的程序：simpIOp940
    url: http://sobereva.com/467
  - id: 468
    title: 谈谈势能面交叉对激发态优化的影响
    url: http://sobereva.com/468
  - id: 659
    title: 巨幅减小Gaussian的TDDFT计算产生的fch文件的尺寸的方法
    url: http://sobereva.com/659
updated: 2026-11-21
---

# TD-DFT激发态

## 什么时候用

- 用户要算 UV-Vis 吸收光谱、最大吸收峰、荧光或磷光发射能、激发态几何优化/频率、振子强度、跃迁指认，或判断某个态是不是电荷转移（CT）/里德堡（Rydberg）激发。
- 日志里出现 `Excited State   1:`、`Ground to excited state transition electric dipole moments`、`Total Energy, E(TD-HF/TD-KS)` 等行。
- 用户问"TDDFT 算得准不准""该用什么泛函/基组""为什么激发能是负的""为什么 S1 优化出来的结构不对"。
- 用户要求用更高级方法（EOM-CCSD、CASPT2 等）算激发能：先用本技能判断 TDDFT 是否真的不够，再决定是否转人工。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 基态 S0 几何未优化、优化不收敛或频率有虚频 | 先按 `gaussian-opt-convergence` 处理；S0 结构可靠是 TDDFT 的前提 |
| 基态 SCF 不收敛 | 属 SCF 收敛问题，不能用改 td 关键词硬压，先转 `gaussian-scf-convergence` |
| 基态过渡态/IRC/频率与热化学的问题 | 转 `gaussian-ts-search`、`gaussian-irc`、`gaussian-freq-thermo`；这些是激发态任务的几何或能量基础 |
| 溶剂模型选型与溶解自由能 | 转 `gaussian-solvation`；本技能只处理激发能/发射能口径下的 eq/neq |
| 重元素、相对论效应显著或特殊开壳层/高自旋基态等体系 | 转 `gaussian-special-systems`；本技能的泛函/基组默认只覆盖常规有机体系 |
| 双电子激发特征明显，或要定量研究圆锥交叉/势能面交叉 | TDDFT 自身的软肋（265/468），需多参考方法；转人工评估，不在工作台承诺精度 |
| 需要旋轨耦合矩阵元、磷光寿命或磷光光谱 | Gaussian 的 TDDFT 不含旋轨耦合（314），需 PySOC/ORCA 等外部程序；Agent 不能运行外部程序，只能交代所需文件和步骤 |
| 需要 NTO、hole-electron、IFCT、跃迁密度等激发分析 | 需要 fch 文件 + Multiwfn；Agent 不能运行 Multiwfn、不能下载二进制 fch/chk，只能把要求写进报告交给用户 |
| 只是要 NMR、芳香性 NICS | 转 `gaussian-nmr` |
| 要振动分辨的电子光谱或实验光谱拟合 | 超出本技能范围（本技能只做不考虑核振动的电子光谱），转人工 |

## 前置信息

1. `project_state` / `get_panel_state` 查项目里已有的结构、方案和运行；项目里没有结构时用 `add_structure` 加入用户提供的 XYZ；不臆造 structure_id、run_id 和坐标。
2. **先问清要哪个量**：垂直吸收（S0 结构下 S0→S*）、垂直发射（S* 结构下 S*→S0，荧光取 S1、磷光取 T1）、绝热激发能（两个极小点能量差），还是只优化激发态/算频率——四者流程不同（314）。
3. 结构：S0 必须已优化；荧光/磷光还要求激发态极小点结构。电荷与多重度由用户确认。
4. 基态自旋多重度：闭壳层可用 `td=(singlets)`（默认）、`td=(triplets)`、`td=(50-50)`；开壳层基态不能指定激发态自旋，只能按 `<S**2>` 判断（理想值：单重态 0.0、二重态 0.75、三重态 2.0、四重态 3.75、五重态 6.0，314）。
5. 体系特征：价层局域、CT、Rydberg、三重态、大共轭染料——这是选泛函的依据；拿不准就按默认局域激发算，并在报告中声明风险。
6. nstates/root：研究第 i 态时至少算 i+3 个态、稳妥算 i+5（314）；做激发态优化时 nstates 至少 i+2，避免交叉时跟踪失败（468）。
7. 溶剂：实验在什么溶剂里？极性不可忽略就用隐式溶剂（表单 `solvent`/`solvent_model` 生成 `scrf`）。默认线性响应；态特定需要手工多步输入，见下文。
8. 机时与产物：nstates、是否要组态系数（`IOp(9/40)`）、fch 体积都要事先说清，避免跑完无法分析（467/659）。

## 标准流程

总链路：S0 优化 → 垂直激发（S0 结构下 TD 单点）→ S1/T1 优化（激发态几何）→ 垂直发射能/光谱。每一步的输出结构就是下一步的输入，报错或结果异常时先确认几何来源对不对。

### 第 0 步：选任务类型

| 目标 | 几何来源 | route 任务关键词 |
| --- | --- | --- |
| 垂直吸收 / UV-Vis | S0 优化结构 | `td=(nstates=N,root=1)` |
| 荧光发射能 | S1 优化结构 | S1 优化：`td=(nstates=i+3,root=1) opt`；发射能取 S1 优化末步的 S0→S1 激发能 |
| 磷光发射能 | T1 优化结构（UDFT） | T1：`opt`（多重度 3，不写 td）；发射能：`td=(triplets)` 或 E(T1)-E(S0) |
| 激发态频率 / TS / IRC | 激发态几何 | `td(root=i) freq`、`td(root=i) opt=(ts,calcfc)` 等；G16 已支持 TDDFT 解析 Hessian（314） |
| 溶剂中的吸收/发射 | 同上 | 表单 `solvent`/`solvent_model` 自动加 `scrf` |

关键提醒：

- 荧光发射能直接在 S1 优化输出里取**最后一次** `Excited State   1` 的激发能；不要拿 S1 结构再做一次普通 TD 当发射能（那时激发态处于非平衡溶剂，与发射口径相反）。若必须换大基组单独算发射，TD 里加 `Eqsolv`（314）。
- 磷光：Gaussian 不支持 TDDFT 的 SOC，`td=(triplets)` 的振子强度必为 0，不能画磷光光谱或算磷光寿命（314）；磷光只报激发能。
- T1 优化用 UDFT（电荷/多重度 `0 3`，只写 `opt`），耗时只比基态优化多一点；**不要写 `0 3` + `TD(triplet) opt`**，314 明确指出这样算出来根本不是 T1。UDFT 只能给 T1，要优化更高三重态才用 TDDFT。

### 第 1 步：选泛函与基组（默认 + 升级）

默认策略（价层局域、单重态为主）：`PBE1PBE/6-31G(d)`（PBE0 在 Gaussian 写作 PBE1PBE；相对高精度激发能误差约 0.1~0.3 eV，B3LYP 略逊，265）；条件允许就换 `TZVP`/`def2-TZVP` 改善定量精度（314/265）。

升级条件：

- CT 或 Rydberg 特征明显 → 换 `CAM-B3LYP`、`wB97XD` 或 `M06-2X`（三者孰优无定论，265）；Rydberg 必须加弥散函数，至少 `aug-cc-pVDZ`（314）。
- 以三重态为主 → `M06-2X` 表现较好，PBE1PBE/B3LYP 平庸；几乎所有方法都低估三重态激发能（265）。
- 大共轭染料：25% HF 成分可能偏低，可试 `PBE38`、`BMK`（265）。
- 用 `B3LYP` 做 TDDFT 不算错，但它对 CT 态和部分大共轭体系偏差大，甚至出现无意义的 ghost 态；纯 GGA 泛函不要用于 TDDFT（265）。
- Tamm-Dancoff 近似（TDA）对三重态更好、单重态略差，振子强度偏低，画 UV-Vis/ECD 一般不优先（265）；是否启用、在 G16 里怎么写由用户确认，不要凭记忆往 route 里塞关键词。
- 以上都试过仍与实验差很远、且体系不是双激发/多参考特征 → 才考虑 EOM-CCSD 等更贵方法（EOM-CCSD 对单电子激发误差 <0.3 eV，优于 TDDFT，但更贵且对多参考/双激发不好，265）；工作台需 custom route，由用户确认。
- 文章提到的高精度参考：LR-CC3 可当激发能金标准、CASPT2 对双激发/多参考特征更合适（265）；执行这些方法需要 Dalton/Molpro/Molcas 等外部程序或专门的用法经验，超出工作台能力，转人工。

### 第 2 步：建方案并改 route

1. `create_plan(name, structure_id, task_kind="td", method, basis, charge, multiplicity, solvent, solvent_model, dispersion, nproc, mem, ...)`：程序自动生成 `td=(nstates=10,root=1)` 并写 `%chk`。
2. 表单**不暴露** `td_nstates`/`td_root`。要改 nstates/root、加 `opt`/`freq`、写 `50-50`/`DEmin`/`IOp(9/40=4)`：`get_plan_input(plan_id)` 取完整 GJF → 只改 route 行 → `set_plan_input(plan_id, input_text=..., notes=...)` 得到**新 plan_id**，旧批准随即失效。
3. **不要**在 `extra_route` 里再写一个 `td=...`：td 模板已含 `td=`，重复关键字行为不可控。若从 `opt` 模板出发、用 `extra_route` 加 `td=(...)` 可以，但同样要 preview 确认 route 无重复。
4. `preview_plan(新 plan_id)`：确认无阻断项（电荷/多重度与结构一致、nproc/mem 未超限），并用一句话把警告（方法/任务组合可疑、分区待联调等）转述给用户。
5. `request_submission(新 plan_id)` 交用户本人批准；Agent 不能自行提交或批准。

### 第 3 步：跑完读数

1. `list_runs` 找到运行，`sync_run(run_id)` 下载日志。
2. `parse_run`/`read_log_summary` 拿终止状态、SCF、几何；激发能、振子强度、组态系数、`<S**2>` 主要靠 `read_run_file(run_id, role="log", ...)` 分页读原文，并记录行号。
3. 要读的行：
   - `Excited State   1:  Singlet-A  5.3393 eV  232.21 nm  f=0.0062  <S**2>=0.000`：态号、自旋/对称性、激发能（eV 与 nm）、振子强度、`<S**2>`；
   - 其后的 `23 -> 25  -0.20249`：主要轨道跃迁与系数（默认只印 |系数|>0.1 的项，314/467）；
   - root 指定态额外印 `Total Energy, E(TD-HF/TD-KS) = ...`（314），用于能量差；
   - 跃迁偶极矩表 `Ground to excited state transition electric dipole moments` 的分量平方和 `Dip. S.` 与 `Osc.`。
4. 判读：振子强度 f<0.01 一般视为跃迁禁阻（314）；垂直激发能通常比实验最大吸收峰高 0.1~0.3 eV 量级（265），这个差值不是算错；用 nstates 核对 Excited State 行数，越高阶的态误差越大（314）。
5. 激发态优化：核对 `Optimization completed`，并对比**首步与末步**被优化态的激发能和主要轨道跃迁是否一致；不一致说明路径上发生了态交换（468），不能只报"root=N 优化成功"。

### 第 4 步：补算更多态/更高能量区间

- 先用低级别或小基组试算，估计覆盖 2~7 eV 要多少态；小体系可能 10 个够，共轭大分子可能上百（314/265）。
- 补算更高能区用 `DEmin`，单位是 0.001 eV：例如上次输出的最高激发能是 4.1213 eV，就用 `td=(nstates=50,DEmin=4122)`，只算 4.122 eV 以上的 50 个态；348 原文示例 `TD(nstates=50,DEmin=5329)` 对应只算 5.329 eV 以上。取值应比上次最高激发能略高一点（348）。DEmin 结果与一次算大批态一致，是安全的（348）。
- 工作台每次运行在远端独立目录、**不支持跨运行 `%chk` 续算**，所以文章里 `guess=read` 省 SCF 的写法不可用；用 DEmin 补算会重做 SCF，成本要事先说明。
- 分批结果拼光谱需要外部脚本/Multiwfn，Agent 不做，只交付文本表格和行号。

### 第 5 步：fch 与激发分析的交接

- G16 C.01 起 fch 额外保存激发态密度与基态-激发态跃迁密度，体积暴涨（文章示例：C60 算 50 态，chk 1356 MB、fch 1915 MB；fchred 可减到 38 MB，Multiwfn 导出可到 19 MB 以下；659）。
- Agent 不能下载二进制 fch/chk，也不能运行 Multiwfn/AICD/NBO。需要 NTO、hole-electron、跃迁密度等分析时，在报告里写清：需要哪个 fch、让用户在超算上用 fchred 或 Multiwfn（主功能 100→2）先压缩再传回本地，然后用 Multiwfn 做 NTO/hole-electron 分析。
- 只有确实要用全部组态系数做分析时才在 route 加 `IOp(9/40=4)`（输出 |系数|>10^-4 的项，默认只印 >0.1）；日志会变得很大，可用文章提供的 simpIOp940 过滤（467）——同样由用户在本地做。

## 输入与关键词模板

```text
! 1) 垂直吸收：S0 优化后单点（PBE0 默认；CT/Rydberg 按上面的升级条件换泛函）
#p PBE1PBE/6-31G(d) td=(nstates=10,root=1) int=ultrafine

! 2) 荧光：S1 优化（root=1，nstates 留余量；末步 S0->S1 激发能即发射能）
#p PBE1PBE/6-31G(d) td=(nstates=5,root=1) opt=(maxcycles=100) int=ultrafine

! 3) 磷光：T1 优化用 UDFT，电荷/多重度 0 3，不写 td
#p PBE1PBE/6-31G(d) opt=(maxcycles=100) int=ultrafine

! 4) 磷光发射能（方法一）：在 T1 结构下 0 1 做 TD(triplets)，第一激发能
#p PBE1PBE/6-31G(d) td=(nstates=3,triplets) int=ultrafine

! 5) 溶液中的吸收：线性响应 + SMD（表单 solvent/solvent_model 自动生成 scrf 行）
#p PBE1PBE/6-31G(d) td=(nstates=20) scrf=(smd,solvent=ethanol) int=ultrafine
```

`td` 选项速查（314）：`nstates=N` 算最低 N 个态（默认 3）；`root=i` 表示对第 i 态做优化/频率等（默认 1）；`singlets`（默认）/`triplets`/`50-50`（同时算 N 个单重态和 N 个三重态），仅基态闭壳层可用。

溶剂口径（314）：

- 默认线性响应（LR）就够，优化激发态也用 LR（省时、有解析梯度）。
- 垂直吸收/发射严格来说要用非平衡（neq）溶剂；Gaussian 用 LR 时，在特定结构下算激发能对激发态自动按 LR-neq 处理（正好对应吸收），激发态优化时按 LR-eq 处理、输出的基态能量在 eq 下——所以吸收、S1 优化、末步发射能都可以直接用默认 `scrf`。
- 态特定（SS）更准但一次只能算一个态、失去解析梯度、耗时多一个量级（314）：需要 `scrf(externaliteration,read)`、`noneq=write/read`、`geom=check guess=read` 的多步输入。工作台只支持单次输入内 Link1，且须 `set_plan_input` 写完整输入 + 用户确认，默认不启用。

```text
! 补算更高能区（348）：DEmin 单位 0.001 eV，4122 即 4.122 eV；取值比上次最高激发能略高一点
#p PBE1PBE/6-31G(d) td=(nstates=50,DEmin=4122) int=ultrafine
! 需要全部组态系数供 Multiwfn 分析（467；会让日志很大）
#p PBE1PBE/6-31G(d) td=(nstates=10) IOp(9/40=4) int=ultrafine
```

## 验收清单

- [ ] `Normal termination`；日志中 `Excited State` 行数等于 nstates（`td=(50-50)` 时是 2×nstates），且覆盖到 root 指定的态。
- [ ] 激发能全为正值；态的自旋/对称性与 `<S**2>` 自洽，并用主要轨道跃迁（或用户提供的 NTO 结果）说明是哪个态。
- [ ] 报告写清泛函/基组/nstates/root/溶剂模型，并写明激发能类型（垂直吸收/垂直发射/绝热）和几何来源（S0 或 S* 优化结构、优化级别）。
- [ ] 若做了激发态优化：有 `Optimization completed`，且已核对首末步被跟踪态的能量与跃迁特征，没有未说明的态交换。
- [ ] 磷光类任务：已说明振子强度为 0 是因为 Gaussian 不含 SOC，磷光光谱/寿命需要外部程序。

## 常见失败与诊断

| 现象 / 日志信号 | 可能原因 | 处理 |
| --- | --- | --- |
| 激发能出现负值或异常低 | 参考态不是当前结构下真正的基态 | 查电荷/多重度；做 `stable=opt` 单点找真正基态后用 `guess=read` 重算（314）；工作台可把两步写成同一输入的 Link1，需 set_plan_input 并用户确认 |
| CT 态激发能显著偏低 | 低 HF 成分泛函的长程行为不对 | 换 `CAM-B3LYP`/`wB97XD`/`M06-2X`；仍偏差就说明体系超出常规 TDDFT，报告中声明（265） |
| Rydberg 态缺失或能量明显不对 | 基组没有弥散函数 | 至少 `aug-cc-pVDZ`，一般用 `aug-cc-pVTZ`（314/265） |
| 优化 S1 后结构/能量不对，或频率出虚频 | 激发态极小点对称性常低于基态 | 优化前把 S0 结构人为微扭破坏对称性，再优化 S1（314） |
| 优化中态序变化、不同 root 收敛到同一结构 | 势能面交叉 + Gaussian state-tracking 失效 | nstates 至少 i+2；试 `opt=(maxstep=3,notrust)`；首末步比对跃迁特征；必要时在新结构上用 `root=2` 重优化 S1（468） |
| S1 优化中途跳到别的态 | 交叉处走了绝热面 | 同上；报告要说明"优化的是哪个透热态"，不能只写 root 序号（468） |
| 把 S0→S1 垂直激发能当荧光发射能 | 没做 S1 优化或取错行 | 荧光必须取 S1 优化末步的 S0→S1 激发能（314） |
| 磷光振子强度为 0 | Gaussian TDDFT 不含旋轨耦合 | 不是算错；需 PySOC/ORCA 等外部程序（314） |
| 日志或 fch 巨大（数百 MB 到 GB） | G16 C.01 起 fch 存激发态密度/跃迁密度；IOp(9/40) 加输出 | 减少 nstates；用户在本地用 fchred/Multiwfn 压缩（659）；只在需要分析时加 IOp(9/40=4)（467） |
| 吸收光谱范围不够、缺高能峰 | nstates 太少 | 用 DEmin 分批补算（348），注意每次重做 SCF |

## 向用户报告的口径

按顺序简报（先结论，再依据，再下一步）：

1. **结论**：算了什么（垂直吸收/荧光/磷光/激发态优化），关键数值（激发能 eV 与 nm、振子强度、发射能）。
2. **方法**：泛函/基组/nstates/root/溶剂模型/几何来源；若做过激发态优化，注明优化级别与是否收敛。
3. **证据**：日志行号 + 关键 `Excited State` 行原文（态号、eV、nm、f、`<S**2>`）和主要跃迁（轨道号与系数）。
4. **可靠性**：默认泛函相对高精度激发能的误差量级（PBE0 约 0.1~0.3 eV，265）；是否存在 CT/Rydberg/双激发风险、是否出现态交换；垂直激发能与实验最大吸收峰本来就可能差 0.1~0.3 eV（265）。
5. **下一步**：需要什么分析（NTO/hole-electron 要 fch+Multiwfn）、是否建议换泛函/加弥散/补算高能态，以及机时变化。
6. **限制**：Agent 只读文本日志，不出图、不做 Multiwfn 分析、不下载二进制文件；磷光不做 SOC。

示例（行号与数值均为占位符，实际报告必须来自日志）：

> 在 S0 优化结构（方法/基组）上算了 10 个单重态垂直激发，日志第 `<行号>` 行。最大吸收对应 S0→S2：`<x>` eV（`<y>` nm）、f=`<z>`，主要跃迁 `<a>→<b>`（系数 `<c>`）；S1 是 `<...>` 的弱吸收。这是气相值，若实验在乙醇中建议加 SMD 重算；要判断 CT 特征需要 fch + Multiwfn 做 NTO 分析（我无法运行 Multiwfn）。

## 来源与延伸阅读

- [314 Gaussian中用TDDFT计算激发态和吸收、荧光、磷光光谱的方法](http://sobereva.com/314)（Sobereva，最后更新 2026-07）
- [265 乱谈激发态的计算方法](http://sobereva.com/265)（Sobereva，最后更新 2021-06）
- [321 CIS、TDDFT计算的CT激发能随CT距离的渐进行为的总结](http://sobereva.com/321)（Sobereva）
- [348 在Gaussian中对不同能量区间分批计算激发态](http://sobereva.com/348)（Sobereva，2016-09）
- [467 简化用了IOp(9/40=x)的Gaussian的CIS/TDDFT任务的输出文件的程序：simpIOp940](http://sobereva.com/467)（Sobereva，最后更新 2019-09）
- [468 谈谈势能面交叉对激发态优化的影响](http://sobereva.com/468)（Sobereva，2019-03）
- [659 巨幅减小Gaussian的TDDFT计算产生的fch文件的尺寸的方法](http://sobereva.com/659)（Sobereva，2023-02）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
