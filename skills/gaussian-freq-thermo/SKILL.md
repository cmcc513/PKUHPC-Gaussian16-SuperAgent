---
id: gaussian-freq-thermo
name: 频率与热化学
version: 1.0.0
category: 任务
difficulty: core
task_kind: freq
default_task: freq
description: 在已收敛结构上做频率计算，核对虚频与热化学四行输出，按文章口径选用频率校正因子并报告自由能与日志行号。
triggers:
  - 做频率分析确认是不是极小点
  - opt freq 跑完了该看什么
  - freq 出现虚频怎么办
  - 要算自由能 G 和零点能
  - 频率校正因子怎么取
  - 低频模式和小虚频怎么处理
keywords:
  - freq
  - opt freq
  - scale
  - ZPE
  - thermal correction
  - imaginary frequency
  - Shermo
  - intmodes
  - RRHO
  - quasi-RRHO
requires_tools:
  - project_state
  - list_runs
  - read_run_file
  - read_log_summary
  - parse_run
  - sync_run
  - add_structure
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - compare_runs
required_inputs:
  - structure_id
  - method
  - basis
  - charge
  - multiplicity
  - 结构来源（是否已在同一级别、同一条件下优化收敛）
  - 温度与压力（默认 298.15 K、1 atm）
acceptance:
  - 日志有 Normal termination，且频率模式数为 3N−6（非线性）或 3N−5（线性），N 为原子数
  - 虚频个数、数值与处置方式写入报告；保留小虚频时必须说明来源和对热化学量的影响
  - Sum of electronic and zero-point Energies 及 thermal Energy/Enthalpy/Free Energy 四行齐全，温度、压力与方案一致
  - 报告给出 Sum of electronic and thermal Free Energies= 的数值与 parser 给出的日志行号，并写清校正因子或准 RRHO 口径
steps:
  - 确认结构在同一级别收敛，或直接在同一运行内用 opt freq 一次完成
  - 需要 scale、temperature、freq=intmodes 时走 get_plan_input 编辑完整 GJF 再 set_plan_input，随后 preview_plan 并 request_submission
  - sync_run/parse_run 后核对 Normal termination、模式数、虚频与热化学四行
  - 按 278/699 分诊虚频，按 221/390/780 的口径处理校正因子，必要时建议用 Shermo 复核
  - 按同一比较组同条件原则报告 G、ZPE 与证据行号
sources:
  - id: 221
    title: 谈谈谐振频率校正因子
    url: http://sobereva.com/221
  - id: 390
    title: 基频频率校正因子实际效果测试
    url: http://sobereva.com/390
  - id: 780
    title: 比普通频率校正方法更好的幂律校正的介绍以及在Multiwfn中绘制振动光谱时的使用
    url: http://sobereva.com/780
  - id: 699
    title: 谈谈有小虚频时热力学量的计算
    url: http://sobereva.com/699
  - id: 552
    title: 使用Shermo结合量子化学程序方便地计算分子的各种热力学数据
    url: http://sobereva.com/552
  - id: 106
    title: Gaussian中分析振动模式成份的关键词freq=intmodes
    url: http://sobereva.com/106
  - id: 278
    title: Gaussian中几何优化收敛后Freq时出现NO或虚频的原因和解决方法
    url: http://sobereva.com/278
updated: 2026-11-21
---

# 频率与热化学

## 什么时候用

出现下列需求时启用本技能：

- 要确认某个结构是不是真正的极小点：`opt freq` 跑完看虚频；
- 要零点能（ZPE）、热校正量、焓 H、熵 S、自由能 G，用于构象、反应、结合能比较；
- 用户问“freq 和 opt freq 有什么区别”“校正因子取多少”“小虚频能不能忽略”“G 该用哪个数”；
- 已有优化好的结构，只需要补频率和热化学数据。

