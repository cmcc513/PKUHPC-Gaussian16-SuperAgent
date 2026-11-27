---
id: gaussian-input-hygiene
name: 输入与关键词规范
version: 1.0.0
category: 输入
difficulty: core
task_kind: ""
default_task: ""
description: 按 GJF 分段结构逐项核对输入，按 331 清单清除多余或有害关键词，并正确处理对称性、5d/6d 与积分格点。
triggers:
  - 帮我检查输入文件
  - Gaussian 报错输入格式
  - 关键词是不是写多了
  - nosymm 要不要加
  - int=ultrafine 要写吗
  - 5d 还是 6d
keywords:
  - route
  - nosymm
  - symm
  - int=ultrafine
  - 5d
  - 6d
  - scf=tight
  - guess
  - pop=full
  - geom=check
  - "%nprocshared"
  - "%mem"
requires_tools:
  - project_state
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - sync_run
  - read_run_file
  - read_log_summary
required_inputs:
  - structure_id 或待检查的 GJF 原文
  - 计算目的与任务类型
  - method
  - basis
  - charge
  - multiplicity
acceptance:
  - GJF 各分段完整（Link0/route/title/电荷多重度/坐标/附加段/末尾空行），电荷多重度与结构一致
  - Link0 显式写 %nprocshared=<核数> 与 %mem=<内存>，且与 Slurm 申请的核数/内存一致（缺任意一行都不算合格）
  - route 中无重复或矛盾关键词；每个被删或被保留的可疑关键词都能指出 331/297/51/69 的依据
  - 需要用户确认的项（方法、基组、对称性、电子态、特殊关键词）已确认并写入 notes
  - 日志回显的方法、基组、溶剂、格点、对称性与方案一致
steps:
  - 核对 Link0 的 %nprocshared/%mem 与 Slurm 申请一致（手改 GJF 时最易漏）
  - get_plan_input 取完整 GJF，按分段自检表逐项核对
  - 按 331 清单逐条排查多余/被滥用关键词，给出规范写法
  - 按 297/51/69 决定 nosymm、5d/6d 与积分格点
  - set_plan_input 写回完整 GJF 并 preview_plan
  - 同步后读日志回显，确认方法/基组/溶剂/格点与方案一致
sources:
  - id: 27
    title: 写高斯输入文件的不错的参考
    url: http://sobereva.com/27
  - id: 331
    title: 常见的多余的和被滥用的Gaussian关键词
    url: http://sobereva.com/331
  - id: 297
    title: 谈谈Gaussian中的对称性与nosymm关键词的使用
    url: http://sobereva.com/297
  - id: 51
    title: 谈谈5d、6d型d壳层基函数与它们在Gaussian中的标识
    url: http://sobereva.com/51
  - id: 69
    title: 密度泛函计算中的格点积分方法
    url: http://sobereva.com/69
updated: 2026-11-21
---

# 输入与关键词规范

## 什么时候用

- 用户贴来一个 GJF、或让 Agent 检查/整理工作台方案生成的输入；
- 作业报错怀疑是输入格式问题（段错位、缺空行、关键字拼错、基组段不全）；
- 用户问"这个关键词要不要写""要不要加 nosymm""要不要写 int=ultrafine""5d 还是 6d"；
- 方案来自文献、"祖传关键词"或 AI 生成，需要按文章标准清理；日志回显的方法/基组/溶剂/格点与方案对不上，需要回查输入。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 要选泛函/基组/色散校正 | 转 `gaussian-method-basis`（色散另见 `gaussian-dispersion`）；本技能只核对写法，不替用户选级别 |
| 要选隐式溶剂模型、配 scrf 参数 | `gaussian-solvation` |
| 多步 Link1、IOp、非标准路径 | `gaussian-multistep-link` |
| SCF 不收敛本身；虚频/热化学口径 | 分别转 `gaussian-scf-convergence`、`gaussian-freq-thermo`；本技能只负责把 `IOp(5/13=1)`、`scf=xqc` 等错误写法拿掉 |
| 几何优化不收敛本身 | `gaussian-opt-convergence` |
| 混合基组/genecp/赝势的完整输入写法 | 本技能只给原则；具体基组段必须按用户确认的基组来源写，拿不准就问 |
| 纯结构问题（元素/电荷/多重度与化学不符） | 先回用户确认结构，不能靠改关键词"修好" |

