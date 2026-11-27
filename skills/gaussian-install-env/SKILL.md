---
id: gaussian-install-env
name: 安装与运行环境
version: 1.0.0
category: 环境
difficulty: core
task_kind: ""
default_task: ""
description: 从探测、上传 g16.tbz、bsd/install 到环境文件和水分子单点验证，并给出装不上、跑不动的排查顺序。
triggers:
  - gaussian_status 显示未安装或不可用
  - Gaussian 装不上、找不到 g16
  - 作业一提交就失败或立刻结束
  - Unable to allocate memory 或磁盘满
  - 想确认超算环境能不能算 Gaussian
  - 安装后怎么验证
keywords:
  - g16root
  - GAUSS_SCRDIR
  - bsd/install
  - g16.profile
  - "%nprocshared"
  - "%mem"
  - gaussian_status
  - Slurm
requires_tools:
  - cluster_settings
  - list_partitions
  - project_state
  - gaussian_status
  - list_runs
  - sync_run
  - read_run_file
  - read_log_summary
  - parse_run
  - add_structure
  - create_plan
  - preview_plan
  - get_plan_input
  - set_plan_input
  - add_to_batch
  - submit_batch
  - request_submission
required_inputs:
  - 集群主机与账号
  - g16.tbz 安装包（版本、是否 AVX2）
  - 安装目录
  - scratch 目录
  - 物理核数与物理内存
  - 分区与 walltime
acceptance:
  - gaussian_status 显示 Gaussian 16 可用
  - 界面验证显示通过（版本、作业号、SCF 能量）
  - 正式水分子单点运行 Normal termination，且有 SCF Done 行号
  - "%nprocshared/%mem 未超调度申请，无许可、库、内存、磁盘报错"
steps:
  - 用 gaussian_status 探测环境，未找到时引导用户上传并一键安装
  - 确认解压目录、bsd/install 与环境文件（g16root、GAUSS_SCRDIR、profile）
  - 让用户在界面做水分子单点验证，记录界面显示的版本、作业号与 SCF 能量
  - 需要可复核证据时建正式水分子单点方案，提交后读日志核验
  - 失败时按 找不到 g16→许可→库/指令集→内存→磁盘→调度 排查
sources:
  - id: 439
    title: Gaussian的安装方法及运行时的相关问题
    url: http://sobereva.com/439
  - id: 258
    title: 使用Gaussian时的几个实用脚本和命令
    url: http://sobereva.com/258
updated: 2026-11-21
---

# 安装与运行环境

## 什么时候用

用户遇到下面任一情况时启用本技能：

- 首次连接集群，`gaussian_status` 提示未探测或未发现可用的 Gaussian 16；
- 用户问“Gaussian 装好了吗”“现在能不能提交计算”；
- 作业一提交就失败或立刻结束，日志出现 `command not found`、许可、库、内存、磁盘类报错；
- 要重装/升级、换机器、换安装目录或 scratch 目录；
- 作业被调度器杀掉，怀疑超时、超内存；
- 用户想批量提交、批量检查正常终止、批量提取能量，需要命令行等价物。

## 不适用与转交

| 现象/需求 | 转交 |
| --- | --- |
| 方法/基组/溶剂/色散怎么选 | 决策类技能 |
| SCF 不收敛、优化不收敛、虚频怎么修 | `gaussian-opt-convergence` 等诊断技能 |
| 输出解读、能量读取位置、引用规范 | `gaussian-output-evidence` |
| 超算账号申请、分区配额、计费、许可采购 | 找超算管理员，Agent 不代办 |
| Gaussian 许可文件/序列号的获取与转存 | 用户本人与 Gaussian 官方；不得索要或转存许可文件 |
| 本机 Windows 版 Gaussian/GaussView 的安装与界面操作 | 不在工作台范围，用户手动处理 |

## 前置信息

1. `project_state` 看环境摘要；`gaussian_status` 看探测结果（版本、来源、`g16root`、profile/module）。
2. 若未安装，收集：安装包路径与版本（如 16.C.01）、是否 AVX2 版本、安装目录（默认 `~/g16/16.C.01`）、scratch（默认 `~/pkuhpc/scratch`）、物理核数、物理内存、默认分区、walltime。
3. 按本集群策略，登录节点通常不能直接下载：安装包由用户本机下载后经界面 SFTP 上传，或使用集群上已有的包；不确定就先问管理员，不要把 `wget` 失败当成配置错误。
4. 认证（密码、手机令牌）只在桌面认证窗口输入，绝不要求用户写进聊天。
5. Agent 没有安装类工具：安装必须由用户在“连接与设置 → Gaussian 环境”点击完成；Agent 只解释步骤、读状态、做验收。

