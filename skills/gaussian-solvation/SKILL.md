---
id: gaussian-solvation
name: 隐式溶剂与溶解自由能
version: 1.0.0
category: 决策
difficulty: core
task_kind: ""
default_task: ""
description: 选对隐式溶剂模型与溶剂名，配好 scrf 后正确计算溶解自由能与溶剂下自由能，避免模型、级别和标准态混用。
triggers:
  - 要不要加溶剂模型
  - 溶解自由能怎么算
  - SMD 和 IEFPCM 该用哪个
  - scrf 关键词怎么写
  - 离子液体/含 Br I 体系的溶剂环境
  - 带溶剂优化总不收敛
keywords:
  - scrf
  - SMD
  - IEFPCM
  - solvent
  - solvent_model
  - eps
  - epsinf
  - SMD18
  - uESE
requires_tools:
  - project_state
  - add_structure
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - list_runs
  - sync_run
  - read_run_file
  - read_log_summary
required_inputs:
  - structure_id
  - method
  - basis
  - charge
  - multiplicity
  - solvent
  - 计算目的（优化/频率、单点、溶解自由能、溶剂下自由能）
acceptance:
  - route 中的 scrf 模型与溶剂名与用户确认一致，整条 route 没有重复 scrf，也没有 CPCM
  - 溶解自由能用同一结构的同一 M05-2X/6-31G* 级气相与 SMD 单点求差，并写明是 1M→1M 还是 1atm→1M
  - 溶剂下自由能按"气相自由能 + 溶解自由能 + 1.89 kcal/mol"组合，1.89 只加一次
  - 各步日志 Normal termination，报告写明模型、级别、标准态与证据行号
steps:
  - 先定计算目的：结构/频率、溶解自由能，还是溶剂下体系自由能
  - 按目的选模型：opt freq 用 IEFPCM，能量与溶解自由能用 SMD
  - create_plan 填 solvent/solvent_model；自定义溶剂或特殊模型走 get_plan_input→set_plan_input
  - 成对准备气相与溶剂单点，读能量求差并按标准态加 1.89 kcal/mol
  - 离子液体、含 Br/I、离子体系按 SMD18/uESE/SMD-GIL 规则处理并在报告中说明
  - 复核日志回显与报告口径，不把 SMD 能量当气相能量
sources:
  - id: 42
    title: 谈谈分子模拟中的隐式溶剂模型与GB模型
    url: http://sobereva.com/42
  - id: 327
    title: 谈谈隐式溶剂模型下溶解自由能和体系自由能的计算
    url: http://sobereva.com/327
  - id: 431
    title: 通过SMD溶剂模型描述离子液体溶剂环境的方法
    url: http://sobereva.com/431
  - id: 593
    title: 比SMD算溶解自由能更好的溶剂模型uESE的使用
    url: http://sobereva.com/593
  - id: 613
    title: 显著改进SMD溶剂模型描述Br和I元素精度的溶剂模型SMD18的介绍
    url: http://sobereva.com/613
updated: 2026-11-21
---

# 隐式溶剂与溶解自由能

## 什么时候用

用户提出下列任一需求时启用本技能：

- 问"这个体系要不要加溶剂模型""用 SMD 还是 PCM/IEFPCM"；
- 要算**溶解自由能**（溶质从气相进入某溶剂），或要报**溶剂环境下体系的自由能**；
- 要在溶剂模型下做优化/振动分析，或带 SMD 的作业难收敛、出小虚频，准备换模型；
- 体系是离子、离子液体、含 Br/I，需要溶剂环境下的能量或反应自由能；
- 报告需要写清"这个能量对应哪个溶剂模型、哪个标准态"。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 用户明确只算气相 | 不用本技能，按普通任务做，不加 scrf |
| 需要显式溶剂、溶质-溶剂团簇或显式+隐式杂化模型 | 本技能只覆盖隐式溶剂；显式部分要单独建模，方案与机时先问用户 |
| 优化不收敛的通用处理（步数、震荡、Hessian 策略） | 另见 `gaussian-opt-convergence`；本技能只判断"溶剂模型是不是诱因" |
| 虚频判定与热化学口径 | 转交 `gaussian-freq-thermo`；本技能只说明 SMD 可能引入假虚频 |
| 后 HF、TDDFT 的溶剂外迭代与激发能 | 外迭代只对后 HF、TDDFT 等有意义，SCF 类方法写 externaliteration 毫无意义（327）；激发态转 `gaussian-tddft`，后 HF/方法选择转 `gaussian-method-basis` |
| 溶剂下的 pKa、氧化还原势 | 有专门流程，需用户给出实验/参比方案，不要套本技能模板 |