## 前置信息

1. `project_state` 确认项目、结构、方案；有 plan_id 时 `get_plan_input(plan_id)` 读**完整 GJF 原文**，不要凭记忆判断。
2. 确认任务类型（`single_point`/`opt`/`opt_freq`/`freq`/`ts`/`irc`/`scan`/`td`/`nmr`/`custom`）与目的，才知道哪些关键词该有、哪些该删。
3. 确认 method、basis、charge、multiplicity 的来源：用户明确给过，还是方案里已有？缺失的必须问，不能静默填默认值。
4. 确认输入来源：工作台表单生成、用户手写、文献/他人提供、AI 生成。后两类要按 331 重点审查。
5. 若是用户手写 GJF、且写法不确定，可建议按 27 的办法查 Gaussian 自带 test 例子（`tests` 目录与 `tests.idx`）核对格式，不要自创格式。

## 标准流程

### 第 0 步：按分段结构核对 GJF

> **硬性要求（每一个 input.gjf 都要满足）**：Link0 必须显式写 `%nprocshared=<核数>` 和 `%mem=<内存>`，
> 且与 Slurm 申请的 `-n` 核数、内存一致。缺任何一行都不提交：Gaussian 会退回环境默认线程数
> （常见是整机 64 线程）和默认内存，与调度分配严重不符时会被拖慢数倍甚至被 OOM 杀掉。
> 手工改写 GJF（尤其 `set_plan_input`）时最容易漏掉这两行——写完先看第 1、2 行对不对。

Gaussian 输入按段解析，任何一段错位都会导致后面全错：

| 段 | 内容 | 常见错误 |
| --- | --- | --- |
| Link0 | `%nprocshared`、`%mem`、`%chk` 等 `%` 行 | `%mem` 超过调度申请；`%chk` 路径/文件名非法；该有 chk 的任务（如 td）没写 |
| route | 以 `#` 开头的**单行**，方法/基组/任务关键词 | 拼错关键字；方法或基组里带空格；重复 `opt`/`freq`/`scrf` |
| title 与相邻空行 | title 任意文字但不可省；前后空行分隔 route 与电荷多重度 | 少空行 → 电荷多重度行被当成 title，报错或算错体系；多空行同样错位 |
| 电荷多重度 | 例如 `0 1` | 与电子数奇偶矛盾；与结构/自旋态不一致 |
| 坐标 | 元素符号 + 三个坐标（默认埃） | 元素符号非法；原子数与结构不符；坐标行多/少 |
| 附加段 | ModRedundant 行、`gen`/`genecp` 基组与赝势、`read` 段等 | 位置放错；`opt=modredundant` 没配；基组段元素没覆盖全；段间空行不对 |
| 末尾空行 | 输入文件最后必须有空行 | 缺末尾空行 → `End of file` 类报错 |

自检顺序：先看段落是否齐全、顺序是否正确，再看 route 关键词，最后看坐标与附加段。**段落错位时不要只改关键词**，先把结构补对。

### 第 1 步：按 331 清理多余和被滥用关键词

总原则是 Sobereva 的剃刀原理：**如无必要，勿增关键词**；达到同一目的用的关键词越少，通常说明越有经验（331）。逐条核对：

