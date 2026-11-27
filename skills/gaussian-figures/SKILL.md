---
id: gaussian-figures
name: 计算结果配图（plot_chart / run_python）
version: 1.0.0
category: 输出
difficulty: core
task_kind: ""
default_task: ""
description: 把 Gaussian 结果画成用户能直接读懂的图：选对图型、标清单位与方法、只用有出处的数据，并在回答里把图和数值对应起来。
triggers:
  - 画个图
  - 画图给我看
  - 做个对比图
  - 可视化一下
  - 这个结果用图表示
keywords:
  - 画图
  - 作图
  - 折线
  - 柱状
  - 散点
  - 光谱
  - UV-vis
  - 能级
  - plot_chart
  - run_python
  - matplotlib
requires_tools:
  - project_state
  - list_runs
  - parse_run
  - read_run_file
  - compare_runs
  - plot_chart
  - run_python
required_inputs:
  - 要画的数据（能量、自由能、频率、跃迁波长、扫描坐标等）及其来源运行与日志行号
  - 比较组的条件是否一致（方法/基组/溶剂/温度/电荷/多重度）
  - 用户想从图里看什么（趋势、差值、分布还是光谱形状）
acceptance:
  - 每张图的数据都能追到某个 run_id 与日志行号（或工具结构化结果），没有手编数值
  - 坐标轴有物理量与单位；标题写明方法与条件（泛函/基组/溶剂/温度）
  - 多组数据同图时条件一致性已核对；条件不同则分图或明确标注
  - 回答里先用一句话说明图展示什么，再指出图上可读出的关键数值，图与正文不矛盾
  - 图文件保存在项目内（plots/ 或项目根目录），并已在对话中显示
steps:
  - 明确要回答的问题与图型：比较→柱状/条形；趋势或光谱→折线；相关性→散点；多面版→run_python
  - 用 parse_run / read_run_file / compare_runs 取数，记录 run_id 与行号，换算单位（1 Hartree = 627.5095 kcal/mol）
  - 检查各数据点条件是否一致：方法、基组、溶剂、温度、电荷、多重度、是否同一收敛级别
  - plot_chart 传入 series 或 categories+values，写清 title/xlabel/ylabel，必要时加 annotations 标注关键峰位或差值
  - 多面板、从日志算派生量或需要自定义排版时用 run_python，脚本里 savefig 到 plots/ 或项目根目录
  - 打开图片确认没有缺字、遮挡、坐标轴颠倒；确认后用一句话解读并给出下一步
sources:
  - id: workbench-guide
    title: PKUHPC-Gaussian16-SuperAgent 使用说明（绘图）
    url: internal:docs/使用说明.md
  - id: workbench-plotting
    title: 绘图实现（agent/plotting.py）
    url: internal:src/pkuhpc_g16/agent/plotting.py
updated: 2026-11-23
---

# 计算结果配图（plot_chart / run_python）

用户说“画个图”时，目标不是画得花哨，而是让结论**一眼可读、可核对**。这个技能规定：什么时候画什么图、数据从哪来、图上必须写什么、以及回答里怎么把图和数值对应起来。

## 什么时候用

- 用户要比较多个构象/分子的能量、自由能、能垒、激发能、Δλ。
- 用户想看扫描曲线、IRC 能量曲线、模拟 UV-vis/IR 谱形状。
- 用户问“有没有趋势”“相关不相关”“差多少”，文字表格不如一张图。
- 用户明确说“画图/可视化/做个图给我看”。

## 不适用与转交

| 情况 | 转交 |
| --- | --- |
| 只是要一张能量对比表 | 直接 Markdown 表格 + `compare_runs`，不必出图 |
| 数据还没同步或没解析 | 先 `sync_run` → `parse_run`，没有数据不要画 |
| 需要实验谱图数字化 | 工作台不做曲线数字化；请用户提供数值表 |
| 结构示意图（分子 3D 图） | 用结构查看器的“导出 PNG”，不是绘图工具 |

## 前置信息

1. 先确认要画什么：比较能量要用 `compare_runs` 的同一参考点；光谱要 `parse_run` 里的跃迁波长与振子强度；扫描要 `read_run_file` 里的逐点能量。
2. 确认数据已落地：运行必须已 `sync_run`（本地日志存在）且 `parse_run` 能给出能量/自由能/频率，否则先补齐再画。
3. 确认比较条件：同一张图里的点是否同级别、同溶剂、同温度；不一致就分图。
4. 确认用户视角：是要“差值多大”（柱状 + 数值标注），还是“形状长什么样”（折线），还是“有没有相关”（散点）。

## 标准流程

### 第 0 步：先选图型

| 用户的问题 | 图型 | `plot_chart` 参数 |
| --- | --- | --- |
| 几个构象/取代基的相对能量或 Δλ | 柱状 `bar`（类别少）或条形 `hbar`（标签长） | `categories` + `values` |
| 扫描曲线、IRC、光谱、随变量变化的量 | 折线 `line` | `series[{x, y, label}]` |
| 两个量的相关性（ΔHOMO vs ΔLUMO、计算 vs 实验） | 散点 `scatter` | `series[{x, y, label}]` |
| 多面板组合图（a/b/c/d） | 脚本 | `run_python` + `subplots` |

### 第 1 步：先把数据取准

