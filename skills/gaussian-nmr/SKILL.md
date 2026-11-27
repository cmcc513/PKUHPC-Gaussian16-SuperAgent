---
id: gaussian-nmr
name: NMR化学位移
version: 1.0.0
category: 任务
difficulty: core
task_kind: nmr
default_task: nmr
description: 算 1H/13C 等 NMR 化学位移：选泛函基组（revTPSS/pcSseg-1、B972）、同级别 TMS 参考或标度法、读屏蔽张量并给出可追溯的 ppm。
triggers:
  - 算 NMR 化学位移
  - 屏蔽张量 / Isotropic 输出
  - 计算氢谱或碳谱
  - TMS 参考物
  - revTPSS/pcSseg-1
  - 标度法（scaling）换算化学位移
keywords:
  - nmr
  - giao
  - csgt
  - TMS
  - pcSseg-1
  - revTPSS
  - B972
  - NICS
  - IOp(10/93=2)
requires_tools:
  - project_state
  - get_panel_state
  - add_structure
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - add_to_batch
  - submit_batch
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
  - 目标核（1H / 13C / 其他）
  - solvent 与 solvent_model
  - 参考物与换算方式（TMS 标准法或标度法）
acceptance:
  - 日志正常终止，且每个目标核都有可定位的 Isotropic 屏蔽值（记录行号）
  - 参考物与目标分子用完全相同的 method/basis/溶剂计算，或写清标度法的参数来源与级别
  - 报告写清方法/基组/溶剂模型/参考物/换算公式，ppm 值标明单位与符号约定
  - 结构已优化（合适级别）；柔性分子已说明构象处理方式，未做平均时明确标注风险
steps:
  - 确认目标核、实验溶剂与参考物，以及要标准 TMS 法还是标度法
  - 检查结构已在合适级别优化，并选定泛函/基组路线（revTPSS/pcSseg-1 + IEFPCM 优先，否则 B972/def2-TZVP）
  - 用 create_plan 建 nmr 方案；自定义基组或 nmr=csgt 走 get_plan_input→set_plan_input
  - preview_plan 通过后 request_submission，等用户本人批准；TMS 用同级别单独建方案
  - 运行后 read_run_file 读各核 Isotropic 值并换算 ppm，同时记录行号
sources:
  - id: 354
    title: 谈谈如何又好又快地计算NMR化学位移
    url: http://sobereva.com/354
  - id: 623
    title: revTPSS泛函结合pcSseg-1基组是计算NMR很好的选择
    url: http://sobereva.com/623
  - id: 670
    title: 基于Gaussian的NMR=CSGT任务得到各个轨道对NICS贡献的方法
    url: http://sobereva.com/670
updated: 2026-11-21
---

# NMR化学位移

## 什么时候用

- 用户要算 1H/13C（或其他核）的 NMR 化学位移、屏蔽张量、谱图指认，或比较计算值与实验 ppm。
- 用户提到 TMS 参考、标度法（scaling）、`revTPSS/pcSseg-1`、`B972`、`nmr=giao`、`nmr=csgt`、芳香性 NICS。
- 日志里出现 `Isotropic =`、`Anisotropy =`、`XX=`/`YY=`/`ZZ=` 等屏蔽张量块，或 `NMR` / `GIAO` 字样。
- 用户问"屏蔽值怎么变成化学位移""为什么我的 ppm 和实验差很多""NMR 要不要优化结构/加溶剂/用多大基组"。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 结构未优化、优化不收敛或频率有虚频 | 先按 `gaussian-opt-convergence` 处理；NMR 对结构很敏感，结构不可靠时 ppm 不可解释 |
| 需要振动校正/非谐效应或更高精度的绝对屏蔽 | 文章明确其精度结论是忽略振动校正后的经验结果（623）；这类需求超出本技能，转人工并说明限制 |
| 重原子、相对论效应显著的体系 | 文章只针对常见有机体系的 H/C 等，其他元素结论未覆盖；转 `gaussian-special-systems` 评估 |
| 要画 NMR 谱、拟合实验谱或做构象权重平均 | 需 Multiwfn 等外部程序；Agent 不能运行，只交付 ppm 表与行号，绘图由用户完成 |
| 需要 NBO/NCS 分解、AICD、自写批处理脚本 | 外部程序，转人工；本技能只说明所需文件与输入写法 |
| 要写自定义/混合基组（pcSseg 的 gen 段）但不确定格式 | 转 `gaussian-basis-ecp` 核对其 gen/genecp 写法 |
| 泛函/基组选择的一般性问题，或结果可信性与证据规范 | 转 `gaussian-method-basis`、`gaussian-output-evidence` |
| 只是要激发态/吸收光谱 | 转 `gaussian-tddft` |
| 要算 NICS 芳香性 | 用本技能"进阶：NMR=CSGT 与 NICS"部分；逐轨道分解受工作台 chk 限制，见下文 |
| 体系内有强氢键、必须显式溶剂或做 QM/MM | 文章只讨论隐式溶剂下的常规有机体系，这类需求转人工评估，不要直接把隐式溶剂结果当最终答案 |