| 多余/有害写法 | 为什么 | 规范写法 |
| --- | --- | --- |
| `scf=maxcyc=几百`、`scfcyc=几百`、`opt=maxcyc=几百`、`optcyc=几百` | 加大迭代/步数上限不是收敛技巧，多数情况只是浪费机时 | 删；不收敛按 SCF/优化技能处理 |
| `freq=noraman` | 只有 HF 做 freq 默认算 Raman，其它方法默认不算，写了白写 | 删 |
| `IOp(5/13=1)` | SCF 不收敛仍继续，是掩耳盗铃；官方也明确表态反对 | 删，先解决 SCF 不收敛 |
| `scrf` 里写 `CPCM` | CPCM 是 PCM 的近似，Gaussian 里对中性体系参数还有错 | 绝不用；优化/频率用默认 PCM，能量用 SMD（详见溶剂技能） |
| 不需要时写 `nosymm` | 白丢对称性加速与不可约表示；只有三类用途（见第 2 步） | 删，除非属于 297 的三类用途 |
| `scf=tight` | G09 起 SCF 收敛限默认就是 tight | 删 |
| 给非 DFT 方法设 `int=fine`/`int=ultrafine`，或 G16 里重复写 `int=ultrafine` | 积分格点只对 DFT 有意义；G16 默认已是 ultrafine | 非 DFT 方法不设、重复的删；但**程序模板自带的那一处 `int=ultrafine` 必须保留、不得重复写**（opt/opt_freq 缺它程序会给 WARNING），只有明尼苏达泛函难收敛时才考虑再显式提高 |
| `test`、`sp` | `test` 无意义；`sp` 本是单点默认 | 手写输入里的删；**平台 `single_point` 模板自带的 `sp` 属模板项，保留、不必删** |
| 开壳层/闭壳层方法名前写 `U`/`R` | 多重度 1 默认 R，>1 默认 U | 删；只有自旋极化单重态才需要明确写 `U` |
| 激发态写 `root=1`；开壳层参考态写 `singlet`/`triplet`/`50-50` | root=1 是默认；这三个只对闭壳层参考态有意义 | 手写时删；**平台 `td` 模板自带的 `td=(nstates=...,root=...)` 是模板项，保留、不要重复加** |
| `freq=numer`、`polar=enonly` | 有解析导数时白费几十到几百倍时间，精度还更低 | 用 `freq`、`polar` |
| `scrf` 里写 `solvent=water` | 水是默认溶剂 | 删 |
| `opt=calcall` 时又写 `freq` | calcall 最后一步 Hessian 精确，程序自动做振动分析 | 删 `freq` |
| 乱用 `density`（SCF 类型、`density=current`、opt freq 任务） | 多数场合多余或毫无影响 | 只在需要后 HF/激发态密度或保险的 `out=wfn` 场合写 |
| 在 SCF 类方法（HF/DFT/半经验/MCSCF）上写 `scrf=externaliteration` | 外迭代只对后 HF、TDDFT 等有意义 | 删 |
| `gen pseudo=read` | 老版本写法 | 用 `genecp` |
| 在 `opt`/`freq`/超极化率等涉及导数的任务里写 `scf=conver=6` | 能量收敛够了不代表波函数导数够准，可能导致优化震荡、频率不准 | 用默认收敛限；仅 SCF 实在难收敛且精度要求低时短期用 |
| `IOp(1/8=x)`、`IOp(6/7=3)` | 有对应关键词却被写成 IOp | 用 `opt=maxstep`（须配 `notrust`）；轨道系数用 `pop=full`（但见下一行） |
| `pop=full` | 输出文件急剧膨胀，打开/传输都变慢 | 删；需要轨道系数就保留 fch 文件 |
| `scf=xqc`/`scf=qc` 当默认、`int=Acc2E=12` | 前两者每步贵好几倍且说明波函数可能有问题；G16 已默认 Acc2E=12 | 删；想省时可显式 `int=acc2e=10` |
| `NMR=GIAO`、`guess=huckel` 等默认项 | GIAO 是默认且最好；默认初猜通常最佳，换初猜常更慢甚至不收敛 | NMR 写 `nmr`；初猜删掉 |
| `gfinput`、`gfprint`、无意义分割 `%rwf` | 打印基组定义日常用不上；分割 rwf 只在单个 scratch 分区不足时有意义 | 日常计算删；**仅在核对基组/ECP 时临时使用 gfinput/gfprint**（见 `gaussian-basis-ecp`） |
| QST2/QST3 里写 `noeigen`、SCF/TD 里写 `direct` | QST 不逐步做 Hessian 本征值检测；SCF/TD 默认算法就是 direct | 删 |
| `scrf` 里写 `read` 但末尾没有自定义溶剂段 | 无意义，且可能把其它信息误读成溶剂参数 | 删 `read`，或补齐参数段 |

