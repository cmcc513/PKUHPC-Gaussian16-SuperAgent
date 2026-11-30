# 技能目录

本表由 `tools/build_manifest.py` 从各 SKILL.md 的 frontmatter 生成，勿手改。

| 技能 | 分类 | 默认任务 | 触发场景 | 难度 |
| --- | --- | --- | --- | --- |
| [色散校正](gaussian-dispersion/SKILL.md) | 决策 | 咨询/决策 | 要不要加色散校正；DFT-D3 怎么设置；em=gd3bj 是什么意思 | core |
| [泛函与基组选择](gaussian-method-basis/SKILL.md) | 决策 | 咨询/决策 | 该用什么泛函；该用什么基组；B3LYP 能不能用 | core |
| [隐式溶剂与溶解自由能](gaussian-solvation/SKILL.md) | 决策 | 咨询/决策 | 要不要加溶剂模型；溶解自由能怎么算；SMD 和 IEFPCM 该用哪个 | core |
| [重元素与开壳层体系](gaussian-special-systems/SKILL.md) | 决策 | 咨询/决策 | 镧系/稀土/锕系配合物；过渡金属配合物；多重度/自旋态怎么选 | advanced |
| [用户附件阅读与引用](gaussian-attachments/SKILL.md) | 输入 | 咨询/决策 | 我上传了文件；看一下这个 PDF；附件里是实验数据 | core |
| [混合基组与赝势](gaussian-basis-ecp/SKILL.md) | 输入 | 咨询/决策 | 混合基组怎么写；赝势基组怎么选；genecp 输入 | advanced |
| [输入与关键词规范](gaussian-input-hygiene/SKILL.md) | 输入 | 咨询/决策 | 帮我检查输入文件；Gaussian 报错输入格式；关键词是不是写多了 | core |
| [多步任务与Link](gaussian-multistep-link/SKILL.md) | 输入 | 咨询/决策 | 一个输入里跑多步；--Link1-- 怎么写；geom=check/guess=read | advanced |
| [频率与热化学](gaussian-freq-thermo/SKILL.md) | 任务 | 频率 | 做频率分析确认是不是极小点；opt freq 跑完了该看什么；freq 出现虚频怎么办 | core |
| [IRC与反应路径验证](gaussian-irc/SKILL.md) | 任务 | IRC | 走 IRC；IRC 验证过渡态；反应路径 | advanced |
| [NMR化学位移](gaussian-nmr/SKILL.md) | 任务 | NMR | 算 NMR 化学位移；屏蔽张量 / Isotropic 输出；计算氢谱或碳谱 | core |
| [势能面扫描与限制性优化](gaussian-scan/SKILL.md) | 任务 | 扫描 | 扫描二面角或键长；做势能面扫描；scan 任务怎么写 | core |
| [TD-DFT激发态](gaussian-tddft/SKILL.md) | 任务 | TD-DFT | 算紫外可见吸收光谱 / UV-Vis；TDDFT 激发能；荧光或磷光发射能 | core |
| [过渡态搜索](gaussian-ts-search/SKILL.md) | 任务 | 过渡态 | 找过渡态；过渡态搜索；反应能垒/势垒是多少 | advanced |
| [几何优化不收敛的处理](gaussian-opt-convergence/SKILL.md) | 诊断 | 优化+频率 | 几何优化不收敛；Error termination request processed by link 9999；Optimization stopped. Number of steps exceeded | core |
| [SCF不收敛的诊断与处理](gaussian-scf-convergence/SKILL.md) | 诊断 | 咨询/决策 | SCF不收敛；Convergence failure -- run terminated；L502 报错 | core |
| [计算结果配图（plot_chart / run_python）](gaussian-figures/SKILL.md) | 输出 | 咨询/决策 | 画个图；画图给我看；做个对比图 | core |
| [输出证据与可信性](gaussian-output-evidence/SKILL.md) | 输出 | 咨询/决策 | 该从输出文件哪里读电子能量；这个能量或自由能可信吗；怎么引用方法、基组和程序 | core |
| [安装与运行环境](gaussian-install-env/SKILL.md) | 环境 | 咨询/决策 | gaussian_status 显示未安装或不可用；Gaussian 装不上、找不到 g16；作业一提交就失败或立刻结束 | core |
| [波函数分析（Multiwfn）](multiwfn-analysis/SKILL.md) | 输出 | 咨询/决策 | 做波函数分析；画个轨道图；看 HOMO 和 LUMO；做 QTAIM 或 AIM 分析；算原子电荷 | core |
| [fchk 提取与波函数文件管理](multiwfn-fchk-evidence/SKILL.md) | 流程 | 咨询/决策 | 下载 fchk；提取 chk；formchk；我有本地 fchk；波函数文件在哪 | core |

## 按分类

### 决策

