---
id: gaussian-ts-search
name: 过渡态搜索
version: 1.0.0
category: 任务
difficulty: advanced
task_kind: ts
default_task: ts
description: 用户要找一个基元反应的过渡态时，先用限制性优化把反应坐标固定住得到局域最优结构，再以它为初猜提交 opt=(ts,calcfc,noeigentest) freq，并用虚频与 IRC 验证结果。
triggers:
  - 找过渡态
  - 过渡态搜索
  - 反应能垒/势垒是多少
  - TS 优化不收敛
  - 虚频个数不对
  - QST2/QST3
keywords:
  - opt=TS
  - calcfc
  - noeigentest
  - qst2
  - freq
  - 虚频
  - 初猜结构
  - IRC
  - opt=modredundant
  - 限制性优化
  - 约束没生效
  - 预测卡
requires_tools:
  - project_state
  - get_panel_state
  - add_structure
  - create_plan
  - preview_plan
  - get_plan_input
  - set_plan_input
  - request_submission
  - sync_run
  - parse_run
  - read_log_summary
  - read_run_file
  - measure_geometry
  - edit_geometry
  - interpolate_path
  - render_structure
  - audit_constraints
required_inputs:
  - structure_id
  - method
  - basis
  - charge
  - multiplicity
  - 过渡态初猜结构及其来源
  - 目标反应（反应物与产物）
acceptance:
  - TS 初猜来自限制性优化（opt=modredundant 固定反应坐标）得到的局域最优结构，并记录约束坐标/值与最终几何；跳过时须有用户同意的理由
  - 日志有 Normal termination，且 Optimization completed（附证据行号）
  - 频率任务恰好 1 个虚频，且虚频振动方向对应目标反应坐标
  - IRC 两侧连通预期的反应物与产物极小点，或明确写出未验证的原因与计划
  - 报告写清方法/基组、初猜来源、是否改过 route 与结果置信程度
steps:
  - 确认体系、反应式、电荷、多重度与计算级别，并写下预测卡（预期键长/键角区间、虚频方向、IRC 两端）
  - 用 measure_geometry/edit_geometry/interpolate_path 摆出几何：目标值建进坐标，ModRedundant 只写不带数值的 F
  - 先做限制性优化（opt=modredundant 固定反应坐标）得到局域最优结构；跑完用 audit_constraints 核对约束是否真的生效
  - render_structure 出图确认形状，再把 TS 初猜 add_structure 并 create_plan(task_kind="ts")
  - preview_plan 预检，request_submission 交用户批准后再提交
  - sync_run/parse_run/read_log_summary 核对终止、优化完成与虚频个数
  - 需要时转 gaussian-irc 验证连通性，再按结论报告
sources:
  - id: 44
    title: 过渡态、反应路径的计算方法及相关问题
    url: http://sobereva.com/44
  - id: 460
    title: 简谈Gaussian里找过渡态的关键词opt=TS和QST2、3
    url: http://sobereva.com/460
  - id: 422
    title: 将Gaussian与ORCA联用搜索过渡态、产生IRC、做振动分析
    url: http://sobereva.com/422
  - id: 421
    title: 将Gaussian与Grimme的xtb程序联用搜索过渡态、产生IRC、做振动分析
    url: http://sobereva.com/421
updated: 2026-11-24
---

# 过渡态搜索

## 什么时候用

用户提出以下任一需求时启用本技能：

- 明确说“找过渡态 / 算 TS / 过渡态搜索 / 反应能垒、势垒”；
- 描述了一个基元反应（断键、成键、异构化、构象转变、质子转移），要求给出对应的鞍点结构；
- 已经有一个“大概像过渡态”的结构，要求确认或精修成一阶鞍点；
- 已有 TS 任务报错、优化不收敛、虚频个数不对，需要复核到底哪里错了；
- 从扫描或其它途径拿到候选峰值结构，需要判定能不能作为过渡态。

## 不适用与转交