隐藏边界：隐式溶剂把溶剂当连续介质，表现不了强氢键、水桥、溶剂催化、溶质-溶剂间电荷转移，也处理不好膜环境和抗衡离子（42、327）。出现这些需求时必须回到用户确认是否加显式溶剂。

## 前置信息

1. `project_state` 看项目里有没有结构/方案/运行，拿到 `structure_id`。
2. 明确**计算目的**（决定模型）：
   - 只优化几何/算频率 → 溶剂只影响势能面，用 IEFPCM 即可；
   - 算溶解自由能或溶剂下自由能 → 必须有 SMD 能量；
   - 只做一次高精度单点 → 溶剂用 SMD。
3. 确认**溶剂名**：工作台表单只预置约 23 种溶剂（water/ethanol/acetonitrile/THF/DMSO 等规范名及别名），用户说"乙醇"要落到 `ethanol`。
   **列表外的合法 Gaussian 溶剂名（如 1,4-dioxane、1-butanol）`create_plan` 会抛 `InputBuildError`**：把溶剂字段留空（或 `solvent_model="none"`），在 `extra_route` 显式写 `scrf=(smd,solvent=...)`（不能再靠表单生成 scrf），或用 `get_plan_input`→`set_plan_input` 改 route；混合溶剂等另算。
4. 确认**电荷/多重度**：离子体系的溶解自由能误差天然更大，必须写对电荷。
5. 确认计算级别：优化/频率级别自由；**算溶解自由能必须用参数化级别**——SMD 用 M05-2X/6-31G*（M06-2X/6-31G* 也可以），阴离子仍用 6-31G*，不要加弥散（327）。
6. 若用户只说"帮我算溶解自由能"没给级别，先问；默认建议 M05-2X/6-31G* 并说明理由，不要静默替换。

## 标准流程

### 第 0 步：判断要不要溶剂模型

- 中性分子、局部不显离子性：溶剂对几何和频率影响很小，`opt freq` 带不带差异肉眼难辨；**但如果不确定，一律加上**，代价只是略增耗时，还能避免审稿质疑。
- 局部带显著电荷、离子性明显：**必须加**，否则优化出的结构可能与溶剂中相差甚远、定性错误。
- 研究溶液中的反应（尤其路径上出现离子性物种）：**心里没数就所有计算都加隐式溶剂**，必要时再加显式溶剂。
- 只在气相才有意义的性质（如真空中的固有结构、气相反应）不要强加溶剂。

### 第 1 步：选溶剂模型

默认策略（327）：

| 任务 | 默认模型 | 工作台落地 |
| --- | --- | --- |
| 几何优化、振动分析 | IEFPCM（`scrf=(pcm,solvent=...)`） | `solvent_model="pcm"` |
| 单点能、溶解自由能、溶剂下自由能 | SMD（`scrf=(smd,solvent=...)`） | `solvent_model="smd"` |

理由只有一句：SMD 的非极性函数形式与参数化最好，算能量最准；但 SMD 在个别体系（尤其柔性体系）会让优化难收敛、给高对称结构造出虚频，而 IEFPCM 没这个问题，且对几何/频率这类任务主要起作用的是极性部分（327）。**优化用的溶剂模型与算溶解自由能用的模型不同不冲突**（327）。