## 前置信息

1. `project_state` / `get_panel_state` 查已有结构、方案和运行；项目里没有结构时用 `add_structure` 加入用户提供的 XYZ；不臆造 structure_id、run_id 和坐标。
2. **先问清目标**：算什么核（1H、13C 还是其他）、实验溶剂与参考物（通常 TMS）、要绝对屏蔽值 σiso 还是化学位移 δ（ppm）。
3. 结构：已在合适级别优化。文章测过：B3LYP/6-31G* 在真空下优化就够，换更贵的优化基组对 NMR 结果影响不大且无明显规律（623）；若结构已在其他恰当级别优化好，可直接拿来算 NMR，不必为 NMR 专门重优化（623）。
4. 柔性分子：不同构象的化学位移不同，构象分布是主要误差来源之一（354）；要构象搜索与玻尔兹曼平均，这一步需要外部工具，由用户提供多构象结构或在报告中声明未做平均。
5. 方法与基组路线（默认 + 升级见"标准流程"）：若有 pcSseg-1 基组定义，首选 revTPSSrevTPSS/pcSseg-1 + IEFPCM 氯仿（623 的验证条件）；没有则用 B972/def2-TZVP；最省事可与标度法配套用 B3LYP/6-31G(d)。
6. 参考物：TMS 必须与目标分子用**完全相同**的 method/basis/溶剂/换算方式；用标度法时不需要算 TMS，但要拿到对应级别的拟合参数。
7. 电荷/多重度由用户确认；开壳层体系若做逐轨道分析，β 轨道序号规则特殊（670）。
8. 成本：DFT 的 NMR 单点是常规开销；Gaussian 里 MP2 做 NMR 极其昂贵（354/623），默认不用 MP2。按工作台常规方式申请 nproc/mem 即可。

## 标准流程

### 第 0 步：选级别与换算方式

| 路线 | 方法/基组 | 如何换算 | 适用与依据 |
| --- | --- | --- | --- |
| A（首推，需 pcSseg-1 定义） | 优化 B3LYP/6-31G(d)；NMR 用 `revTPSSrevTPSS/pcSseg-1` + IEFPCM 氯仿（623 的验证条件） | TMS 同级别求差 | 1H 与标度法相当，13C 略逊标度法但优于其他普通泛函/MP2 大基组（623，IEFPCM 条件） |
| B（表单最省事，标度法） | 优化 B3LYP/6-31G(d) 气相；NMR 用 B3LYP/6-31G(d) + SMD 氯仿 | δ=(截距−σiso)/(−斜率) | 354 推荐的标准省事路线；1H 可直接用文章给的该级别参数，13C 需用户提供该级别参数或改用 TMS 标准法 |
| C（无 pcSseg、不用标度法） | 优化 B3LYP/6-31G(d)；NMR 用 `B972/def2-TZVP` + IEFPCM 氯仿 | TMS 同级别求差 | 354 的通用推荐：B97-2 在 Gaussian 写作 B972；pcSseg-1 比 def2-TZVP 更划算 |
| 交叉检验 | A 与 B 各算一次 | — | 623 建议两法互相验证，结果差异大时先查结构/构象 |

关键事实（写报告要引用）：