| 情况 | 处理 |
| --- | --- |
| 只是优化极小点、优化不收敛 | 转 `gaussian-opt-convergence` 技能 |
| TS 已找到，要验证连通哪一对极小点 | 转 `gaussian-irc` 技能 |
| 无势垒反应（自由基结合、自由基向烯烃加成、气相离子向中性分子加成） | 不要硬找 TS；按 44 的说明向用户解释该类途径无过渡态 |
| 主要只涉及一两个几何变量、需要先扫一遍找峰值 | 按 `gaussian-scan` 技能用 `opt=modredundant` 扫描，得到峰值结构后再回本技能 |
| 双自由基、强相关、过渡金属/镧系配合物 | 转 `gaussian-special-systems` 技能先确认电子态与基组 |
| 需要 xtb/ORCA 预优化、NEB、GRRM、MECP 等外部程序或算法 | 工作台不能运行这些程序；只能建议用户在本机做好初猜，把结构导回工作台 |

## 前置信息

1. `project_state` / `get_panel_state`：确认已有结构、方案、运行，避免重复建体系。
2. 与用户逐项确认：
   - 反应式或要断/成哪几根键，反应是放热还是吸热（影响初猜取向，见 44 的 Hammond-Leffler 讨论）；
   - `charge` 与 `multiplicity`（开壳层体系按 `gaussian-special-systems` 的规则先确认）；
   - 方法、基组、色散、是否隐式溶剂（溶剂会改变势能面，凝聚相反应通常应带隐式溶剂；强氢键还要显式溶剂，见 44）；
   - 是只需要 TS 能量，还是还要频率、IRC、后续热化学。
3. 初猜结构的来源必须写清：用户给的结构 / 文献或实验结构 / `scan` 最高点 / 低水平预优化 / 其它类似反应的 TS 模板。来源决定可信度和后续操作。
4. 找 TS 不需要昂贵基组，但**找 TS、做 freq、走 IRC 必须用同一计算级别**（方法、基组、溶剂、色散、积分格点等任何影响势能面的设定都要一致）；否则后续验证无意义。级别由用户确认，Agent 不静默改。

## 标准流程

**步骤 1：先判断“这个体系该不该找 TS”**

- 44 明确指出并非所有反应都经历过渡态；自由基结合、自由基向烯烃加成、气相离子向中性分子加成等属于无势垒途径，盲目找 TS 是徒劳的。
- 多步反应必须拆成基元步骤逐步处理；不要拿总反应式（如 A→B 的整个过程）直接去跑 QST2（460 明确批评这种用法，认为整条复合反应的任何一步 TS 都无法这样找到）。
- 44 提到势垒小于约 21 kcal/mol 时室温下可以发生，可用来说明量级；但最终结论仍以计算结果为准，不要拿这个数替代计算。

**步骤 2：选方法（默认 `opt=TS`，不要默认上 QST2）**

| 情形 | 默认做法 |
| --- | --- |
| 有一个大致合理的 TS 初猜（最常见） | 用 `task_kind=ts`，route 为 `opt=(ts,calcfc,noeigentest,maxcycles=100) freq` |
| 反应物/产物结构可靠、原子顺序容易一一对应，但 TS 涉及几何变量太多、手工摆放很费事 | 可尝试 QST2（必须 `set_plan_input` 写两段结构），仍要 freq 验证 |
| 同时有反应物、产物和 TS 初猜 | QST3（更麻烦，成功几率不比 `opt=TS` 高多少，460 认为基本没有实际价值、无需考虑） |
| 完全不知道 TS 长什么样 | 先扫描关键坐标或做低水平预优化得到初猜，再上 `opt=TS`；不要用 QST2 碰运气 |

为什么默认 `opt=TS`（460）：`opt=TS` 只需要一个初猜结构；QST2 必须同时给反应物和产物、两段结构原子顺序必须完全一致，程序内部插值出的初猜往往很差，代码本身也偶有莫名报错；QST3 还要再给 TS 初猜，实际价值很小。QST2 只在“知道 TS 大概模样但涉及变量太多不好摆、且反应物/产物结构好确定、原子顺序好对齐”时才值得一试。

**步骤 3：先用限制性优化把反应坐标固定住（原则性要求）**

> **原则：过渡态任务先做限制性优化，再找 TS。**
> 不要直接拿"摆出来的"几何去跑 `opt=TS`。标准做法是用 `opt=modredundant` 把目标反应坐标
> （键长/键角/二面角）固定在某个值附近，让其余自由度全部弛豫，得到该约束下的**局域最优结构**；
> 逐点收紧或扫描这个坐标，取能量最高、结构最像 TS 的一帧作为初猜，再上 `opt=(ts,calcfc,noeigentest) freq`。
> 跳过这一步的典型后果是 0 个虚频、多个虚频、优化震荡或收敛到别的鞍点，白烧机时。

