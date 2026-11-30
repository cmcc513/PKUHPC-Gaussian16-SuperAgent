---
id: multiwfn-analysis
name: 波函数分析（Multiwfn：轨道 / QTAIM / 原子电荷）
version: 1.0.0
category: 输出
difficulty: core
task_kind: ""
default_task: ""
description: 把集群上算完的 Gaussian 作业变成可用的波函数分析：先 prepare_fchk 拿到 fchk，再按需跑分子轨道 cube、QTAIM 拓扑或原子电荷，解释图与表，并处理未启用 Multiwfn 时的统一话术。
triggers:
  - 做波函数分析
  - 画个轨道图
  - 看 HOMO 和 LUMO
  - 做 QTAIM 或 AIM 分析
  - 算原子电荷
  - Multiwfn
keywords:
  - HOMO
  - LUMO
  - 轨道
  - 等值面
  - QTAIM
  - AIM
  - 临界点
  - BCP
  - 原子电荷
  - Mulliken
  - Hirshfeld
  - fchk
  - formchk
  - Multiwfn
requires_tools:
  - multiwfn_status
  - prepare_fchk
  - multiwfn_orbitals
  - multiwfn_qtaim
  - multiwfn_charges
  - multiwfn_read_output
required_inputs:
  - 要分析的运行（必须已结束）或一个本地 fchk 路径
  - 想要的分析类型：分子轨道、QTAIM 拓扑还是原子电荷
  - 轨道分析的轨道列表（默认 HOMO,LUMO）
acceptance:
  - 先调用 multiwfn_status；未启用时按统一话术回答，不假装执行
  - 结果里带 HOMO/LUMO 能量与 gap（轨道）、BCP 的 ρ/∇²ρ/ε（QTAIM）或电荷总和校验（电荷）
  - 图（轨道切片、QTAIM 键路径图、电荷着色图）已在对话中显示，且与表格数值一致
  - 明确告知用户：使用 Multiwfn 得到的数值在发表时必须在正文引用程序原文
  - 不把 Multiwfn 结果当作 Gaussian 日志的替代：能量、收敛、频率仍以日志为准
steps:
  - 调用 multiwfn_status 看 enabled/version；未启用就按统一话术回答并指到「连接与设置 → 外部程序」
  - 用 run_id（已结束的运行）或用户给的本地 fchk_path；只有 run_id 时先 prepare_fchk 并告知将下载多少 MB
  - 轨道用 multiwfn_orbitals(orbitals="HOMO,LUMO", quality=medium)；QTAIM 用 multiwfn_qtaim()；电荷用 multiwfn_charges(scheme=mulliken|hirshfeld)
  - 需要核对原始输出时用 multiwfn_read_output(call_id, start_line, max_lines)
  - 先校验后解释：电荷求和等于总电荷、QTAIM 核临界点数等于原子数、cube 与 fchk 同体系
  - 解释时把数值与化学结论对应，并提醒正文引用两篇 Multiwfn 原文
sources:
  - id: multiwfn-site
    title: Multiwfn 官网（下载与手册）
    url: http://sobereva.com/multiwfn
  - id: multiwfn-cite-2012
    title: Tian Lu, Feiwu Chen, J. Comput. Chem. 33, 580 (2012)
    url: https://doi.org/10.1002/jcc.22885
  - id: multiwfn-cite-2024
    title: Tian Lu, J. Chem. Phys. 161, 082503 (2024)
    url: https://doi.org/10.1063/5.0216272
  - id: workbench-guide
    title: PKUHPC-Gaussian16-SuperAgent 使用说明（波函数分析）
    url: internal:docs/使用说明.md
updated: 2026-11-30
---

# 波函数分析（Multiwfn：轨道 / QTAIM / 原子电荷）

这个技能负责「Gaussian 算完 → 本机 Multiwfn 分析 → 对话里给图给表」这条链路。Multiwfn 只在**本机**运行，集群上永远不调用它。

## 什么时候用

- 用户要看分子轨道形状、HOMO/LUMO 能量与 gap、轨道相位。
- 用户问成键性质、键的共价性、环/笼结构、弱相互作用 → QTAIM。
- 用户要原子电荷（Mulliken / Hirshfeld）做趋势比较。
- 用户手上已有 fchk/wfn 文件，想直接分析。

## 不适用与转交

- 能量、自由能、虚频、收敛判据：以 Gaussian 日志为准，用 parse_run / compare_runs，不要用 Multiwfn 结果替代。
- NBO/NPA、ESP、IGMH、AdNDP、DOS：v1 未启用，明确告知“该分析尚未启用”，不要用别的菜谱凑。
- 未启用 Multiwfn 时不要尝试“本地手算”或编造轨道图；只给设置指引。
- 构象搜索等需本机其它程序的步骤，同样不要假装执行。

