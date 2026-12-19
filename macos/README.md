# 个人 Mac 版开发手册

## 当前交接

**Phase 2A 已验收，停止扩展模拟窗口。Phase 1 复验未通过，尚未获准接入真实下载。**

**维护者现在只需决定何时启动下一批。** 无需重验窗口或自行运行测试。准备继续时，可直接使用[下一批的授权示例和验收方法](#维护者下一步)。想看这次验收了什么，见[窗口验收记录](specs/02a-window.md#验收记录)。

| 关心的问题 | 当前结论 |
|---|---|
| 已完成什么 | Phase 0 和 0.5 开发基础、[Phase 2A 模拟窗口](https://github.com/xuandyy/link-downloader/milestone/3)已验收。窗口可演示单项、双项取消和不同结局，不生成文件。|
| 引擎现状 | Swift CLI 曾驱动 Python 生成本地样本，后续独审发现误删、错发等问题。模拟窗口独立于媒体引擎。|
| 下一步做什么 | 等维护者授权返回 Phase 1，先修 Swift 常驻内存 R11，补对应的 R13 关键回归，再做简短集成评估。R11 不依赖文件方案。|
| 什么挡住真实下载 | R03 缺安全回收和稳定交付两项证据。2B 接入前须解决 F01–F10 和 F13（P0）共 11 项阻塞，按原 95 条要求完成候选集成与独立重验，再由维护者许可。|
| 离个人日用还差什么 | 先接通真实引擎并从 Finder 独立启动（M1），再补任务恢复、历史、设置、登录、字幕和百度、夸克网盘（M2）。|

[产品路线图](ROADMAP.md) · [治理规格 #20](https://github.com/xuandyy/link-downloader/issues/20) · [引擎现行决定](specs/01-file-safety-draft.md) · [Phase 1 任务](https://github.com/xuandyy/link-downloader/milestone/2) · [协作规则](../AGENTS.md) · [测试](TESTING.md) · [上游](UPSTREAM.md)

从 `codex/macos` 接手，先核对本次授权和目标 Issue。以上是推荐顺序，真实依赖看 GitHub。旧[冻结规格](specs/01-media-engine-integration.md)与[父任务 #2](https://github.com/xuandyy/link-downloader/issues/2)保留原验收条款，后续决定只在明确调整的范围内优先。

## 维护者下一步

**为什么先修 R11？** 媒体客户端会连续处理多项任务。要先确认 Swift 进程长时间运行后，内存占用能稳定下来。这项修复不需要等待文件安全方案。R11 是[引擎修复清单](specs/01-file-safety-draft.md#真实接入的条件)里的任务编号，对应 W1 常驻稳定性。GitHub 的 [#11](https://github.com/xuandyy/link-downloader/issues/11) 是早期的 M02，不能按数字直接对应。

**授权示例**（由维护者发出后生效）

> 同意返回 Phase 1。请领队完成 R11 常驻内存修复和配套 R13 关键回归，做简短集成评估，交付修复前后对照和复验方法后停止。暂不接入真实下载，不提交、推送或更新 GitHub。

**收到交付后看三件事。** 按[治理规格的 W1 要求](https://github.com/xuandyy/link-downloader/issues/20)核对结果，由领队提供证据。

1. 同样的长会话下，修复前的问题能否复现，修复后内存是否趋于稳定，文件描述符是否持续增加？
2. 关键消息和任务终态有没有丢失，处理速度有何变化，配套测试是否真的执行并通过？
3. 还有哪些风险、未验项和回退办法？据此决定是否接受本批、授权集成或要求补证。单批通过不放行 Phase 2B。

## 重看 Phase 2A 模拟窗口

在仓库根目录运行 `swift run --package-path macos/Swift demo-window`，按[冻结规格和体验步骤](specs/02a-window.md)复走。只需 SwiftPM 和 macOS 系统框架。启动后使用内置样例，关闭后不保留任务。

## 媒体客户端工程验证

下列命令会启动真实进程，仅用于获准的引擎验证。**Phase 2A 窗口不得调用。** 使用临时目录、虚构资料和回环样本，不接触真实登录、Cookie、历史或用户文件。当前版本仍有文件安全缺口，不能仅凭成功回执认定成品可用。

完成初始化后，下面的命令编译 CLI、启动真实引擎并验证两种实际成品。CLI 会从当前目录选择 Python 和引擎，只在可信工作树运行。

```sh
swift build --package-path macos/Swift --product media-cli
macos/Swift/.build/debug/media-cli </dev/null
.venv-macos/bin/python -B -m unittest macos.test_media_cli.CLITest.test_single_file macos.test_media_cli.CLITest.test_merge
```

第二条命令自动握手，输入结束后自动关闭，应看到编号 17 和 23 的两行回复。交互调试去掉 `</dev/null`，参考[共享样例](media_protocol.json)逐行发送 JSON。直接调试 Python 用 `.venv-macos/bin/python -I -B macos/media_engine.py`，此时要自行发送 hello。不要使用 `-S`，媒体核心需要虚拟环境里的包。

1. 对获准媒体发送 `parse`，请求编号取不同的非负整数（避开自动握手和关机使用的 17、23），小于 2 的 53 次方。一次只解析一个链接，收到 `accepted` 后等待所有 `item` 与 `parse_end`。进程保留最近 64 个结果，单次最多提取 64 项。可用 `release` 传入 `resultId` 释放结果。
2. 将同一结果的 `resultId` 和 `formatId` 交给 `download`，指定已存在、可写的绝对目录。按 `taskId` 区分并发事件。下载进度和可空的后处理进度 `post` 范围均为 0 到 1，`post_eta` 单位为秒。仅在 `delivered` 后使用实际路径。
3. `cancel` 的接受回复只表示已请求停止，等待 `cancelled` 或其他终态。出现 `ownership_changed` 时检查保留的文件，不要按名字批量清理。断连后未确认的结果按未知处理，先核对磁盘，显式重启并重新解析，禁止自动重放。
4. 结束前等待所需任务完成。发送 `shutdown` 或关闭 CLI 输入会停止在途工作。标准输出独占 UTF-8 NDJSON，诊断走标准错误。输入单帧限制 1 MiB，进度可合并，积压超过 256 条或单帧写出超过 3 秒会断连。

[Swift 客户端](Swift/Sources/MediaClient/MediaClient.swift) 每次 `run` 拥有独立进程和管道。获准进入 2B 后，窗口才在后台调用并及时消费事件。Python [运行环境](media_core.py) 在导入配置前建立全新资料目录，[协议入口](media_engine.py) 在导入前隔离工具标准流。[下载适配器](media_download.py) 保留上游任务调度，停用直链多连接回退以免按名称删除临时文件。单文件吞吐量可能降低，任务间仍可并发。

## 在仓库根目录运行

Swift 包的部署目标为 macOS 13 及以上。Apple Silicon 原生环境需要 Git、PATH 中的 python3、Python 3.13（含 venv、pip）和符合 [go.mod](../pan/go.mod) 的 Go。Mac 专项及完整检查还需要 SwiftPM、XCTest、可查询测试子进程的 pgrep 和本机回环端口权限。完整检查另需 Node.js。Git 版本标签可选，有上一正式版标签时会额外核对 [Android 版本基线](../tools/android_baseline.json)。

| 命令 | 行为 |
|---|---|
| `./macos/bootstrap` | 准备 Python、Go 模块和媒体工具，执行快速检查。首次可联网，重复运行保留已有环境 |
| `./macos/check` | 检查虚拟环境、pip 依赖、一致性、内核、历史审计和 Mac 媒体工具脚本 |
| `./macos/check mac` | 编译 Swift CLI，运行 XCTest 和全部 Mac Python 测试，含回环媒体交付 |
| `./macos/check full` | 包含快速与 Mac 专项（去重），追加软件更新、Node.js、真实媒体工具、核心离线、Go vet 和测试 |

单项和模块命令、耗时目标及关键用例登记见 [测试编写与管理](TESTING.md)。

- **Python** 找不到 python3.13 时可用 `PYTHON313=.venv/bin/python ./macos/bootstrap`，要求该解释器是 3.13。直接依赖见 [requirements.txt](../requirements.txt)，[约束](constraints.txt) 来自验证过的 3.13 环境的 `pip freeze`。可用 PIP_INDEX_URL 或 PIP_FIND_LINKS 指定包源，忽略 pip 配置文件和外部安装目的地。损坏或依赖变化时手动执行 `./macos/bootstrap --rebuild-python`。原环境保留在 build/macos/previous-*/.venv-macos，Python 准备失败时自动恢复。保留原 .venv。
- **Go** 每个工作树使用独立的 build/macos/go-mod。初始化通过临时模块清单下载，若本机已有完整下载缓存，可用 `GOPROXY="file://$(go env GOMODCACHE)/cache/download" ./macos/bootstrap`。检查沿用 [上游正式构建标签](../tools/release_check.py)（当前为 `nowebtorrent,purego_utp,nosqlite`）、只读模块和禁下载配置，临时构建缓存每次重建。
- **媒体工具** 空工作树从 [Martin Riedl](https://ffmpeg.martin-riedl.de/) 获取 arm64 9.1 开发工具。[固定版本和校验值](media_tools.py) 同时覆盖归档和可执行文件。检查 ass、subtitles、H.264 编码与解码后字幕像素。已有 ffmpeg/ 中的工具和 .exe 链接只验证不覆盖。缺滤镜、损坏或需要切换版本时优先在干净克隆验证，或自行备份并移走整个 ffmpeg/ 后重新初始化。保留旧目录便于回退。检查阶段不下载或更新工具。
- **隔离** 每个克隆或工作树单独初始化，不复制虚拟环境。测试使用临时 HOME、APPDATA、TMPDIR 和离屏 Qt，清除代理变量并设置大小写 NO_PROXY 通配值，仅影响测试子进程。绕过代理不等于网络防火墙。Node.js 用于 test_v8_head，缺失属于环境异常。
- **结果** 返回 0 表示通过，1 表示行为失败，2 表示环境或运行器异常（含混合故障），130 表示用户中断。每条命令单独管理进程组，超时或中断时先请求退出再强制清理。检查输出脱敏汇总、测试标识及耗时。上游关键用例依赖 VD-OK，平台跳过仅接受已知 Windows 原因。Mac 专项核对关键方法的实际成功记录，跳过即报错。

## 当前验证基线

### Phase 2A 模拟窗口

2026-12-20，维护者通过同一版原生窗口验收。双任务可任选一项取消，另一项继续处理并完成。失败、缺片、补齐与结果未知各有明确提示。[验收记录](specs/02a-window.md#验收记录)区分窗口实测、展示状态测试和引擎验证。

本机快速检查 168 项、模拟窗口单独运行的 9 项 XCTest 均通过。`./macos/check full` 首轮返回 1。Swift 21 项（含窗口 9 项）、Mac Python 73 项、上游 Python 674 项通过，7 项 Windows 专用跳过，无命令超时。Go vet 通过，Go 测试 14 个包通过，[TestRateLimit](../pan/internal/engine/download_test.go) 失败。

保持正式构建标签单跑该用例 3 次均通过，随后单跑 `internal/engine` 包通过，重跑检查器的整个 Go 组也通过（vet 和 15 个包）。未改动 Go 代码或断言。首轮只记录了测试名，原因未确定，不能认定与历史上未记录名称的失败相同。若再现，由集成负责人保留脱敏的首轮失败断言和耗时。

### Phase 1 早期验收

> **历史记录** · 以下结果来自早期验收，供冻结规格追溯。后续独审推翻了当时的阶段通过结论。[当前交接](#当前交接)说明还要补哪些验证。

2026-12-19，在 Apple Silicon 独立克隆验收 `591e44d`。使用新建 Python 3.13 虚拟环境和独立 Go 模块目录，复用本机 Go 下载缓存和经校验的 FFmpeg/ffprobe 9.1。Swift 6.4.4，XCTest 与 CLI 均从源码构建。重复初始化、完整回归返回 0，验收克隆工作树干净。

| 检查 | 实测 |
|---|---|
| 快速 | 一致性 50、内核 8、审计 105、媒体工具 5，共 168 项通过，15.78 秒 |
| 完整 | 上游 Python 674 通过，7 项 Windows 专用跳过，Mac Python 73 项和 Swift 12 项通过，0 失败，0 命令超时，394.15 秒 |
| Mac Python | CLI 30、协议 7、匿名隔离 1、初始化 6、检查器 18、媒体工具 5、进程管理 6 |
| 关键行为 | 一致性 1/1、核心 28/28、Mac Python 13/13 成功。含文件归属、网络重试、断连与真实音视频合并 |
| Go | 正式标签 vet 成功，15 个测试包通过 |

Windows 跳过覆盖文件权限、后台优先级、DPAPI 旧令牌和四项内置浏览器行为。只使用回环样本和本机临时目录，未验证外部站点、外置卷或网络卷。独立审查复现的替换文件、Range 回退和断流重试问题已加入回归。更新上游或 yt-dlp 时按[适配复核](UPSTREAM.md#媒体引擎适配复核)逐项检查。

验收中一次完整检查只有 14 个 Go 包通过，旧汇总未保留失败名称。相同构建标签的 Go 单跑和最终完整复验均为 15 个包通过，原因未能复现。检查器现在只报告失败的顶层 Go 测试名，避免泄露子用例输入。若再现，由集成负责人保留首轮记录并单跑对应包。早期两轮检查重叠时还曾出现检查器超时用例偶发失败，独占复验通过。

## 架构与源码入口

SwiftUI 和 AppKit 负责交互。当前 Python 常驻进程保留解析对象和下载队列，Swift 只取展示字段和短期选择编号。窗口复用客户端，不另写调度器。Phase 2C 独立打包时须把解释器和媒体工具从开发路径切到应用资源。网盘将由 Swift 直连 Go，沿用[协议样例](../pan/protocol.json)。

读源码从 [Parser](../app/core/parser.py)、[DownloadManager](../app/core/manager.py) 和 [宿主状态处理](../app/task_events.py) 开始。一次解析可能有多个结果，下载完成还需宿主触发存盘。可参考 [Android 解析对象管理](../android/app/src/main/python/parse_results.py)。同步流程见 [UPSTREAM.md](UPSTREAM.md)。

上游对照基线为 v2.9.2（`3347acc`），现有共享补丁见 [Darwin 防覆盖改名](UPSTREAM.md#共享源码修改清单)。它适用于 Go 网盘引擎，不能证明 Python 媒体路径已通过文件安全验收。
