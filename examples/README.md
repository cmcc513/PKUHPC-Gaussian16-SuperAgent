# 示例结构

- `water.xyz`：水分子，单点能验证使用。
- `butane-anti.xyz`：正丁烷反式（C1–C2–C3–C4 二面角约 180°）。
- `butane-gauche.xyz`：正丁烷邻位（约 65°）。

三个文件都由 RDKit ETKDGv3 + MMFF94 生成，仅作为 Gaussian 初猜，不是 DFT 优化结构。运行 `python -m pkuhpc_g16.cli --demo butane` 可以在虚拟集群上完成 opt+freq 并比较 ΔG。
