---
id: gaussian-basis-ecp
name: 混合基组与赝势
version: 1.0.0
category: 输入
difficulty: advanced
task_kind: ""
default_task: ""
description: 用 gen/genecp 写混合基组、自定义基组与赝势：给出 GJF 分段模板、元素与原子对应规则、ECP 段格式与错位排查，并说明必须走 set_plan_input。
triggers:
  - 混合基组怎么写
  - 赝势基组怎么选
  - genecp 输入
  - 自定义基组
  - 过渡金属用什么赝势
  - 日志读基组报错
keywords:
  - gen
  - genecp
  - pseudo=read
  - Lanl2DZ
  - SDD
  - def2-TZVP
  - ECP
  - BSE
  - LACVP
requires_tools:
  - project_state
  - get_panel_state
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - read_run_file
  - read_log_summary
  - sync_run
  - parse_run
required_inputs:
  - structure_id 或完整 XYZ 与原子顺序
  - 各元素的基组或赝势需求
  - charge
  - multiplicity
  - 目标理论方法（泛函或后 HF）
  - 基组定义来源（Gaussian 内置名或 BSE 定义文件）
acceptance:
  - set_plan_input 写入的 GJF 中 route 为 gen 或 genecp，基组段与赝势段完整且每个原子都有定义
  - preview_plan 无阻断项，实际提交快照与用户批准一致
  - 提交后日志显示基组/赝势被正常读入、基函数数合理、作业 Normal termination
  - 报告中写清每个元素用的基组/赝势、核电子数与来源，并说明对后续分析的限制
steps:
  - 按周期与体系判断是否真的需要赝势，选定基组/赝势组合
  - 从 BSE 或 Gaussian 内置名取得基组与赝势定义，核对元素覆盖
  - get_plan_input 取完整 GJF，改写 route 并补基组段/赝势段
  - set_plan_input 生成新修订并 preview_plan，确认无阻断
  - 用户批准提交后读日志核对基组/ECP 读入、NBasis 与终止状态
sources:
  - id: 60
    title: 详解Gaussian中混合基组、自定义基组和赝势基组的输入
    url: http://sobereva.com/60
  - id: 373
    title: 谈谈赝势基组的选用
    url: http://sobereva.com/373
  - id: 188
    title: 赝势的函数形式以及在量子化学程序中定义的方式
    url: http://sobereva.com/188
  - id: 344
    title: Gaussian中非内置的理论方法和泛函的用法
    url: http://sobereva.com/344
  - id: 550
    title: 在Gaussian中自定义范围分离泛函的方法
    url: http://sobereva.com/550
  - id: 213
    title: LACVP这类方式命名的基组的含义
    url: http://sobereva.com/213
  - id: 336
    title: 谈谈量子化学中基组的选择
    url: http://sobereva.com/336
updated: 2026-11-21
---

# 混合基组与赝势

## 什么时候用

- 用户要求不同元素用不同基组（如配体用小基组、金属用赝势基组）；体系含第 4 周期以后元素，需要判断用不用赝势。
- 需要 Gaussian 没内置的基组/赝势（cc-pVnZ-PP、Lanl08、Lanl2TZ 等），要从 BSE 粘贴定义。
- 要在已有基组上加弥散/极化函数、用 extrabasis，或要用非内置泛函、自定义范围分离泛函（IOp 方式）。

## 不适用与转交

| 情形 | 转交技能 |
| --- | --- |
| 只问常规体系该用什么泛函/基组，不涉及混合或赝势 | `gaussian-method-basis` |
| 要不要加色散、D3 阻尼选择、自定义 D3 参数 | `gaussian-dispersion` |
| 溶剂模型设置 | `gaussian-solvation` |
| 赝势体系要算 NMR、超精细耦合，或基组/ECP 读入后 SCF 不收敛 | 本技能只说明限制；流程转 `gaussian-scf-convergence` 等技能 |

## 前置信息

1. `project_state` / `get_panel_state`：拿到 `structure_id`、已有方案与当前 `plan_id`。
2. 坐标区原子顺序：基组段/赝势段既可用元素符号（作用于该元素全部原子），也可用原子序号，序号即坐标区顺序，必须与结构一致。
3. 每个元素的基组名或自定义定义（必须来自 BSE 或文章补充材料，不能手改数值）；`charge`、`multiplicity`；
   目标方法是 DFT 还是后 HF（后 HF 对基组要求更高）。
4. 工作台边界：表单 `method`/`basis` 不能含空格，也放不下坐标后的基组段，所以 gen/genecp 一定走
   `get_plan_input` → 编辑完整 GJF → `set_plan_input`，不能靠 `extra_route` 拼。

## 标准流程

### 第 0 步：判断是否真的需要赝势（373、336）

