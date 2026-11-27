---
id: gaussian-method-basis
name: 泛函与基组选择
version: 1.0.0
category: 决策
difficulty: core
task_kind: ""
default_task: ""
description: 按体系类型与任务类型给出泛函、基组的默认选择，说明何时升级或降级、何时必须先问用户，并区分单点/优化/频率等任务。
triggers:
  - 该用什么泛函
  - 该用什么基组
  - B3LYP 能不能用
  - 优化和单点分别用什么级别
  - 要不要加弥散函数
  - 这个任务该用哪种计算类型
keywords:
  - B3LYP
  - M06-2X
  - wB97XD
  - def2-TZVP
  - 6-31G(d)
  - basis set
  - diffuse
  - 基组外推
  - task_kind
requires_tools:
  - project_state
  - get_panel_state
  - add_structure
  - create_plan
  - get_plan_input
  - set_plan_input
  - preview_plan
  - request_submission
  - compare_runs
required_inputs:
  - 体系元素组成与原子数
  - charge
  - multiplicity
  - 用户要回答的化学问题（几何/能量/激发能/NMR）
  - 是否含弱相互作用、大共轭、过渡金属或重元素
  - 机时与核数预算
acceptance:
  - 方案中 method/basis/dispersion 与本文决策表或用户指定一致，报告中写明选择依据
  - 需要弥散的场合已加弥散，不该加的场合（NMR、普通几何优化、阳离子）没有乱加
  - opt/freq/IRC 使用同一级别；单点升档时报告写清优化级别与单点级别
  - 同一比较组内全部运行的方法、基组、色散、溶剂一致
  - preview_plan 无阻断项，且用户已批准实际提交的快照
steps:
  - 把用户的化学问题翻译成 task_kind，确认程序模板生成的任务关键词合适
  - 按体系类型选泛函，特别检查弱相互作用、大共轭、过渡金属、激发态四类陷阱
  - 按任务类型选基组：优化/频率用中小基组，单点升档
  - 判定是否需要弥散函数与色散校正，并按需转交专门技能
  - 表单填 method/basis/dispersion 建方案，表单覆盖不了的走 get_plan_input→set_plan_input
  - 提交前做一致性自检，提交后在报告中写明级别与升降级理由
sources:
  - id: 272
    title: 简谈量子化学计算中DFT泛函的选择
    url: http://sobereva.com/272
  - id: 336
    title: 谈谈量子化学中基组的选择
    url: http://sobereva.com/336
  - id: 557
    title: 谈谈量子化学研究中什么时候用B3LYP泛函优化几何结构是适当的
    url: http://sobereva.com/557
  - id: 415
    title: 量子化学研究中切换泛函应当注意的问题
    url: http://sobereva.com/415
  - id: 282
    title: 不同DFT泛函的HF成份一览
    url: http://sobereva.com/282
  - id: 119
    title: 谈谈弥散函数和“月份”基组
    url: http://sobereva.com/119
  - id: 172
    title: 谈谈能量的基组外推
    url: http://sobereva.com/172
  - id: 387
    title: 浅谈为什么优化和振动分析不需要用大基组
    url: http://sobereva.com/387
  - id: 680
    title: 辨析计算化学中的任务类型和理论方法
    url: http://sobereva.com/680
updated: 2026-11-21
---

# 泛函与基组选择

## 什么时候用

- 用户问“该用什么泛函/基组”“B3LYP 行不行”“优化用什么级别”“单点要不要升基组”。
- 用户给的级别明显与任务不匹配（用 HF 或 MP2、用不带极化的 6-31G、用 B3LYP 算 π-π 复合物）。
- 用户只描述化学问题（“两个构象哪个更稳定”“算个紫外光谱”），需要先翻译成任务类型 + 方法 + 基组。
- 一批计算要横向比较，需要确认各运行级别统一。

## 不适用与转交

| 情形 | 转交技能 |
| --- | --- |
| 混合基组、gen/genecp、赝势、自定义基组、非内置泛函 | `gaussian-basis-ecp` |
| 要不要加色散、选 gd3 还是 gd3bj | `gaussian-dispersion` |
| 溶剂模型与 SMD/IEFPCM 设置 | `gaussian-solvation` |
| 优化不收敛、虚频、SCF 不收敛 | `gaussian-opt-convergence`、`gaussian-freq-thermo`、`gaussian-scf-convergence` |
| 过渡态、IRC、扫描的具体操作 | `gaussian-ts-search`、`gaussian-irc`、`gaussian-scan` |
| 含第 5 周期及以后元素、需要赝势 | `gaussian-basis-ecp`、`gaussian-special-systems`（本技能只给“该用赝势”的结论） |

