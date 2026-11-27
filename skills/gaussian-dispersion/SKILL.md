---
id: gaussian-dispersion
name: 色散校正
version: 1.0.0
category: 决策
difficulty: core
task_kind: ""
default_task: ""
description: 判断什么时候必须加 DFT-D3 色散校正、选零阻尼还是 BJ 阻尼，说明工作台 dispersion 字段的映射、全组一致性与不能叠加的情形。
triggers:
  - 要不要加色散校正
  - DFT-D3 怎么设置
  - em=gd3bj 是什么意思
  - 弱相互作用结合能怎么算
  - 加不加 D3 结果差多少
  - 构象能量比较
keywords:
  - empiricaldispersion
  - gd3
  - gd3bj
  - DFT-D3
  - D3(BJ)
  - DFT-D4
  - B3LYP-D3
  - weak interaction
requires_tools:
  - project_state
  - get_panel_state
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - compare_runs
  - read_log_summary
  - read_run_file
required_inputs:
  - 体系是否含弱相互作用或构象问题
  - method
  - basis
  - task_kind
  - 同一比较组内已有运行
  - charge
  - multiplicity
acceptance:
  - 同一比较组内所有运行的 dispersion 设置一致（都加或都不加，阻尼形式相同）
  - 加了色散的运行在日志中有 R6Disp 证据行，能量为校正后能量，且正常终止
  - opt/freq/IRC/单点使用同一种色散设置，报告写明加不加与哪种阻尼
  - 对自带色散校正的泛函没有重复叠加 D3
steps:
  - 判断体系是否由弱相互作用、构象或中大型体系主导
  - 判断当前泛函是否已能较好描述色散（M06-2X、双杂化、自带 D 的泛函）
  - 选 none / gd3 / gd3bj，注意明尼苏达系列只零阻尼、HF 只 BJ
  - 用表单 dispersion 字段或 set_plan_input 写 em=，保证同组一致
  - 提交后读日志核对 R6Disp 行与终止状态，并在报告中说明
sources:
  - id: 210
    title: DFT-D色散校正的使用
    url: http://sobereva.com/210
  - id: 413
    title: 谈谈“计算时是否需要加DFT-D3色散校正？”
    url: http://sobereva.com/413
  - id: 464
    title: DFT-D4色散校正的简介与使用
    url: http://sobereva.com/464
updated: 2026-11-21
---

# 色散校正

## 什么时候用

- 用户问“要不要加色散校正/DFT-D3”“em=gd3bj 是什么”“加不加结果差多少”。
- 体系是二聚体、复合物、分子晶体团簇、π-π 堆积、氢键网络、吸附、柔性大分子构象、离子液体等
  弱相互作用可能影响结构或相对能量的情形。
- 同一批计算里要比较构象能、结合能、反应能，需要确认各运行的色散设置统一。
- 用户换了泛函，需要重新判断色散设置是否要跟着变。

## 不适用与转交

| 情形 | 转交技能 |
| --- | --- |
| 泛函与基组本身怎么选（含哪些泛函自带色散） | `gaussian-method-basis` |
| 基组重叠误差 BSSE、counterpoise 的具体做法 | `gaussian-method-basis`（BSSE/counterpoise 属基组与能量问题） |
| 色散校正已设好但 SCF 不收敛、优化不收敛 | `gaussian-scf-convergence`、`gaussian-opt-convergence` |
| 溶剂模型与 SMD 设置 | `gaussian-solvation` |
| 要用 Gaussian 16 没有的 DFT-D4 | 本技能给出结论：G16 不支持，不能在本工作台做；替代方案见正文 |

## 前置信息

1. `project_state` / `get_panel_state`：确认 `plan_id`、当前 `method`/`basis`/`dispersion` 字段值，
   以及同一比较组里已经有哪些运行。
2. 判断体系是否“弱相互作用主导”：非键连原子间距离近、存在 π 堆积或氢键、体系柔、要做构象搜索、
   研究吸附/二聚体结合能——满足任一就按“涉及弱相互作用”处理。
3. 确认泛函类型，因为它决定色散设置：
   - 老一代泛函（BLYP、B3LYP、PBE、PW91）：色散描述很差或完全失败，涉及弱相互作用时必须加；
   - M05/06/08 系列（M06-2X 等）：已能较好描述色散，一般不必加，且只能用零阻尼；MN15、MN15L 等较新成员可配 BJ；
   - 自带校正的泛函（B97D、wB97XD、B2PLYPD 等）与双杂化（DSD-PBEP86 等）：已含色散，不能重复加。