## 前置信息

1. `multiwfn_status` 显示 enabled=true 且有版本号。
2. 一个已结束的运行（有 job_id）或用户给的本地波函数文件路径。
3. 走运行路径时本地要有 `runs/<run>/input.fchk`，否则先 `prepare_fchk`。
4. 轨道分析需要的轨道列表（默认 HOMO,LUMO）。

## 标准流程

1. `multiwfn_status` 确认可用；不可用则按统一话术回答。
2. 没有 fchk 就 `prepare_fchk(run_id)`；用户有本地文件就直接传 `fchk_path`（只引用不复制）。
3. 按需求选工具：
   - `multiwfn_orbitals`：`orbitals="HOMO,LUMO"`、`quality="low|medium|high"`。
   - `multiwfn_qtaim`：无参数，返回临界点与 BCP 性质。
   - `multiwfn_charges`：`scheme="mulliken"` 或 `"hirshfeld"`。
4. 读返回的结构化数据（cubes / bcp / atoms）与图片路径；必要时 `multiwfn_read_output` 看原文。
5. 校验：电荷求和、核临界点数、cube 与 fchk 的原子数/坐标。
6. 用一句话说明图展示什么，再指出关键数值与化学含义，最后提醒引用要求。

## 输入与关键词模板

```text
轨道：multiwfn_orbitals(run_id=..., orbitals="HOMO,LUMO", quality="medium")
若干轨道：orbitals="HOMO-1,LUMO,LUMO+1" 或 "20-23"
QTAIM：multiwfn_qtaim(run_id=...)           # 或 fchk_path="D:/wf/benzene.fchk"
电荷：multiwfn_charges(run_id=..., scheme="hirshfeld")
原文：multiwfn_read_output(call_id=..., start_line=1, max_lines=120)
```

未启用时的固定话术：

```text
未找到 Multiwfn，请从官网下载并设置路径
下一步：打开 连接与设置 → 外部程序，填入 Multiwfn.exe 的完整路径并勾选“启用 Multiwfn”；官网 http://sobereva.com/multiwfn
```

## 验收清单

- [ ] 调用前已确认 `multiwfn_status`，未启用时没有执行任何分析。
- [ ] 结果带关键数值：轨道能量与 gap / BCP 的 ρ、∇²ρ、ε / 逐原子电荷与总和。
- [ ] 图片已显示且与表格数值一致（同一轨道、同一体系）。
- [ ] 明确告知用户：使用 Multiwfn 的数值发表时须在**正文**引用两篇原文。
- [ ] 没有把 Multiwfn 结果当成日志证据的替代。

## 常见失败与诊断

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 未找到 Multiwfn… | 未启用 / 路径错 / 缺 `libiomp5md.dll` | 设置页修正路径后点“测试” |
| 该运行还没有本地 fchk | 没下载 | 先 `prepare_fchk` 或选本地 fchk |
| 该作业没有写 chk 文件 | 输入缺 `%chk=` | 重算并保留 `%chk`（默认方案已带） |
| formchk 失败 | 集群 formchk 不可用 / chk 不完整 | 看返回的远端 stderr，必要时重跑作业 |
| 分析对象不匹配 / 坐标不一致 | fchk 与作业不是同一体系 | 换正确文件，不强行解释 |
| 运行被终止（超时） | 网格太细、轨道太多 | `quality=low`、减少轨道数 |
| 电荷求和不等于总电荷 | 电荷表被截断 / 体系不匹配 | 重跑分析，确认 fchk 与体系一致 |

## 向用户报告的口径

- 先说结论，再给数值与依据：“HOMO = −0.2469 a.u.、LUMO = 0.0037 a.u.、gap = 0.2506 a.u.（来自 fchk 轨道能量，Multiwfn 2026.11.29）”。
- QTAIM 用“键临界点 ρ = 0.279 a.u.、∇²ρ = −0.98 a.u.、ε = 0.03 → 共享壳层特征、键轴基本对称”这样的句式。
- 电荷说明方案（Mulliken 依赖基组、Hirshfeld 更稳健），只作趋势证据。
- 每次都要加一句引用提醒（正文引用两篇原文）。

## 来源与延伸阅读

- Multiwfn 官网与手册：<http://sobereva.com/multiwfn>
- Tian Lu, Feiwu Chen, J. Comput. Chem. 33, 580 (2012)，DOI: 10.1002/jcc.22885
- Tian Lu, J. Chem. Phys. 161, 082503 (2024)，DOI: 10.1063/5.0216272
- 工作台使用说明「4.5 波函数分析」：`docs/使用说明.md`