## 标准流程

### 第 1 步：探测现有环境

`gaussian_status` 返回 `Gaussian <版本>（<source>），$g16root = <根目录>，版本档案 <profile/module>`：

- 返回可用：跳到第 5 步做水分子验证；若用户刚在界面验证过，可引用界面结果继续。
- 返回“尚未探测”：`gaussian_status` 读的是缓存，让用户到“连接与设置 → Gaussian 环境”点“探测”；手工安装后也要重新探测。
- 返回未发现可用 Gaussian 16：进入第 2 步。

### 第 2 步：上传安装包

- 用户在本机取得 `g16.tbz`（Gaussian 16 的 tar.bz2 安装包）；按本集群策略登录节点通常不能在线下载，需本机下载后上传。
- 用户在界面“文件与终端”把包上传到集群（如 `~/uploads/g16.tbz`），或在界面直接选择本机包。
- 工作台会校验安装包：配置了期望 SHA256 时比对本机文件，上传后再比对远端文件；任何一次不一致都必须停止并重新取包。
- 不要在任何输入框、聊天或日志里出现许可文件内容、密码、序列号。

### 第 3 步：解压与 bsd/install

- 工作台一键安装的固定动作：校验 → `tar -xf` 解压到安装根目录 → 找到 `<root>/g16/bsd/g16.profile` → 若包内有 `bsd/install` 则把安装根目录经标准输入交给它执行 → 写环境文件。
- 解压后必须能找到 `g16/bsd/g16.profile`；找不到说明包不对（不是 Gaussian 16 安装包），直接报错停止，不要猜路径。
- 手工安装时按 439 的流程：解压到用户主目录、建 scratch 目录、写环境变量、`chmod 750 -R *`、`Default.Route` 设默认资源。
- 439 的口径：安装后必须 `chmod 750 -R *`，否则 Gaussian 会以 “files in the gaussian directory are world accessible. this must be fixed” 拒绝运行。

### 第 4 步：写环境文件（以 439 为准）

文章给出的最少配置是三行（写进 `~/.bashrc`）：`g16root`、`GAUSS_SCRDIR`、`source <安装目录>/g16/bsd/g16.profile`。工作台会生成等价的环境文件 `~/pkuhpc/g16-<版本>.env`，内容为：

```bash
export g16root=<安装根目录>
. "<安装根目录>/g16/bsd/g16.profile"
export GAUSS_SCRDIR="$HOME/pkuhpc/scratch"
mkdir -p "$GAUSS_SCRDIR"
```

要点：

- **不要手动设 `PATH`、`LD_LIBRARY_PATH`、`GAUSS_EXEDIR`**：439 明确说 `g16.profile` 会自动设好，手动再设属于多余步骤且容易与 profile 冲突（`formchk: command not found` 多因没按规范加载 profile）。
- `GAUSS_SCRDIR` 指向的目录必须存在且可读写，否则任务一开始就报 `PGFIO/stdio: No such file or directory`，日志里出现 `Gau-<pid>.inp` 找不到。
- `Default.Route` 可设默认资源（`-M-` 内存、`-P-` 核数），优先级低于输入文件里的 `%mem`/`%nprocshared`；G16 C.01 的 `-M-` 有 bug，必须在输入里写 `%mem`（439）。
- 工作台的每个 `run.sbatch` 会自动 `export GAUSS_SCRDIR=$PWD/scratch`、`mkdir -p`、运行前后清空 scratch，所以每次运行互不污染。

### 第 5 步：水分子单点验证

- 界面一键验证：用户在“连接与设置 → Gaussian 环境”点“验证 Gaussian（水分子单点）”，等价于内置技能 `water-sp-verify`：单点、`%nprocshared=2`、`%mem=2GB`、walltime 15 分钟，在 `~/pkuhpc/verify/<时间戳>` 独立目录提交；界面直接显示版本、作业号、SCF 能量。
- 该验证作业不进入运行记录，无法用 `list_runs`/`read_log_summary` 读取；Agent 只能引用用户界面显示的结果，并注明“来源：界面验证”。
- 需要 Agent 自己能复核的证据时：用 `add_structure` 加入水分子 XYZ（或复用已有水结构）→ `create_plan(task_kind=single_point)` → `preview_plan` → `request_submission` 由用户批准，提交后 `sync_run` → `read_log_summary` 核 `terminated`、`energy_hartree`、`energy_line`，必要时 `read_run_file` 读 `SCF Done` 原文行。
- 验收报告分开写：界面验证 = 界面显示通过（版本/作业号/SCF 能量）；正式运行 = `Normal termination` 行号 + `SCF Done` 能量行号。

