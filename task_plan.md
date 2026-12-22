# 公开执行计划（R6 + R7 离线收口快照）

- [x] S1–S4 核心：可校验文件事务、外部验证与有限修复、SQLite 持久运行时/预算/恢复、有界读写与多语言符号子集。
- [x] R5：消除顶层图单实例硬编码并泛化封闭 profile 终态资源封口；补齐测试并入 CI 白名单；清理 4 项闲置依赖与死代码；R5 公开快照 `2c0d545` 已通过远端 Ubuntu / Windows 双平台托管 CI `49314852481`（历史基线，不借用给 R6/R7 新源码）。
- [x] R6：声明式 NoTLS 原生执行器收敛（`NoTlsRunnerProfile` + `GenericNoTlsNativeRunner`）、`django-15252`/`sympy-18835` 封闭 `ERROR`-baseline 准入、`xarray-4094` 白名单只读 `/trusted-pandas` 挂载、目录枚举优化与祖先重解析点拒绝；20/20 固定 SWE-bench 任务均已完成本地 Linux Docker 生产原图/SQLite/终态封口闭环（零付费模型请求）。
- [x] R7（离线实现与门禁）：已合入历史观测折叠（`last_n_observations`）、可配置研究轮次（`research_round_limit`）、单文件事务内局部编辑自纠（`local_retry_limit`）、可选有界 F2P 反馈修复（`RepairPolicy.BOUNDED_F2P_FEEDBACK`，默认保留 `REGRESSION_ONLY`）及 `RunConfig` 语义摘要绑定；本地全量支持套件 `unittest` / `pytest` 各 1,266 项（1,244 通过 / 22 跳过 / 0 失败）与离线 wheel 冒烟通过。
- [ ] R6 + R7 新公开快照双平台托管 CI：待本快照推送后在 GitHub Actions `ubuntu-latest` 与 `windows-latest` 独立验证通过。
- [ ] R8：R7 单变量真实模型对照实验、原 4 元账本剩余 16 个未用槽评测（待新双平台 CI 通过、刷新价格与预算授权后启动）与独立 Windows 实验室隔离安全恢复（继续后置）。

本文件是公开摘要；详见 [docs/STATUS.md](docs/STATUS.md)、[docs/NATIVE_RESEARCH.md](docs/NATIVE_RESEARCH.md) 与 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。确定性单测、Mock/金补丁控制、作者校准与真实模型结果严格分列，不互相替代。