## 前置信息

1. `project_state` / `get_panel_state`：确认已有结构、草稿方案，以及要改的是哪个 `plan_id`；不得凭记忆假设结构 ID。
2. 必须问清（缺一项就先问，不静默猜）：元素组成与原子数；`charge` 与 `multiplicity`；用户真正要的答案
   （几何、相对能量、反应能垒、激发能、NMR）；是否含弱相互作用/大共轭/过渡金属/重元素；`nproc` 与 `walltime` 预算。
3. 用户明确指定计算级别（如复现文献）时以用户为准，只在明显不匹配时提示风险，不偷偷换成自己的偏好；
   文献复现、高精度热化学（双杂化/CCSD(T)）、重元素、特殊电子态（双自由基、多参考、自旋态不确定）四类必须先问。

## 标准流程

### 第 1 步：把问题翻译成 task_kind（680）

任务类型与方法要分清：优化、频率、IRC、扫描、单点、MD 是任务；DFT、HF、后 HF 是方法，原则上任何方法都能做任何任务（并非所有组合都实用）。

| 用户想要 | task_kind | 程序生成的关键词（不要再写一遍） |
| --- | --- | --- |
| 单点能量、单点比较 | single_point | `sp`（程序模板自带，不必加/删） |
| 优化到极小点 | opt | opt=(maxcycles=100) |
| 极小点 + 热化学/自由能/验证虚频 | opt_freq | opt=(maxcycles=100) freq |
| 已优化结构的频率 | freq | freq |
| 过渡态 + 验证 | ts | opt=(ts,calcfc,noeigentest,maxcycles=100) freq |
| 反应路径 | irc | irc=(calcfc,maxpoints=20,stepsize=10) |
| 键长/二面角扫描、限制性优化 | scan | opt=modredundant + extra_modredundant |
| 垂直激发、吸收光谱 | td | td=(nstates=10,root=1) |
| NMR 化学位移 | nmr | nmr=giao |

### 第 2 步：选泛函（272 为主，557 约束优化场合，415 约束切换）

| 用途 | 默认（Gaussian 16 能直接算） | 升级或替换 | 依据 |
| --- | --- | --- | --- |
| 主族有机体系几何优化 + 频率 | B3LYP（配 gd3bj 色散） | 大共轭、离域误差明显时改用 wB97XD 或 M06-2X | 272、557 |
| 单点能量、反应能、构型能差（有机） | M06-2X | 双杂化（G16 内置 DSDPBEP86，自带 D3） | 272 |
| 弱相互作用 | B3LYP-D3(BJ) 优化，M06-2X 或双杂化算能量 | 精度优先时单点用双杂化 | 272、557 |
| 激发能 | 局域价层用 PBE0；大共轭/CT/Rydberg 用 CAM-B3LYP、wB97XD；三重态用 M06-2X | | 272、282 |
| NMR | B3LYP + 标度法（或 revTPSS 配 pcSseg-1） | | 272、336 |
| 过渡金属-有机反应（闭壳层） | PBE0-D3(BJ) | 首选 wB97X-V/wB97M-V（Gaussian 无），其次 MN15、TPSSh-D3(BJ) | 272 |
| 过渡金属-有机反应（开壳层） | PBE0-D3(BJ) | TPSS0-D4、PBE0-D4 优先；G16 无 D4，退用 PBE0-D3(BJ) | 272 |
| 过渡金属配位键键长、金属-金属键 | 3d 用 TPSS/TPSSh、4d/5d 用 PBE0；d-d 直接成键必须纯泛函（TPSS、PBE、BP86） | | 272、557 |
| 大共轭体系几何 | wB97XD 或 M06-2X | 不要用 B3LYP | 557 |
| 团簇 | 碳团簇 B3LYP；其它主族团簇 PBE0/TPSSh；金团簇 TPSSh | | 272、557 |

**关键词拼写**：上表里的 PBE0 在 Gaussian 中必须写 `PBE1PBE`——直接写 `PBE0` 在 G16 中实际是
PBE0-DH 双杂化（573/678），成本和能量都不同；PBE0-D3(BJ) 实际写 `PBE1PBE/… em=GD3BJ`。
其余名称可写紧凑形式：`M06-2X`→`M062X`、`wB97X-D`→`wB97XD`、`DSD-PBEP86`→`DSDPBEP86`、
`CAM-B3LYP` 保持原样。填 `create_plan(method=...)` 时用这些关键词形式，别填文献全名。

不要用 HF 和 MP2（272）：HF 精度差且不比 DFT 明显便宜；MP2 比普通泛函贵、精度还不如选对了的泛函，
双杂化才是合理的后 HF 升级方向。