4. 确认任务类型：opt、opt_freq、freq、irc、td、单点分别处理（见第 3 步）。
5. 工作台表单的 `dispersion` 三档是 `none`/`gd3`/`gd3bj`（接口还接受别名 `d3zero`，会映射为 `gd3`），**没有 D4**。

## 标准流程

### 第 1 步：判断该不该加（413）

必须加：

- 研究弱相互作用，且当前泛函对色散描述不足（B3LYP、BLYP、PBE、PW91 这类老泛函）。
  413 引用的 Grimme 数据：弱相互作用平均误差 BLYP 18.56 kcal/mol、BLYP-D3 3.70 kcal/mol；
  B3LYP 15.43 kcal/mol、B3LYP-D3 2.94 kcal/mol。不加 D3 的老泛函基本不能用。
- 柔性大分子、构象搜索、分子内弱相互作用明显影响构象与相对能量的体系。
- 中大型体系的反应能/热化学（D3 同时也改进中长程相关，体系越大越明显）。

不必加（加了一般也无害）：

- 泛函已能较好描述色散：M06-2X、双杂化；以及自带 D2/D3 的泛函（这类**不能叠加**）。例外：M06-2X 一般不必加，
  但算 π-π 堆积建议尽量加 D3（413）。
- 只体现化学键作用的小分子、简单配合物、简单阴阳离子对。
- 只算与波函数有关的量：gap、轨道、偶极矩、极化率、NMR、原子电荷、键级、静电势、垂直激发能、
  垂直电离能/电子亲和能、同一几何下的单-三重态能量差。413 指出这些量 D3 不影响（同几何下校正能
  精确抵消，且 D3 不改波函数）；但 D3 会通过改变优化出的结构间接影响它们。
- 小体系反应能（加不加差别不大），能垒本身也没有看到 D3 带来改进（413）。

模糊时的默认：**不知道该不该加就加**（413 的结论）。但先排除“泛函自带色散”和“M05/06/08 只能零阻尼”
这两种情形，否则会重复计数或用错阻尼。

### 第 2 步：选零阻尼 gd3 还是 BJ 阻尼 gd3bj（210、413）

- 零阻尼（`em=GD3`）是 DFT-D3 原文形式，阻尼函数在近距离精确衰减到 0，避免与泛函本身重复描述近程相关。
- BJ 阻尼（`em=GD3BJ`）物理意义更明确，结果通常稍好，对分子内色散的优势更明显；目前更常用。
- 傻瓜式默认：非自带色散、非 M05/06/08 系列的泛函 → `gd3bj`。
- 例外：M05/06/08 系列（M06-2X、M05-2X 等）只能用零阻尼，因为它们已含一定中程相关，用 BJ 会重复计数；
  MN15、MN15L 等较新成员可配 BJ（210）。HF 只能用 BJ（210）。
- 一个比较组里阻尼形式必须统一：`gd3` 与 `gd3bj` 是两个不同的方法，混用不可比。
- 元素覆盖：D3 支持 H～Pu（210），D4 最高到 Rn（464）；体系含超重元素时先确认所用泛函与色散参数是否覆盖该元素。

### 第 3 步：保证全流程与全组一致（413）

- D3 校正的是势能面，所以优化、振动分析、IRC、单点、扫描都要用同一种色散设置：要加都加，要不加都不加。
  优化不加而单点加，几何与能量口径不一致，结果说不清。
- 一系列体系用同一泛函时，只要一个加了 D3，其它所有计算都得加；涉及能量求差的（复合物减片段、
  构象 A 减构象 B）更必须统一。
- 换泛函或换基组后要重新确认色散设置：换到自带色散的泛函（wB97XD）要去掉 `em=`；换回 B3LYP 要加回来。

### 第 4 步：在工作台里设置

1. 常规情况直接在建方案时填 `dispersion`：`none` / `gd3` / `gd3bj`，程序会在 route 里生成
   `em=GD3` / `em=GD3BJ`。不要在 `extra_route` 里再写一遍 `em=`，避免重复关键字。