温度/压力与 geom 类选项按同一原则处理：默认条件够用就不写；用户明确要非默认热化学条件时才加 `temperature`/`pressure`，并写进报告；不要用 IOp 去改温度/压力（IOp 规范另见多步与 Link 技能）。`geom=check`/`readfc` 这类依赖旧 chk 的写法在本工作台**默认不可用**（每次运行独立目录、不支持跨运行 chk），除非用户明确要求并人工确认文件位置。

### 第 2 步：对称性与 nosymm（297）

事实：Gaussian 默认**开启对称性**——先把输入坐标转到标准朝向，再判断点群并利用对称性加速，同时给出轨道/振动模式的不可约表示。

`nosymm` 只有三个正当用途：

1. **需要实际坐标与输入一致**：沿某键轴加 `field` 外电场、做密度差图、CDA/ETS-NOCV 等要求片段与整体坐标对应的分析；
2. **让优化/扫描轨迹连续**：默认每步都被转到标准朝向，轨迹在可视化时剧烈跳变（另一种办法是改读 Input orientation）；
3. **对称破缺计算**：体系本身有对称性时，加 `nosymm` 才容易得到对称破缺态。

不属于这三类就不要写 `nosymm`；盲写会白丢加速、丢掉不可约表示。另注意：`nosymm` 只是禁止利用对称性，**不等于限制或破坏对称性**——高对称初始结构即使写了 `nosymm` 也可能一直保持（297）。

对称性相关的其余规则：

- 默认判断标准较严，坐标精度不足时判不出真实点群，可加 `symm=loose`（更宽松用 `symm=veryloose`）。
- 优化中对称性可能自发降低：常见诱因是弥散函数和 DFT 积分格点精度不够（尤其 M06-2X 这类对格点敏感的泛函）。处理顺序：去掉弥散函数重优化 → 提高积分格点 → 换泛函/用不依赖格点的方法；若仍降低，很可能高对称结构不稳定，低对称结构才是真正的极小点（297、69）。
- 想 100% 保持对称性只能按对称性写内坐标并用 `opt=z-matrix`，代价大；想主动破坏对称性就人为扰动初始结构。
- 对称性判断结果要在日志里核对：点群、不可约表示、以及是否真的利用了对称性。

### 第 3 步：5d/6d 与基函数计数（51）

- Gaussian 一般默认用 **6d**（6 个笛卡尔型 d 函数）；用 `gen` 等关键词时往往默认 5d。5d 输出里的 `D 0`、`D+1`、`D-1`、`D+2`、`D-2` 只是标识，不是复数轨道。
- 5d 与 6d 的独立基函数数目不同：同一基组在两种设置下 `basis functions` 数会差；6d 比 5d 多一个近似 s 型的 `r²` 函数，还会带来一定线性相关问题，并不比 5d 更好。
- 若同时有 d 和 f：5d 应配 7f，6d 应配 10f。
- **核对口径**：与文献、其它程序或另一批结果比较前，先确认 5d/6d 设置一致（基函数数目、能量都可能不同）。工作台表单里改不了 5d/6d 时，走 `set_plan_input`，并先问用户要用哪一种，不能悄悄改。

### 第 4 步：DFT 格点积分精度（69）

- 只有 DFT 才有交换-相关能格点积分；HF、半经验、后 HF 不涉及，给它们设 `int=` 没有意义（331）。
- G16 默认 `int=ultrafine`，G09 默认 `int=fine`；本工作台 route 已默认写 `int=ultrafine`，**不要再叠加**（331）。只有明尼苏达系列泛函（M06HF、M06-2X 等）对格点敏感，SCF/优化不收敛时优先考虑提高格点（331、69）。
- 格点太粗会破坏旋转不变性（同一分子不同朝向能量不同）；频率计算中整体转动模式频率明显偏离 0 时，往往提示积分精度不够，需要更细格点（69）。
- 优化收敛限与格点要配套：`opt=tight` 建议结合 `int=ultrafine`，`opt=verytight` 建议结合更细的 `int=grid=199974`（69）。
- Meta-GGA 类泛函（如 M05-2X）对格点比 GGA 更敏感，必要时用更大格点（69）。
- 需要量化比较不同体系能量差时，必须用**相同格点设置**、用同一程序的结果（69）。

### 第 5 步：在工作台里落实修改