- `parse_run` 拿结构化结果（能量、自由能、虚频、跃迁），需要原始行号时 `read_run_file`。
- 多个运行比较用 `compare_runs`，它会检查条件一致性和缺项。
- 能量换算固定：1 Hartree = 627.5095 kcal/mol = 2625.50 kJ/mol；相对值要说明参考点（例如 anti = 0）。

### 第 2 步：核对可比性

同一个图里的数据点必须满足：同一泛函/基组/色散校正、同一溶剂模型、同一温度与压强、同一电荷与多重度、同一收敛标准。任一不同就分图，或在图注里明确标出差异——**不要**把不同级别算出的数直接画进同一根柱子里。

### 第 3 步：画图

- `title` 写方法与条件：`丁烷构象相对自由能（B3LYP/6-31G(d)，298 K）`。
- `xlabel`/`ylabel` 必须有物理量和单位：`ΔG / kcal mol−1`、`wavelength / nm`、`ΔE / eV`。
- 类别标签用用户认识的短名（anti/gauche、F/NO2/oMe），不要用内部 id。
- 关键数值用 `annotations` 标在图上（峰位、能隙、差值）。
- 数据点很少时把 `show_values` 留在 true，让柱子顶上带数值。

### 第 4 步：脚本出图（`run_python`）

用于多面板、需要自己算派生量的情况：

```python
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), dpi=160)
axes[0].plot(wavelengths, intensities)
axes[0].set_xlabel("wavelength / nm")
axes[1].bar(["F", "H", "NO2"], [-14, 0, 41])
fig.tight_layout()
fig.savefig("plots/absorption.png", dpi=160)
```

- 工作目录是**项目根目录**，可以读 `runs/<run_id>/gaussian.log` 等已同步文件。
- 保存到 `plots/` 或项目根目录都会被收集并显示；只有 `.png/.jpg/.webp/.bmp/.svg/.pdf` 才算输出。
- 不能联网、不能调用系统命令、不能删除文件；单次最长 300 秒（默认 60 秒）。
- 缺少 matplotlib 时工具会明确报错，改用 `plot_chart` 或让用户安装。

### 第 5 步：图与文字对应

回答结构：

1. 一句话结论：`gauche 比 anti 高 0.62 kcal/mol（ΔG，298 K）`。
2. 图说明：这张图画了什么、横纵轴是什么、颜色/类别代表什么。
3. 依据：`run_xxx` 的 `Sum of electronic and thermal Free Energies=` 行号。
4. 限制：构象搜索是否完备、是否只比较了这两个、有没有未收敛项。

## 输入与关键词模板

绘图请求的整理格式（Agent 内部使用，不是 Gaussian 输入）：

```text
问题：gauche 比 anti 高多少？
数据：run_anti（anti opt+freq，G = -158.0xxx Eh）
      run_gauche（gauche opt+freq，G = -158.0yyy Eh）
换算：ΔG = (G_gauche - G_anti) × 627.5095 = 0.62 kcal/mol
图型：bar，categories=["anti","gauche"]，values=[0, 0.62]
标题：丁烷构象相对自由能（B3LYP/6-31G(d)，298 K）
轴：ΔG / kcal mol−1
依据：两次运行均正常终止、无虚频（日志行号 …）
```

## 验收清单

- [ ] 图里的每个数值都能指到 `run_id` + 日志行号或工具结构化结果。
- [ ] 坐标轴有物理量与单位，标题写明方法与条件。
- [ ] 同图数据条件一致；不一致已分图或标注。
- [ ] 图上没有缺字（中文/上标）或遮挡，正负号方向正确。
- [ ] 回答先用一句话说明图展示什么，再给关键数值与依据，图和正文不矛盾。
- [ ] 图片保存在项目内并已在对话中显示（工具结果里能看到图片卡片）。

## 常见失败与诊断

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 图里中文变成方框 | 系统缺少中文字体 | 换英文标签，或安装中文字体后重画 |
| `绘图失败：series[i] 的 x 与 y 长度不一致` | 数据点数不齐 | 重新取数，确保同一序列的 x/y 等长 |
| 图空白 / 没有数据 | 用了未同步或未解析的运行 | `sync_run` → `parse_run` 后重画 |
| `run_python` 报缺少 matplotlib | 环境未安装 | 让用户 `pip install matplotlib`，或改用 `plot_chart` |
| 脚本超时 | 计算量过大或死循环 | 先降采样/预计算，再绘图；单次上限 300 秒 |
| 图片不显示 | 文件被移到项目外或被删除 | 重新出图；图片必须在项目目录内 |

## 向用户报告的口径

1. **图**：直接给图 + 一句话它展示什么。
2. **数值**：图上关键点与差值，带单位。
3. **依据**：运行名称、作业号、日志行号。
4. **限制**：样本数、条件一致性、是否只比较了子集。

## 来源与延伸阅读

- 本技能为工作台自建流程，依据的是程序内的绘图工具与界面行为，不改编自 Sobereva 文章。
- 绘图实现：[src/pkuhpc_g16/agent/plotting.py](../../src/pkuhpc_g16/agent/plotting.py)
- 对话与绘图说明：[docs/使用说明.md](../../docs/使用说明.md)
- 取数与证据规范配合 `gaussian-output-evidence`；光谱类结论配合 `gaussian-tddft`。
