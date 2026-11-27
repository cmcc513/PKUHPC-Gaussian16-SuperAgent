# Sobereva Gaussian 16 技能库

给 **PKUHPC-Gaussian16-SuperAgent** 的 Agent 使用的中文技能库。内容来自
[sobereva.com（思想家公社的门口）](http://sobereva.com/list.html) 中与 Gaussian 相关的教程，
经阅读、提炼、改写为“触发条件 → 前置信息 → 工具步骤 → 输入模板 → 验收判据 → 故障诊断 → 报告口径”
的可执行流程，而不是文章摘要。

> 本目录是**技能库**，现已集成到工作台：`src/pkuhpc_g16/agent/skills.py` 读取
> `manifest.json`，系统提示词只注入一行式目录，模型用 `list_skills`/`read_skill` 按需加载正文。
> 目录内的 `tools/*.py` 是技能库自己的维护脚本（生成清单、校验格式），与工作台主程序无关。

## 1. 为什么是“技能”而不是“知识库”

工作台的 Agent 已经有工具（`create_plan`、`set_plan_input`、`preview_plan`、`request_submission`、
`sync_run`、`parse_run`、`compare_runs`、`read_run_file` 等），缺的是**“什么情况该怎么做、做到什么程度算对”**。
因此每个技能都要求：

- 能在没有人类专家的情况下按步骤执行，并明确何时必须停下来问用户；
- 科学判据可核查（日志事实 + 行号），不靠模型“感觉对”；
- 与工作台真实能力一致（程序生成的 route、预检、日志解析、人工批准、远端目录限制）；
- 不复制原文，只做转述、结构化与链接引用（站点声明禁止转载）。

> **两条硬规则（已写入技能与系统提示词）**
> 1. 每个 `input.gjf` 都必须显式写 `%nprocshared=<核数>` 与 `%mem=<内存>`，并与 Slurm 申请一致；
>    缺失时工作台预检直接阻断（Gaussian 会退回环境默认线程数，严重超订）。
> 2. 过渡态任务原则上先用 `opt=modredundant` 固定反应坐标做**限制性优化**，得到局域最优结构，
>    再以它为初猜跑 `opt=(ts,calcfc,noeigentest) freq`；跳过时必须有用户同意的理由。

## 2. 目录结构

```text
skills/
├─ README.md              本文件：设计、格式、接入方式
├─ manifest.json          机器可读清单（含工作台 Skill dataclass 兼容字段）
├─ catalog.md             人读技能目录（按分类）
├─ prompt-summary.md      可直接注入 system prompt 的“可用技能”清单
├─ SOURCES.md             引用的 sobereva 文章索引与技能映射
├─ gaussian-*/SKILL.md    每个技能一个目录（共 18 个）
└─ tools/
   ├─ build_manifest.py   从 SKILL.md frontmatter 生成 manifest/catalog/prompt/SOURCES
   └─ validate_skills.py  校验 frontmatter、工具名、来源链接、正文结构
```

## 3. 技能清单

完整目录见 [catalog.md](catalog.md)。按用途分五类：

| 分类 | 技能 | 解决的问题 |
| --- | --- | --- |
| 决策 | 泛函与基组选择、色散校正、隐式溶剂与溶解自由能、重元素与开壳层体系 | 让 Agent 在“傻瓜式”界面背后替用户做合理的默认选择，并知道何时必须问 |
| 输入 | 混合基组与赝势、输入与关键词规范、多步任务与 Link | 表单覆盖不了的高级输入怎么写、怎么核对 |
| 任务 | 频率与热化学、势能面扫描与限制性优化、过渡态搜索、IRC 与反应路径验证、TD-DFT 激发态、NMR 化学位移 | 每类计算的完整流程、关键词、验收 |
| 诊断 | 几何优化不收敛的处理、SCF 不收敛 | 失败日志怎么读、按代价从低到高怎么救 |
| 输出/环境 | 输出证据与可信性、安装与运行环境 | 能量从哪读、结果可不可信、环境怎么装怎么验 |
| 工作台 | 用户附件阅读与引用 | 用户上传的文本/图片/PDF 怎么读、怎么引用、读不到时怎么说 |

## 4. SKILL.md 格式

每个技能一个目录，目录名 = `id`，内含唯一文件 `SKILL.md`。开头是 YAML frontmatter，正文是固定九节。

```yaml
---
id: gaussian-opt-convergence
name: 几何优化不收敛的处理
version: 1.0.0
category: 诊断                      # 决策|输入|任务|诊断|输出|环境
difficulty: core                    # core|advanced
task_kind: opt_freq                 # 工作台 TaskKind；咨询类为空字符串
default_task: opt_freq              # 与 task_kind 一致
description: 一句话（20–120 字），进技能目录和提示词
triggers: [优化不收敛, Error termination request processed by link 9999]
keywords: [opt, calcfc, gdiis, maxstep]
requires_tools: [project_state, set_plan_input, preview_plan, request_submission]
required_inputs: [structure_id, method, basis, charge, multiplicity]
acceptance: [日志出现 Optimization completed, 频率任务无虚频]
steps: [读日志确认失败原因, 逐级调整设置, 重新预检提交, 复核收敛判据]
sources:
  - id: 164
    title: 量子化学计算中帮助几何优化收敛的常用方法
    url: http://sobereva.com/164
updated: 2026-11-21
---
```

正文固定二级标题（缺一不可）：

```text
# <name>
## 什么时候用
## 不适用与转交
## 前置信息
## 标准流程
## 输入与关键词模板
## 验收清单
## 常见失败与诊断
## 向用户报告的口径
## 来源与延伸阅读
```

约定：

- `requires_tools` 只能写工作台真实注册的工具名（见 `prompt-summary.md` 与 `src/pkuhpc_g16/agent/tools.py`）；
- `required_inputs`、`acceptance`、`steps`、`default_task`、`description` 与 `Skill` 数据类字段直接对应；
- `sources` 只列真实存在、且正文确实引用过的 sobereva 文章；
- 正文末尾统一声明：文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。

## 5. 接入方式（已集成到工作台）

本技能库现已作为工作台**系统内置技能**运行，代码接入点是：

- `src/pkuhpc_g16/agent/skills.py`：读取 `manifest.json`，把每个技能转成
  `pkuhpc_g16.agent.skills.Skill`（保留原有三个内置技能作为兜底），并提供
  `skills_prompt()`（技能目录）、`read_skill_text()`（按需加载正文/单节）、`match_skills()`（触发词预筛）；
- `src/pkuhpc_g16/agent/prompts.py`：把技能目录与使用约定注入 system prompt，并附带本轮输入命中的技能提示；
- `src/pkuhpc_g16/agent/tools.py`：新增 Agent 工具 `list_skills`、`read_skill`；
- `src/pkuhpc_g16/paths.py`：`skill_library_dir()` 在源码运行时指向仓库 `skills/`，
  PyInstaller 打包后指向 `resources/skills`（`scripts/pkuhpc_g16.spec` 已把本目录打进数据文件）。

渐进披露设计不变：system prompt 只放一行式目录（约 3k 字符），模型命中后用 `read_skill`
读取正文；正文超过 18000 字符时可再用 `section` 参数按二级标题分节读取。

### 5.1 目录字段映射

`manifest.json` 的 `skills[].required / acceptance / steps / description / default_task`
直接对应 `Skill` 字段；`tools` 字段用于校验（`tests/test_skills.py` 会确认技能引用的工具都已注册）。

### 5.2 打包分发

`scripts/pkuhpc_g16.spec` 已加入：

```python
(str(project_root / "skills"), "pkuhpc_g16/resources/skills")
```

源码运行时用仓库根目录的 `skills/`；冻结后用 `paths.resource_root() / "skills"`。

### 5.3 Agent 执行约定（已写入系统提示词）

1. 先按触发条件选技能；一次最多加载 2 个，避免上下文膨胀。
2. 技能只是“怎么做”的建议，**不覆盖**工作台硬规则：方法/基组/溶剂/电荷/多重度要用户确认，
   提交必须人工批准，结果必须带日志证据。
3. 技能里的验收清单是报告前的门禁；未满足时明确告诉用户卡在哪，不能“先给结论再说”。
4. 技能与日志事实冲突时，以日志为准，并在回答中说明。
5. 技能正文里的“转交”指向其他技能时，按指向加载，不重复造流程。

## 6. 新增/修改技能

1. 复制任一现有技能目录，改名成新的 `id`；
2. 修改 frontmatter 与正文（保持九节结构）；
3. 运行：

```powershell
$env:PYTHONUTF8='1'
python skills\tools\validate_skills.py
python skills\tools\build_manifest.py      # 重新生成 manifest/catalog/prompt/SOURCES
python skills\tools\validate_skills.py --strict
```

校验器会检查：id/目录一致、字段齐全、`task_kind` 合法、工具名存在、来源链接与 id 匹配、
九节齐全、版权声明存在、正文长度合理。（两个脚本需要 PyYAML；若环境没有，先 `python -m pip install pyyaml`。）

## 7. 科学边界与责任

- 技能是**流程与判据**，不是计算结果；所有结论仍以 Gaussian 日志为准。
- 技能默认“工作台能做的事”：设计输入、预检、提交、同步、解析、比较、读原始日志。
  **不能**运行 Multiwfn、PySOC、xTB、ORCA 等外部程序，不能把远端二进制 `fch/chk` 带回本地；
  需要这些步骤时技能会明确写“用户在本机完成”，Agent 不得假装执行。
- 技能不包含 Gaussian 程序本体、安装包或许可文件；商业软件许可由用户所在课题组/学校提供。
- 引用的文章版权归 Sobereva 所有，仅作链接引用与结构化转述；需要公式、推导、完整示例时请读原文。