溶剂效应的组成要分清：极性部分体现静电作用与溶剂对电子分布的极化，是主体，算错会定性错误；非极性部分包括孔洞形成做功、溶剂熵效应、交换互斥与色散吸引，只有两部分都考虑，溶解自由能才能定量准确（42、327）。PCM/CPCM/COSMO 只明确规定了极性部分怎么算；SMD/SMx 才明确规定了非极性部分并分别拟合参数，所以算能量优先 SMD（327）。

必须记住的细节（327）：G09/16 的 `scrf` 默认就是 PCM（IEFPCM 形式），**默认不计算非极性部分**；要算非极性得在 `scrf` 里写 `read`，并在输入末尾写 `Dis` / `Rep` / `Cav`。SMD 默认同时给出极性与非极性贡献，非极性贡献还会单独输出。**绝不要在 Gaussian 里用 CPCM/COSMO**：CPCM 是 PCM 的近似，且 Gaussian 中对中性体系参数是错的，IEFPCM 才是更好的实现形式。水是 `scrf` 默认溶剂，写 `solvent=water` 属于多余关键词。`externaliteration` 只对后 HF/TDDFT 有意义，DFT/HF 本身是 SCF，写了没有意义。

### 第 2 步：把溶剂写进方案

1. **接口 `solvent_model` 默认是 `smd`：做 opt+freq 必须显式传 `solvent_model="pcm"`，能量单点再传 `smd`**，否则会静默生成 SMD、踩到难收敛/假虚频。常规内置溶剂：`create_plan(..., solvent="ethanol", solvent_model="pcm")`，程序用规范名生成 `scrf=(pcm,solvent=Ethanol)`（溶剂名大小写不敏感）；能量单点则传 `solvent_model="smd"` 得到 `scrf=(smd,solvent=Ethanol)`。
2. 要改模型、换自定义溶剂、加 `read` 或 `modifysph`：**不能在 `extra_route` 里再叠一个 `scrf`**（route 会出现重复关键字）。正确路径：`get_plan_input(plan_id)` 取完整 GJF → 只改 route 中的 `scrf(...)`、按需补自定义段 → `set_plan_input(plan_id, input_text=..., notes="...")` 生成新修订并记下新 plan_id → `preview_plan(新 plan_id)` → `request_submission(新 plan_id)` 交用户批准（旧批准已失效）。
3. 预检只拦结构性错误（电荷/多重度奇偶、route 单行、nproc/mem 等），**溶剂名对不对、模型与任务搭不搭，要靠 Agent 自己核对**。
4. 本工作台每次运行在远端独立目录、**不支持跨运行 `%chk` 续算**：要"气相优化 + 溶剂单点"，不能用 `geom=check` 跨作业取几何。做法是把优化后的坐标整理成新结构（`add_structure`），再为"气相单点"和"溶剂单点"各建一个方案，保证两份输入除 `scrf` 外完全一致。

### 第 3 步：算溶解自由能（最常见、最容易错）

定义：溶剂模型下的单点能减去气相单点能（327）：

```text
ΔG_solv(1M→1M) = E(scrf=smd,solvent=...) − E(同结构、同级别、无 scrf)
```

必须同时满足：

- **同一结构**：两条单点用同一份坐标（气相优化的结构一般就够；SMD 参数拟合用的就是气相结构；结构受溶剂影响大时先带溶剂优化，327）；
- **同一级别**：都用 M05-2X/6-31G*（或 M06-2X/6-31G*）；优化级别可以不同。级别越高不等于溶解自由能越准，一定要用参数化级别（327）；
- **标准态**：隐式溶剂模型算出的差值对应"1M 气相 → 1M 溶液"。化学上的溶解自由能定义是"1 atm 气相 → 1M 溶液"，所以要和实验值比较时再加 298.15 K 下 1 atm→1M 的 **1.89 kcal/mol**（327）。报告里必须写清是哪个标准态。