默认策略：**新建体系直接走 `opt freq` 一个运行**，同一次任务里优化和频率用完全相同的级别与数值设置，天然避免“优化和频率级别不一致”这一类虚频来源；只有用户已经提供同级别、同条件优化收敛的几何时，才单独跑 `freq`。

## 不适用与转交

| 现象或需求 | 交回 |
| --- | --- |
| 优化没收敛、link 9999、NStep 超限 | `gaussian-opt-convergence` |
| 频率出 NO/虚频而且需要重新优化几何 | 按 278 的原因分诊后转 `gaussian-opt-convergence`，本技能只判定和解释 |
| 只有一个明显虚频且结构像过渡态，用户其实想找 TS | 先问清目的，转 `gaussian-ts-search` |
| 低频/构象熵、标准态、准 RRHO 的正式计算 | 本技能给口径；需要 Shermo 正式计算时说明本工作台不内置该工具 |
| 溶剂环境下优化/频率的选择（SMD vs IEFPCM） | `gaussian-solvation` |

## 前置信息

1. `project_state` / `list_runs` 找到目标运行，确认 `run_id`、是否已 `sync_run`。
2. `read_run_file(run_id, role="log", start_line=1, max_lines=120)` 确认 route：方法、基组、`freq` 写法、溶剂、`int=`；再看电荷、多重度是否与结构一致。
3. `read_log_summary(run_id)` 先取解析字段：`Normal termination`、`Optimization completed`、`SCF Done`、频率表、虚频、热化学 G/H/ZPE 与行号。**解析字段只是索引，交付前必须回到原始日志核对该行。**
4. 确认前提：结构是否在同一级别、同一溶剂、同一积分格点下优化收敛（278 的第 (1) 类虚频来源）。若不一致，不要“将就着做 freq”，改成同一运行的 `opt freq` 重做。
5. 问清温度、压力、标准态与用途（相对比较还是绝对自由能）；这些口径决定报告里怎么写，不能默认糊过去。
6. 工作台事实：每次运行在远端独立目录，**不能跨运行用 `%chk` 续算**，所以别指望“先优化一个运行、再 `freq` 读旧波函数”。单个 `freq` 任务的输入结构必须由 `add_structure` 重新加入并核对原子顺序；能在同一运行内解决的，优先用 `opt_freq`。

## 标准流程

### 第 0 步：先分清 freq 与 opt freq

- `opt freq`：在同一任务里先优化、再做频率。优化与频率使用完全相同的级别和数值设置，频率阶段用精确 Hessian 复核几何，任务结束自动给出热化学。从初始结构出发时这是默认选择。
- 单独 `freq`：假定输入结构**已经在同一级别、同一条件下优化收敛**，只算 Hessian、频率和热化学，不重新优化。工作台里必须自己保证结构来源与级别一致（从旧日志取几何会丢精度，见 278 的 PS2 讨论）。
- 频率计算的前提永远是“结构已收敛”：没收敛就做 freq，热化学和虚频都没有意义（278/699）。优化本身的问题交给 `gaussian-opt-convergence`；注意 `opt=calcall` 优化结束后会自动做振动分析，不需要再单独写 `freq`（278）。

### 第 1 步：建方案

- 新体系：`create_plan(task_kind="opt_freq", method=..., basis=..., charge=..., multiplicity=..., solvent=...)`，程序生成 `opt=(maxcycles=100) freq`，正常情况保持模板即可。
- 已同级别优化好的结构：`add_structure` 后用 `create_plan(task_kind="freq")`，程序生成 `freq`。
- 需要 `scale=`、`temperature=`、`freq=intmodes`、`freq=(modredundant,intmodes)` 等模板外写法时：`get_plan_input` 取完整 GJF → 只改 route 行 → `set_plan_input` 生成新修订并记下新 plan_id。**不要用 `extra_route` 再叠一个 `freq` 或 `opt`**，重复任务关键词行为不可控；旧 plan_id 的批准同时失效。

### 第 2 步：预检与提交

