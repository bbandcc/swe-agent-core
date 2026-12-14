# 公开执行计划（R5 快照）

- [x] S1–S4 核心：可校验文件事务、外部验证与有限修复、SQLite 持久运行时/预算/恢复、有界读写与多语言符号子集。
- [x] R5：消除顶层图对单实例硬编码并泛化封闭 profile 终态资源封口（Xarray4493 / Flask5063 / SymPy14308）；补齐 Flask5063、SymPy14308、Xarray archive 与 Windows 空 `GIT_CONFIG_VALUE_n` 测试并纳入 CI 白名单；清理 4 项闲置依赖（`gitingest`/`diff-match-patch`/`thefuzz`/`fuzzysearch`）与死代码 `helpers/tools.py`；同步文档并清理全部公开快照断链。
- [x] R5 代码快照 `2c0d545` 远端 Ubuntu / Windows 双平台托管 CI `49314852481` 通过（Ubuntu pytest 1,125 通过/101 跳过，Windows pytest 1,146 通过/80 跳过，均收集 1,226 项、0 失败）。
- [ ] R6：声明式 NoTLS 原生执行器收敛、两题受控 `ERROR` 基线准入及剩余任务原图闭环。
- [ ] R7：核心 Agent 解决率优化切片与同预算对照实验。
- [ ] R8：剩余真实模型槽评测与独立 Windows 实验室隔离安全恢复（后置）。

本文件是公开摘要；确定性单测、Mock 控制、作者校准与真实模型结果分列，不互相替代。