| 元素范围 | 建议 |
| --- | --- |
| 前三周期（H～Ar） | 强烈不建议用赝势：省不了多少机时，反而损失精度，可选赝势基组也很少 |
| 第四周期 | 用不用皆可，一般推荐用；只有少量第四周期元素且想省事时用全电子也可以 |
| 第五周期及以后 | 除非必须全电子（如要算内层相关、NMR），强烈建议用赝势 |

赝势的好处：不显式处理内层电子、大幅省时，相对论赝势可等效纳入标量相对论效应；坏处：依赖内层电子的性质（NMR、超精细耦合、内层激发）算不了，做波函数分析必须用小核赝势，大核赝势精度通常不如小核。

### 第 1 步：选基组 + 赝势组合（373 第 4 节）

| 计算条件 | DFT | 后 HF / 多参考 |
| --- | --- | --- |
| 一般 | 过渡金属 lanl2TZ，主族 lanl08(d) | Lanl2TZ(f) 或 SDD；主族 lanl08(d) |
| 不错 | 过渡金属 lanl2TZ(f) 或 SDD，主族 lanl08(d) | cc-pVTZ-PP 或 def2-TZVPP |
| 很好 | def2-TZVP | cc-pVQZ-PP 或 def2-QZVPP |

- 373 不推荐 Lanl2DZ（如今精度明显偏低），赝势基组起码 lanl2TZ / lanl08(d) 起；全电子基组底限 6-31G(d)（336 §1.2）。
  含第五周期以后元素默认用 def2-TZVP（后 HF 至少 def2-TZVP，373）；Gaussian 内置 def2 对 H～Kr 是全电子、
  第五六周期（不含锕系）自动配小核 Stuttgart 赝势，所以 `#p B3LYP/def2TZVP opt` 不需要 genecp（60）。镧系定义未内置，改用 SDD 或另行粘贴定义。
- 用赝势时不要混用"别的赝势配套的基组"：不同赝势的赝轨道内层形状不同，乱配会失真（188）。

### 第 2 步：写 gen / genecp 的结构（60）

1. route 写 `gen`（自定义/混合全电子基组）或 `genecp`（等价于 `gen pseudo=read`，要读赝势）。
2. 坐标区之后空一行再写基组段；每段以元素（或原子序号）+ `0` 开头，以 `****` 结束，最后一段的 `****` 也要写。
3. 每个原子都必须有定义；不能多定义不存在的元素，否则报错——想写“有则生效、无则不报错”的通用定义，可在已有元素行后追加 `-` 前缀，如 `C -F 0`（60）。
4. 同一原子重复定义时基函数累加：要给部分 H 单独设基组必须用序号精确指定（如 `C 5 0`、`2 3 4 0`），不能先
   写 `H 0` 再写 `2 3 0`。赝势段写在基组段之后：每个 ECP block 用**空行**分隔、段末保留空行，**不要再写 `****`**（`****` 只用于基组段）。
5. `extrabasis` 只能追加函数、不能与 gen 混用；不要用 `@/path/xxx.gbs` 引用外部文件（远端独立目录没有该文件），
   必须内联粘贴。

### 第 3 步：赝势段格式与 BSE 拷贝（60、188）

- 内置赝势：第一行 `Cu 0`（元素或原子序号 + 0），第二行写赝势名 `Lanl2` 或基组名 `Lanl2DZ`，二者等价（此处仅演示格式，选基组见第 0–1 步）。
- 自定义 ECP block：第一行 `元素 0`，第二行 `元素-ECP L 核电子数`（188），之后是势数据行；顺序固定：先 L 及以上公共势，
  再按 l=0,1,2… 依次定义修正势，名字随意但顺序不能错。
- Stuttgart 赝势规范写法是 `nXY`：n=被赝势化的核电子数，X=S/M 为拟合参考体系，Y=HF/WB/DF 表示是否含相对论；
  记不住就直接写 `SDD`，Gaussian 会按内置表给重元素配 Stuttgart 赝势与基组（60）。
- 从 BSE 拷贝时：页面前一半是赝势基组定义、后一半是赝势定义，分别贴进基组段与赝势段，顺序不能反，
  数值原样保留（60）。

### 第 4 步：自定义基组的语法（60）

- 每个壳层：壳层类型 + 收缩度 + 刻度因子（总写 1.00），随后每行"指数 收缩系数"；`SP` 壳层的 s、p 共用指数、
  系数分两列。未收缩壳层（弥散、极化）收缩度必为 1、系数必为 1.0，容易认出。
- 数据行建议用 Fortran 双精度写法（如 `0.4380000000D-01`）；直接写普通小数会被按单精度读入，末尾多出小误差。
- 加弥散/极化的正规做法：从 BSE 拷对应壳层追加到该元素定义末尾（重复定义会累加），或用 extrabasis。
  例如给 Lanl2DZ 的 Cu 加 f 极化就是追加一个 `F 1 1.0` 壳层（60）。