B3LYP 什么时候适当（557）：

- 适当：普通主族有机体系（不含大共轭、不显著涉及弱相互作用）；杂化泛函里最快之一，对积分格点不敏感；
  优化过渡态一般能给出合理结构；文献支撑多，审稿风险低。
- 不合适：弱相互作用体系（不加 D3 连定性都错）；大共轭体系（键长均等化、体系被压平）；CT 与里德堡
  激发态及其优化；d-d 直接成键（必须纯泛函）；金团簇与金属晶格常数；个别电子结构特殊的体系（557 举 [IF6]-）；
  拿它算能量（对有机体系已严重落伍）。拿不准时用 B3LYP 与 wB97XD 各优化一次，结构相符才放心用。

切换泛函的硬规则（415）：只有三种正当理由——不同问题适用不同泛函、便宜的做优化/频率而贵的算单点、
研究目的本身是对比泛函。几何优化、振动分析、IRC 必须严格同级别；横向比较不能混泛函；不同泛函绝对能量
不能互减；单点级别不应低于优化级别；不要为凑实验数据换泛函；报告里必须写清切换理由，写不清就统一。

HF 成分的作用（282）：B3LYP 20%、PBE0 25%、TPSSh 10%、M06-2X 54%、wB97XD 近程 22.2%/远程 100%、
CAM-B3LYP 近程 19%/远程 65%。HF 成分越高 TDDFT 激发能越高，这是 CT/Rydberg 必须用长程 HF 成分高
的泛函的原因；该表只用于解释现象，不能用来挑“最贴实验值”的泛函。

### 第 3 步：选基组（336；优化/频率降档依据是 387）

| 任务 | 默认 | 可用上限 | 说明 |
| --- | --- | --- | --- |
| opt / opt_freq / ts / irc | 6-31G(d) 或 def2-SVP | 6-311G(d,p)、def-TZVP | 优化+频率对基组不敏感，别在这里烧机时 |
| 单点能（DFT） | 6-311G(d,p) 或 def2-TZVP | def2-TZVPP | def2-QZVP 给 DFT 已偏浪费 |
| 后 HF（CCSD(T)、双杂化等） | def2-TZVP 起步（MP2 可 def-TZVP） | cc-pVTZ、def2-TZVPP | 再高用 cc-pVQZ、def2-QZVPP |
| 弱相互作用能 | DFT 底限 6-31+G(d,p)，可用 6-311+G(d,p) | jul-cc-pVTZ（ma-def2 需自定义） | 色散主导时考虑 counterpoise，只用于能量 |
| 激发态 | 6-311+G(d,p) 或 def2-TZVP | 带弥散的大基组 | 默认建议（336 无专门 TD 基组条款）；里德堡/CT 必须带弥散（119） |
| NMR | pcSseg-1（强烈推荐） | 算 J 用 pcJ 系列 | 不要加弥散；被考察原子不能上赝势 |
| 偶极矩 | 必须带弥散：def2-TZVPD、aug-cc-pVTZ | | Pople 基组极不适合 |
| 极化率、超极化率 | 必须带弥散：ZPOL、jul-cc-pVDZ、aug-cc-pVDZ | | 按 336 §2.5；Pople 基组极不适合 |
| 基于基函数的分析 | 6-31G(d)～6-311G(d,p) | | 带弥散会毁掉 Mulliken/Mayer 这类分析 |

- Pople 基组（6-31G(d)、6-311G(d,p)）适合粗到中等精度的 DFT；3-zeta 以上、尤其后 HF 优先 def2、pcseg 系列；
  6-31G、6-311G 这种不带极化函数的裸基组不要用，6-31G(d) 才是底限（336）。Dunning cc-pVXZ 是给后 HF 优化的，
  用在 DFT 上性价比低。387 的结论：优化和振动分析不需要大基组——以 def2-QZVP 为参照，def2-SVP 键长误差约
  0.3%、频率误差约 0.13%，但键能误差达 26.4 kJ/mol，所以结构用中小基组、能量才升档，优化到 def2-TZVPP 已足够。
- 基组外推（172）：只有系统构建的序列（cc-pVnZ、def2、pc-n、ANO）能外推，Pople 系列不能；SCF 能量外推
  意义不大（3-zeta 已接近极限），相关能外推才有必要（TZ/QZ 起步，DZ/TZ 只比 TZ 强一点）；外推只作用于单点，
  不改变优化/频率级别；求差值时所有体系都要外推且用同一对基组。工作台没有自动外推工具，需要多个独立
  单点方案并在报告中人工汇总，只在用户明确要高精度时做。