- Gaussian 的 `nmr=giao` 就是 GIAO；GIAO 是公认首选且 Gaussian 默认，额外写 `=GIAO` 属多余（354）。**不要在 `extra_route` 里再写 `nmr=`**，模板已含。
- 基组：6-31G**/def2-SVP 很糙，6-311G(2d,p) 凑合，def2-TZVP 比较理想，def2-QZVP/cc-pVQZ 完美；**弥散函数对 NMR 没有意义**，只会暴增耗时（354）。pcSseg-1 大小约等于 6-31G**，NMR 精度却接近 def2-TZVP/cc-pVTZ；pcSseg-0 比 6-31G** 还小，pcSseg-2 更大但改进有限（354）。
- 泛函：KT 系列专为磁性质设计但 Gaussian 不支持；B97-2（写作 B972）长期是通用推荐（354）；623（2021）首推 revTPSS/pcSseg-1：在 IEFPCM 氯仿下，1H 与标度法相当、13C 略逊标度法（623）。revTPSS 在 Gaussian 中必须写成 `revTPSSrevTPSS`，表示交换与相关都用 revTPSS（623）。
- WC04/WP04 是专为氯仿下碳/氢谱设计的泛函（在 BLYP 基础上用 IOp 改参数，原文参数化时配 6-311+G(2d,p) 和 IEFPCM）；但标度法出现后它们在精度上没有优势，还要被迫带上多余的弥散函数，不建议作为默认（354）。
- 溶剂：用隐式溶剂表现实际溶剂（实验多为氯仿）。623 的精度结论基于 **IEFPCM 氯仿**，354 的标度法参数基于 **SMD 氯仿**——按所选路线用对应模型，不要混用，也不要把 SMD 结果套用 623 的精度结论（354/623）。氯仿极性弱，加溶剂与不加对精度互有胜负，但为了严谨还是加，耗时增加有限；几何优化可以在气相做（354）。
- 大基组不等于更好：标度法下用大基组精度可能不升反降；revTPSS 用 pcSseg-2 反而比 pcSseg-1 差（354/623）。

### 第 1 步：建方案

1. 结构优化：`create_plan(task_kind="opt"` 或 `"opt_freq", method="B3LYP", basis="6-31G(d)")`；若项目里已有合适级别优化好的结构，直接引用，不必重算（623）。
2. NMR 方案：`create_plan(task_kind="nmr", method, basis, charge, multiplicity, solvent, solvent_model, nproc, mem, ...)`。程序自动生成 `nmr=giao`，并按 `solvent`/`solvent_model` 加 `scrf`。路线 A/C 用 `solvent_model="pcm"`（IEFPCM）表现氯仿，路线 B（标度法）用 `solvent_model="smd"`，不要混用。
3. 需要 `nmr=csgt`、`IOp(10/93=2)`、自定义基组（pcSseg/gen，gen 写法见 `gaussian-basis-ecp`）、Link1 时：`get_plan_input(plan_id)` 取完整 GJF → 改 route/坐标区 → `set_plan_input(plan_id, input_text=..., notes=...)` 得到**新 plan_id**，旧批准失效。
4. `preview_plan(新 plan_id)`：只检查 route 行、电荷/多重度、`%nprocshared`/`%mem` 等；**preview 不校验 gen/genecp 的基组区/赝势区格式**，pcSseg 的基组定义、`****` 分隔与空行必须按模板人工核对（见 `gaussian-basis-ecp`），再把警告转述给用户。
5. `request_submission(新 plan_id)` 交用户本人批准；Agent 不能自行提交或批准。

### 第 2 步：TMS 参考与 ppm 换算

- **标准 TMS 法**：δ = σiso(TMS) − σiso(分子)，两者必须同 method/basis/溶剂（354）。TMS 结构用项目已有或用户提供的标准结构（Si 上连四个 CH3），不要臆造坐标；TMS 也按选定优化级别优化后再算 σiso，保证与分子几何口径一致。
- **标度法**：δ = (截距 − σiso)/(−斜率)，截距/斜率是事先对一批有机分子拟合的标度参数（354）。文章给出 B3LYP/6-31G(d) 气相优化 + B3LYP/6-31G(d) + SMD 氯仿 这一级别下 1H 的截距 32.2109、斜率 −1.0157，即 δ=(32.2109−σiso)/1.0157；13C 需用该级别对应的另一组参数，但文章未给数值、工作台也没有自动取网站参数的途径——由用户提供对应参数，或直接用同级别 TMS 标准法（354）。
- 用标度法时**不需要**算 TMS，也不要盲目换大基组（354）。

### 第 3 步：跑完读数

1. `list_runs` 找到运行，`sync_run(run_id)` 下载日志。
2. `parse_run`/`read_log_summary` 侧重基态能量/频率/热化学；**NMR 屏蔽张量通常要用 `read_run_file(run_id, role="log", ...)` 分页读原文**，并记录行号。
3. 日志格式（354 的示例）：每个原子一块，如
   `11  H    Isotropic =    31.8273   Anisotropy =    10.7602`，
   后跟 `XX=... YX=... ZX=...` 等 3×3 张量分量。GIAO 的各向同性屏蔽值 σiso 就是 `Isotropic`（三个对角元的平均值，354）。
