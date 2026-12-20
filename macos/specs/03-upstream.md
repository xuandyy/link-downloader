# Phase 3 上游评估

**规划期评估，已归档。** 后续在独立克隆完成演练并回退，详见[阶段记录](../README.md#phase-3-验收与集成)和 [P01](https://github.com/xuandyy/link-downloader/issues/49)。

2026-12-20 · 对照 Mac `e679a19`。本次只读核实，在决定是否吸收更新、如何复用恢复逻辑后停止。未取回 Git 引用、试合并或执行回归。后续见[技术方案](03-design.md)和[工单 P01](03-tickets.md#p01)。

## 版本结论

**保留 v2.9.2 开发，不重复合并。** 原作者[最新正式版](https://github.com/MoyerZhang-Claude/link-downloader/releases/tag/v2.9.2)发布于 2026-12-19，标签指向 [3347acc](https://github.com/MoyerZhang-Claude/link-downloader/commit/3347acc56c25b237f0263e81448e91c920afc4c8)。该提交是本地 `main`、`upstream/main`、`v2.9.2` 与 Mac 分支的共同基线，已通过 [69d076c](https://github.com/xuandyy/link-downloader/commit/69d076cf8dc87ec615603b4831bf1a3ef5f2e96d) 合入。个人远程 `codex/macos` 为 [e679a19](https://github.com/xuandyy/link-downloader/commit/e679a19473d80720c00e4115e8628aef2711ecf9)。个人远程 `main` 仍在 `fa17df1`（v2.9.0），落后本地 main 44 个提交。本次不动它，不影响 Mac 开工。

本地 `git diff --name-status v2.9.2..e679a19 -- . ':(exclude)macos/**'` 仅见忽略清单、协作规则和三处 [Darwin 排他改名相关文件](../UPSTREAM.md#darwin-文件交付)。共享媒体、Android、依赖、构建、工作流及上游测试相对稳定版均无其他差异。发布版已带有合并进度和 Android 长片修复，但 Mac 自己管理合并与核验，需要单独接入。

### 远端开发线

本地跟踪引用未更新。只读核对原作者 [v2.9.2 到 7d517bf 的比较](https://github.com/MoyerZhang-Claude/link-downloader/compare/v2.9.2...7d517bfe8cdf2f321fc946cbd7d3fec5ff2fb0fe)，远端 main 领先 8 个提交（含 4 个合并），涉及 19 个文件。检查了提交清单和关键差异。没有发现必须抢先纳入的媒体恢复、凭据或成品损坏修复。此判断只覆盖该区间。

| 变化 | 对 Mac 的取舍与复验点 |
|---|---|
| [#62 工具后缀](https://github.com/MoyerZhang-Claude/link-downloader/pull/62) | 影响配置、媒体选项、管理器、运行时工具和离线测试。Mac 预检与打包仍要求真实工具和 `.exe` 链接。演练核对工具发现、丢件拒绝、限制 PATH 的独立包、合并解码与测试发现。保留现有链接，等正式同步后再按[适配清单](../UPSTREAM.md#媒体引擎适配复核)决定撤除。 |
| [#63 iOS 的 Go 行为](https://github.com/MoyerZhang-Claude/link-downloader/pull/63) | 涉及 Telegram、种子。未触及 Darwin 改名补丁。保留 Go 回归，若限速测试再现，记录末次读量与耗时，不放宽断言。 |
| [#64 镜像工作流](https://github.com/MoyerZhang-Claude/link-downloader/pull/64) | 将镜像操作限于原仓库。此次不发布、不触发工作流、不配置分发凭据。 |
| [#65 字体、浏览器与网盘启动钩子](https://github.com/MoyerZhang-Claude/link-downloader/pull/65) | 现有 Swift 窗口和匿名引擎不接入 Qt 与浏览器。Phase 5 再比较网盘启动需求，当前保留 Swift 直连 Go 方向。 |

开发线未改依赖清单或 Mac 组包脚本，但共享导入和测试变动可影响离线回归。Git 路径无直接重叠也不能证明运行兼容。依据为发布页、GitHub 版本与比较记录、本地标签和源码，不含 Windows、Android 或 macOS 新候选实跑。

## 恢复行为对照

按[上游使用说明](../../使用文档/功能说明.md)的下载、退出、文件名和历史行为，配合下列实现与断言取舍。下表中的 Mac 行为均为提案。

| 场景 | 原作者依据 | Mac 采用与差异 |
|---|---|---|
| 手动继续 | Windows [暂停和让位](../../app/core/manager.py)与[未完成队列](../../app/task_store.py)，Android [恢复入口](../../android/app/src/main/java/com/videodl/app/DownloadRepo.kt)与[队列用例](../../android/app/src/test/java/com/videodl/app/VideoJobsTest.kt) | 两端重开视频任务都等手动继续。沿用调度与停稳信号，借鉴 Android 原档重选、缓存失效先告知。Mac 不用当前窗口列表覆盖全队列。 |
| 选轨与来源 | Windows 精简快照过滤部分请求头，仍可留含查询的地址。Android [重解析与文件核对](../../android/app/src/main/python/bridge_resume.py)、[选择用例](../../android/app/src/test/java/com/videodl/app/TaskSelectionTest.kt) | 不导入两端原始快照。持久任务与尝试分开，安全来源独立于可清空的历史。证据不足要求补链、重新确认或新建。 |
| 字节续传 | Windows [并行重试和暂停](../../tools/offline/fast.py)，Android [停稳清单](../../android/app/src/main/java/com/videodl/app/VideoJobs.kt) | 优先做好强实体验证的直链。拒绝只凭稀疏文件长度、旧片号或相同画质续写。普通桌面不能照搬整目录回收。 |
| 发布与历史 | Windows [交付检查点](../../app/core/manager.py)、[同档记录](../../app/history.py)、[重启与换入断言](../../tools/offline/media.py)，Android [保存](../../android/app/src/main/java/com/videodl/app/Storage.kt)及[故障断言](../../android/app/src/test/java/com/videodl/app/StorageSafetyTest.kt) | 借鉴前置记录与保存后核实。Mac 同档另下一份保留各自路径，仅对已确认交付记历史，不默认保存浏览或解析历史。 |
| 等待和缺片 | Windows [后处理进度断言](../../tools/offline/ffmpeg.py)、[缺片断言](../../tools/offline/fragments.py)，Android [网络与本地处理名额](../../android/app/src/main/java/com/videodl/app/VideoSlots.kt)、[长片修复](../../发布说明/2.9.2.md) | 复用进度字段，单独量核验负载。沿用 D2、D6，避免把下载完成或工具返回零当成交付。 |

另参考 KlaraGraff [#60 启动和通知失败](https://github.com/KlaraGraff/link-downloader/pull/60)、[#58 移动卷](https://github.com/KlaraGraff/link-downloader/pull/58)。转化为半加载退出、同名冲突与中断实验。对方 PR 和磁盘映像均不代表本项目实盘验收。唯一同步来源仍是原作者。

## 演练与重评

1. 获准后先复查正式版、标签、工作树和空间。稳定版已是祖先，空合并无法检验适配。建议仅在可丢弃的独立克隆内，以固定 Mac 提交为基线（可用 `e679a19`，优先选首个已验证的 Phase 3 切片），取原作者固定 `7d517bfe8cdf2f321fc946cbd7d3fec5ff2fb0fe` 作演练。该提交只用于试验，不作为发版基线。
2. 按[同步手册](../UPSTREAM.md#先在临时分支验证)串行跑试前、试后完整回归，核查运行时钩子、真实客户端与独立包。记录两端提交、冲突、首败、补丁、复测、维护成本。中止试合并或回到隔离副本原提交，核对长期分支和用户资料未变。冲突无法安全消解时明确报告，禁止带回未验变更。
3. 新正式版发布时重新比较。涉及严重问题立即报告和评估，常规差异留到稳定节点。取回其他版本、正式同步和推送 main 另需授权。若演练只验证了冲突或失败，保留未通过项，不能声称同步通过。
