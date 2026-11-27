---
id: gaussian-output-evidence
name: 输出证据与可信性
version: 1.0.0
category: 输出
difficulty: core
task_kind: ""
default_task: ""
description: 从 Gaussian 日志读出正确级别的电子能量与热化学量，核对波函数与可比性，让结论都配上行号、参数与引用。
triggers:
  - 该从输出文件哪里读电子能量
  - 这个能量或自由能可信吗
  - 怎么引用方法、基组和程序
  - 重复不出文献里的计算数据
  - 需要 fch/wfn/cube/rwf 做波函数分析
  - 两个结果能不能直接放在一起比
keywords:
  - SCF Done
  - EUMP2
  - CCSD(T)
  - 双杂化
  - ZPE
  - fch
  - wfn
  - cube
  - rwf
  - compare_runs
requires_tools:
  - project_state
  - list_runs
  - sync_run
  - read_log_summary
  - parse_run
  - read_run_file
  - get_plan_input
  - set_plan_input
  - compare_runs
  - remote_list
  - remote_read_text
  - search_literature
required_inputs:
  - run_id
  - method
  - basis
  - charge
  - multiplicity
  - solvent
acceptance:
  - 每条结论都带日志文件名与行号，且读取位置与方法级别匹配
  - 报告写全方法/基组/溶剂/色散/温度/电荷多重度/程序版本与证据行号
  - compare_runs 判为可比；若不可比，原因已写进报告且不给出排序
  - 二进制文件（chk/fch/wfn/cube/rwf）未被声称已解析，只说明用户侧导出路径
steps:
  - 用 project_state/list_runs/sync_run 锁定运行并同步日志
  - 按方法级别在日志中定位电子能量，区分 ZPE 与热化学量
  - 用 read_log_summary/compare_runs 建证据链，必要时读原始日志
  - 核查程序差异、重复文献、实验结构三类可信性问题
  - 按报告模板输出结论、行号、可复现参数与引用
sources:
  - id: 488
    title: 谈谈该从Gaussian输出文件中的什么地方读电子能量
    url: http://sobereva.com/488
  - id: 55
    title: 高斯fch文件与wfn波函数文件的介绍及转换方法
    url: http://sobereva.com/55
  - id: 125
    title: Gaussian型cube文件简介及读、写方法和简单应用
    url: http://sobereva.com/125
  - id: 112
    title: 提取Gaussian的rwf文件信息的工具rwfdump简介
    url: http://sobereva.com/112
  - id: 314
    title: Gaussian中用TDDFT计算激发态和吸收、荧光、磷光光谱的方法
    url: http://sobereva.com/314
  - id: 573
    title: 谈谈不同量子化学程序计算结果的差异问题
    url: http://sobereva.com/573
  - id: 678
    title: 谈谈重复不出来计算化学文献里的数据的可能原因
    url: http://sobereva.com/678
  - id: 569
    title: 实验测定分子结构的方法以及将实验结构用于量子化学计算需要注意的问题
    url: http://sobereva.com/569
  - id: 370
    title: 写计算化学文章时引用理论方法、基组、程序时应注意的问题
    url: http://sobereva.com/370
updated: 2026-11-21
---

# 输出证据与可信性

## 什么时候用

用户提出下面任一需求时启用本技能：

- 问“电子能量从输出文件哪里读”“SCF Done 是不是最终能量”“这个数能不能用”；
- 要把结果写进论文、报告或答辩材料，需要说清方法级别与可信性；
- 想用 `chk`/`fch`/`wfn`/`cube`/`rwf` 做轨道、密度、ESP、AIM 等波函数分析；
- 说自己重复不出文献数据，或两个程序/两次计算的数字对不上；
- 要拿实验晶体结构、PubChem 结构直接算，或要做两组比较却不确定条件是否一致。

## 不适用与转交

| 现象/需求 | 转交 |
| --- | --- |
| SCF 不收敛、优化不收敛、虚频怎么修 | `gaussian-opt-convergence` 等诊断技能 |
| 两个构象的相对稳定性、ΔG 排序 | `conformer-compare` / `minimum-check` |
| 方法、基组、溶剂、色散怎么选 | 决策类技能 |
| Gaussian 装不上、作业一提交就失败 | `gaussian-install-env` |
| 需要 Multiwfn/GaussView 的具体操作步骤 | 本工作台不内嵌这些程序；只说明导出文件与工具 |
| 判断某篇文献结论对错 | 需用户提供原文；`search_literature` 只给题录，不能当参数证据 |