下面这些不要做：

- 把不同温度、溶解焓、溶解熵一起从这套流程"算出来"——没戏，参数是冲着标况溶解自由能拟合的（327）。
- 额外加平动/转动熵的溶剂校正项——文献已表明不改进反而更糟，不做（327）。
- 对质子、Li⁺、Mg²⁺ 这类电荷密度极高的单原子离子只靠 SMD 求差——必须显式+隐式杂化；质子/常见离子有现成准确值可直接引用（327）。
- 对净电荷 ±1 的多原子离子仍硬用 SMD：能算，但误差大得多，应优先建议 uESE（见第 5 步）。

### 第 4 步：算溶剂环境下体系自由能

按 327 的组合式（报告里照抄这条口径）：

```text
G(溶剂, 1M) = G(气相, 1atm) + ΔG_solv(1M→1M) + 1.89 kcal/mol
```

- 气相自由能默认就是 298.15 K、1 atm 标况；用什么级别算气相自由能与用什么级别算溶解自由能互不相干，两部分各自尽量算准（327）。
- 气相自由能由粗到细三档（327）：① 中低级别 `opt freq` 直接读 `Sum of electronic and thermal Free Energies`（精度差，不能用于发表）；② 中低级别优化+频率取 `Thermal correction to Gibbs Free Energy`，再与高精度单点相加；③ 再用准 RRHO 模型算热校正量，柔性体系更准。
- `1.89 kcal/mol` 只加一次；不要把 SMD 单点能当成气相能量再叠加。
- 若只粗略估溶剂下自由能：`opt freq` 取热校正量 + 高精度级别带溶剂单点 + 1.89 kcal/mol；这相当于用高级别算溶解自由能，精度低于参数化级别（327），报告要注明。

### 第 5 步：特殊体系按文章规则处理

- **离子液体溶剂（431）**：SMD 对离子液体没有特殊性，但很多离子液体的 SMD 参数找不全。可用 SMD-GIL 的离子液体平均参数代替缺失值：`eps=11.5`、`epsinf=2.0449`、`HBondAcidity=0.229`、`HBondBasicity=0.265`、`SurfaceTensionAtInterface=61.24`；芳香度/卤素度不属于平均参数，要按具体离子液体组成自己算（芳香碳占重原子比例、卤素占重原子比例）。写法必须是 `scrf=(smd,read,solvent=generic)` 加输入末尾参数块，表单生成不了，走 `set_plan_input`。
- **含 Br/I 或涉及卤键成断（613）**：Gaussian 不支持 SMD18，但可以 `scrf=(smd,solvent=...,read)` 后在输入末尾写 `modifysph` 再写 `I 2.74`、`Br 2.60` 覆盖 SMD 原半径。SMD18 建议配 M06-2X；若要与原文误差抵消，流程是 M06-2X 下带 SMD18 做 `opt freq`、直接读自由能再加 1.89 kcal/mol；**若存在 <100 cm⁻¹ 的低频振动，必须改用准 RRHO 模型（如 Shermo）计算热力学量，不能直接读 Gaussian 默认 RRHO 的自由能**。
  基组按原文：I 的 def2-TZVPD 是赝势基组、需配相应 ECP（走 `genecp`），Cl、Br 的 def2-TZVPD 则是全电子基组，其它元素用 def2-TZVP。该流程很贵，可用便宜基组做 `opt freq` 再单点。G16 已修正 G09 中半径修改传不到 freq 的问题。若只是想让 SMD 对离子体系好一点，文章还提到把半径整体换成 Bondi 的 SMD-B（613 末尾），但这属于用户明确要求的试验，需先确认。