`preview_plan(plan_id)` 确认无阻断项（电荷/多重度、nproc/mem、route 单行等），把警告如实转述给用户，再 `request_submission(plan_id)` 由用户本人批准；`submit_plan` 只能由人工批准后执行。

### 第 3 步：解析并判定“是不是极小点”

`sync_run` → `parse_run` / `read_log_summary`，逐条核对：

1. `Normal termination`，且 `SCF Done` 正常（SCF 问题转 `gaussian-scf-convergence`）；
2. 频率模式数 = 3N−6（非线性分子）或 3N−5（线性分子），N 为原子数；数目不对说明任务或结构有问题；
3. 虚频个数与数值：以 `read_log_summary` 的虚频字段或原始日志中的数值与行号为准，逐项核对；
4. 热化学四行是否存在：`Sum of electronic and zero-point Energies`、`...thermal Energies`、`...thermal Enthalpies`、`...thermal Free Energies`；
5. 温度、压力、分子质量、转动对称数（parser 可读），是否与方案设定一致。

### 第 4 步：虚频分诊（与 opt-convergence 的分工）

先按 278/699 查原因，再决定“消掉”还是“解释后使用”：

| 原因（699 的分类） | 典型表现 | 处理 |
| --- | --- | --- |
| (1) 频率与优化的级别/数值设置不同 | 用户手工拼了两个任务 | 一律重做，同一运行 `opt freq` |
| (2) 初始结构对称性高于真实极小点 | 虚频模式破坏对称性 | 按虚频模式扰动结构后重优化 |
| (3) 程序 bug（如旧版 D3(BJ) 解析 Hessian） | 平缓体系莫名虚频 | 换版本或换色散版本，属工具问题 |
| (4) 势能面数值噪音（SMD 明显） | 柔性/弱相互作用体系假虚频 | 优化+频率改用 IEFPCM，能量再用 SMD |
| (5) 几何优化收敛不够精确 | 常见于柔性大分子 | 能消尽量消：见 opt-convergence 的 tight/calcfc/recalc/calcall 阶梯 |
| (6) 积分格点不够 | M06-2X 等明尼苏达泛函 | G16 默认 `int=ultrafine`；极小的顽固虚频可试 `int=superfine`（很贵） |

判定规则（以文章为准，不要自造硬阈值）：

- **文章没有给出“小于多少 cm⁻¹ 就可以忽略”的统一阈值**。699 明确说，小虚频常见于势能面平缓的柔性大分子/弱相互作用复合物，文章举例 `9.8i`、`27.3i cm^-1`，这类“小虚频”普遍小于 50 cm⁻¹；但其它原因也可能产生数值很小的虚频，所以**大小只是线索，判断必须靠原因分诊和后续热化学用途**。
- 出现虚频先分诊：前 4 类原因**必须**解决；第 (5)(6) 类在计算资源允许时尽量消掉。
- `opt` 四个 YES 而 `freq` 出现 NO：278 解释为优化用近似 Hessian、频率用精确 Hessian，位移判据会变。若超出默认收敛限不到 2 倍且**没有虚频**，一般可接受；数值超出明显或出现虚频则按 opt-convergence 收紧优化。
- 只有 1 个较大虚频、结构看起来像鞍点：先问用户是不是要找过渡态，别把它当极小点算热化学。

带着小虚频算热化学的边界（699 的结论，报告里要写清）：

| 计算的量 | 带一个小虚频能否用 | 说明 |
| --- | --- | --- |
| 电子能量 E | 可以 | 结构已在默认收敛限内，能量变化极小 |
| ZPE、U(0) | 可以 | 低频对 ZPE 贡献很小，示例中 ZPE 差约 −0.3 kcal/mol |
| U(T)、焓 | 勉强（1 个可，多个不建议） | 少一个低实频会低估，约 0.5 kcal/mol 量级 |
| 熵 S、自由能 G | 风险最大，精度要求高时**必须消掉** | RRHO 对低频极敏感；多个小虚频或高温时不要冒险 |

