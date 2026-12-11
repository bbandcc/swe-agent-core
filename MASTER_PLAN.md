# 当前源码快照

来源私有源码提交 `e67a2cbf91b8c814d64aa272d59dfe82ba3ae0fb`。本快照提供可校验编辑、有限验证修复、预算/轨迹/SQLite记录及固定原生执行接口。

新增Xarray只读材料校验/归档、原生runner接线和guest可写工作树。只读卷和266源码物化已做Linux非root实际探针；当前Xarray完整原图/SQLite与硬退出恢复仍未通过资格验收，不能当成新增核心闭环或真实解题成绩。独立研究材料、原题/参考补丁、原始运行记录和凭据不公开。

原固定20题账本仍为4已用/16未用，仅3题真实模型调用、19请求、0解决；既有记录12作者环境/4核心图，没有用组件测试增加分子。Windows guest隔离恢复仍需独立实验环境，普通CI不替代。

当前源码的远端CI与发行须以本快照提交的真实结果为准，不沿用旧提交成绩。本地支持门：`uv sync --locked`、`uv run --locked python -m tests.test_s5d2_ci_contract --suite unittest`、同命令`--suite pytest`、`uv run --locked python -m compileall -q agent tests`。
