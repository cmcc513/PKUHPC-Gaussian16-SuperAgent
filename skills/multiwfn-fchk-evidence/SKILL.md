---
id: multiwfn-fchk
name: fchk 提取与波函数文件管理（prepare_fchk / 本地 fchk）
version: 1.0.0
category: 流程
difficulty: core
task_kind: ""
default_task: ""
description: 从已结束的 Gaussian 运行里安全地取出 chk→fchk 并下载到本机，或登记一个本地波函数文件；管好目录、哈希、失败原因与大文件下载的信息告知。
triggers:
  - 下载 fchk
  - 提取 chk
  - formchk
  - 我有本地 fchk
  - 波函数文件在哪
keywords:
  - fchk
  - chk
  - formchk
  - 波函数
  - wfn
  - wfx
  - molden
  - 哈希
  - SHA256
requires_tools:
  - prepare_fchk
  - list_runs
  - multiwfn_status
required_inputs:
  - 运行 ID（必须已结束）或本地波函数文件路径
  - 用户是否希望强制重新生成
acceptance:
  - 下载前用一句话告知用户“将下载约 xx MB 的 fchk 到本地”，但不等确认、不设阈值
  - 返回 fchk 的绝对路径、字节数与 SHA256
  - 下载失败时给出可直接执行的下一步（重算保留 %chk / 检查 formchk / 检查磁盘）
  - 本地文件只登记路径与哈希、不复制进项目
steps:
  - list_runs 找到已结束且带 job_id 的运行
  - 检查该运行 input.gjf 是否写了 %chk；没有就说明要重算保留 chk
  - 调用 prepare_fchk(run_id)；本地已有且哈希一致时工具直接复用，force=true 才重下
  - 把 fchk 路径或 run_id 交给 multiwfn_orbitals / multiwfn_qtaim / multiwfn_charges
  - 用户已有本地文件时直接传绝对路径（.fchk/.fch/.molden/.wfn/.wfx），不要复制进项目
sources:
  - id: gaussian-formchk
    title: Gaussian formchk 工具说明
    url: https://gaussian.com/utilities/
  - id: workbench-guide
    title: PKUHPC-Gaussian16-SuperAgent 使用说明（fchk）
    url: internal:docs/使用说明.md
updated: 2026-11-30
---

# fchk 提取与波函数文件管理（prepare_fchk / 本地 fchk）

`chk` 是 Gaussian 计算中写的检查点文件，`fchk`（formatted checkpoint）是 Multiwfn 等程序读得懂的文本版本。本技能只管“安全地把 fchk 拿到本机”。

## 什么时候用

- 用户要做波函数分析，但本地还没有 fchk。
- 用户问“波函数文件在哪”“怎么把 chk 变成 fchk”。
- 用户手上有一个本地 fchk/wfn，想直接用它分析。

## 不适用与转交

- 作业还在排队/运行：没有完整 chk，等结束再说，不要提前 formchk。
- 输入里没有 `%chk=`：只能重算保留，不要试图从日志反推波函数。
- 需要分析本身（轨道/QTAIM/电荷）时转 `multiwfn-analysis` 技能。

## 前置信息

1. 运行的 job_id 与状态（必须终态）。
2. 该运行本地是否有 `input.gjf`（用来解析 `%chk=`）。
3. 集群环境是否已加载（formchk 随 Gaussian 安装）。
4. 本地是否已有 `runs/<run>/input.fchk` 及其 SHA256。

## 标准流程

1. `list_runs` 选运行；不是终态就先等。
2. `prepare_fchk(run_id)`；发起前用一句话告知“将下载约 xx MB 的 fchk 到本地”（信息告知，不请求批准）。
3. 读返回的 `fchk_path`、`size`、`sha256`，并把路径告诉用户。
4. 需要重新生成时传 `force=true`；否则哈希一致会直接复用。
5. 本地文件通道：直接把绝对路径传给分析工具，工具只登记路径与 SHA256。

## 输入与关键词模板

```text
下载：prepare_fchk(run_id="...")            # 已有则复用
强制：prepare_fchk(run_id="...", force=True)
本地：multiwfn_qtaim(fchk_path="D:/wf/benzene.fchk")
```

失败信息与对应的下一步：

```text
该作业没有写 chk 文件，需重算并保留 %chk   → 改输入重算（默认方案已带 %chk）
formchk 失败 + 远端 stderr                 → 检查 Gaussian 环境、chk 完整性、磁盘空间
该运行还没有本地 fchk                      → 先 prepare_fchk 或指定本地文件
文件不存在 / 是目录 / 扩展名不受支持        → 让用户重新指定
```

## 验收清单

- [ ] 只对终态运行调用；运行中的运行被明确拒绝。
- [ ] 下载前已告知预计大小；没有二次确认、没有阈值拦截。
- [ ] 返回并展示了绝对路径、字节数、SHA256。
- [ ] 本地文件没有被复制进项目（只引用）。
- [ ] 失败时给出了可直接执行的下一步，而不是只说“失败了”。

## 常见失败与诊断

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 作业还没有结束 | 仍在排队/运行 | 等结束，或用 `wait_for_runs` |
| 该运行没有作业号 | 提交未核实 | 先同步/核实作业号 |
| 该作业没有写 chk 文件 | 输入缺 `%chk=` | 重算时保留 `%chk` |
| formchk 失败 | 环境未加载 / chk 不完整 / 磁盘满 | 看远端 stderr，必要时重跑 |
| 没有生成 input.fchk | formchk 静默失败 | 检查 chk 是否被写全（作业是否正常终止） |
| SHA256 不一致（外部文件） | 文件被移动或修改 | 停下来让用户重新指定，不要静默换文件 |

## 向用户报告的口径

- “已把 `runs/xxxx_water/input.fchk`（1.2 MB，SHA256 8c93…）下载到本机，可以直接做轨道/QTAIM/电荷分析。”
- 失败时：“这个作业没有写 chk（输入里没有 `%chk=`），需要重算并保留 chk；默认方案已经带 `%chk`，改回默认输入再提交即可。”

## 来源与延伸阅读

- Gaussian 工具（formchk）说明：<https://gaussian.com/utilities/>
- 工作台使用说明「4.5 波函数分析」：`docs/使用说明.md`
- 相关技能：`multiwfn-analysis`（拿到 fchk 之后怎么分析）