- 一个小的虚频、常温、只要电子能/ZPE 时，可以带着它交付，但报告必须说明；
- 要熵或 G（尤其高温、多个小虚频）时，先按 278 尽量消掉；实在消不掉就用 Shermo 的准 RRHO（Grimme 或更推荐的 Minenkov）并在报告中交代，而不是硬套 Gaussian 的 RRHO；
- “把小虚频当实频处理”（Shermo `imagreal`、`18i` 当 `18 cm⁻¹`）是非主流做法，699 认为过于主观、缺乏系统检验、可能起反效果，不建议轻易使用。

### 第 5 步：热化学读法与校正因子口径

Gaussian 的四个热化学量（221 的记号，`scale=1.0` 时即原始谐振结果）：

- `Zero-point correction` = ZPE 校正量（A）；
- `Thermal correction to Energy` = B；
- `Thermal correction to Enthalpy` = C，注意 **C 不是 ΔH**，而是 ZPE+ΔH；
- `Thermal correction to Gibbs Free Energy` = D。

由 A、C、D 拆出：ZPE=A，ΔH=C−A，−TΔS=D−C；自由能 `G = E + ZPE + ΔH − TΔS`。其中电子能量 E 可以用更高级别单点算，热力学校正量必须来自与几何优化同级别的频率任务（221）。若用 `scale=X`，Gaussian 会先按 X 缩放频率再算 A–D，所以报告里的 A–D 已经隐含了该因子，不能重复再乘。

低频为什么敏感：RRHO 模型下频率趋近 0 时振动熵的贡献急剧增大，低频模式的数值差异会直接放大到 −TΔS 和 G 上（699/552）。这是含低频体系要改用准 RRHO、并在报告中交代口径的根本原因。

校正因子（221/390/780）要点：

- 有 5 类互不相同的因子：基频、谐振频率、ZPE、ΔH=H(T)−H(0)、熵；**不能混用**，ΔH 和熵的因子还依赖温度。
- Gaussian 的 `scale=X` 只有一个全局因子，且只作用于热化学计算，**输出的频率仍然是未校正的**（默认 `scale=1.0`）。如果要按 ZPE/ΔH/熵分别用不同因子，Gaussian 本身做不到，需用 Shermo 分别设定（552）。
- 因子要**查表并引用原始文献**：Truhlar 组 freqscale 页面、CCCBDB、J. Phys. Chem. 1996 表 10（含 298.15 K 的 ΔH、S 因子）、J. Phys. Chem. A 2004、J. Comput. Chem. 2012 等（221 的获取清单）；不同来源同一级别结果接近但不能混级使用。
- 文章给出的示例值仅用于说明量级与取值方法，**不是默认值**：B3LYP/6-31G* 的 ZPE 因子示例 `0.9806`（552）、基频因子示例 `0.991`（390）、221 里 `scale=0.9135 temperature=323` 只是写法示例；B3LYP/def2-TZVP 幂律参数示例λ1=1.17656、λ2=0.974839（780）。用之前必须核对方法、基组、温度并引用原始拟合文献。
- 幂律校正（780）：校正后频率与谐振频率满足幂律关系（λ1 缩放、λ2 在指数上），比均匀缩放整体更好，基组越大收益越明显，6-31G* 是可用的下限，追求精度建议 def2-TZVP；纯泛函也能受益；个别模式仍可能变差；对热力学量，用基频因子与用专门的热力学因子结果几乎一样，实现见 Multiwfn（2026-08-21 起）。本工作台不内置该功能，写报告时不要假装算过。

温度、压力与标准态：

- Gaussian 默认 298.15 K、1 atm；`temperature=` 可改温度，`pressure=` 可改压力（221/552 提到这两个关键词）；
- 溶液 1 M 标准态与气相 1 atm 标准态不同：298.15 K 下差约 1.89 kcal/mol（0.003012 a.u.），只有在需要“溶液标准态自由能”时才加，组内相对比较不受影响，但报告必须写清标准态（552）。