## 前置信息

1. `project_state` / `list_runs` 找到 `run_id` 并确认状态；本地没有日志先 `sync_run`。
2. `read_log_summary(run_id)` 取 `route`、`charge`、`multiplicity`、`energy_line`、`gibbs_line`、`geometry_line`、`imaginary_frequencies`。
3. `read_run_file(role="log", start_line=1, max_lines=200)` 读日志开头，确认程序版本、方法/基组、溶剂模型与溶剂、色散、温度/压力、任务类型。
4. 明确用户要的是哪种量：电子能量、ZPE、0 K 内能、焓、自由能 G，四者不能混说。
5. 要比较时，先确认两组的计算级别、溶剂、电荷/多重度、温度一致，再谈 ΔG。
6. 方法/基组/溶剂/电荷多重度缺失时先问用户，不得从旧运行静默套用。

## 标准流程

### 第 1 步：按方法级别确定读哪一行

Gaussian 输出里的能量标签与计算级别绑定（488）：

| 计算级别 | 电子能量读哪里 | archive 段标签 |
| --- | --- | --- |
| HF、普通泛函 DFT（B3LYP、M06-2X、PBE0 等） | `SCF Done:  E(...) =` | `HF=`（DFT 也写在这里） |
| MP2 | 最终能量读 `EUMP2 =`；`SCF Done`/`HF=` 只是 HF 级 | `MP2=` |
| 双杂化泛函（B2PLYP 等） | 最终读 `E(B2PLYP) =` 这类带方法名的行 | `MP2=` |
| CCSD(T) | `CCSD(T)=` | `CCSD(T)=` |
| CASSCF | `EIGENVALUES AND EIGENVECTORS OF CI MATRIX` 下的 `EIGENVALUE` | `HF=`（多态时为最高序号态） |
| TDDFT 激发态 | `Total Energy, E(TD-HF/TD-KS) =`（HF 参考时以日志实际标签为准，314） | archive 只有基态 `HF=` |
| 半经验（AM1、PM7 等） | `SCF Done`，但数值是标况生成焓，不是电子能量 | `HF=` |
| 分子力学 | `Energy=` | `HF=`（也不是电子能量） |
| 组合方法（G4、G4(MP2)、CBS-QB3 等） | 优化型任务：`xxx(0 K)=` 减 `E(ZPE)=`；`=SP` 型读 `xxx Energy=`；G4(MP2) 的 `G4MP2(0 K)=` 不在解析器覆盖内，必须读原文 | `G4MP2=` 等 |

要点（488/678）：
- 报能量必须写成“某方法/某基组下的电子能量 = 数值 Eh（gaussian.log 第 N 行）”，不能只报一个数。
- 双杂化最容易读错：`SCF Done` 只是第一步 SCF 值；GaussView 的 Results–Summary 里 `E(RB2PLYP)` 也可能是这个中间量（488 明确提醒），以日志为准。
- 优化任务的 archive 段能量对应最后一步结构；不要拿中间步能量当结果。
- 外推能量（CBS 等）方法不唯一，必须写清各步基组与外推方式（678），不能和单点级别直接混比。

### 第 2 步：区分电子能量、ZPE 与热化学量

- 电子能量不含 ZPE；ZPE 只能由 `freq` 得到（488）。
- `Sum of electronic and zero-point Energies=` = 电子能量 + ZPE，是 0 K 内能，不是电子能量。
- 内能、焓、自由能必须做振动分析才有；日志给 `Thermal correction to ...` 与 `Sum of electronic and thermal ...`。
- 组合方法的 `E(0 K)` 类量同样含 ZPE；要电子能量就减去 `E(ZPE)`。
- 日志中的 `E(RB3LYP)`/`E(UB3LYP)` 只是 `SCF Done` 的标签，即该级别电子能量，不是含 ZPE 的 E(0)。

### 第 3 步：波函数与中间文件能做什么（55/125/112）