- 约束坐标必须就是目标反应坐标（破/成的键、关键角），与后续 IRC 方向一致；约束值从反应物侧逐点推进
  （一般每步 0.05–0.1 Å / 2–5°），记录每一步能量，最高点附近再加密。
- 工作台里两种做法：`gaussian-scan` 的 `B`/`A`/`D ... S` 刚性扫描；或 `opt=modredundant` 配 `B ... F`
  冻结坐标做限制性优化。做 TS 初猜优先用后者（其余自由度会弛豫，结构更合理）。
- 约束优化得到的结构要 `get_plan_input` 核对（Link0 的 `%nprocshared`/`%mem`、电荷多重度、坐标），
  再用 `set_plan_input` 生成 `task_kind=ts` 的新方案；旧约束方案留在批次里时注意区分名称。
- 只有用户明确说明已有可信初猜（文献/实验/高水平计算给出）并同意跳过约束优化时，才可以省略这一步，
  但要在 notes 里写清理由和初猜来源。
- 柔性扫描（`opt=modredundant` 逐点弛豫）非常贵。要靠扫描找 TS 初猜时，可以**先用 PM7 等半经验级别粗扫**
  （`#p pm7 opt=modredundant` 或 `scan`，见 `gaussian-scan`）大致定位反应坐标上的能垒位置，
  再把该帧结构交给 DFT + 大基组做限制性优化与 `opt=TS`。半经验结果只用来定位，不能作为能垒或结论。

**步骤 3.0：ModRedundant 的三个坑（会静默毁掉整轮计算）**

| 坑 | 现象 | 正确做法 |
| --- | --- | --- |
| 带数值的 `F`：`B 4 13 1.3500 F` | 回显被削成 `B 4 13`，约束根本没生效，原子跑到几 Å 外，白烧 4 个作业 | 把目标值**直接建进坐标**（`edit_geometry`），ModRedundant 只写 `B 4 13 F`。预检会直接拒绝“数值 + F” |
| 冻结接近 180° 的键角：`A 1 2 3 F`（当前 175°） | 内坐标矩阵病态，优化中途 `l103` 段错误 | 不要冻角度。需要约束直线性用 `L 1 2 3 F`；否则改冻相关键长/二面角 |
| 一次冻太多自由度（>4，且角度与二面角混杂） | 约束互相冗余，优化走不动或收敛到别的鞍点 | 冻结 ≤4 个，优先 2–3 个距离 + 1 个二面角；每加一条都要能说出它对应哪个反应坐标 |

- 预检（`preview_plan`）已经内置前两条的硬阻断与第三条的警告；看到 `modred_frozen_value` /
  `modred_linear_angle` 不要绕过，回到几何改用 `edit_geometry` 把数值建进去。
- 摆位时的“晚度”判断：F 等强离去基团、放热反应的下坡型 TS 偏**晚**（C–X 已拉长、C–H 基本未动）；
  Cl/Br 等较弱离去基团、吸热或位阻大的体系常偏**早**（C–H 拉长、C–X 还较短）。
  同一套初猜不要套用到所有通道，按离去基团分别调 `d(C–X)`/`d(C–H)`。

**步骤 3.05：用手上的几何工具摆位（不要心算坐标）**

| 工具 | 用途 |
| --- | --- |
| `measure_geometry` | 量指定键长/键角/二面角（原子编号 1 起算，与 ModRedundant 一致），并列出最近的非键接触，防止两个原子重叠 |
| `edit_geometry` | 按内坐标改结构：`bond`/`angle`/`dihedral` 设目标值，`translate`/`rotate` 动片段，`carry` 把甲基等一起带着转 |
| `interpolate_path` | 在反应物与产物之间插值出 f=0.4/0.5/0.6 的早/中/晚三个初猜；产物会先做刚体对齐，180° 旋转导致的塌缩会明确警告 |
| `render_structure` | 导出球棍 PNG（可高亮关键键、标原子号）并显示在对话里，用来让用户一眼判断“像不像 TS” |