1. 表单能覆盖的（方法、基组、任务、溶剂、色散、nproc、mem、partition、walltime）直接 `create_plan` 填，不要手改 GJF。
2. 需要删/改关键词：`get_plan_input(plan_id)` 取全文 → 编辑完整 GJF → `set_plan_input(plan_id, input_text=..., notes="改了哪些、依据")`；**不要用 `extra_route` 叠加重复关键字**（如已有 `opt=` 再叠 `opt=`）。
3. `set_plan_input` 会产生新 plan_id、旧批准失效；随后必须 `preview_plan`，再 `request_submission` 交用户本人批准。
4. 预检只拦结构性错误（route 缺失/非单行、电荷多重度与电子数矛盾、nproc/mem 超限、method/basis 含空格等），**它不判断科学性**；格点、对称性、关键词取舍都要 Agent 自己负责。
5. 输入末尾空行、`%chk`、`%nprocshared`、`%mem` 由程序生成时已是正确格式；手工改写时要保留这些约定。

### 必须停下来问用户的情况

- 要改方法、基组、泛函、色散校正（哪怕是为了收敛）；要加特殊关键词：`field`、`genecp`、`opt=z-matrix`、`freq=hpmodes`、`temperature`/`pressure`、`geom=check/readfc` 等；
- 要确认对称性与电子态：点群是否保持、多重度、是否开壳层、是否做对称破缺；
- 用户给的写法来自文献/他人/AI 且与 331 清单冲突（如 `IOp(5/13=1)`、`scf=xqc`、`pop=full`）；或电荷/多重度与结构对不上，无法从化学常识判断。

### 第 6 步：复核日志回显

`sync_run` → `read_log_summary` / `read_run_file` 读日志开头，核对：

- 方法、基组是否与方案一致；基函数数目是否与 5d/6d 选择相符；`NAtoms`、电荷、多重度是否与结构一致；
- `scrf` 溶剂模型/溶剂名、积分格点设置是否与方案一致；
- 对称性是否被判出并利用（点群、不可约表示）；若用户要求保持对称性，确认优化过程中未意外降低。

## 输入与关键词模板

最小可用 GJF 骨架（工作台生成的方案已满足，用户手写时按此核对）：

```text
%nprocshared=8
%mem=16GB
%chk=job.chk
#p B3LYP/6-31G(d) opt freq int=ultrafine

Title

0 1
C   0.000000   0.000000   0.000000
...

```

常见写法整改对照（改完仍要 `preview_plan`）：

```text
#p B3LYP/6-31G(d) opt freq int=ultrafine scf=tight freq=noraman   ← 原写法
#p B3LYP/6-31G(d) opt freq int=ultrafine                          ← 删默认项后（程序模板自带的 ultrafine 保留）

#p U B3LYP/6-31G(d) opt freq guess=huckel pop=full gfinput nosymm ← 原写法
#p B3LYP/6-31G(d) opt freq int=ultrafine                          ← 单重态默认 R，其余无必要

#p B3LYP/6-31G(d) opt=calcall freq                                ← 原写法
#p B3LYP/6-31G(d) opt=calcall int=ultrafine                       ← calcall 自带频率分析

#p B3LYP/6-31G(d) opt=modredundant int=ultrafine                   ← 扫描/限制性优化时
B 1 2 S 20 0.05                                                    ← ModRedundant 行在坐标后
```

## 验收清单

- [ ] GJF 分段齐全、顺序正确；title 与电荷多重度没有被空行错位；末尾有空行。
- [ ] Link0 显式写了 `%nprocshared=<核数>` 和 `%mem=<内存>`，且与 Slurm 申请的核数/内存一致（缺任意一行都算不合格）。
- [ ] 电荷/多重度与结构一致，`preview_plan` 无阻断项。
- [ ] route 中没有重复或矛盾关键词（`opt`/`freq`/`scrf` 各只出现应有的次数）。
- [ ] 331 清单逐条过完；每个被删关键词都能说出依据，没有为了"保险"保留无用关键词。
- [ ] `nosymm`/`symm=loose`、5d/6d、`int=` 的取舍有明确理由，且已写入 notes 或报告。
- [ ] 需要用户确认的项目（方法/基组/对称性/电子态/特殊关键词）已确认；日志回显的方法、基组、溶剂、格点、对称性与方案一致，证据行号已记录。