| 文件 | 是什么、从哪来 | 能做什么 | 工作台怎么处理 |
| --- | --- | --- | --- |
| `chk` | 二进制检查点；保留 rwf 中最重要的数据 | GaussView 看轨道/振动；`geom=check`、`guess=read` 的输入 | Agent 不能下载；请用户用界面 SFTP 下载或 GaussView 打开 |
| `fch`/`fchk` | `formchk` 把 `chk` 转成的 ASCII 文件 | Multiwfn 读入做轨道、密度、ESP、AIM、ELF 等分析 | 同样不能带回本地；`remote_read_text` 只适合小文本，不能读二进制 |
| `wfn` | route 写 `output=wfn`，坐标后空行写路径（55） | 传统 AIM 分析；只含占据轨道；g 及以上角动量无法输出 | 用户侧用 Multiwfn/GaussView 处理 |
| `cube` | 格点标量文件，Gaussian、Multiwfn 等可产生；单位 bohr（125） | 等值面、密度/ESP/轨道图；Multiwfn 主功能 5 可算函数并导出 | 同上；Agent 只核对日志与文件列表 |
| `rwf` | Link 间传临时数据的主文件，正常结束自动删除；chk 是其精华副本（112） | 一般无需保留；特殊分析用 `rwfdump` 按槽位提取 | 默认拿不到，也不建议保留 |

工作台边界（必须对用户讲清）：

- Agent 侧只有 `remote_read_text` 文本读取与 `remote_list`，且只能访问项目远端目录；**没有**取回二进制 `chk/fch/wfn/cube/rwf` 的工具。下载由界面 SFTP 完成、用户本人操作。
- 因此不要说“我已分析该 fch”“从 chk 看到轨道能级”；只能说“日志显示已生成，文件在远端运行目录，需要在本地用 GaussView/Multiwfn 打开”。要做 AIM/ESP/ELF/轨道/等值面分析时，建议 fch/wfn 或 cube + Multiwfn；只看轨道和振动用 GaussView + chk。需要自定义 cube 等高级写法时，走 `get_plan_input` → `set_plan_input` 由用户确认。

### 第 4 步：核查三类可信性问题（573/678/569）

**A. 不同程序/版本之间的差异（573）**

- 基组：同一基组在不同程序中默认球谐/笛卡尔不同；Gaussian 会自动做基组简化（`int=nobasistransform` 关闭，`int=ExactBasisTransform` 只做无损简化），能量差可达 0.0001 Hartree 量级；基组定义本身也可能有版本差异。
- 方法定义：如 B3LYP 的 VWN3/VWN5 差异；G16 里 `PBE0` 关键词实际是 PBE0-DH；开壳层默认 U/RO 不同；冻核默认不同。
- 数值设置：DFT 积分格点（G16 默认 `int=ultrafine`）、积分屏蔽 `int=acc2e=N`、密度拟合（RIJ）加速、SCF 收敛限与不稳定波函数（`stable=opt`）、D3 参数版本、溶剂模型实现（如 SMD 极性部分 Gaussian 用 IEFPCM 第二版）、常数版本。
- 结论：不同程序/版本的数字不能默认严格可比；要比较就先统一能统一的设置，并写明差异。

**B. 重复不出文献数据的排查顺序（678）**

1. 结构是不是同一个：质子化态、构象、晶体还是气相、SI 坐标单位（Bohr 还是 Å）、是否少画氢、slab 厚度/覆盖率/真空层。
2. 设置是否一致：方法及参数、基组与辅助基组、溶剂模型、色散、冻核、积分精度、TDDFT 是否 TDA、热化学模型、频率校正因子。
3. 电子结构状态：净电荷、多重度、开壳层单重态是否做对称破缺、磁性体系初猜、波函数稳定性（`stable`）。
4. 算的东西和方式：垂直/绝热、相互作用能与结合能、标准/浓度校正自由能、定义不唯一的量（原子电荷、gap、分子半径）。
5. 精度预期：差别在收敛限和方法误差内就算重复出来（678 举例：二面角 123.64° vs 123.69°、反应能 −8.12 vs −8.18 kJ/mol 可接受；激发能差 0.02 eV 可接受、0.1 eV 就明显不同）。
6. 自己是否有硬伤（关键词、单位、读错数据、对称性没利用或误设高对称）；最后再怀疑文献本身。

**C. 实验结构能不能直接用（569）**

- X 光衍射给的是晶体环境下的热平均结构；柔性分子在晶体中的构象可能明显不同，不能直接拿来算气相/溶液。
- X 光给出的氢位置普遍偏短：从实验结构建模时先补足氢并优化；研究晶体环境时用冻结重原子的限制性优化、只优化氢，之后出虚频属预期，不要当错误。
- 微波谱/GED 测的是气相结构，且不是势能面极小点结构（转动常数有有效/平衡之分，GED 是热平均距离）；做几何精度对比要选对应的量。
- PubChem/ChemSpider 等下载的结构可能是从 2D 用经验算法生成的，未经确认不能当真实结构。

### 第 5 步：用工作台工具建证据链