推荐顺序：`measure_geometry` 看现状 → `edit_geometry` 把关键键长/二面角设到目标值
（目标值直接写进坐标，这样后面的 `F` 才能不带数值）→ `measure_geometry` 复核 →
`render_structure` 出图 → `create_plan`。需要早/中/晚三个候选时用 `interpolate_path`。

**步骤 3.1：准备初猜结构（决定成败的一步）**

- 以反应物或产物几何为基础，把反应相关键长放在反应物/产物之间的中间值，键角/二面角按假想的协同变化逐步调整。
- 按 Hammond-Leffler 假设（44）：放热反应的 TS 结构更接近反应物，吸热反应的 TS 更接近产物；初猜应据此偏向一侧。
- 对称性：如果确信 TS 对称性高于平衡态、且在该对称性下 TS 就是能量最低点，可以按该对称性建模；若不确定，不要设对称性，否则容易收敛到高阶鞍点（44）。
- 模板法（44）：若已有同机理反应的 TS，保留反应位点的关键几何，替换外围原子，常能快速得到合理初猜。
- 扫描法（44 的赝坐标法）：若反应主要由一个坐标驱动，按 `gaussian-scan` 技能扫该坐标，把能量最高点结构当初猜；涉及多个坐标时扫描有滞后效应，可靠性差，不要过度依赖。
- 低成本预优化：460 认为 PM6/PM7 对多数有机反应能给出定性合理的 TS 结构（建议加 `calcall` 提高成功率）；421 表明涉及过渡金属时 PM7 可能完全失效，而 GFN-xTB 能维持住合理结构。**工作台不能执行 xtb/ORCA**，这类预优化只能由用户在自己机器上做，再把结构以 XYZ 导入 `add_structure`；Agent 绝不能说“我在工作台用 xtb/ORCA 跑了预优化”。
- 原子顺序：QST2/QST3 要求各段结构原子顺序逐一相同；建议从同一份反应物结构复制顺序再改坐标，不要重新画。
- 检查配位数、质子位置、电荷/多重度是否与化学常识一致；粗错的结构再怎么调关键词也救不回来。

**步骤 4：在工作台建方案并提交**

1. `add_structure(name, xyz_text, charge, multiplicity)` 导入 TS 初猜，记下 `structure_id`。
2. `create_plan(name, structure_id, task_kind="ts", method, basis, charge, multiplicity, solvent, solvent_model, dispersion, nproc, mem, partition, walltime, title)`；程序会生成 `opt=(ts,calcfc,noeigentest,maxcycles=100) freq`。
3. `get_plan_input(plan_id)` 核对完整 GJF：route、电荷/多重度、坐标顺序、`%nprocshared`/`%mem`、末尾空行。
4. `preview_plan(plan_id)`；把阻断项原样转述给用户，警告项说明风险，不得绕过。
5. `request_submission(plan_id)` 交给用户本人在桌面批准；Agent 不能自行提交。
6. 如需改 `maxcycles`、`tight`、`calcall`、`recalc=n` 等：`get_plan_input` → 只改 route 对应部分 → `set_plan_input` 生成新 `plan_id` → 重新 `preview_plan` → 重新 `request_submission`。旧方案的批准随即失效。

**步骤 4.5：“预测—核对”闭环（提交前写，结果后逐项对）**

提交任何 TS/限制性优化之前，先在回答里写一张预测卡：

```text
预测卡（E2，F 通道，B3LYP/6-31G(d)，SMD(DCE)）
- 关键几何：d(Cβ–H) 1.35–1.55 Å；d(Cα–F) 1.95–2.20 Å；d(Cβ···O) 1.15–1.30 Å；二面角 H–Cβ–Cα–F ≈ 180°（反式共平面）
- 预期虚频：唯一虚频，振动方向为 H 从 Cβ 转移到 O
- 预期 IRC 两端：反应物为底物 + OH⁻（或 F⁻ 离去）；产物为烯烃 + H₂O
- 失败判据：虚频方向不对 / 2 个虚频 / 100 步不收敛 → 只改一个变量重来
```

