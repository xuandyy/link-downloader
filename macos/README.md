# 个人 Mac 版开发手册

## 当前交接

**M1 基础可用版已验收，Phase 2C 已合入 `codex/macos`。** 维护者确认通过的独立应用基于 `1cd94b4`。从 Finder 打开后，可匿名解析公开媒体网页、选择格式和目录、下载、取消、打开成品并在 Finder 定位。关窗后下载继续，退出后不恢复。

本机可直接使用仓库同级的 `link-downloader-acceptance/phase2c/1cd94b4 体验/链接解析下载器.app`，无需终端。其他开发工作树见[构建独立应用](#构建独立应用)。本批保留[原作者稳定版 v2.9.2](https://github.com/MoyerZhang-Claude/link-downloader/releases/tag/v2.9.2)（`3347acc`），未修改共享代码。

[冻结的 M1 规格](specs/02-m1.md#phase-2c-验收记录) · [验收、集成和归档](#phase-2c-验收与集成) · [中文复盘](#m1-复盘)

## 维护者下一步

**无需操作。本批停在 M1，Phase 3 未启动。** 后续由维护者决定何时转段。若另行授权，下一位领队先按[上游手册](UPSTREAM.md#何时同步)复核稳定版，再按[路线图](ROADMAP.md#phase-3-规划时重新评估)评估任务恢复与数据兼容。当前没有选定存储方案或授权迁移。

在 [M1 父任务 #27](https://github.com/xuandyy/link-downloader/issues/27) 查看阶段结论，在 [2C 工单](https://github.com/xuandyy/link-downloader/milestone/5) 查看各项验收依据。GitHub 上的 `codex/macos` 保存源码和文档，应用与验收包保留在本机。

## 构建独立应用

在已初始化的 Apple Silicon 工作树根目录，先退出上次构建的应用，再运行以下命令。构建使用 SwiftPM、系统图标和签名工具，无需管理员权限、开发者证书或修改钥匙串。

```sh
./macos/build-app
```

输出为 `build/macos/链接解析下载器.app`。把整个应用移到开发目录外，再用 Finder 打开。运行时自带解释器、证书、媒体核心和工具。启动时校验清单，缺件请换用完整副本。正式应用只用本机临时签名，未经公证，不用于分发。

- **解释器。** [构建脚本](bundle_runtime.py)要求可移动的独立 arm64 Python 3.13 和仅依赖系统库的扩展。实测为 uv 管理的 CPython 3.13.18。开发环境能运行不代表外链 Homebrew 或 Python.framework 的解释器能打包。已安装合适解释器时，可用 `PYTHON313="/独立解释器的绝对路径/python3.13" ./macos/bootstrap --rebuild-python` 重建本工作树环境，保留原 `.venv`。无需在运行机器上安装 uv。
- **回退。** [打包入口](build_app.py)在新包通过签名检查后，将可验证的旧应用保留在同级 `previous-*/` 下。若原位置有其他文件或链接，先自行核对。出现严重问题时退出应用，保留成品与待核对材料，从 Finder 打开完整旧副本。首次构建没有旧副本时可用[开发窗口](#重看-phase-2b-真实窗口)对照。不要用旧版接管未确认的暂存。
- **验证。** 按[独立应用联验](TESTING.md#独立应用联验)重跑。开发窗口仍可用 `swift run --package-path macos/Swift live-window` 启动，保留 [2A 模拟窗口](#重看-phase-2a-模拟窗口)与[引擎命令行](#媒体客户端工程验证)。开发窗口不申请系统通知。

## 重看 Phase 2C 独立应用

如需复走，先退出开发实例，再从 Finder 冷启动独立应用。粘贴 [W3Schools HTML Video](https://www.w3schools.com/html/html5_video.asp) 的网页地址，选第一项原画质和保存目录，开始下载。关窗后从 Dock 回到原任务，播放约 10 秒的成品，核对音画、格式和 Finder 落点，再按 ⌘Q 退出。

首次主动下载才询问通知权限。拒绝后仍能下载。短片可能在切到后台前就完成，前台不发通知。可在已初始化的工作树运行 `.venv-macos/bin/python -I -B macos/window_samples.py`，将输出的 `slow.mp4` 地址交给独立应用下载。出现进度后关窗，在 45 秒内回到样本终端输入 `release` 回车。后台通知应隐藏媒体信息，点击应只定位原任务。输入 `quit` 回车结束服务。不必重置权限。

## 重看 Phase 2B 真实窗口

如需用临时目录复走，在已初始化的长期工作树根目录打开两个终端，分别执行下面两条命令。第一条提供本机网页，第二条启动窗口，临时保存位置只用于本次体验。两者都不需要账号。

```sh
.venv-macos/bin/python -I -B macos/window_samples.py
```

```sh
swift run --package-path macos/Swift live-window --downloads-folder "$(mktemp -d)"
```

1. 粘贴第一条命令输出的 `multi.html` 网址，回车后选「全部下载」。两项完成后，分别打开，核对两秒测试图和三秒青绿色画面。清空卡片后按 ⌘J，下载记录和成品仍在。
2. 用 ⌘L 粘贴 `manifest.mpd`，分别下载推荐画质和仅音频。保持选中相同格式，再点卡片中格式框右侧的「下载」，选「再下载一份」，在 Finder 确认同名文件没有覆盖。用 `sample.m3u8` 检查缺一片、约一秒的提示。
3. 用 `slow.mp4` 开始下载，按 ⌘Q 选「返回」。按 ⌘W 或点红色关闭按钮，在样本终端输入 `release` 并回车，点 Dock 图标回到同一任务。请及时放行，若已超时可手动重试。要重走慢下载，重开样本服务并用新网址。取消后等到「已取消」。结束样本服务输入 `quit`。
4. 任选获准的公开视频网页测试实际下载，核对所选画质、声音、落点和退出。只打开可信来源。省略第二条命令的 `--downloads-folder` 及其参数可改用系统下载目录。

打开音频会调用系统默认播放器。Apple Music 可能出现首次使用提示，或将作品加入资料库。只想试听时，可选「在 Finder 中显示」后按空格键预览。

如需重看 Phase 1，在已初始化的工作树运行以下命令。六项用例会生成本机样本，核对实际成品、音轨、缺片提示、取消和并发隔离。

```sh
swift build --package-path macos/Swift --product media-cli
.venv-macos/bin/python -B -m unittest -v macos.test_media_cli.CLITest.test_single_file macos.test_media_selection.SelectionTest.test_dash_audio_then_video macos.test_media_fragments.FragmentTest.test_missing_middle macos.test_media_concurrency
```

## 重看 Phase 2A 模拟窗口

在仓库根目录运行 `swift run --package-path macos/Swift demo-window`，按[冻结规格和体验步骤](specs/02a-window.md)复走。只需 SwiftPM 和 macOS 系统框架。启动后使用内置样例，关闭后不保留任务。

## 媒体客户端工程验证

下列命令会启动真实进程，仅用于获准的引擎验证。**Phase 2A 窗口不得调用。** 使用临时目录、虚构资料和回环样本，不接触真实登录、Cookie、历史或用户文件。同时核对终态、实际成品和进程是否结束。

完成初始化后，下面的命令编译 CLI、启动真实引擎并验证两种实际成品。CLI 会从当前目录选择 Python 和引擎，只在可信工作树运行。

```sh
swift build --package-path macos/Swift --product media-cli
macos/Swift/.build/debug/media-cli </dev/null
.venv-macos/bin/python -B -m unittest macos.test_media_cli.CLITest.test_single_file macos.test_media_cli.CLITest.test_merge
```

第二条命令自动握手，输入结束后自动关闭，应看到编号 17 和 23 的两行回复。交互调试去掉 `</dev/null`，参考[共享样例](media_protocol.json)逐行发送 JSON。直接调试 Python 用 `.venv-macos/bin/python -I -B macos/media_engine.py`，此时要自行发送 hello。不要使用 `-S`，媒体核心需要虚拟环境里的包。

1. 对获准媒体发送 `parse`，请求编号取不同的非负整数（避开自动握手和关机使用的 17、23），小于 2 的 53 次方。一次只解析一个链接，收到 `accepted` 后等待所有 `item` 与 `parse_end`。进程保留最近 64 个结果，单次最多提取 64 项。可用 `release` 传入 `resultId` 释放结果。
2. 将同一结果的 `resultId` 和 `formatId` 交给 `download`，指定已存在、可写的绝对目录。按 `taskId` 区分并发事件。下载进度和可空的后处理进度 `post` 范围均为 0 到 1，`post_eta` 单位为秒。仅在 `delivered` 后使用实际路径。含 `missingFragments` 时必须提示内容不完整和缺片数，有 `missingSeconds` 时展示估计时长。
3. `cancel` 的接受回复只表示已请求停止，等待 `cancelled` 或其他终态。出现 `ownership_changed` 时检查保留的文件，不要按名字批量清理。收到 `unknown_outcome` 或断连后未确认的结果按未知处理，先核对磁盘，显式重启并重新解析，禁止自动重放。
4. 结束前等待所需任务完成。发送 `shutdown` 或关闭 CLI 输入会停止在途工作。标准输出独占 UTF-8 NDJSON，诊断走标准错误。输入单帧限制 1 MiB，进度可合并，积压超过 256 条或单帧写出超过 3 秒会断连。

[Swift 客户端](Swift/Sources/MediaClient/MediaClient.swift) 每次 `run` 拥有独立进程和管道。真实窗口在后台调用客户端，保持与模拟窗口的隔离。Python [运行环境](media_core.py) 在导入配置前建立全新资料目录，[协议入口](media_engine.py) 在导入前隔离工具标准流。[下载适配器](media_download.py)复用上游调度和选轨。[直链传输](media_transfer.py)对声明支持区间、有强 ETag 且至少 1 MiB 的资源并发请求，逐段核对响应和写入字节。无可靠依据时单流读取，断流无法确认时保留材料并失败。[点播分片](media_fragments.py)按有界窗口读取，在内存中交给唯一写入者，避免按文件名接管分片或进度文件。

[文件交付](media_storage.py)在引擎启动时的临时目录下使用应用专用的 `.vd-media`。每任务单独暂存。只在自建目录操作期间短时禁止换入，用户保存目录权限不变。工具使用已打开的描述符。先复制出独立候选，校验摘要和[全部音视频轨](media_validation.py)，再向用户原选目录排他发布。重名时自动编号。保留空暂存根，失败时保留任务材料供检查，临时区可能由系统清理，尚不提供跨重启恢复。遇到无法保证原子发布的跨卷目的地会拒绝，不回退为直接覆盖。独立副本和严格解码会增加暂存空间与处理时间。当前单流交付时可能同时保留分段文件、已完成流和核验副本，长片应为临时卷预留空间。

媒体合并、探测和解码通过[短时工具进程组](media_process.py)执行。每次调用由同一虚拟环境的 Python 启动器监测引擎存活并等待写入者退出，避免主命令先退出、子进程继续写入。无常驻服务。发布后若文件身份或内容变化，`failed` 会携带 `unknown_outcome`，先核对实际落点，不能自动重发。封装检查与发布后确认增加开销，待长视频和并发实测后按 D6 复评。

单个请求的错误不应导致其他任务中断。两端都不能明确解析的可选值（如非有限数值）按无效请求拒绝。依赖登录、非 HTTP 传输或特定浏览器模拟的站点可能无法使用。2B 实测范围见下方候选核验。

[真实窗口会话](Swift/Sources/LiveSession/WindowSession.swift)通过 `resolve` 将分享文案或 BV 号归一化，由会话定位重复结果。正式解析后以短期 `resultId` 和 `formatId` 提交任务，封面经 `cover` 异步请求，最多接收 512 KiB，过大或不可解码时保留占位。一次解析最多等 90 秒，超时后丢弃迟到结果。

下载命令可带 `directoryDevice` 和 `directoryInode` 两个十进制字符串。窗口用它们核对提交前与引擎受理时的目录，默认重试也先确认原目录身份。进度可附 `stage`、`downloaded`、`total`、`speed`、`eta`，计量单位为字节、字节每秒与秒。打开和定位前用 `delivered.identity` 中的设备、inode、大小、修改与状态变更时间核对实际路径，避免接管同名替换物。

文件的状态变更时间也会随扩展属性变化。若只有这一项变化，窗口才在后台读取同一个普通文件，核对交付时已验证的 SHA-256 摘要（`delivered.sha256`，Base64）。读取前后及交给系统前复核身份，防止中途换入。仅在这条路径多读一次文件，大文件可能要等一会儿。缺少摘要或身份与内容核对失败时保留文件，提示用户核对。发布阶段的检查不变。

[网络适配](media_requests.py)按新操作取得系统普通 HTTP 和 HTTPS 代理及例外，在途任务的分段、重解析和内部重试沿用受理时的配置。重定向按每跳目标判断。暂不支持认证代理、自动代理或 SOCKS。优先保留用户原有选择，来源重新签发地址后若无法确认作品和各条流一致，要求重新解析和选格式。

## 在仓库根目录运行

Swift 包的部署目标为 macOS 13 及以上。Apple Silicon 原生环境需要 Git、PATH 中的 python3、Python 3.13（含 venv、pip）和符合 [go.mod](../pan/go.mod) 的 Go。Mac 专项及完整检查还需要 SwiftPM、XCTest、可查询测试子进程的 pgrep 和本机回环端口权限。完整检查另需 Node.js。Git 版本标签可选，有上一正式版标签时会额外核对 [Android 版本基线](../tools/android_baseline.json)。

| 命令 | 行为 |
|---|---|
| `./macos/bootstrap` | 准备 Python、Go 模块和媒体工具，执行快速检查。首次可联网，重复运行保留已有环境 |
| `./macos/check` | 检查虚拟环境、pip 依赖、一致性、内核、历史审计和 Mac 媒体工具脚本 |
| `./macos/check mac` | 编译 Swift CLI，运行 XCTest 和全部 Mac Python 测试，含回环媒体交付 |
| `./macos/check full` | 包含快速与 Mac 专项（去重），追加软件更新、Node.js、真实媒体工具、核心离线、Go vet 和测试 |
| `./macos/build-app` | 从已初始化的工作树[构建独立应用](#构建独立应用)，需要可移动的独立 Python 3.13 |

单项和模块命令、耗时目标及关键用例登记见 [测试编写与管理](TESTING.md)。

- **Python** 找不到 python3.13 时可用 `PYTHON313=.venv/bin/python ./macos/bootstrap`，要求该解释器是 3.13。直接依赖见 [requirements.txt](../requirements.txt)，[约束](constraints.txt) 来自验证过的 3.13 环境的 `pip freeze`。可用 PIP_INDEX_URL 或 PIP_FIND_LINKS 指定包源，忽略 pip 配置文件和外部安装目的地。损坏或依赖变化时手动执行 `./macos/bootstrap --rebuild-python`。原环境保留在 build/macos/previous-*/.venv-macos，Python 准备失败时自动恢复。保留原 .venv。
- **Go** 每个工作树使用独立的 build/macos/go-mod。初始化通过临时模块清单下载，若本机已有完整下载缓存，可用 `GOPROXY="file://$(go env GOMODCACHE)/cache/download" ./macos/bootstrap`。检查沿用 [上游正式构建标签](../tools/release_check.py)（当前为 `nowebtorrent,purego_utp,nosqlite`）、只读模块和禁下载配置，临时构建缓存每次重建。
- **媒体工具** 空工作树从 [Martin Riedl](https://ffmpeg.martin-riedl.de/) 获取 arm64 9.1 开发工具。[固定版本和校验值](media_tools.py) 同时覆盖归档和可执行文件。检查 ass、subtitles、H.264 编码与解码后字幕像素。已有 ffmpeg/ 中的工具和 .exe 链接只验证不覆盖。缺滤镜、损坏或需要切换版本时优先在干净克隆验证，或自行备份并移走整个 ffmpeg/ 后重新初始化。保留旧目录便于回退。检查阶段不下载或更新工具。
- **隔离** 每个克隆或工作树单独初始化，不复制虚拟环境。测试使用临时 HOME、APPDATA、TMPDIR 和离屏 Qt，清除代理变量并设置大小写 NO_PROXY 通配值，仅影响测试子进程。绕过代理不等于网络防火墙。Node.js 用于 test_v8_head，缺失属于环境异常。
- **结果** 返回 0 表示通过，1 表示行为失败，2 表示环境或运行器异常（含混合故障），130 表示用户中断。每条命令单独管理进程组，超时或中断时先请求退出再强制清理。检查输出脱敏汇总、测试标识及耗时。上游关键用例依赖 VD-OK，平台跳过仅接受已知 Windows 原因。Mac 专项核对关键方法的实际成功记录，跳过即报错。

## 当前验证基线

### Phase 2C 验收与集成

**2026-12-20，维护者确认整体验收通过。** [C05](https://github.com/xuandyy/link-downloader/issues/47) 以这份独立应用为验收对象。[2B 记录](#phase-2b-候选核验)和[后续交付修复](#交付与缺片复验)单独保留。维护者未逐项反馈所用网页、通知权限选择、后台投递、点击定位及 Dock 操作，未将这些细项另记为实测通过。

- **版本。** 签名和包内文件清单与技术候选一致。长期工作树合入前快速检查 168 项通过，从 `1c7ee62` 快进至 `0212048`，相对 `1cd94b4` 仅增加两份手册改动。四个 2C 临时工作树已回收，本地短分支保留。
- **长期分支复核。** 合入后首次 `./macos/check full` 用时 545.18 秒，Swift 70 项（关键 29/29）、Mac Python 188 项、上游 Python 674 项、Go vet 和 15 个包通过，无超时。仅跳过 7 项 Windows 专用用例。
- **重建。** 重新执行 `./macos/build-app` 后，签名、包内合并和解码通过，本机样本与候选输出逐字节一致。重建包的启动器散列不同，动态库依赖一致。运行资源仅有 7 份安装清单的 12 条记录不同，涉及未随包分发的命令行脚本。已移除复验副本，保留验收原包。
- **归档。** 在长期工作树的 `build/macos/phase2c/` 执行 `shasum -a 256 -c Phase2C.zip.sha256` 可核对正式包。仓库同级的 `link-downloader-acceptance/phase2c/` 有同名备份。压缩包含验收记录、原候选证据、集成日志与校验值，应用单独保留。
- **回退。** 若出现严重回归，退出应用，保留成品与待核对材料。可在独立工作树用集成前的 `1c7ee62` 启动开发窗口对照，勿用旧版接管暂存。

### M1 复盘

- **界面与引擎。** SwiftUI 和 AppKit 展示任务。Python 保留解析结果与队列，Swift 通过消息提交选择、接收进度和最终结果。两项同时下载时，按任务编号取消一项，等引擎确认停止，另一项继续。进度到顶后仍要等合并、音轨核验和交付回执。
- **独立打包。** 把解释器、模块、证书、媒体工具和进程监护随包携带，换来脱离开发环境的能力。代价是包体积和首次启动开销。此次只延长首次握手，后续若有启动卡顿，先区分模块加载和正常请求耗时。通知沿用 Windows 的后台提示时机，只发送状态和本次会话的任务标识。
- **维护与日用。** 继续复用上游站点解析和选轨，升级时复测包内依赖、工具启动与成品，检查回调是否仍符合预期。M2 还缺跨重启恢复、历史与设置、暂停继续、登录、字幕和百度与夸克网盘。短期选择编号会随引擎退出失效，不能直接拿来恢复历史任务。

### Phase 2C 候选核验

2026-12-20，技术候选 `1cd94b4`，Apple M5（Mac17,3）、macOS 26.6.2、Swift 6.4.4。以下保留验收前的技术核验范围。此次未改共享代码或阶段验收条件。

- **构建与启动。** [C01](bundle_runtime.py) 准备包内解释器与工具，[C02](Swift/Sources/LiveWindow/Launcher.swift) 从应用资源加载。成品文件共 194,981,685 字节，2,142 项运行资源。签名与两个相对链接通过核验。51 个 arm64 二进制的最低版本均不高于 13.0。SwiftPM 保留了 Xcode 搜索路径，实际引用和加载的库不依赖开发目录。用限制搜索路径的启动服务单次冷启，从发起到窗口显示后检测到引擎子进程为 1.58 秒，非可下载耗时。再过 4 秒，窗口和引擎的常驻内存分别约 105 和 75 MiB。
- **冷启动修复。** 新副本首次导入原生模块实测 11.43 秒，超过原握手期限。模拟慢启动在 10.04 秒断开，改为只给首次握手 30 秒后，在 11.02 秒完成握手和退出。普通命令仍按原期限。代价是启动过程中退出可能须多等握手或超时，主线程继续响应。
- **回归。** 候选树首次 `./macos/check full` 用时 575.77 秒，Swift 70 项（关键 29/29）、Mac Python 188 项、上游 Python 674 项、Go vet 和 15 个包通过。无超时，仅跳过 7 项 Windows 专用用例，涉及内置浏览器、文件权限、旧 DPAPI 令牌及后台优先级。检查器已登记启动、构建、运行资源与通知关键用例。
- **实际应用。** 在含中文和空格的仓库外路径，从 Finder 冷启动，核对关于页及上游来源，匿名解析 [W3Schools HTML Video](https://www.w3schools.com/html/html5_video.asp) 得到两项。关窗再从 Finder 打开，原会话保留。用真实 Swift 客户端调用这份包内运行资源下载第一项，约 10 秒，320×176 H.264 和两条 AAC 均解码通过。样本为 Blender Foundation 的 Big Buck Bunny 片段（[许可说明](https://commons.wikimedia.org/wiki/File:Big_Buck_Bunny_Trailer_400p.ogv#Licensing)）。网页样本与命令行结果单独记录。
- **并发与文件。** 使用独立标识的本地签名副本避开正式通知权限。窗口完成本机分离流合并，点「打开」后系统接受请求，Finder 选中正确成品。两项同时传输时取消一项，退出提示剩一项。返回后关窗，另一项完成，恢复原会话核对状态，退出后未发现残留引擎。已解码两份成品，取消项未落盘。未凭打开请求推断播放器实际播放。
- **独立审查。** 同一候选复核签名、清单、匿名环境、代理与拒绝回退、合并、同名保护、取消及退出。离屏核对深浅外观和通知定位。缺件、包外链接均被拒绝，移走 ffprobe 的副本进入错误提示流程，自动化读取弹窗超时，实际显示和退出按钮未核实。受控测试覆盖拒绝权限、四类后台结果、前台静默和点击定位。工具未获准操作 Dock。受控测试不单独证明真实通知投递或 Dock 点击。
- **范围与材料。** 没有新增 B 站、长视频、真实外置卷、其他机型或 macOS 13 实机结论。候选证据在长期工作树的 `build/macos/phase2c/1cd94b4/`，含完整日志、复验说明及校验值。旧材料里的待验说明仅反映候选交付当时的状态。

### 交付与缺片复验

2026-12-20，基于 `84bc0b0` 的后续修复。沿用[文件交付决定 D2、D6](specs/01-file-safety-draft.md#已确认的媒体交付决定)和 [M1 终态规则](specs/02-m1.md#成品取消与异常)。可在已初始化的工作树根目录用以下命令复走八项回归。

```sh
swift build --package-path macos/Swift --product media-cli
.venv-macos/bin/python -B -m unittest -v \
  macos.test_media_storage.StorageTest.test_numbered_path_too_long_before_publication \
  macos.test_media_cli.CLITest.test_delivered_despite_empty_output_list \
  macos.test_media_cli.CLITest.test_unknown_when_published_path_unreadable \
  macos.test_media_fragments.FragmentTest.test_hls_gap_uses_segment_duration \
  macos.test_media_fragments.FragmentTest.test_hls_gap_requires_unambiguous_duration \
  macos.test_media_fragments.FragmentTest.test_hls_gap_does_not_mask_truncated_video \
  macos.test_media_validation.MediaValidationTest.test_short_video_gap_does_not_extend_tail_tolerance \
  macos.test_media_validation.MediaValidationTest.test_held_frame_is_not_a_second_missing_segment
```

- **已发布文件。** 原版能用目录句柄写入完整路径过长的文件，却因上游重扫清单失败而允许重试。现在[发布前](media_storage.py)逐个检查含编号的完整路径，仍由排他改名防覆盖。实测 1,020 字节的中文空格目录连续两次拒绝，均未落盘，改选短目录后内容逐字节一致。模拟清单读取短暂失败时，[引擎](media_download.py)按回执、完整路径和文件身份确认交付。若到最终确认仍无法核实，保留成品，返回 `unknown_outcome`，禁止直接重试。此时原暂存可能已清理。独审另测了发布后取消、退出、换入文件和目录及并发同名。
- **变长 HLS。** 六秒视频分成 1、3、1、1 秒四片，原版缺任一中间片都按 1.5 秒核验。现按[媒体片与 EXTINF 的对应关系](media_fragments.py)逐轨累计，初始化段不占片长，无法确认对应关系时拒绝跳片。界面仍按比例提示。独审发现保留时间戳空洞时还会放过视频尾部截短。[核验](media_validation.py)现防止同一缺口在中间和片尾重复抵扣。实测短音轨、视频少帧、0.2 秒缺片、可变帧率、带初始化段的 fMP4 和重试补齐，另有 17 组本机样本独立复核。视频覆盖时长根据帧间隔和时间戳估算，保留原 0.25 秒容差。
- **检查结果。** 改动前快速检查 168 项通过。首轮完整检查因独审新增短缺片和可变帧率反例主动中止（32.02 秒，退出码 130）。修复后从头运行 `./macos/check full`，503.33 秒通过。Swift 61 项，Mac Python 177 项无跳过，上游 Python 674 项通过，仅跳过 7 项 Windows 专用用例，Go vet 和 15 个包通过，无超时。上方八项另跑 9.459 秒全部通过。本机 `build/macos/post2b-ark8mL0w/` 保存复验记录、首轮与最终日志、受测代码校验值。
- **复验范围。** 仅使用 Apple Silicon 上的临时目录、回环服务和自制媒体。未重做公网或维护者窗口体验，未验证外置卷、极端帧率、其他机型。若出现严重回归，先停用受影响的下载并保留现场，可在独立目录从 `84bc0b0` 对照，勿用旧版接管原暂存。

### Phase 2B 候选核验

**2026-12-20，维护者已验收 Apple Silicon 上的 `d49b562`。** 上游稳定版仍为 v2.9.2（`3347acc`），本批没有同步或修改共享代码。[2B 范围与验收记录已冻结](specs/02-m1.md#phase-2b-验收记录)。

- **亲验与修复。** 维护者发现 Apple Music 打开 M4A 后，下载器会误报文件已移动。独立实验确认只写扩展属性就会触发。改用交付时已有的摘要补核内容，确认退出后取消补核。新增元数据、原地等长改写并恢复修改时间、同名换入和退出回归，独审通过。维护者确认音频播放、重复定位、缺片提示、实际点击 Dock 恢复和真实网页成品音画与定位均正常。
- **修复版回归。** 首次 `./macos/check full` 返回 1（496.81 秒），Go 14 包通过，`TestRateLimit` 失败，只有用例名，具体原因未确定。原标签单跑 5 次通过（1.36–1.67 秒），再跑所在包通过。未改实现、断言或超时。同提交全量复跑返回 0（502.83 秒），Swift 61 项通过（关键 22/22），Mac Python 168 项通过无跳过，上游 Python 674 项通过、7 项 Windows 专用跳过，Go vet 和 15 包通过，无超时。

- **修复前记录。** 首轮 `038e08c` 完整通过，随后修正分享文案的链接边界并补充双任务交换取消。`5af43ca` 的 `./macos/check full` 用时 481.75 秒，Swift 59 项通过（关键 20/20），Mac Python 168 项通过，无 Mac 跳过。上游 Python 674 项通过，7 项仅限 Windows 的浏览器、文件权限、DPAPI 和优先级用例跳过，Go vet 和 15 个包通过，无超时。
- **本机体验。** 实操解析、双卡全部下载、仅音频选择、编号副本、清卡、Finder 定位、取消、重试、收起恢复和退出。用 FFmpeg 核对成品、音轨和解码。实测 ⌘W 和 ⌘1，另用 AppKit 回调验证后台完成后仍是同一会话。自动化工具访问 Dock 超时，维护者在复验时完成实际点击。窗口使用开发工作树，走查时临时加了便于系统识别的应用外壳。
- **独审。** 已复现并修复失效地址刷新后错发其他作品、回环地址走代理、含账号的输入被截短、同名文件或目录被替换时误认、旧卡重复解析及批量受理计数丢失。网络与文件、进程两路独审分别复核通过。详见[窗口联验说明](TESTING.md#真实窗口联验)。
- **网页体验。** 未能确认合适的哔哩哔哩样本授权，使用 [W3Schools HTML Video](https://www.w3schools.com/html/html5_video.asp) 中 Blender Foundation 的 Big Buck Bunny 片段（[作品许可说明](https://commons.wikimedia.org/wiki/File:Big_Buck_Bunny_Trailer_400p.ogv#Licensing)，CC BY 3.0）。解析两项，只下载第一项原画质，MP4 约 10 秒，320×176 H.264 和两条 AAC 音轨全部解码通过。修复版重复试用同一网页，第一项成品与前版逐字节相同。未验证 B 站、长视频、真实外置卷或其他机型。下载刚开始时系统可能将零字节显示为英文 Zero KB。
- **本地集成。** 维护者授权后，`codex/macos` 从 `075f7aa` 快进至 `0261922`。长期工作树合入前快速检查 168 项通过，合入后窗口构建成功。首轮完整检查返回 2，冷探测退出测试在进程组消失前遇到短暂的权限错误。独跑 10 次复现 2 次，另一次观察到 6.335 毫秒后确认进程组已消失。`8b7f35e` 只修正测试，仍须在原 5 秒内确认退出，持续无法确认仍报错。原用例连续 20 次、模块 9 项通过，独审通过。复跑 `./macos/check full` 用时 491.96 秒。Swift 61 项（关键 22/22）、Mac Python 168 项、上游 Python 674 项、Go vet 和 15 个包通过。仅跳过上述 7 项 Windows 专用用例，无超时。回收候选工作树后，长期工作树快速检查 168 项、真实窗口联验 13 项全部通过。
- **本机材料。** 长期工作树的 `build/macos/phase2b/` 保留启动脚本和 `integration/集成记录.md`（首轮 `integration-full.log`，复跑 `integration-final.log`）。在该目录执行 `shasum -a 256 -c Phase2B.zip.sha256 Phase2B-audio.zip.sha256 Phase2B-integration.zip.sha256` 核对原验收包、音频复验包和集成包。另在仓库同级 `link-downloader-acceptance/` 按阶段备份验收资料。Phase 1 和 2B 的候选工作树已回收，本地分支保留。其他克隆可按手册复跑。
- **回退。** 若有严重回归，退出开发实例并保留未确认材料。需要对照时从集成前的 `075f7aa` 在独立目录复核，避免旧版接管暂存文件。

### Phase 1 引擎重验

2026-12-20，维护者验收 [`483414e`](https://github.com/xuandyy/link-downloader/commit/483414e53c33523dcda8ee24ec22c26bbf5b1c8b)。R14 集成和 R15 独立重验在同一台 Apple Silicon Mac 的独立工作树执行，分别使用独立虚拟环境、构建产物与测试数据。两轮 `./macos/check full` 均通过，耗时分别为 463.55 秒和 464.12 秒，无超时。快进合入长期分支后，快速检查 168 项及上方六项体验用例通过。

| 每轮实测 | 结果 |
|---|---|
| Swift XCTest | 24 项通过，含 9 项模拟窗口测试，另核对 7 项关键方法 |
| Mac Python | 141 项通过，无跳过 |
| 上游 Python | 674 项通过，7 项仅限 Windows 的浏览器、文件权限、DPAPI 和后台优先级测试跳过 |
| Go | vet 和 15 个包通过 |

**验收判断。** 原 95 条中 94 条通过。[M05 第六条](https://github.com/xuandyy/link-downloader/issues/14)的条件未触发，解析只有一个结束事件，无需共享补丁。F01–F10 和 F13 的反例均已修复并复验。保留两项维护限制，Go 仍按包核对，协议示例未全部自动录制。此前两版因独审发现错发、继承写入等问题被替换，首败记录随证据包保留。

**适用范围。** 仅实测本机回环和合成媒体。跨卷失败通过注入 EXDEV 验证，未使用真实外置卷、个人凭据或公网样本。10 万次握手后半程 Swift 常驻内存稳定在约 7.6 MiB。接电交替测试时系统热状态正常，两秒短片单项耗时中位数从 38.3 毫秒增至 106.8 毫秒，主要差距在下载请求至完成回执之间。工具退出确认、严格解码及文件核验增加开销。公网速率和长片能耗仍待实测，按 D6 再评估日用策略。

**材料与回退。** 本机验收资料单独保存在 `build/macos/phase1/`，含验收报告、逐项复验表和三个 ZIP。在该目录用 `shasum -a 256 -c SHA256SUMS` 核对。报告记录的是合入前的候选状态，交接以本页为准。其他克隆可按[测试规范](TESTING.md)从验收提交复跑。若出现严重回归，停止受影响的下载并保留未确认材料，不让旧版接管暂存文件。

### Phase 2A 模拟窗口

2026-12-20，维护者通过同一版原生窗口验收。双任务可任选一项取消，另一项继续处理并完成。失败、缺片、补齐与结果未知各有明确提示。[验收记录](specs/02a-window.md#验收记录)区分窗口实测、展示状态测试和引擎验证。

本机快速检查 168 项、模拟窗口单独运行的 9 项 XCTest 均通过。`./macos/check full` 首轮返回 1。Swift 21 项（含窗口 9 项）、Mac Python 73 项、上游 Python 674 项通过，7 项 Windows 专用跳过，无命令超时。Go vet 通过，Go 测试 14 个包通过，[TestRateLimit](../pan/internal/engine/download_test.go) 失败。

保持正式构建标签单跑该用例 3 次均通过，随后单跑 `internal/engine` 包通过，重跑检查器的整个 Go 组也通过（vet 和 15 个包）。未改动 Go 代码或断言。首轮只记录了测试名，原因未确定，不能认定与历史上未记录名称的失败相同。若再现，由集成负责人保留脱敏的首轮失败断言和耗时。

### Phase 1 早期验收

> **历史记录** · 以下结果来自早期验收，供冻结规格追溯。后续独审推翻了当时的阶段通过结论。后续修复及正式结论见[引擎重验](#phase-1-引擎重验)。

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

SwiftUI 和 AppKit 负责交互。当前 Python 常驻进程保留解析对象和下载队列，Swift 只取展示字段和短期选择编号。窗口复用客户端，不另写调度器。独立应用把 `Contents/Resources/Runtime` 交给同一客户端，开发窗口仍使用工作树。[通知](Swift/Sources/LiveWindow/DownloadNotifications.swift)只接收本次会话的任务标识和状态。网盘将由 Swift 直连 Go，沿用[协议样例](../pan/protocol.json)。

读源码从 [Parser](../app/core/parser.py)、[DownloadManager](../app/core/manager.py) 和 [宿主状态处理](../app/task_events.py) 开始。一次解析可能有多个结果，下载完成还需宿主触发存盘。可参考 [Android 解析对象管理](../android/app/src/main/python/parse_results.py)。同步流程见 [UPSTREAM.md](UPSTREAM.md)。

上游对照基线为 v2.9.2（`3347acc`），现有共享补丁见 [Darwin 防覆盖改名](UPSTREAM.md#共享源码修改清单)。它适用于 Go 网盘引擎，不能证明 Python 媒体路径已通过文件安全验收。