- 从其它程序/文献拷定义时，注意 d、f 壳层的球谐/笛卡尔约定（Gaussian 的 5D/6D、7F/10F 关键词），约定不一致会让基函数数目和能量悄悄变样。

### 第 5 步：非内置泛函与自定义范围分离泛函（344、550）

- 普通泛函用 IOp 自定义：`IOp(3/76)`、`IOp(3/77)`、`IOp(3/78)` 设定 a、b（HF 交换系数）、c、d、e、f。
  例如 B3LYP*（HF 成分 15%）：
  `BLYP IOp(3/76=1000001500,3/77=0720008500,3/78=0810010000)`（344）。
- 范围分离泛函：`IOp(3/107)`/`IOp(3/108)` 设 HFx、DFx 的 ωLong/ωShort，`IOp(3/119)`/`IOp(3/120)` 设
  cLong/cShort，`IOp(3/130)`/`IOp(3/131)` 设 cFull（550）。例如在 CAM-B3LYP 上只改 α=0.15、β=0.4、ω=0.25：
  `CAM-B3LYP/def2TZVP IOp(3/107=0250000000,3/108=0250000000) IOp(3/119=0400000000,3/120=0400000000) IOp(3/130=01500,3/131=01500)`
- 致命陷阱：IOp 只对第一个任务生效。写 `opt freq` 时 freq 收不到 IOp，等于优化和频率用了不同泛函，
  结果作废；用 IOp 自定义方法做 opt+freq 必须拆成两个方案（344、550）。

### 第 6 步：LACVP 类命名（213）

| 名字片段 | 含义 |
| --- | --- |
| LAV | 只考虑价层（lanl1，大核）；LAV1/2/3 = 极小基/双 zeta/准三 zeta；后缀 x 表示轻元素基组 S=STO-3G、D=D95V、P=6-31G |
| LACV | 价层+亚价层，即 lanl2 系列（双 zeta）；LACV3 是去收缩的准三 zeta |
| LACVD/LACVP/LACV3P | 轻元素分别用 D95V/6-31G/6-311G |

这类命名极度非主流、同名在不同文献里含义可能不同（如 LACVP++** 是作者自行改的），**不能把名字当成基组内容的
等价物**；报告里要写清元素与基组来源，优先用 def2/cc-pVnZ-PP/SDD 体系。

### 第 7 步：在工作台落地

1. `create_plan` 建草稿（`method` 填真实泛函，`basis` 先填占位内置基组，`dispersion` 按需），拿到 `plan_id`。
2. `get_plan_input(plan_id)` 读完整 GJF；保留 `%nprocshared`、`%mem`、`%chk`、标题、电荷/多重度、坐标、末尾空行。
3. 改 route：把 `<method>/<basis>` 改成 `<method>/gen` 或 `<method>/genecp`，保留程序生成的任务关键词
   （`opt=(maxcycles=100) freq` 等），再追加基组段与赝势段。
4. `set_plan_input(plan_id, input_text=..., notes="...")` 生成新修订（自身会做预检并返回 snapshot_hash），记下新
   `plan_id`（旧批准失效）；可用 `preview_plan` 复核。预检只查结构、电荷/多重度与电子数、route 语法、`nproc`/`%mem`
   是否超限，**不检查基组与 ECP 是否配套、元素覆盖是否完整**——这部分必须 Agent 自己核对并在报告里说明。
5. `request_submission(新 plan_id)` 交用户批准；提交后 `sync_run` → `parse_run` → `read_run_file` 核对。

### 第 8 步：日志侧核对

- 路由回显应含 `gen`/`genecp`；日志中会出现基组/赝势被读入的提示（具体措辞以实际 G16 输出为准，可搜索
  `gen`、`basis`、`ECP`）。
- 用 `IOp(3/24=1)` 或 `GFInput`/`GFPrint` 可列出每个原子实际用的基组，用来确认混合基组没串位（60）；
  这两项**仅在核对基组/ECP 时临时使用，日常计算删除**（与 `gaussian-input-hygiene` 的清理清单一致）。
  注意 IOp 只对第一个任务生效，加了它 opt+freq 要分开做。
- 核对 `NBasis` 是否与预期量级相符（漏粘壳层会明显偏小）；核对电子数（用赝势的元素价电子变少，数量对不上
  就是 ECP 的核电子数或段落贴错）；最后必须有 `Normal termination`。

## 输入与关键词模板

### 模板 A：内置基组名的混合基组（gen）