2. 已有方案要改、或表单覆盖不了（例如自定义 D3 参数、自定义范围分离泛函配 D3）：
   `get_plan_input` 读完整 GJF → 改 route → `set_plan_input` 生成新修订（新 `plan_id`，旧批准失效）。
3. 自定义 D3 参数（G16 C.01 及以后）：用 IOp 设定，数值除以 10^6 写入：
   `IOp(3/174)`=S6、`IOp(3/175)`=S8、`IOp(3/176)`=SR6、`IOp(3/177)`=A1、`IOp(3/178)`=A2（210）。
   G16 B.01 及更早版本只能用环境变量，本工作台的作业脚本由程序生成、Agent 不改 sbatch，因此
   **这类需求要明确告诉用户做不到**，或用 IOp 方式。
4. IOp 只对多步任务的第一个任务生效：用自定义 D3 参数做 opt+freq 时，freq 会拿不到参数，必须把
   opt 和 freq 拆成两个方案（210）。工作台每次运行独立目录、不能跨运行读 `%chk`，拆方案时要从日志抄
   优化后的坐标重新建结构。
5. 每次设置改动后 `preview_plan`；提交仍须用户批准（`request_submission`）。

### 第 5 步：提交后核对（日志证据）

- 加了色散：日志应出现 `R6Disp:  Grimme-D3(BJ) Dispersion energy= ... Hartrees.` 一类行，以及
  `Nuclear repulsion after empirical dispersion term = ...`；Gaussian 是把校正能并入核互斥项，
  最终总能量已经是校正后的能量（210）。
- 核对任务确实正常终止、SCF 收敛；opt 任务看 `Optimization completed`，freq 任务看虚频。
- `compare_runs` 会检查方法、基组、溶剂、温度、电荷、多重度、虚频、收敛、同构象等，
  **但不检查色散设置**：同一组里色散是否一致要 Agent 自己核对 route 行，并在报告里说明。
- 如果日志里没有 R6Disp 行，说明色散没生效，回查 route 是否被表单覆盖或写成 `none`。

### 第 6 步：关于 DFT-D4 的边界（464）

- D4 的关键改进是色散系数依赖于（EEQ）原子电荷，因此对带显著电荷的体系（过渡金属配合物、离子化合物）
  比 D3 更好；无显著带电原子时 D4 与 D3 精度差不多，至少不输于 D3（464）。
- **Gaussian 16 不支持 DFT-D4**（464 明确说 Gaussian 从 25 版开始才支持；文中也把 G16 归为“不支持
  DFT-D4 的 Gaussian 16”）。因此本工作台只能做 D3；用户要求 D4 时如实说明，不要用 `em=` 硬凑。
- 替代路径：本工作台不能运行外部程序；如需 D4，请用户在本机用 Grimme 的 dftd4 对已有结构算校正能后再人工叠加
  （464 还给出用 Gaussian `external` 关键词把 D4 接入能量/受力/Hessian 的方法，属自建接口，本工作台不支持）。注意 D4 参数库对个别泛函（如 M06-2X）可能缺失（464）。

## 输入与关键词模板

表单 `dispersion` 字段与 route 关键词的映射：

| dispersion | route 中生成 | 适用 |
| --- | --- | --- |
| none | 不写 | M05/06/08 系列（M06-2X 等）默认；wB97XD/DSDPBEP86 等自带色散；纯构型与电子性质 |
| gd3 | em=GD3 | M05/06/08 系列需要加色散时（只能零阻尼）；M06-2X 算 π-π 堆积建议加（413） |
| gd3bj | em=GD3BJ | B3LYP、BLYP、PBE、PBE0、TPSS 等老/普通泛函的默认；MN15、MN15L 可用 |

典型 route（`int=ultrafine` 由程序默认加）：

```text
#p B3LYP/6-311+G(d,p) opt=(maxcycles=100) freq em=GD3BJ int=ultrafine
```

```text
#p M062X/def2TZVP em=GD3 int=ultrafine
```

自定义 D3 参数（210 的写法，G16 C.01 及以后；上例是 TPSSh 的 D3(BJ) 参数）：

```text
#p TPSSh/def2TZVP em=GD3BJ IOp(3/174=1000000,3/175=2238200,3/177=452900,3/178=4655000)
```

（IOp 自定义参数时 opt 与 freq 必须拆成两个方案；G16 B.01 及更早版本此写法不适用。）