### 第 4 步：弥散函数判定（119）

- 必须加：偶极矩与多极矩、极化率与超极化率、里德堡激发、阴离子体系能量与电子亲和能。
- 强烈建议加：弱相互作用能、红外与 Raman/ROA 强度。
- 可以加：反应势垒（只对 3-zeta 及以下档次；def2-TZVP 自身带一点弥散特征，加了改进不大）、阴离子或
  弱相互作用体系的结构优化与频率。
- 不要加：中性且无显著弱相互作用、无局部负电荷时的原子化能、价层激发、键能、电离能、几何优化、NMR——
  不改进精度，只增耗时、增加 SCF 收敛难度（119 说乱用弥散的情形比该加没加多得多）。氢一般也不加弥散：
  写 6-311+G(d,p)，不要写 6-311++G(d,p)。
- 局部带负电的判断：文章给的定量判据是原子电荷（ADCH 比 -0.5 更负时有意义）；工作台没有 Multiwfn，
  按形式电荷与成键环境估算，并在报告中说明这是估算。
- 弥散必不可少而算不动时，宁可降低 zeta 数也要保住弥散（119）。

### 第 5 步：与色散、溶剂衔接

- 弱相互作用、构象、中大型体系默认加色散；B3LYP、PBE、BLYP 这类老泛函必须加。选阻尼与是否该加转
  `gaussian-dispersion`（注意 M05/06/08 系列只能配零阻尼，wB97XD/DSDPBEP86 自带色散不能再叠）。溶剂相问题：
  能量单点用 SMD，opt/freq 建议 IEFPCM（详见 `gaussian-solvation`），溶解自由能必须用溶剂模型专门参数化的
  级别（336 指出 SMD 参数化最好的是 M05-2X/6-31G*，基组再大结果只会变糟）。

### 第 6 步：在工作台落地

1. 表单只暴露 `method`/`basis`/`extra_route`/`dispersion`/`solvent` 等字段；`method`、`basis` 不能含空格
   （`preview_plan` 会阻断），按 Gaussian 关键词写法填：`6-31G(d)`、`6-311+G(d,p)`、`def2TZVP`、`pcSseg-1`，
   方法写 `M062X`（文献里写作 M06-2X）。
2. 常规组合直接 `create_plan`。不要用 `extra_route` 再叠加 `opt=`、`freq`、`td=` 等任务关键词——程序模板
   已经生成，重复关键字行为不可控。
3. 表单覆盖不了的（非内置泛函、自定义基组、gen/genecp、IOp、多步 Link1）：`get_plan_input` 读完整 GJF →
   编辑 → `set_plan_input` 生成新 plan（新 plan_id，旧批准失效）→ `preview_plan` → `request_submission`。
4. `preview_plan` 只做电子数/多重度/route 语法/资源这类语法级检查，不判断选型是否科学；选型正确性由本技能
   的判据和报告里的依据负责。
5. 每次运行在远端独立目录，不支持跨运行 `%chk` 续算；要用上一轮几何继续算，只能从日志抄坐标、`add_structure`
   建新结构再 `create_plan`。提交必须由用户批准，Agent 只能 `request_submission`。
6. 提交前自检：同一比较组 method/basis/solvent/温度/电荷/多重度一致（`compare_runs` 会检查这些可比性条件，
   但**不检查色散**——dispersion 是否一致必须 Agent 自己核对 route）；opt/freq/IRC 同级别，单点可升档但报告
   要写清两个级别；做外推的都用同一对基组。

## 输入与关键词模板

`create_plan` 字段填法（`method`、`basis` 不含空格）：

| 场景 | task_kind | method | basis | dispersion |
| --- | --- | --- | --- | --- |
| 主族有机 opt+freq | opt_freq | B3LYP | 6-31G(d) | gd3bj |
| 有机体系精确单点 | single_point | M062X | def2TZVP | none |
| 更高精度单点 | single_point | DSDPBEP86 | def2TZVPP | none（内置 D3） |
| 弱相互作用二聚体 opt+freq | opt_freq | B3LYP | 6-311+G(d,p) | gd3bj |
| 阴离子体系 | opt_freq | B3LYP | 6-31+G(d,p) | gd3bj |
| 激发能 | td | CAM-B3LYP | 6-311+G(d,p) | none |
| NMR（标度法见 `gaussian-nmr`） | nmr | B3LYP | pcSseg-1 | none |
| 过渡金属配合物 | opt_freq | PBE1PBE | def2TZVP | gd3bj |

程序生成的 route 形如（顺序按程序模板：任务关键词 → 溶剂/色散 → `int=ultrafine` → `extra_route`）：