```text
%nprocshared=8
%mem=16GB
%chk=job.chk
#p B3LYP/gen opt=(maxcycles=100) freq em=GD3BJ int=ultrafine

mixed basis example

0 1
C   0.000000   0.000000   0.000000
H   0.000000   0.000000   1.090000
H   0.000000   1.027662  -0.363333
H  -0.889981   0.513831  -0.363333
H   0.889981   0.513831  -0.363333

C 0
6-311G(d,p)
****
H 0
6-31G(d,p)
****
```

（坐标区后必须有空行；每段以 `****` 结束；`H 0` 表示所有 H，`2 3 0` 表示指定原子。）

### 模板 B：赝势 + 混合基组（genecp）

```text
%nprocshared=8
%mem=16GB
%chk=job.chk
#p B3LYP/genecp opt=(maxcycles=100) freq em=GD3BJ int=ultrafine

Cu complex with ECP

0 1
Cu  0.000000   0.000000   0.000000
C   0.000000   0.000000   1.940000
O   0.000000   0.000000   3.055400

Cu 0
Lanl2DZ
****
C O 0
6-31G(d)
****

Cu 0
Lanl2
```

（最后是赝势段：`Lanl2` 也可直接写 `Lanl2DZ`，ECP block 之间用空行分隔、不加 `****`；末尾按工作台约定保留空行。这里用 Lanl2DZ 仅为演示内置赝势格式，实际选基组见第 0–1 步。自定义基组格式见第 4 步，数值从 BSE 原样粘贴，如碳的壳层依次是 `S 6 1.00`、`SP 3 1.00`、`SP 1 1.00`、`D 1 1.00`。）

## 验收清单

- [ ] route 为 `gen` 或 `genecp`；genecp 时基组段在前、赝势段在后，两段都在。
- [ ] 每个出现的元素都有定义、没有多定义不存在的元素；混合基组没有把某元素全部原子误设成两套基函数。
- [ ] 基组段每个 `****` 在位、坐标区与基组段之间有空行；赝势段以空行分隔、**不加 `****`**；赝势 block 顺序
      正确、核电子数与赝势一致；`preview_plan` 无阻断项，报告中说明"预检只查语法/电子数，ECP 正确性由 Agent 核对"。
- [ ] 日志中基组/ECP 被正常读入、`NBasis` 与预期相符、SCF 收敛、`Normal termination`，并记录证据行号。

## 常见失败与诊断

| 日志信号或现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 报错找不到某元素基组 / 基函数缺失 | 漏定义元素，或某段被 `****` 提前截断 | 逐段核对元素覆盖与 `****` 位置 |
| 某元素基函数数明显偏多 | 同一元素被重复定义（累加） | 用原子序号精确指定，别在 `X 0` 后再给部分原子设基组 |
| 坐标被当成基组，或基组被读进坐标 | 坐标区与基组段之间少空行 | 补空行后重新 `set_plan_input` |
| genecp 读不到赝势 / 报 pseudo 错误 | 缺赝势段，或两段顺序反了 | 按"基组段→赝势段"重排（BSE 页面后一半才是赝势） |
| 用了赝势但电子数不对、SCF 异常 | 赝势名或核电子数填错 | 对照文章/BSE 核对 `元素-ECP L 核电子数` |
| opt 与 freq 结果互相矛盾 | 用 IOp 自定义方法却把 opt freq 写在一起 | 拆成两个方案分别做（IOp 只对第一个任务生效） |

## 向用户报告的口径

1. **结论**：每个元素用什么基组/赝势（名字、核电子数、来源），是否使用自定义定义。
2. **证据**：日志中基组/ECP 读入位置、`NBasis`、电子数、`Normal termination` 的行号；`preview_plan` 结果。
3. **限制与下一步**：预检只做语法级检查，ECP 与基组配套性由 Agent 核对；用 IOp 自定义方法时为何把 opt/freq 拆成
   两个作业；赝势体系不能算哪些性质（NMR、超精细、内层相关）；自定义定义来源与版本差异；新 `plan_id` 需用户批准。

## 来源与延伸阅读

- [60 详解Gaussian中混合基组、自定义基组和赝势基组的输入](http://sobereva.com/60)（Sobereva，最后更新 2019-09）
- [373 谈谈赝势基组的选用](http://sobereva.com/373)（Sobereva，最后更新 2022-11）
- [188 赝势的函数形式以及在量子化学程序中定义的方式](http://sobereva.com/188)（Sobereva，2013-05）
- [344 Gaussian中非内置的理论方法和泛函的用法](http://sobereva.com/344)（Sobereva，最后更新 2022-02）
- [550 在Gaussian中自定义范围分离泛函的方法](http://sobereva.com/550)（Sobereva，最后更新 2022-11）
- [213 LACVP这类方式命名的基组的含义](http://sobereva.com/213)（Sobereva，最后更新 2018-10）
- [336 谈谈量子化学中基组的选择](http://sobereva.com/336)（Sobereva，最后更新 2023-05）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