- **离子体系溶解自由能（593）**：uESE 是基于 CM5 原子电荷的"后"溶剂模型，**不进入 SCF、不影响电子结构、不能算受力/Hessian**，只适合算溶解自由能；参数在气相 B3LYP/def2-TZVP 结构和波函数上拟合，所以 CM5 电荷必须在该级别下算。统计上中性体系 MAE 小于 1 kcal/mol，阴/阳离子都在 3 kcal/mol 以内，而 SMD 算阴离子约 8 kcal/mol；算 ±1 价离子强烈建议 uESE，高价离子必须显式+隐式杂化。uESE 是 Gaussian 之外的独立程序（配合 Multiwfn 生成输入），**本工作台不能自动运行**：只能向用户说明并建议手动做，不能把 uESE 结果写成工作台算的。

### 第 6 步：复核

`sync_run` → `read_log_summary` / `read_run_file`，逐条核对：

- 每步 `Normal termination`；
- 日志开头回显的溶剂模型、溶剂名、`scrf` 参数（自定义 `eps`、`modifysph` 半径）与方案一致；
- 两条单点是否为同一结构、同一方法/基组（只差 `scrf`）；
- 能量读取位置正确（单点能、自由能热校正量不要读串）；换算与标准态加项已在报告中写明。

## 输入与关键词模板

常规组合（其余部分沿用方案生成的内容）：

```text
#p B3LYP/6-311G* opt freq scrf=(pcm,solvent=Ethanol) int=ultrafine
#p M052X/6-31G* scrf=(smd,solvent=Ethanol)                 ← 溶剂单点
#p M052X/6-31G*                                            ← 同结构气相单点
```

自定义溶剂（只考虑极性部分时，327；混合溶剂按体积比混合这两个量）：写法与下面 SMD-GIL 模板相同，只是末尾参数段只写 `eps=...` 与 `epsinf=...` 两行。

SMD-GIL 离子液体（431；前 5 个参数为 SMD-GIL 平均值，`CarbonAromaticity`/`ElectronegativeHalogenicity` 是 [BMIM][NTf2] 的组成值 0.12/0.24，换体系要重算）：

```text
#p M052X/6-31G* scrf=(smd,read,solvent=generic)
Title

0 1
...坐标...

eps=11.5
epsinf=2.0449
HBondAcidity=0.229
HBondBasicity=0.265
SurfaceTensionAtInterface=61.24
CarbonAromaticity=0.12
ElectronegativeHalogenicity=0.24
```

SMD18 半径修正（613；`modifysph` 与半径行属于输入文件末尾的附加段，注意空行分隔）：

```text
#p M062X/def2TZVP opt freq scrf=(smd,solvent=acetonitrile,read)
Title

0 1
...坐标...

modifysph

I 2.74
Br 2.60
```

换算：1 Hartree = 627.51 kcal/mol；298.15 K 下 1 atm→1 M 为 1.89 kcal/mol（327）。

## 验收清单

- [ ] route 中的 `scrf` 模型与溶剂名和用户确认的一致；没有重复 `scrf`，没有 CPCM。
- [ ] 溶解自由能用同一结构、同一 M05-2X/6-31G*（或 M06-2X/6-31G*）级气相与 SMD 单点求差；阴离子未擅自加弥散。
- [ ] 报告写明该数值是 1M→1M 还是 1atm→1M；与实验值比较时已加 1.89 kcal/mol。
- [ ] 溶剂下自由能按"气相自由能 + 溶解自由能 + 1.89 kcal/mol"组合，且 1.89 只加一次。
- [ ] 所有运行 `Normal termination`，日志回显的溶剂参数与方案一致，证据行号已记录。
- [ ] 特殊模型（SMD18、SMD-GIL、自定义 eps、uESE 建议）在报告中单独说明依据与限制。

## 常见失败与诊断