## 常见失败与诊断

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 报错读不到坐标 / `End of file in ZSymb` / 提示 `Title Card Required` | 空行缺失或多余，电荷多重度被当 title、坐标被当电荷行 | 按分段骨架重排空行，`get_plan_input` 逐行核对 |
| `End of file in input` | 末尾缺空行；`gen`/`genecp`/`read` 段没写完 | 补末尾空行与附加段 |
| `Unrecognized keyword` / `Illegal keyword` | 关键字拼错、重复、写在不允许的位置 | 对照手册与 331 清单改正；重复的直接删 |
| SCF 报错或电子数异常 | 电荷/多重度写错 | 停下问用户，不能靠改关键词硬算 |
| 基函数数目/能量与文献对不上 | 5d/6d 设置不同；基组写法不同 | 统一 5d/6d 后重算，报告注明（51） |
| 点群判断与预期不符 | 坐标精度不足、默认判断标准严 | 对称化结构后重试，必要时 `symm=loose`（297） |
| 优化中对称性意外降低 | 弥散函数、积分格点精度不足（尤其 M06-2X） | 去弥散重优化 → 提高格点 → 换泛函；仍降低则低对称可能是真极小点（297、69） |
| 频率出现小虚频、整体转动模式偏大 | 格点/优化收敛不足或几何问题 | 更细格点 + 更严优化收敛限（69） |
| 输出文件异常巨大/传输慢、计算时间远超预期 | `pop=full`、`gfprint`、`%rwf` 分割、`nosymm`、`freq=numer`、`int=` 过度提高 | 按 331/297 逐项清理 |
| 日志开头 `Default is to use a total of 64 processors` / 单步 wall time 异常长 | 输入缺 `%nprocshared`，Gaussian 用环境默认线程数，与 Slurm `-n` 严重超订 | 补 `%nprocshared=<核数>`（与 `-n` 一致）后重新提交 |
| 作业被 OOM killed / `Erroneous Write` | 输入缺 `%mem`，或 `%mem` 超过调度内存 | 补 `%mem=<内存>` 并确保不超过申请值 |
| 关键词明明写了却没生效 | 关键字不在该任务/该 Link 下生效，或写在错误段 | 查手册确认适用范围；不要用 IOp 绕过 |

## 向用户报告的口径

1. **结论**：输入是否合规；如果不合规，问题属于格式、关键词还是电子态。
2. **证据**：指出具体段落/关键词与行号（来自 `get_plan_input` 的 GJF），说明依据（331/297/51/69）。
3. **改了什么**：删了哪些关键词、加了哪些、为什么；是否重新预检、新 plan_id。
4. **待确认**：方法/基组/对称性/电子态/特殊关键词里哪些必须用户拍板。
5. **风险**：删除默认关键词不影响结果；但改格点、对称性、5d/6d 会影响能量可比性，必须在报告里说明。

示例口径：

> 这条 route 里有 `scf=tight`、`freq=noraman`、`int=ultrafine` 和 `nosymm`。前三个在 G16 下都是多余项（scf 默认 tight、非 HF 的 freq 默认不算 Raman、G16 默认 ultrafine，331），`nosymm` 不属于 297 列出的
> 三类用途，会白丢对称性加速。已按完整 GJF 走 set_plan_input 删除并重新预检（新 plan_id=…），请你批准。

## 来源与延伸阅读

- [27 写高斯输入文件的不错的参考](http://sobereva.com/27)（Sobereva，写于约 2008 年）
- [331 常见的多余的和被滥用的Gaussian关键词](http://sobereva.com/331)（Sobereva，最后更新 2026-08）
- [297 谈谈Gaussian中的对称性与nosymm关键词的使用](http://sobereva.com/297)（Sobereva，最后更新 2021-11）
- [51 谈谈5d、6d型d壳层基函数与它们在Gaussian中的标识](http://sobereva.com/51)（Sobereva，最后更新 2011-07）
- [69 密度泛函计算中的格点积分方法](http://sobereva.com/69)（Sobereva，最后更新 2011-08）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