- **色散校正**（`gaussian-dispersion`）：判断什么时候必须加 DFT-D3 色散校正、选零阻尼还是 BJ 阻尼，说明工作台 dispersion 字段的映射、全组一致性与不能叠加的情形。
- **泛函与基组选择**（`gaussian-method-basis`）：按体系类型与任务类型给出泛函、基组的默认选择，说明何时升级或降级、何时必须先问用户，并区分单点/优化/频率等任务。
- **隐式溶剂与溶解自由能**（`gaussian-solvation`）：选对隐式溶剂模型与溶剂名，配好 scrf 后正确计算溶解自由能与溶剂下自由能，避免模型、级别和标准态混用。
- **重元素与开壳层体系**（`gaussian-special-systems`）：镧系/过渡金属配合物、双自由基、多参考、旋轨耦合与势能面交叉等特殊体系，提交前确认自旋态、电荷、赝势与能力边界，并判断何时转交专家。

### 输入

- **用户附件阅读与引用**（`gaussian-attachments`）：处理用户上传的文本、日志、GJF、图片与 PDF：先列清单再分页读取，分清能看到与读不到的内容，并把关键数据转成可核对的计算参数。
- **混合基组与赝势**（`gaussian-basis-ecp`）：用 gen/genecp 写混合基组、自定义基组与赝势：给出 GJF 分段模板、元素与原子对应规则、ECP 段格式与错位排查，并说明必须走 set_plan_input。
- **输入与关键词规范**（`gaussian-input-hygiene`）：按 GJF 分段结构逐项核对输入，按 331 清单清除多余或有害关键词，并正确处理对称性、5d/6d 与积分格点。
- **多步任务与Link**（`gaussian-multistep-link`）：用 Link1 把多个 Gaussian 任务串成一个输入时，正确写每段 Link0/route/几何传递、安全使用 IOp，并逐段复核结果。

### 任务

- **频率与热化学**（`gaussian-freq-thermo`）：在已收敛结构上做频率计算，核对虚频与热化学四行输出，按文章口径选用频率校正因子并报告自由能与日志行号。
- **IRC与反应路径验证**（`gaussian-irc`）：过渡态找到后用 IRC 验证两侧是否连通预期的反应物与产物，并决定 maxpoints、stepsize、算法以及是否需要只跑单侧。
- **NMR化学位移**（`gaussian-nmr`）：算 1H/13C 等 NMR 化学位移：选泛函基组（revTPSS/pcSseg-1、B972）、同级别 TMS 参考或标度法、读屏蔽张量并给出可追溯的 ppm。
- **势能面扫描与限制性优化**（`gaussian-scan`）：用 opt=modredundant 做柔性扫描与限制性优化，写对 ModRedundant 行、选对扫描或冻结变量，并把能量曲线正确用于构象、过渡态初猜与反应路径。
- **TD-DFT激发态**（`gaussian-tddft`）：用 TD-DFT 算垂直激发、吸收/荧光/磷光与激发态优化：按激发类型选泛函基组、改 nstates/root、判读激发能与振子强度并诊断 CT 态和根追踪问题。
- **过渡态搜索**（`gaussian-ts-search`）：用户要找一个基元反应的过渡态时，先用限制性优化把反应坐标固定住得到局域最优结构，再以它为初猜提交 opt=(ts,calcfc,noeigentest) freq，并用虚频与 IRC 验证结果。

### 诊断

- **几何优化不收敛的处理**（`gaussian-opt-convergence`）：优化报错 9999、NStep 超限、长时间震荡或优化后频率出虚频时，先判明是否真不收敛，再按代价从低到高调整优化设置并复核。
- **SCF不收敛的诊断与处理**（`gaussian-scf-convergence`）：日志出现 Convergence failure、L502 或 SCF has not converged 时，先排除建模与输入错误，再按代价从低到高调整 SCF 设置，并判定能否放宽收敛限继续后续任务。

### 输出

- **计算结果配图（plot_chart / run_python）**（`gaussian-figures`）：把 Gaussian 结果画成用户能直接读懂的图：选对图型、标清单位与方法、只用有出处的数据，并在回答里把图和数值对应起来。
- **输出证据与可信性**（`gaussian-output-evidence`）：从 Gaussian 日志读出正确级别的电子能量与热化学量，核对波函数与可比性，让结论都配上行号、参数与引用。

### 环境

- **安装与运行环境**（`gaussian-install-env`）：从探测、上传 g16.tbz、bsd/install 到环境文件和水分子单点验证，并给出装不上、跑不动的排查顺序。

### 波函数分析（本机 Multiwfn）

- **波函数分析（Multiwfn：轨道 / QTAIM / 原子电荷）**（`multiwfn-analysis`）：先 prepare_fchk 拿到 fchk，再按需跑分子轨道 cube、QTAIM 拓扑或原子电荷，解释图与表，未启用时用统一话术。
- **fchk 提取与波函数文件管理**（`multiwfn-fchk`）：从已结束的运行取出 chk→fchk 并下载，或登记本地波函数文件；管好哈希、失败原因与大文件下载的信息告知。

### 波函数分析（本机 Multiwfn）

- **波函数分析（Multiwfn：轨道 / QTAIM / 原子电荷）**（`multiwfn-analysis`）：先 prepare_fchk 拿到 fchk，再按需跑分子轨道 cube、QTAIM 拓扑或原子电荷，解释图与表，未启用时用统一话术。
- **fchk 提取与波函数文件管理**（`multiwfn-fchk`）：从已结束的运行取出 chk→fchk 并下载，或登记本地波函数文件；管好哈希、失败原因与大文件下载的信息告知。