- `read_log_summary` 给 `energy_line`、`gibbs_line`、`geometry_line` 与虚频列表；对常规任务可直接做“数值 + 行号”引用，但组合方法要按下一句核对行号。
- `parse_run` 的 `energy_hartree`：能识别组合方法时取 `final_energy_hartree`，否则取最后一个 `SCF Done`；`read_log_summary.energy_line` 却固定是最后一个 `SCF Done` 的行号——组合方法两者可能不是同一行，行号必须人工重读原文。G4(MP2)（上表点名）的 `G4MP2(0 K)=` 不在 final_energy 正则覆盖内，会回落成最后一个 SCF 能量，必须 `read_run_file` 读 `G4MP2(0 K)=`/`E(ZPE)=` 原文行；MP2、双杂化、CCSD(T)、CASSCF、TDDFT、半经验同理读 `EUMP2`、`E(方法名)`、`CCSD(T)=`、`Total Energy, E(TD-HF/TD-KS)` 原文行。
- `compare_runs` 会检查正常终止、优化收敛、分子式、方法、基组、溶剂名、电荷/多重度、温度、虚频、是否有 G、重原子 RMSD 是否同一构象，并给出不可比原因；它**不检查**色散设置、溶剂模型类型、积分精度、程序版本、SCF 稳定性、频率校正因子，这些要人工核对。
- 分页读日志：`read_run_file(run_id, role="log", start_line=..., max_lines=...)`，单次最多 500 行，按返回的 `next_line` 续读；Slurm 报错看 `role="stdout"/"stderr"`，输入看 `role="input"`，脚本看 `role="script"`。

### 第 6 步：不能声称的四类结论

1. 未正常终止或 SCF 未收敛的能量，哪怕日志里有数值。
2. 条件不一致的 ΔG：方法/基组/溶剂/温度/电荷多重度/构象任一不同都不行。
3. 没有频率数据就给出的“自由能”“热力学稳定性”。
4. 没做 IRC/TS 搜索就宣称的反应机理；没做 `stable` 就宣称的“基态波函数”。

### 第 7 步：按引用规范写报告（370）

- 方法：众所周知的基础方法可不引原文，但较高级方法、或提出者仍在世的方法要引原文；原文以程序手册给出的引用为准，不要照抄别人文章的引用。例如 B3LYP 应引 1994 年提出它的原文，而不是其灵感的 B3PW91 原文。
- 基组：无论多常用都要引；同一基组不同元素可能出自不同文章，用变体还要引变体原文。
- 程序：按官方要求引用 Gaussian 16 并写清版本号；引用写在正文，不要只放补充材料。
- 报告必须写全：程序与版本、方法、基组（含赝势/辅助基组）、溶剂模型与溶剂、色散校正、电荷与多重度、温度/压力、几何来源与优化级别、频率校正因子（如使用）、每条数据的日志行号。

## 输入与关键词模板

读能量时让 `read_run_file` 定位这些行（Gaussian 16 输出标签）：

```text
SCF Done:  E(RB3LYP) =  -XXX.XXXXXXXXX     A.U. after    N cycles
EUMP2 =  -XXX.XXXXXXXXXXXXXXX
E(B2PLYP) =  -XXX.XXXXXXXXXXX
CCSD(T)=  -XXX.XXXXXXXXXX
Total Energy, E(TD-HF/TD-KS) =  -XXX.XXXXXXXX
EIGENVALUES AND EIGENVECTORS OF CI MATRIX
Sum of electronic and zero-point Energies=  -XXX.XXXXXXXX
Sum of electronic and thermal Free Energies=  -XXX.XXXXXXXX
Normal termination of Gaussian 16 at ...
```

需要 `wfn` 时（55）：route 加 `output=wfn`，坐标区之后空一行写路径：

```text
#p B3LYP/6-31G(d) output=wfn

Title

0 1
O  0.000000  0.000000  0.000000
...

/home/user/pkuhpc/<project>/<run>/wave.wfn
```

注意：改完整 GJF 走 `get_plan_input` → `set_plan_input`，不要用 `extra_route` 叠任务关键词；每次运行在远端独立目录，旧 `chk` 不能跨运行复用。

论文/报告可直接套用的参数段模板：