Shermo（552）能做什么、为什么要用它：

- 直接读 Gaussian（以及 ORCA、GAMESS-US、NWChem、xtb、CP2K）的振动分析输出，算内能、焓、熵、自由能、热容、配分函数；ZPE、U(T)−U(0)、S、CV 的频率因子可分别设定；可扫温度/压力、做构象 Boltzmann 权重与构象熵、处理浓度/标准态转换；
- 对含低频的柔性体系，可用准 RRHO 模型替代 Gaussian 的 RRHO（Gaussian 不支持准 RRHO，柔性大体系自由能误差可达几乃至十几 kcal/mol，552）；Shermo 判断点群/对称数也比 Gaussian 稳健，两者不一致时以 Shermo 为准（552）。
- 本工作台的 parser 只解析 Gaussian 原生 RRHO 结果。若用户需要准 RRHO/分项因子/幂律校正，明确说明需用 Shermo/Multiwfn 离线计算，并要求用户提供输出文件路径或数值，**不能由 Agent 凭空生成这些结果**。
- Shermo 输出中与 Gaussian 的 `Sum of electronic and thermal Free Energies=` 对应的标签是 `Sum of electronic energy and thermal correction to G`；后者只属于 Shermo，**Gaussian 日志里没有这个标签**，引用与验收时不要混淆。

振动模式指认：用户问“这个峰主要是什么振动”时，用 106 的 `freq=intmodes`（见下），把每个简正模式分解为冗余内坐标贡献。

## 输入与关键词模板

```text
# 推荐默认：同一运行内优化+频率
#p B3LYP/6-31G(d) opt=(maxcycles=100) freq int=ultrafine

# 结构已同级别优化好，只做频率
#p B3LYP/6-31G(d) freq int=ultrafine

# 指定温度与单一全局校正因子（只影响热化学，输出的频率仍是未校正的）
#p B3LYP/6-31G(d) freq scale=0.9806 temperature=298.15 int=ultrafine

# 指定理论方法/基组后改 freq 写成 intmodes（分解冗余内坐标贡献）
#p B3LYP/6-31G(d) freq=intmodes int=ultrafine

# 自定义冗余内坐标 + intmodes（坐标区之后空一行写 B 7 9）
#p B3LYP/6-31G(d) freq=(modredundant,intmodes) int=ultrafine
```

修改方式（工作台）：

1. `get_plan_input(plan_id)` 取完整 GJF；
2. 只改 route 行，保留 `%nprocshared`、`%mem`、`%chk`、电荷/多重度、坐标与末尾空行；
3. `set_plan_input(plan_id, input_text=..., notes="freq scale=...（sobereva 221）")` 得到新 plan_id；
4. `preview_plan` → `request_submission`。

脚本/批处理里用 Shermo 复核（离线，不属于本工作台工具，写出命令只为说明口径）：

```text
Shermo example.out -T 298.15 -sclZPE 0.9806 -ilowfreq 2
```

## 验收清单

- [ ] 日志有 `Normal termination`，SCF 正常收敛。
- [ ] 频率模式数 = 3N−6（非线性）/3N−5（线性），且频率表完整。
- [ ] 虚频为 0，或已按 278/699 分诊并在报告中写明原因、数值、处置与热化学影响。
- [ ] 热化学四行齐全，温度/压力与方案一致；报告给出 `Sum of electronic and thermal Free Energies=` 的数值与 parser 给出的日志行号（不用“热力学数据在日志里”这种含糊说法）。
- [ ] 用了校正因子/准 RRHO/幂律校正的，写明数值、来源文章或原始拟合文献；没用的写 `scale=1.0`（Gaussian 默认）。
- [ ] 与其他结果比较时已核对同一比较组的方法、基组、溶剂、温度、标准态；`compare_runs` 判为不可比时不得强行排序。

## 常见失败与诊断