4. 逐核抄录 σiso 和行号；核对原子编号与结构一致；对称等价原子应给出相同 σiso，不一致要查结构/对称性/SCF。
5. 换算：δ = σiso(TMS) − σiso(分子)；注意符号约定（TMS 的 δ 定义为 0，屏蔽越大 δ 越小），报告中必须写明用的参考物/参数。

### 进阶：NMR=CSGT、NICS 与逐轨道贡献（670）

- 计算 NICS：`nmr=csgt`，在环中心上方 1 Å 处放 `Bq` 幽灵原子（如 `Bq 0. 0. 1.0`），日志中该 Bq 的 `ZZ=` 分量取负即 NICS(1)ZZ（670 的苯示例：ZZ=27.3147，NICS(1)ZZ=−27.3147）。NICS 用 ZZ 分量，不是 Isotropic。
- 总 NICS 与 CSGT/GIAO 选择有关：CSGT 与 GIAO 的总 NICS 会有小差异，一般可忽略；但逐轨道贡献可能差很多，按类求和才接近（670）。
- 逐轨道贡献：route 加 `IOp(10/93=2)`，坐标后依次空行写输出文件名行、空行、轨道序号行（如 `17 20 21`），详见 670。轨道序号必须由用户用 Multiwfn/GaussView 确认（Agent 看不到轨道）；开壳层 β 轨道编号规则特殊（670）。
- **工作台限制**：文章脚本用 `guess=read` 复用 chk，工作台每次运行在远端独立目录、不支持跨运行 `%chk` 续算，所以只能"一组轨道一个独立运行"（不带 guess=read、重做 SCF），用 `add_to_batch` 组织成批次，再用 `submit_batch` 请求人工批准并提交整批；Agent 不能运行 orbNICS.sh/AICD/NBO。

## 输入与关键词模板

```text
! 1) 结构优化（NMR 不要求同级别优化；B3LYP/6-31G(d) 气相足够，623）
#p B3LYP/6-31G(d) opt=(maxcycles=100) int=ultrafine

! 2) NMR 单点：工作台 nmr 模板生成 #p <method>/<basis> nmr=giao + scrf
! 路线 A：revTPSS 必须写 revTPSSrevTPSS；用 IEFPCM 氯仿（623 的验证条件）。
! 若坚持 SMD，必须重算同级别 TMS，且不能引用 623 的精度结论。
#p revTPSSrevTPSS/pcSseg-1 nmr=giao scrf=(pcm,solvent=chloroform) int=ultrafine
! 没有 pcSseg 定义时的内置基组路线（354 的通用推荐；623 测试用的是 IEFPCM 氯仿）
#p B972/def2-TZVP nmr=giao scrf=(pcm,solvent=chloroform) int=ultrafine
! 标度法配套的最便宜级别（354 的级别用 SMD 氯仿，参数即按此拟合）
#p B3LYP/6-31G(d) nmr=giao scrf=(smd,solvent=chloroform) int=ultrafine

! 3) TMS 参考：method/basis/溶剂与目标分子完全一致，电荷/多重度 0 1
! （TMS 结构由用户/项目提供，优化后再按上面的 NMR route 计算）
```

自定义基组（pcSseg-1 在 G16 未内置，至少到 C.01，623）：route 写 `<method>/gen`，坐标后空一行写元素列表与基组名，再空一行粘贴从 BSE 基组库取得的基组定义；整个输入必须用 `set_plan_input` 写完整 GJF，Agent 不得臆造基组参数。

```text
! 4) NICS(1)ZZ：环中心上方 1 A 放 Bq 幽灵原子，CSGT 计算（670）
#p B3LYP/6-31G(d) nmr=csgt int=ultrafine
...
Bq 0.0 0.0 1.0

! 5) 逐轨道贡献：加 IOp(10/93=2)；坐标后空行、输出文件名行、空行、轨道序号行
#p B3LYP/6-31G(d) nmr=csgt IOp(10/93=2) int=ultrafine
...
Bq 0.0 0.0 1.0

nouse.txt

17 20 21
```

## 验收清单

- [ ] `Normal termination`；日志中每个目标核都有 `Isotropic =` 数值，记录行号；若做了 CSGT/NICS，Bq 等关键原子的 ZZ 分量已抄录。
- [ ] 参考物与目标分子的 method/basis/溶剂完全一致（TMS 标准法）；或标度法参数来源、对应级别、截距/斜率写清。
- [ ] 结构已优化（合适级别）；柔性分子已说明构象处理方式，未做构象平均时在报告中标注。
- [ ] 报告写清方法/基组/溶剂模型/参考物/换算公式，ppm 是化学位移 δ 而不是屏蔽值 σiso。
- [ ] 若用了自定义基组，确认 gen 段完整、与 route 中基组名一致，且用户确认过基组来源。