结果回来后逐项对照：几何用 `measure_geometry` 或 `audit_constraints`，虚频方向用
`read_run_file` 读频率段的位移向量，IRC 端点用 `gaussian-irc`。偏差超阈值时**只改一个变量**
（晚度、约束集、某一条键长），不要一次换掉方法和初猜——否则无法判断是哪一步起了作用。

| 失败信号 | 最可能的原因 | 下一步只改这一个 |
| --- | --- | --- |
| 0 个虚频 | 初猜太早/太晚，或掉回极小点 | 把反应坐标再推进/回退 0.05–0.1 Å 重新限制性优化 |
| 2 个及以上虚频 | 另一个坐标也软，或对称性过高 | 放松多余的约束、打破对称；确认是否把两个反应坐标都冻住了 |
| 唯一虚频但方向不对 | 找到了别的反应的鞍点 | 核对反应式与原子编号，重新摆位 |
| 跑满 100 步震荡 | 初猜不在 TS 二次区 | 回到限制性优化，或换插值分数重取初猜 |
| `l103` 崩溃 | 约束集病态（近线性角、重复约束） | 删掉角度约束、改用 `L` 或只留距离约束 |
| 约束“生效”但键长不对 | 回显被削（数值 + F） | `audit_constraints` 确认后重建几何 |

**步骤 5：读结果、判定是否真的找对**

- `sync_run` → `parse_run` → `read_log_summary`，先看 `Normal termination` 与 `Optimization completed`，记下步数。
- 用 `read_run_file(run_id, role="log", ...)` 读频率段，核对虚频个数与数值；再读最后几何，确认结构确实像目标 TS。
- 按 460 的置信度分级向用户说明：
  - 优化出的结构在期望的反应物与产物之间、且**恰好 1 个虚频** → 约 6 成把握；
  - 唯一虚频的振动方向对应目标反应坐标 → 约 8 成把握；
  - 再用 IRC 验证两侧分别连通预期的反应物与产物 → 才算 100%。
- 出现 0 个虚频：多半落到了极小点；多个虚频：初猜不准、对称性过高或当前级别下该结构不是一阶鞍点；1 个虚频但方向不对：找到的是别的反应的 TS。这三类都先改初猜，不要硬调收敛关键词。
- 判定通过后转 `gaussian-irc` 技能做连通性验证。

**步骤 6：失败后的升级路径（按代价从低到高）**

- 优化震荡但看结构变化趋势是对的、最后一帧已像 TS：按 `gaussian-opt-convergence` 技能处理，不要一次性换掉所有设置。
- 初猜不像 TS / 完全没虚频 / 虚频方向不对：换初猜结构（换插入位置、换构象、按 Hammond-Leffler 调整偏向），而不是换方法。
- 体系较大、每次试初猜都贵：先用更便宜但对当前体系能定性合理的级别把结构调到 TS 附近，再作为好级别的初猜继续优化（460 的建议）。
- 反复失败时考虑：当前计算级别/模型下是否根本没有对应的一阶鞍点、反应机理是否理解错了、是否需要显式溶剂或不同电子态；这些是建模问题，应停下来和用户讨论，必要时建议咨询导师。

## 输入与关键词模板

默认 `task_kind=ts` 的完整 GJF 形态（工作台会补 `%nprocshared`、`%mem`、末尾空行等）：

```text
%chk=ts
#p B3LYP/6-31G(d) opt=(ts,calcfc,noeigentest,maxcycles=100) freq int=ultrafine

TS guess for: A + B -> C

0 1
C   0.000000   0.000000   0.000000
...
```

关键词说明（均来自 44/460）：

- `calcfc`：用当前方法精确计算初始 Hessian。Berny 默认用价力场猜 Hessian，不准时容易找不到 TS；`calcfc` 能显著提高成功率和收敛速度。460 提到 `opt=(ts,modredundant,noeigentest)`、`opt=(ts,gediis,noeigentest)` 可以不写 `calcfc`，但成功率明显更低；若方法不支持解析二阶导数，改用这类只依赖梯度的写法（由用户确认）。确需用低水平方法算出的 Hessian 时，本工作台跨运行读 chk 不可用，只能用 Link1 把低水平计算与 TS 优化写在同一输入内读取，并需用户明确确认。
- `noeigentest`：跳过每步 Hessian 本征值符号个数检查，避免一开始就报 `a wrong sign eigenvalue in hessian matrix`；代价是有可能收敛到其它类型的驻点，所以最终必须靠频率和 IRC 复核。
- `freq`：优化结束后自动做振动分析，用来数虚频。
- `maxcycles=100`：步数上限；真正不够用时可改大（例如 150–200），但震荡时加步数通常没用。
- 溶剂/色散/积分格点沿用用户确认的设置；`int=ultrafine` 是工作台默认。