| 现象/日志信号 | 原因 | 处理 |
| --- | --- | --- |
| 带 SMD 的 `opt freq` 难收敛、高对称结构出小虚频 | SMD 势能面数值噪声（327） | 优化/频率改用 IEFPCM，能量单点仍用 SMD；两套模型并存不冲突 |
| 气相优化 + 溶剂单点直接当"溶解自由能"报出 | 漏了标准态换算 | 与实验比较前加 1.89 kcal/mol，并注明 1M→1M |
| 把 SMD 单点能当气相能量继续叠加 | 概念错误 | 气相能量必须来自无 `scrf` 的单点/自由能 |
| 用高精度级别算溶解自由能，结果反而更差 | 未用参数化级别（327） | 溶解自由能固定 M05-2X/6-31G*（或 M06-2X/6-31G*） |
| 日志报错说读不到自定义溶剂 | 写了 `read` 但末尾没有参数段，或参数段前空行不对 | 按模板补齐 `eps/epsinf/...` 或 `modifysph` 段 |
| `scrf` 关键字重复 / 行为异常 | 表单已生成 `scrf`，又在 `extra_route` 叠加 | 只走 `get_plan_input`→改 route→`set_plan_input` |
| `create_plan` 报"不支持的溶剂" | 表单只预置约 23 种白名单，列表外的合法 Gaussian 溶剂（1,4-dioxane、1-butanol 等）会被拒 | 溶剂字段留空或设 `none` 后在 `extra_route` 显式写 `scrf=(smd,solvent=...)`，或 `get_plan_input`→`set_plan_input` 改 route；不要自创拼写 |
| 阴离子溶解自由能与实验差很大 | SMD 对离子体系误差大（593） | 建议 uESE 或显式+隐式杂化；不可继续用 SMD 硬报 |
| 含 Br/I 体系反应自由能偏差大 | SMD 对 Br/I 半径未经优化（613） | 用 SMD18（`modifysph` 改半径），配 M06-2X |
| 离子液体溶剂报错/结果怪 | 参数缺失或乱填 | 用 SMD-GIL 平均参数补缺，芳香度/卤素度按组成重算（431） |
| 想报非 298.15 K 或溶解焓 | 隐式溶剂模型给不出 | 直接告知用户没有可靠办法（327），不要编数值 |

## 向用户报告的口径

按"结论—证据—做了什么—下一步—风险"五段：

1. **结论**：用了哪个溶剂模型、哪个溶剂、对应哪个标准态；溶解自由能/溶剂下自由能是多少。
2. **证据**：气相与溶剂单点能量、差值、换算；日志行号；是否加了 1.89 kcal/mol。
3. **做了什么**：哪些方案（列出 plan_id/run_id）、优化与单点分别用什么模型和级别、为什么。
4. **下一步**：是否还需要 SMD18（Br/I）、uESE（离子）、显式溶剂（强氢键/离子液体），以及机时估计。
5. **风险**：级别不是参数化级别、标准态未换算、离子体系直接用 SMD、自定义参数来源不可靠等，必须明说。

示例口径：

> 乙醇中的溶解自由能为 −4.08 kcal/mol（1M→1M）。气相单点 −153.758808 Hartree、
> SMD 单点 −153.765311 Hartree（gaussian.log 相关行号已记录），差值 ×627.51 得到。
> 该值对应 1M 气相→1M 溶液；若要和文献中 1atm→1M 的溶解自由能对比，需再加 1.89 kcal/mol。
> 计算级别按 SMD 参数化要求用 M05-2X/6-31G*，优化用 IEFPCM。

## 来源与延伸阅读

- [42 谈谈分子模拟中的隐式溶剂模型与GB模型](http://sobereva.com/42)（Sobereva，最后更新 2010-04）
- [327 谈谈隐式溶剂模型下溶解自由能和体系自由能的计算](http://sobereva.com/327)（Sobereva，最后更新 2024-06）
- [431 通过SMD溶剂模型描述离子液体溶剂环境的方法](http://sobereva.com/431)（Sobereva，2018-08）
- [593 比SMD算溶解自由能更好的溶剂模型uESE的使用](http://sobereva.com/593)（Sobereva，2021-04）
- [613 显著改进SMD溶剂模型描述Br和I元素精度的溶剂模型SMD18的介绍](http://sobereva.com/613)（Sobereva，2021-08）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
