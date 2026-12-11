# Xarray4493 C1：固定候选数据

本包只提供数据准入，不产生执行权限、owner、任务槽或模型调用。公开接口为
`materialize_export`、`publish_view`、`fixed_policy`、`prepare_candidate`、
`validate_candidate_inputs`、`PreparedXarray4493Candidate`。

## 固定来源及复用

- [准确BASE](https://github.com/pydata/xarray/tree/a5f53e203c52a7605d5db799864046471115d04f)：266文件、5,383,661字节。
  `research/xarray4493_profile/BASE_EXPORT.json` 与 `SOURCE_AND_FREEZE.json` 是审查来源；
  不在运行时依赖研究目录。完整源码含目录的指纹另绑定于 `profile.FULL_TREE`。
- 固定 row SHA `955abd4a030be374c2d7232b96889a53aa5d06e6239d852fd3f7c123ec252fa1`。
  task、test patch、镜像与完整BASE分别固定；test patch仅出现在可信inputs，不进入模型视图。
- 最终作者材料清单原字节SHA `f6dc09cd0a583a0c4f700a0e2cb6d2f95f09222a34ae918b45da15610780cfda`，
  来源 `research/xarray4493_profile/NATIVE_CALIBRATION_20261201.md` 及原cache的manifest。
  该清单包含Dask/distributed2021.1.1、Bokeh2.4.3、Tornado6.1本地pure、Pandas1.4.4 binary的DATA身份。
  本片不验证/复制投影payload、不执行entry_points、不安装依赖，不放宽生产pure-wheel规则。
- 复用 `repository_candidate.freeze_candidate` 作独立公开复封，复用 `repository_observer.capture_tree`
  作有界文件及路径校验，复用 `native_source_view.protected_component` 与默认访问策略作结构过滤。
  全量BASE先验真，额外隐藏根conftest与properties测试，再发布208文件模型视图；不按gold答案选择文件。

## 合同与限制

调用者从工作开始传入同一个有限绝对 `execution_deadline`；所有阶段前后检查，不创建新预算。
共享有界capture和freeze不是可抢占syscall，不声称严格的操作系统硬超时。
拒绝既存/重叠目的地、链接/junction/hardlink、缺失/额外BASE、非固定任务/补丁/材料清单、
候选漂移与实现漂移。失败暂存保留用于诊断，不返回成功对象。

C1候选只允许修改现有Xarray Python实现；测试、配置、依赖声明、包入口与版本均不可编辑。
完整文件库存和全量模型baseline必须一致。`max_changed_bytes=2MiB` 计入旧文件+新文件，
因为真实dataset.py的双份大小超出通用256KiB限制；不是模型token预算。

实现文件实际字节被环境身份绑定；prepared inputs哈希之外还重新验固定patch、manifest、task、policy、
config和模型baseline。没有候选执行、生产parser改变或真实模型成绩；作者1853项三控制不作为本片结果。
并发恶意宿主namespace写入需要外层隔离，本片是协作式字节边界而非对抗安全证明。

## 验证

`python -m pytest tests/evaluation/test_native_xarray4493_candidate.py -q`。
固定cache缺失时成功准入测试显式skip；不以合成素材替代真实准入。

## C2 固定执行接口（独立于图和模型）

`execution.prepare_execution(...)` 用同一原始 `execution_deadline` 先调用C1，再封存真实材料和可信执行inputs，
返回组合类型 `PreparedXarrayExecution`。C1原inputs不变；包顶层仍不导出runner/observe或允许进入原图的新类型。
容器公开入口位于 `container.lease_owner(directory, execution_deadline=...)`、
`container.observe(prepared, lease, execution_deadline=...)` 与 `container.recover_xarray4493(directory)`。

真实固定材料共4270文件：source266/5,383,661B、deps2494/88,087,862B、binary1510/38,787,550B。
C1的64MiB/4096限制不变；C2采用独立160MiB/8192项上限、24MiB单文件上限，逐项核对完整manifest路径、
普通单link文件、字节SHA与目录集合，并在复制后重新核对来源和目标。最初16MiB单文件上限确实拒绝
Bokeh的20,785,233B `bokeh.json` 和19,812,433B `compiler.js`；拒绝记录保留，未跳过这些文件。
原作者入口build.py不会复制入可信执行挂载，entry_points仍只是固定投影数据，不安装console scripts或执行.pth。

Xarray唯一资源配方为1CPU/1GiB/64PID、nonroot65534:65534、只读root、无网、cap-drop ALL、
no-new-privileges；只读/trusted和/materials两挂载；/work为256MiB私有noexec/nosuid/nodev tmpfs。
原三种NoTLS profile保持512MiB、原tmpfs及30秒GO默认值。
Xarray仅将READY后GO等待固定为120秒，因为真实132MB材料单次宿主校验约19.55秒，父门需复验来源与挂载副本；
仍以原owner/case绝对截止为上限，过期不发GO，不续期或重建。
360秒是新的固定case上限，覆盖观察入口后的复制、父门复验与独立240秒原四文件测试上限；
它是有限工程预算，不是完成时间保证或性能提升结论。慢机器发生timeout仍是失败。

原执行deadline直接原值保存，cleanup使用独立end+15；不经加15再减15的浮点往返。
只有已确认CID/Created/imageID/name/精确label身份可清理，独立recover仅清理、永不恢复执行。
STARTED标记永不删除，UNKNOWN/已清理状态均不得重放。

候选SHA与原deadline属于run identity，静态environment SHA绑定C1固定环境、材料manifest、支持源码及实际host源码；
其中closed profile和容器/观察器源码绑定固定资源与四文件argv。三作者控制可比较同环境，不能当作模型成功率。
新guest先验证完整266文件BASE及候选叠加，再应用固定test patch，在-I/-S启动下校验实际ABI、版本和导入来源，
记录1853病例完整phase及SKIP/XFAIL/XPASS，要求无额外FAIL/ERROR。same-namespace输出仍是协作式证据，不是防伪证明。

### C2 已验边界（2026-12-03）

冻结执行摘要d1cf939的 original/gold/wrong 全新三控制均完成1853项：F2P失败/通过/失败，
P2P1689/1689、同环境与marker合同、三个精确CID清理通过；零模型，不计解题成绩。
同源码另验真实GO前host自退出97：持锁时拒绝恢复，锁释放后两次独立清理、精确NotFound、
原deadline/账本不变，不产生guest结果或完成回执，业务UNKNOWN且不重放。
证据在research/xarray4493_profile/c2_validation_20261203，所有旧失败单独封存。

Windows venv redirector 的启动PID与解释器PID不同，研究控制器单独用OS父子关系和存活/创建时间核对，
保留Popen句柄并在信号前再次poll；这不是Windows隔离安全恢复。runner、原图/SQLite、当前源码自身CI
及真实模型准入仍未开放。完整材料遍历要求私有namespace排除并发宿主writer，不能当文件事务。