QST2 必须走 `set_plan_input` 写完整 GJF（表单不支持多结构）。每段结构有自己的 title、电荷/多重度与坐标，原子顺序必须完全一致，且不要与 `opt=ts` 同时写：

```text
#p B3LYP/6-31G(d) opt=(qst2,calcfc) freq int=ultrafine

reactant title

0 1
<反应物坐标，原子顺序固定>

product title

0 1
<产物坐标，原子顺序与反应物逐一对应>
```

QST3 同理为三段：反应物、产物、TS 初猜（顺序不能错）。QST2/QST3 也要加 `freq` 验证；460 指出 QST2 不强制 `calcfc`，但加上有助于收敛。

可选的低水平预优化（仅用于产生初猜，结果不能当最终 TS）：如工作台允许自定义方案，可 `set_plan_input` 写 `#p PM6 opt=(ts,calcall,noeigentest) freq`（半经验方法不写基组；460 建议这类廉价预优化加 `calcall` 提高成功率），收敛后再把结构作为好级别 `opt=TS` 的初猜。是否采用由用户决定。

不要做的事：

- 不要在 `extra_route` 里再写一个 `opt=` 与程序模板叠加，route 出现重复关键字时行为不可控；
- 不要用优化极小点的关键词（如 `opt=gdiis`）去找 TS；
- 不要只因为 `opt=TS` 一次没成功就转 QST2——460 认为原理上 `opt=TS` 找不出的 TS，QST2 也找不到。

## 验收清单

- [ ] TS 初猜来自限制性优化（`opt=modredundant` 固定反应坐标）得到的局域最优结构，并记录了约束坐标、约束值与最终几何；若跳过了这一步，notes 里有用户同意的理由。
- [ ] 约束行不含“数值 + F”的组合（目标值已建进坐标），没有冻结近线性键角，冻结的自由度 ≤4。
- [ ] 约束优化跑完后用 `audit_constraints` 核对过日志回显与最终几何，报告里给出每行约束的回显与实测值。
- [ ] 提交前写过预测卡（预期键长/键角区间、虚频方向、IRC 两端），结果回来逐项核对过，偏差有解释或只改一个变量重来。
- [ ] 提交前用 `render_structure` 出过结构图，关键键已高亮，用户能一眼判断像不像 TS。
- [ ] 日志有 `Normal termination` 和 `Optimization completed`，两项都记录了证据行号。
- [ ] 频率任务**恰好 1 个虚频**，记录了虚频数值；振动方向与目标断/成键一致（必要时转 IRC 确认）。
- [ ] TS 与后续 freq/IRC 的计算级别完全一致（方法、基组、溶剂、色散、积分格点、电荷、多重度）。
- [ ] 若改过 route（`maxcycles`、`calcall`、`tight` 等），报告写清改动原因；方案是新的 `plan_id`，预检通过且提交快照与用户批准一致。
- [ ] 报告的置信程度有依据（6/8/10 成），没有把“1 个虚频”直接说成“一定找对了”。

## 常见失败与诊断