## 验收清单

- [ ] 同一比较组内所有运行的 dispersion 一致（都 none、都 gd3 或都 gd3bj），报告写明加不加与依据。
- [ ] 加色散的运行日志里有 `R6Disp` 证据行与 `Nuclear repulsion after empirical dispersion term`，
      并记录了行号；能量是校正后能量。
- [ ] opt/freq/IRC/单点/扫描使用同一种色散设置；优化与单点拆开做时两边口径一致。
- [ ] 没有给 wB97XD、B97D、B2PLYPD、DSDPBEP86 这类自带色散的泛函再叠加 D3。
- [ ] M05/06/08 系列只用 gd3（没有用 gd3bj；MN15/MN15L 可 gd3bj）；HF 只用 gd3bj。
- [ ] `compare_runs` 判为可比之后，仍由 Agent 人工核对了色散设置一致（compare_runs 不检查色散）。

## 常见失败与诊断

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 同一批比较里有的加 D3、有的没加 | 建方案时没统一 | 全组统一改为同一 dispersion 后重算，或全部去掉；不同设置不能比较 |
| 优化用 B3LYP、单点用 B3LYP-D3 | 只给能量阶段加校正 | opt/freq/单点统一加；否则结构判断与能量口径不一致（413） |
| 给 M06-2X 设了 gd3bj | M05/06/08 系列只能零阻尼 | 改成 gd3 或 none（210） |
| 给 wB97XD 又写了 em=GD3BJ | 该泛函自带 D2 色散 | 去掉 em=，用 dispersion=none |
| 给 DSDPBEP86 又写 em=GD3BJ | G16 内置关键词已带 D3 | 去掉 em=，避免重复校正 |
| 日志里找不到 R6Disp 行 | 色散没生效（被 none 覆盖或 route 没写） | 查 `get_plan_input` 的 route 与表单设置 |
| 想要 D4 效果 | G16 不支持 D4 | 如实说明：本工作台只能 D3；需 D4 请用户在本机另行完成 |
| 自定义 D3 参数后 freq 结果异常 | IOp 只对第一个任务生效，freq 用了没参数的泛函 | opt 与 freq 拆成两个方案 |
| 加 D3 后热化学反而变差 | 个别泛函 + D3 组合会变差（413 举了 PBE0-D3 算生成焓） | 报告里说明；对有机体系可考虑换泛函而不是硬调色散 |
| 认为加 D3 就能提高所有精度 | D3 只补色散/中长程相关 | 反应能改进有限、能垒基本无改进（413）；方法/基组该换还得换 |
| D3 改了结构导致性质变化 | D3 会影响优化结构 | 若最终要算性质，优化阶段也要用同一色散设置 |

## 向用户报告的口径

1. **结论**：加还是不加、用哪种阻尼（none/gd3/gd3bj），为什么。
2. **依据**：体系是否弱相互作用主导 + 泛函类型（老泛函必须加；M05/06/08 一般不必、π-π 可加；自带色散的不叠加），
   引用对应文章。
3. **数值证据**：日志中 R6Disp 行与色散校正能、行号；是否正常终止。
4. **一致性**：同组所有运行设置一致；`compare_runs` 不检查色散，我已人工核对 route。
5. **限制与下一步**：G16 无 D4；自定义参数需要 IOp 且 opt/freq 拆作业；新方案需用户批准。

示例：

> 这个 π-π 二聚体用 B3LYP 优化必须加色散：sobereva 413 引用的数据里 B3LYP 算弱相互作用平均误差约
> 15 kcal/mol，加 D3(BJ) 后约 3 kcal/mol，且不加 D3 连二聚体结构与相对构象都不可信。因此本组统一用
> B3LYP-D3(BJ)（dispersion=gd3bj）做 opt+freq，单点也用同一设置；若你后面改用 M06-2X，一般不必加 D3，
> 只算 π-π 堆积时可加 gd3（零阻尼）。

## 来源与延伸阅读

- [210 DFT-D色散校正的使用](http://sobereva.com/210)（Sobereva，最后更新 2024-04）
- [413 谈谈“计算时是否需要加DFT-D3色散校正？”](http://sobereva.com/413)（Sobereva，最后更新 2022-05）
- [464 DFT-D4色散校正的简介与使用](http://sobereva.com/464)（Sobereva，最后更新 2025-04）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