| 日志/用户信号 | 诊断 | 处理 |
| --- | --- | --- |
| `freq` 结束但虚频 1 个且数值大 | 结构离极小点远，或其实是过渡态 | 转 opt-convergence 收紧优化；若像 TS 先确认用户目的 |
| 多个虚频 | 几何未收敛/对称性/数值噪音 | 按第 4 步表格逐项排除，通常需重优化 |
| 小虚频（个位数到几十 cm⁻¹） | 柔性/弱相互作用体系常见 | 电子能、ZPE、U(0) 可接受；熵与 G 慎用，见 699 的结论 |
| `freq` 出现 NO、但优化最后四个 YES | 近似 Hessian 与精确 Hessian 判据差异 | 超出 <2 倍且无虚频可接受；否则按 opt-convergence 处理 |
| 输出频率与用户“乘过校正因子”的预期不符 | Gaussian 的 `scale=` 不改变打印频率 | 说明需要用校正后的频率需自己乘或交 Multiwfn/Shermo 处理 |
| 热化学 G 与其他构象差很多，但电子能接近 | 低频/熵处理或构象不唯一 | 检查低频模式、是否准 RRHO、构象是否同一；必要时 Shermo 复核 |
| 用了 `scale` 但 ZPE 和其他热力学量想用不同因子 | Gaussian 只有单一全局因子 | 换 Shermo 分项因子，或明确只用单一因子并写进报告 |
| 想读旧运行的 chk 续算频率 | 工作台每次运行独立目录，不支持跨运行 chk | 用同一运行 `opt_freq`，或重新 `add_structure` 后做 `freq` 并核对级别一致 |

## 向用户报告的口径

先结论，再依据，再下一步，示例：

> 这次是 B3LYP/6-31G(d) 的 `opt freq`（`run …`，gaussian.log 行 …）：优化在第 … 步 `Optimization completed`，
> 频率 3N−6=… 个模式，**无虚频**，可认为该级别下的极小点。
> 298.15 K、1 atm 下 ZPE=… a.u.（行 …），`Sum of electronic and thermal Free Energies=` = … a.u.（行 …），
> 报告中的 G 即用这个数。未使用频率校正因子（`scale=1.0`），所以这是谐振近似值；若要和实验基频/高精度热化学比较，
> 我可以按 221 的建议查同级别因子重算，或你在本地用 Shermo 做准 RRHO 复核。

必须写清的要素：

1. 结论：是否极小点（虚频数、模式数），热化学是否齐全；
2. 口径：方法/基组/溶剂/温度/压力/标准态、是否用校正因子或准 RRHO、电子能来自哪个任务；
3. 证据：G、ZPE、虚频、关键行号；
4. 限制：单点 E 不能当 G；不同级别/温度的 G 不能直接排序；本工作台 parser 只给 RRHO 原生结果；
5. 下一步：需要消虚频、换级别、Shermo 复核或补单点时给出具体方案与新 plan_id，而不是“建议再研究”。

## 来源与延伸阅读

- [221 谈谈谐振频率校正因子](http://sobereva.com/221)（Sobereva，最后更新 2020-08）
- [390 基频频率校正因子实际效果测试](http://sobereva.com/390)（Sobereva，2017-10）
- [780 比普通频率校正方法更好的幂律校正的介绍以及在Multiwfn中绘制振动光谱时的使用](http://sobereva.com/780)（Sobereva，2026-09）
- [699 谈谈有小虚频时热力学量的计算](http://sobereva.com/699)（Sobereva，2024-02）
- [552 使用Shermo结合量子化学程序方便地计算分子的各种热力学数据](http://sobereva.com/552)（Sobereva，最后更新 2025-06）
- [106 Gaussian中分析振动模式成份的关键词freq=intmodes](http://sobereva.com/106)（Sobereva，2011-10）
- [278 Gaussian中几何优化收敛后Freq时出现NO或虚频的原因和解决方法](http://sobereva.com/278)（Sobereva，最后更新 2024-12）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