```text
Gaussian 16, Revision C.01
方法：B3LYP（或 M06-2X / B2PLYP …），色散校正：D3(BJ)（若使用）
基组：6-31G(d)（几何优化）/ def2-TZVP（单点，若使用；注明赝势与辅助基组）
溶剂：SMD / water（或气相）；温度 298.15 K，压力 1 atm
电荷 = 0，多重度 = 1
几何：opt freq 优化，无虚频；电子能量 = -XXX.XXXXXXXX Eh（gaussian.log 第 N 行）
自由能 G = -XXX.XXXXXXXX Eh（gaussian.log 第 M 行）
```

## 验收清单

- [ ] 每个结论都能落到“文件名 + 行号 + 原文数值”，且读取位置与方法级别匹配。
- [ ] 电子能量、ZPE、0 K 内能、焓、自由能 G 没有混用；没有频率数据的不报 G。
- [ ] 报告含程序版本、方法、基组、溶剂、色散、温度、电荷多重度、几何来源与行号，并可在结果页导出 Markdown/CSV。
- [ ] 比较结论已过 `compare_runs`；有不可比原因时明确声明“不给排序”。
- [ ] 涉及 `chk/fch/wfn/cube/rwf` 时只描述文件与用户侧处理方式，未声称已解析二进制内容。
- [ ] 方法/基组/程序引用齐全（370），且写在正文。

## 常见失败与诊断

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 把 `SCF Done` 当成双杂化/MP2 能量 | 读了第一步 SCF 值 | 读 `E(方法名)=`、`EUMP2=` 或 archive `MP2=` |
| 把 `Sum of electronic and zero-point Energies` 当电子能量 | 该值含 ZPE | 电子能量读 `SCF Done`/`EUMP2`/`CCSD(T)=` |
| `parse_run` 能量比预期大很多 | 后 HF/双杂化/组合方法只拿到 SCF 或未覆盖 | `read_run_file` 读原始行并核对标签 |
| archive 段 `HF=` 与实际方法不符 | DFT/半经验/CASSCF 都写 `HF=` 标签 | 以日志正文的能量行为准 |
| TDDFT 能量和基态差很多 | 读的是激发态 `Total Energy, E(TD-HF/TD-KS)`（HF 参考时以日志实际标签为准） | 基态读 `SCF Done`，激发态注明态号 |
| 拿实验结构直接算结果对不上 | 晶体环境/构象/氢位置问题 | 按 569 优化氢或整体优化后再说明 |
| 不同程序数字对不上 | 基组默认、格点、冻核、方法定义差异 | 按 573 逐项排查，先统一设置 |
| `compare_runs` 报不可比 | 条件不一致/有虚频/未收敛/同一构象 | 把原因转述用户，不强行给 ΔG |
| 用户要 fch 做 ESP/AIM | 工作台不取二进制 | 说明用界面下载 + GaussView/Multiwfn 操作 |

## 向用户报告的口径

按“结论 → 证据 → 条件 → 边界 → 下一步”回复：

> **结论**：这是 B3LYP/6-31G(d) 优化后的电子能量，不是自由能。
> **证据**：`SCF Done:  E(RB3LYP) = -XXX.XXXXXXXX Eh`，gaussian.log 第 1234 行；`Optimization completed` 在第 1200 行。
> **条件**：气相、电荷 0、多重度 1；Gaussian 16 C.01。
> **边界**：没做 freq，不能给热化学量；与文献比较需先确认基组定义与溶剂条件。
> **下一步**：若需要 G，新增 opt freq 方案（给出 plan_id，需你批准后提交）。

报告必须同时给出：方法/基组/溶剂/色散/温度/电荷多重度/程序版本/证据行号，缺一视为未完成。

## 来源与延伸阅读

- [488 谈谈该从Gaussian输出文件中的什么地方读电子能量](http://sobereva.com/488)（Sobereva，最后更新 2023-09）
- [55 高斯fch文件与wfn波函数文件的介绍及转换方法](http://sobereva.com/55)
- [125 Gaussian型cube文件简介及读、写方法和简单应用](http://sobereva.com/125)
- [112 提取Gaussian的rwf文件信息的工具rwfdump简介](http://sobereva.com/112)
- [314 Gaussian中用TDDFT计算激发态和吸收、荧光、磷光光谱的方法](http://sobereva.com/314)
- [573 谈谈不同量子化学程序计算结果的差异问题](http://sobereva.com/573)
- [678 谈谈重复不出来计算化学文献里的数据的可能原因](http://sobereva.com/678)
- [569 实验测定分子结构的方法以及将实验结构用于量子化学计算需要注意的问题](http://sobereva.com/569)
- [370 写计算化学文章时引用理论方法、基组、程序时应注意的问题](http://sobereva.com/370)

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