### 第 6 步：资源与并行设置

- `%nprocshared` 按**物理核数**填，不按逻辑核数；开了超线程也不翻倍（439）。
- 只跑一个任务时通常用满物理核；G16 并行到 50 核左右接近收益上限，核数越多并行效率越低；核数很多的机器同时跑两个任务往往比跑一个超大并行任务更划算。
- 多个任务并行时：核数总和 ≤ 物理核数，内存分配总和 ≤ 空余物理内存；耗内存、读写量大的后 HF 任务不要同时挤在一起。
- `%mem`：单任务建议给空余物理内存的 90% 左右；核数为 N 时至少给 N GB；内存不足会导致 `galloc: could not allocate memory`。
- 并行超过 64 核：G16 B.01 及更早版本可能直接报错，按 439 在 `~/.bashrc` 加 `export OMP_THREAD_LIMIT=256`。
- `walltime` 留足余量；被调度器杀掉时先看 `read_run_file(role="stderr"/"stdout")` 里的状态、内存与时间信息。

### 第 7 步：失败时按固定顺序排查

找不到 g16 → 许可 → 库/指令集 → 内存 → 磁盘/scratch → 调度系统：

1. 找不到 g16：环境文件没加载、profile 路径错、`sbatch` 里没有激活命令；
2. 许可类报错：安装包/许可由管理员提供，不要自行替换或共享；找管理员；
3. 库/指令集：`illegal instruction`/`illegal opcode` 多为 CPU 太老不支持 AVX2 版，换非 AVX2 版或换机器；AMD ZEN2 可试 `export PGI_FASTMATH_CPU=sandybridge`（439）；
4. 内存：调小 `%mem` 或加内存；确认没有多个任务超分；
5. 磁盘/scratch：清空残留临时文件、清理旧运行目录；不要在任务运行时清当前任务的临时文件；
6. 调度：确认分区、核数、内存、walltime 申请合理。

## 输入与关键词模板

用户自己在终端操作时（agent 只解释，不代为执行）：

```bash
# 加载工作台生成的环境文件
source ~/pkuhpc/g16-16.C.01.env

# 前台运行；输出重定向到 .out
g16 < test.gjf > test.out
# 断线后仍继续
nohup g16 < test.gjf > test.out &
# 跟踪输出
tail -f test.out
```

258 里的实用脚本，以及本工作台的等价做法（标注“自拟”的不是 258 原文）：

| 258 的命令/脚本 | 作用 | 工作台等价物 |
| --- | --- | --- |
| `runall.sh` 遍历 `*.gjf` | 批量依次执行 | 批次：`create_plan` → `preview_plan` → `add_to_batch` → `submit_batch`（一次人工批准） |
| `grep Converged xx.out -A4` | 看优化收敛 | `parse_run` 的检查项 + `read_run_file` 读 `Converged` 附近原文 |
| （自拟）`grep -L "Normal termination" *.out` | 找异常终止文件 | `read_log_summary` 的 `terminated`，异常再 `read_run_file` |
| `tac $inf \| grep -m 1 "SCF Done"` | 取最后一次 SCF 能量 | `read_log_summary` 的 `energy_hartree` + `energy_line` |
| `chk2fch.sh` 批量 `formchk` | chk 转 fch | 工作台不下载二进制；用户在界面下载 chk 后到装有 Gaussian 的机器执行 `formchk`，或用 GaussView 打开 chk |
| `sed -i` 批量改方法/关键词 | 批量改输入 | 对每个方案 `get_plan_input` → `set_plan_input` 生成新修订（旧批准失效） |
| `find ... -name "*.out" \| xargs rm -f` | 批量删输出 | 不要删远端运行目录；需要时由用户手动清理 |

GJF 资源行（工作台自动生成，手工写时照此格式）：

```text
%nprocshared=16
%mem=60GB
%chk=job.chk
#p B3LYP/6-31G(d) opt freq int=ultrafine

Title

0 1
O  0.000000  0.000000  0.000000
...
```

注意：`%nprocshared` 不能超过调度申请的核数，`%mem` 不能超过申请内存（`preview_plan` 会阻断）；`%chk` 由工作台按运行命名，不能跨运行复用。

## 验收清单