| 日志/现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 优化震荡、`link 9999`、步数用尽 | 初猜离 TS 太远或 Hessian 不准 | 先看最后结构是否像 TS；趋势对按 `gaussian-opt-convergence` 处理；不像就换初猜 |
| 一开始报 `a wrong sign eigenvalue in hessian matrix` | 初猜处 Hessian 负本征值个数不是 1 | 模板已含 `noeigentest`；仍报错说明初猜/级别有问题，换初猜 |
| `Normal termination` 但 0 个虚频 | 收敛到极小点，或该级别下没有对应一阶鞍点 | 换初猜；检查机理/级别；必要时提高级别 |
| 直接拿手工几何跑 `opt=TS` 反复失败（0 个或多个虚频、震荡） | 初猜不在 TS 二次区域 | 回到限制性优化：固定反应坐标逐点弛豫，取最高点结构再上 `opt=TS` |
| 出现 2 个及以上虚频 | 初猜差、对称性过高、结构不在 TS 二次区域 | 重新建模（去掉多余对称性、按反应坐标扰动）；再不行换级别 |
| 唯一虚频的振动方向与目标反应无关 | 找到的是别的反应的 TS | 核对反应式与初猜；换插入原子/构象 |
| QST2 报错或原子不匹配 | 两段原子顺序不一致、结构段格式不对、QST2 代码问题 | 从同一结构复制原子顺序；优先改回 `opt=TS` |
| QST2 自动插值出离谱初猜、不收敛 | QST2 内部初猜质量差 | 改用 `opt=TS` 并手工给初猜 |
| TS 优化跑到别的驻点 | `noeigentest` 跳过检查的代价 | 用 freq 虚频方向和 IRC 复核，不能只看终止状态 |
| 大体系每步很慢 | `calcfc`/`calcall` 代价高 | 先低成本级别找结构再精修；只在必要时用 `calcall` |
| 需要 xtb/ORCA 联用 | 工作台不能执行外部程序 | 说明边界，让用户本机做初猜后导回结构 |
| 日志回显把 `B 4 13 1.35 F` 削成 `B 4 13` | 带数值的 F 会被丢弃 | 目标值建进几何，只写不带数值的 `B 4 13 F`；`audit_constraints` 复核 |
| 优化刚开始就 `l103` 段错误 | 冻结了近线性键角或约束集病态 | 删掉角度约束；需要直线性用 `L`；约束总数 ≤4 |
| 三四个通道用同一套“晚度” | 没按离去基团调整反应坐标位置 | 按 F/Cl/Br 分别设定 `d(C–X)`/`d(C–H)`，或按 BEP 趋势分档 |

## 向用户报告的口径

按“结论 → 证据 → 方法 → 下一步 → 风险”回复：

1. **结论**：是否找到 TS，置信程度（约 6/8/10 成，依据 460 的判据）。
2. **证据**：`run_id`、`Normal termination`/`Optimization completed` 行号、虚频个数与数值、最终结构特征（关键键长/键角）。
3. **方法**：方法/基组/溶剂/色散、初猜来源、是否改过 route、为何这样改。
4. **下一步**：若还没做 IRC，说明这是确认连通性的决定性验证，并给出方案与预计机时；若已做，给出端点优化计划。
5. **风险/限制**：`noeigentest` 可能收敛到其它类型驻点；1 个虚频不等于 100% 找对；QST2 的原子顺序和内部初猜风险；外部程序预优化不在工作台能力内。

示例口径：

> 已找到候选过渡态（`run_id=…`）：日志第 N 行 `Normal termination`、第 M 行 `Optimization completed`，频率段只有 1 个虚频 ××× cm⁻¹，振动方向对应 C–O 键生成，约 8 成把握。计算级别为 PBE1PBE/def2-SVP（PBE0 在 Gaussian 中的关键词是 PBE1PBE；此处用 IEFPCM 水，不用 SMD），初猜由用户提供的结构直接使用，未改 route。下一步建议走 IRC 确认两侧是否连通目标反应物与产物，预计机时约相当于 40 步优化。注意：在 IRC 完成前不能把“1 个虚频”当作最终结论。

## 来源与延伸阅读

- [44 过渡态、反应路径的计算方法及相关问题](http://sobereva.com/44)（Sobereva，最后更新 2019-02）
- [460 简谈Gaussian里找过渡态的关键词opt=TS和QST2、3](http://sobereva.com/460)（Sobereva，2026-08 补充）
- [422 将Gaussian与ORCA联用搜索过渡态、产生IRC、做振动分析](http://sobereva.com/422)（Sobereva，最后更新 2022-07）
- [421 将Gaussian与Grimme的xtb程序联用搜索过渡态、产生IRC、做振动分析](http://sobereva.com/421)（Sobereva，最后更新 2024-10）

421/422 涉及用 Gaussian 的 `external` 机制调用 xtb/ORCA 做预优化或替代能量/梯度计算，只用于理解外部程序能提供什么初猜帮助；本工作台不能执行外部程序，也不生成 `external` 输入。

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
