# 公开执行计划（R6 + R7 双平台闭环 & R8 派发就绪快照）

- [x] S1–S4 核心：可校验文件事务、外部验证与有限修复、SQLite 持久运行时/预算/恢复、有界读写与多语言符号子集。
- [x] R5：消除顶层图单实例硬编码并泛化封闭 profile 终态资源封口；补齐测试并入 CI 白名单；清理 4 项闲置依赖与死代码；R5 公开快照 `2c0d545` 通过双平台 CI `49314852481`。
- [x] R6 + R7 离线收口与双平台 CI：20/20 固定 SWE-bench 任务完成本地真 Linux Docker 生产图闭环；R7a–R7d 合入并绑定 `RunConfig` 语义摘要；脱敏公开快照 `3e6b457` 已通过 GitHub Actions Ubuntu + Windows 双平台托管 CI `51007684212`（Ubuntu pytest 1,165 通过/101 跳过，Windows pytest 1,185 通过/81 跳过，均收集 1,266 项、0 失败）。
- [x] R8 离线对照与受控真实派发接线：已合入 `scripts/r8_ablation.py` 与 `agent/evaluation/r8_*.py`（五档单变量对照 `C0`–`C4`、硬人民币预算守卫、CI/价目双回执门禁及离线集成测试）。
- [ ] R8 真实模型对照评测：待本快照（`e2871f3`）自身通过双平台托管 CI 后，在用户批准的独立预算内执行 R7 单变量真实对照实验；独立 Windows 实验室隔离安全恢复继续后置。

本文件是公开摘要；详见 [docs/STATUS.md](docs/STATUS.md)、[docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。确定性单测、Mock/金补丁控制、作者校准与真实模型结果严格分列，不互相替代。