- [ ] `gaussian_status` 返回可用，并记录版本、`g16root`、profile/module。
- [ ] 界面验证：界面显示通过，记录版本、作业号、SCF 能量（不要求日志行号）。
- [ ] 正式水分子单点运行：`Normal termination`，且 `read_log_summary` 读到 SCF 能量与行号。
- [ ] 验证过程的报错（stdout/stderr 或安装日志）已排除 command not found、许可、库、内存、磁盘问题。
- [ ] 方案里的 `%nprocshared`/`%mem` 未超调度申请，`walltime` 合理。
- [ ] 失败时有明确排查结论（卡在哪一层），没有把环境问题误报成计算方法问题。

## 常见失败与诊断

| 日志信号 | 可能原因 | 处理 |
| --- | --- | --- |
| `g16: command not found` | 环境文件没加载、profile 路径错、sbatch 缺激活命令 | source 环境文件；界面上重新探测；检查 `run.sbatch` 激活行 |
| `files in the gaussian directory are world accessible` | 没做 `chmod 750 -R *` | 按 439 修正安装目录权限 |
| `illegal instruction` / `illegal opcode` | CPU 太老不支持 AVX2 版 | 换非 AVX2 版或换机器；AMD ZEN2 试 `PGI_FASTMATH_CPU=sandybridge` |
| `PGFIO/stdio: No such file or directory`，指向 `Gau-*.inp` | `GAUSS_SCRDIR` 不存在或不可写 | 创建 scratch 并改权限；确认 sbatch 里已 export |
| `Unable to allocate memory` / `galloc: could not allocate memory` | `%mem` 超过实际可分配内存 | 调小 `%mem`，确认空余物理内存与其他任务占用 |
| `sbatch: error: --mem is disabled!` | 该集群不允许 `#SBATCH --mem`，内存随申请核心数分配（未名一号等） | 工作台会自动关掉该集群的 `--mem` 并重试一次；也可手动在“连接与设置 → 超算连接”取消“作业脚本写 --mem”，或用 `cluster_settings(supports_mem=false)`；之后靠核数决定内存（每核约 4G） |
| `sbatch: error: invalid partition` | 分区名与该集群不符（别处写 `cpu`，未名一号是 `C032M0128G` 这类名字） | 先 `list_partitions` 查真实分区名，再用 `update_plan(partition=...)` 改方案；不要靠猜 |
| 申请多节点/跨节点并行 | 工作台 `run.sbatch` 固定 `#SBATCH -N 1`，不配置跨节点并行 | 在单节点内按物理核数申请；确需跨节点先问管理员 |
| `formchk: command not found` | 未按规范加载 profile | 重新 source `g16.profile`，不要手动拼环境变量 |
| 许可/授权类报错 | 安装包或许可配置问题 | 停止，交管理员处理；不索要、不转存许可文件 |
| 磁盘满、scratch 残留巨大 | 中断任务残留临时文件 | 清理 `GAUSS_SCRDIR`；不要在任务运行时清当前任务文件 |
| 没报错却突然停了 | 被调度器杀（超时/超内存）、被他人杀、内存不足、版本 bug、硬件问题 | 先看 stdout/stderr；再核对内存与 walltime；重算一次排除巧合 |
| 作业一直排队 | 分区/资源/配额 | 查队列原因，与用户确认是否换分区或缩短 walltime |

## 向用户报告的口径

按“状态 → 证据 → 资源 → 下一步”回复：

> **状态**：Gaussian 16 环境可用，水分子单点验证正常终止。
> **证据**：界面验证显示 SCF 能量 -76.XXXXXXX Eh（来源：界面验证）；正式单点运行另有 `Normal termination` 第 87 行、`SCF Done` 第 63 行（gaussian.log）。
> **资源**：2 核、2GB 内存、15 分钟；实际用时 …
> **下一步**：可以提交正式方案；提交前我会 `preview_plan` 并等你批准。

未安装时，回复必须说清三件事：当前卡在哪一步（探测/上传/解压/bsd/install/环境文件/验证）、需要用户点哪个界面按钮、验证通过前不要提交正式计算。不要承诺“我帮你装”，Agent 没有安装工具且远端写操作需人工批准。

## 来源与延伸阅读

- [439 Gaussian的安装方法及运行时的相关问题](http://sobereva.com/439)（Sobereva，最后更新 2026-03）
- [258 使用Gaussian时的几个实用脚本和命令](http://sobereva.com/258)（Sobereva，最后更新 2022-06）

以上文章版权归 Sobereva 所有，本技能仅作摘要与链接引用，未转载原文。