```text
#p B3LYP/6-31G(d) opt=(maxcycles=100) freq em=GD3BJ int=ultrafine
```

优化完要在更高精度下算单点：新建 `single_point` 方案，坐标用优化后的几何；G16 内置的双杂化 DSD-PBEP86 自带 D3，不要再写 em=GD3BJ：

```text
#p M062X/def2TZVP int=ultrafine
#p DSDPBEP86/def2TZVPP int=ultrafine
```

## 验收清单

- [ ] 方案的 method/basis/dispersion 与本文决策表或用户指定一致，报告写明依据（哪篇文章的哪条建议）。
- [ ] 需要弥散的场合（阴离子、弱相互作用、激发态、极化率）已加；不该加的（NMR、普通几何优化、阳离子、
      基于基函数的分析）没有乱加。
- [ ] opt/freq/IRC 同级别；单点升档时报告写清“优化级别/单点级别”。
- [ ] 方法/基组/溶剂一致由 `compare_runs` 核对；色散设置由 Agent 核对 route 后写入报告；切换泛函/基组
      或做外推时报告里有理由与一致性说明（415、172）。
- [ ] `preview_plan` 无阻断项，实际提交的快照与用户批准的方案一致。

## 常见失败与诊断

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 基组越大 SCF 越不收敛 | 弥散函数或大基组导致 | 先用小基组完成 opt/freq，单点再升档；转 `gaussian-scf-convergence` |
| 阴离子能量异常、电子“跑掉” | 没有弥散函数 | basis 改 6-31+G(d,p) 或 def2-…D 类 |
| 大共轭体系优化后键长全相等、体系变平 | B3LYP 的离域误差 | 改用 wB97XD 或 M06-2X 重做（557） |
| π-π 复合物优化后散开 | B3LYP 不能描述色散 | 加 gd3bj（转 `gaussian-dispersion`） |
| 优化完单点能量与文献差很多 | 级别不同、没加弥散或色散 | 核对 route、基组、色散是否全组一致 |
| 用了 6-31G 或 6-311G 裸基组 | 缺极化函数 | 至少 6-31G(d)/6-31G(d,p)，精度差别很大（336） |
| 后 HF 用 Pople 基组或对其外推 | 基组序列不适合 | 后 HF 至少 def2-TZVP（MP2 可 def-TZVP）；外推只用 cc-pVnZ/def2 等系统序列 |

## 向用户报告的口径

1. **结论**：推荐的任务类型、泛函、基组、色散设置，一句话说完。
2. **依据**：引用对应文章的建议（如“按 sobereva 557，普通有机体系用 B3LYP 优化是适当的”），并说明是否
   改动了用户指定的级别。
3. **代价与一致性**：升档会增加多少耗时（基组升一档、加弥散比升 zeta 更贵）；优化与单点各用什么级别，
   同组其它运行是否一致；切换泛函/基组时给理由。
4. **风险与确认点**：文献复现是否必须严格照抄、高精度是否值得、重元素是否需要赝势、特殊电子态是否先讨论。

示例：

> 你的体系是主族有机分子、无 π 堆积和阴离子，默认用 B3LYP-D3(BJ)/6-31G(d) 做 opt+freq，无虚频后用单点方案
> M062X/def2TZVP 算能量（依据 sobereva 272、557、387）；复现文献请把文献级别告诉我，有 π-π 堆积则基组改 6-311+G(d,p)。

## 来源与延伸阅读

- [272 简谈量子化学计算中DFT泛函的选择](http://sobereva.com/272)（Sobereva，最后更新 2024-10）
- [336 谈谈量子化学中基组的选择](http://sobereva.com/336)（Sobereva，最后更新 2023-05）
- [557 谈谈量子化学研究中什么时候用B3LYP泛函优化几何结构是适当的](http://sobereva.com/557)（Sobereva，最后更新 2024-10）
- [415 量子化学研究中切换泛函应当注意的问题](http://sobereva.com/415)（Sobereva，最后更新 2026-09）
- [282 不同DFT泛函的HF成份一览](http://sobereva.com/282)（Sobereva，最后更新 2022-05）
- [119 谈谈弥散函数和“月份”基组](http://sobereva.com/119)（Sobereva，最后更新 2026-04）
- [172 谈谈能量的基组外推](http://sobereva.com/172)（Sobereva，最后更新 2017-06）
- [387 浅谈为什么优化和振动分析不需要用大基组](http://sobereva.com/387)（Sobereva，最后更新 2024-02）
- [680 辨析计算化学中的任务类型和理论方法](http://sobereva.com/680)（Sobereva，最后更新 2026-04）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