## 常见失败与诊断

| 现象 / 日志信号 | 可能原因 | 处理 |
| --- | --- | --- |
| 报告的 ppm 数值就是 Isotropic 值 | 把屏蔽值当化学位移 | σiso 必须减 TMS 或代入标度公式（354） |
| TMS 与分子级别/溶剂不同 | 参考物口径不一致 | 用与目标分子完全相同的 method/basis/溶剂重算 TMS（354） |
| 结果与实验偏差明显（尤其柔性、极性体系） | 缺构象平均、振动校正未考虑、溶剂模型简化 | 按文章的误差预期说明；柔性体系做构象搜索与权重平均（354/623） |
| 盲目加大基组后结果没变好甚至变差 | 大基组未必更准；pcSseg-2 反而差于 pcSseg-1 | 按推荐级别选 pcSseg-1/def2-TZVP，不要加弥散（354/623） |
| 用 MP2 算 NMR 排队/机时爆炸 | Gaussian 中 MP2 的 NMR 极其昂贵 | 换 DFT（revTPSS/pcSseg-1 或 B972），除非有明确理由（354/623） |
| 日志里找不到屏蔽张量 | parse_run 不一定提供 NMR 字段 | 用 `read_run_file` 搜 `Isotropic` / `Anisotropy`，分页读完（354） |
| pcSseg-1 报错找不到基组 | G16 未内置 pcSseg | 用 gen 从 BSE 拷定义，`set_plan_input` 写完整 GJF（623） |
| route 出现重复 nmr 关键字 | 在 `extra_route` 里又写了 `nmr=` | 删掉重复项；改 route 一律走 `set_plan_input` |
| NICS 数值符号/口径不对 | 把 Isotropic 当 NICS，或忘了取负 | 用 Bq 处 ZZ 分量取负（670）；结构需先优化 |
| 开壳层逐轨道贡献序号对不上 | β 轨道编号规则特殊 | 按 670 引用的 AICD 说明核对轨道序号，或转人工 |
| 对称等价原子 σiso 不一致 | 结构/对称性被破坏或 SCF 未收敛到同一解 | 检查几何、对称性、SCF 收敛后再解释 |

## 向用户报告的口径

按顺序简报（先结论，再依据，再下一步）：

1. **结论**：各核的化学位移表（δ，ppm），标明参考物（TMS）或标定方式（标度法及参数来源）。
2. **方法**：泛函/基组/溶剂模型/几何优化级别；是否用 pcSseg-1（如何取得定义）、是否做过构象处理。
3. **证据**：`Normal termination`、日志行号、各核 Isotropic 值与 TMS 的 σiso 值（或标度法参数）。
4. **可靠性**：在 revTPSS/pcSseg-1 + IEFPCM 氯仿下，1H 与标度法精度相当，13C 略逊标度法但优于其他普通泛函/MP2 大基组（623）；文章未考虑振动校正等因素，其精度结论是这些误差抵消之后的实用精度（623）。
5. **限制**：Agent 只读文本日志，不出谱图、不做 Multiwfn 分析、不下载二进制文件；需要更精细的构象平均/振动校正/显式溶剂时需外部工具或人工。
6. **下一步**：是否需要换路线交叉检验、补算 TMS、处理构象或改用 CSGT/NICS。

示例（行号与数值均为占位符，实际报告必须来自日志）：

> 在 `<结构/优化级别>` 下用 `<method>/<basis>` + `<溶剂模型>` 算了 `<核种>` 屏蔽值（日志第 `<行号>` 行），TMS 同级别 σiso=`<值>`。按 δ=σiso(TMS)−σiso(分子) 得：`<核>` δ=`<值>` ppm。若为 revTPSS/pcSseg-1 + IEFPCM 氯仿，该级别对 1H 的预期误差量级与标度法相当（623）；13C 若需更准可改用标度法（需用户提供该级别拟合参数）。我没有运行 Multiwfn，谱图需要你用 ppm 表自行绘制。

## 来源与延伸阅读

- [354 谈谈如何又好又快地计算NMR化学位移](http://sobereva.com/354)（Sobereva，最后更新 2020-10）
- [623 revTPSS泛函结合pcSseg-1基组是计算NMR很好的选择](http://sobereva.com/623)（Sobereva，2021-10）
- [670 基于Gaussian的NMR=CSGT任务得到各个轨道对NICS贡献的方法](http://sobereva.com/670)（Sobereva，2023-06）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
