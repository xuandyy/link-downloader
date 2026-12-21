# 个人 Mac 版开发手册

## 当前交接

**2026-12-21 · [复用整理](#复用整理) 产品版本 `1ae6e53`。** 首次核验与复查共用样本，单视频信息和字幕选语接回原作者，保留[直链回读保护](UPSTREAM.md#直链传输复用实测)。本次只构建隔离验收包，未替换下述日用版。源码基线仍为原作者 v2.9.2。

**2026-12-21 · B 站公开和本人收藏夹已可用，主页投稿仍受限。** [#86](https://github.com/xuandyy/link-downloader/issues/86) 的产品版本为 [`41dfded`](https://github.com/xuandyy/link-downloader/commit/41dfded)，在首轮 `8afcca9` 上复用原作者的单页与来源逻辑。上游保持 [v2.9.2](https://github.com/MoyerZhang-Claude/link-downloader/releases/tag/v2.9.2)（`3347acc`）。[集成授权](https://github.com/xuandyy/link-downloader/issues/86#issuecomment-7915151197)与[后续补验](https://github.com/xuandyy/link-downloader/issues/93)分开核对。

- **接手**　了解[维护者的目标与协作偏好](../AGENTS.md#先认识项目和维护者)和[临时签名条件](../AGENTS.md#长期开发条件)，跟读[一条下载路径](#架构与源码入口)。按[改动选测试](TESTING.md#按改动选择验证范围)，恢复或合入先查[哪些结果可以复用](TESTING.md#中断与集成)。
- **查证**　先看[两批维护的结果与回退](#phase-4-后的两批维护)。#85 实站复测用匿名样本，未重测本人登录。电视扫码等亲验结论看[父单 #68 的完成记录](https://github.com/xuandyy/link-downloader/issues/68)和[原版 `6373d3c` 冻结验收](specs/04-login-subtitles.md#阶段验收与回退)，早期待验评论仅供追溯。[Phase 3](#phase-3-验收与集成) 与 M1 证据保留。

## 维护者下一步

个人日用版可直接从 Finder 打开仓库下的 `build/macos/链接解析下载器.app`，换工作树时按[构建方法](#构建独立应用)生成。只使用可信的本机临时签名副本。旧的验收包使用临时目录，登录和成品不会自动迁移。

**列表批次止于 #93。** [公开收藏夹实测](https://github.com/xuandyy/link-downloader/issues/87#issuecomment-7916240455)已从选择到下载、解码、同名保留和历史重开。维护者[亲验本人收藏夹](https://github.com/xuandyy/link-downloader/issues/92#issuecomment-7916361667)可打开目录并查看视频。匿名主页在账号检查步骤收到站点码 `-101`，本人登录后在投稿步骤收到 HTTP 412。保留 [#88](https://github.com/xuandyy/link-downloader/issues/88) 和 [#93](https://github.com/xuandyy/link-downloader/issues/93) 待验，领队待访问条件变化后补验。无需本人反复尝试。下一批由维护者另行启动，不自动进入 [Phase 5](ROADMAP.md#后续批次与停止点)。未同步上游、未公开发布。X 待 M2 实站复验。

## 使用 B 站列表

1. 粘贴一条主页、收藏夹、合集或系列链接，点「解析」。本人收藏及稍后再看需要先在「网站账号」解锁并登录 B 站，勾选「使用登录」，再主动打开「我的 B 站收藏夹」，点击一个来源才显示视频。失败时可用提示中的步骤、HTTP 状态及站点码排查，无需提供账号、链接或截图。站点拒绝访问时停止读取，仍可单独粘贴视频或指定分集。
2. 主页可点「查看其他来源」。在已读标题中搜索，全选、反选、全不选仅影响筛选结果。列表聚焦时用上下键定位，⌘↩ 切换勾选。停止读取或关闭面板保留勾选，点列表卡上的「选择视频」返回。换列表、清卡或重启会放弃原列表。
3. 核对数量、推荐档、字幕和目录。默认确认后只下载本次选择，取消「解析后下载」可逐条选档。多分集不确定时请先核对卡片，其他分集粘贴带 `?p=` 的原链接。点「查看逐项结果」区分解析失败、待受理和已加入。达到容量后可释放已处理结果再继续。已加入的任务在「下载」管理，结果不明先核对下载和历史。

[站点适配](engine/media_bili.py)复用原作者列表识别、投稿分页和来源转换。[引擎](engine/media_lists.py)保留短期游标，[窗口](Swift/Sources/LiveSession/VideoList.swift)保留选择。[批次](Swift/Sources/LiveSession/VideoBatch.swift)逐条交给原有解析与下载。未更改资料库格式。需回退时先退出并保留资料与成品，按[隔离流程](TESTING.md#独立应用联验)核对 `8afcca9` 的首轮版本，不让旧包直接接管现库。

## 使用 Phase 4 独立应用

[解析、任务与历史](#使用-phase-3-独立应用)的操作和快捷键沿用。视频下载默认匿名，跨卷交付仍不支持。点击「网站账号」，设置至少 12 个字符的独立强口令，重开或换包后首次使用账号需解锁。忘记口令只能清除全部登录后重设。专用口令保护应用账号库，同一用户下的其他程序仍能删除或回滚文件。

- **B 站**　可选「电视端扫码」或「网页扫码」，在手机上核对显示的客户端。站点决定有效期和权限，登录后重新解析以查看实际画质，按需勾选[外挂字幕](#外挂字幕怎么用)。
- **抖音、小红书等**　点「网页登录」，用本机 Chrome、Edge 或 Brave 的应用专属配置完成认证，关掉该浏览器窗口或点「我已登录，读取保存」。无法确认窗口状态时会重试。尚未检测到窗口就退出时，须手动确认或点「重新打开」。读取失败可重新打开浏览器。要放弃请在应用内取消。也可手选 Netscape Cookie 文件，核对站点再导入，原文件由自己保管。待验证表示尚未确认权限。
- **本机资料**　浏览器自己管理的独立配置保留在资料库相邻的 `.accounts/browser/`，不受应用口令加密。解锁且启用登录时才自动刷新。取消重新登录会保留原记录并暂停本站自动刷新，重新确认后恢复。快速取消后若新窗口也随之关闭，点「重新打开」重试。取消后浏览器仍可能保留本站资料，可用「清除网页登录」或「退出并清除」。B 站退出还会尝试向站点注销当前会话。
- **清除失败**　关闭独立窗口、检查曾用浏览器是否仍安装及目录权限，重试清除。若无法记录撤销，重启后旧会话可能再次可用。若浏览器已卸载，可恢复它后重试，或确认放弃所有站点后清除全部登录。归属不明的目录保留待核对。原登录任务必须匹配原身份，无法确认时请重新解析另建。

## Phase 4 候选复验

[测试方法](TESTING.md#phase-4-复验) · [首轮与历史候选](specs/04-login-subtitles.md#候选验证记录) · [最终验收](specs/04-login-subtitles.md#阶段验收与回退)。本机脱敏归档在 `build/macos/Phase4-6373d3c.zip` 与同名 `.sha256`，从 `build/macos/` 执行 `shasum -a 256 -c Phase4-6373d3c.zip.sha256`。旧版 `Phase4-814f987/` 的摘要只覆盖当时固定材料，旧进度和停工备份仅用于追溯。

### 外挂字幕怎么用

1. **下载前勾选。** 粘贴作品链接并点「解析」，选好视频画质，勾选「外挂字幕」再点「下载」。默认关闭，仅音频不带字幕。任务提交后再改开关，只影响新任务。
2. **找到字幕。** 在「下载」或「历史」中查看每种语言的结果。点已保存项旁的「定位字幕」，Finder 会显示和视频放在一起的 `.srt` 文件。例如 `课程.mp4` 对应 `课程.zh.srt`，遇到同名文件会另存为 `课程.zh (2).srt`。以「定位字幕」找到的那份为准。
3. **播放时加载。** 字幕是独立文件。播放器没自动显示时，先打开视频，再从播放器的字幕菜单手动加载刚定位的 `.srt`，选中需要的语言。可用支持外挂 SRT 的播放器，例如 [VLC](https://docs.videolan.me/vlc-user/desktop/3.0/en/basic/subtitles.html)。移动或改名时记得一起处理视频和字幕。
4. **少了一种语言时。** 优先保存中文和原语言，人工字幕优先。自动或翻译字幕须由来源提供。看每条的提示区分无可用字幕、B 站要求登录、获取失败和格式无效。已保存的视频和其他字幕仍可用。结果未知时先核对原目录，避免重复下载。

### Phase 4 亲验清单

**由领队准备和核对副本，维护者仅执行本人步骤。** 领队先核对版本、签名、隔离目录和安全复核记录，给出本次使用的应用位置。请只在确认过的隔离副本操作，保留日用版和个人资料。

1. 用获准的单条作品先匿名解析并下载。对照实际画质、媒体轨道和字幕，站点限制、缺轨与失败单列。
2. 由本人在[独立应用](#使用-phase-4-独立应用)完成口令、扫码或网页登录，关闭认证界面后再核对同一作品的授权画质和实际下载。电视端与网页扫码分列，不承诺固定有效期。
3. 复查视频可解码、分集正确、字幕文本与时间轴对应。退出重开，查看历史和定位，核实再次使用账号须解锁。仅清除本轮获准的测试资料，保留本人资料及日用库。证据不含认证材料、私密链接或个人路径。

## 使用 Phase 3 独立应用

下列文件是旧版本，切勿与 Phase 4 交替写同一资料库。旧版本位于仓库同级的 `link-downloader-acceptance/phase3/36ad1e4 本机版/链接解析下载器.app`。本机临时签名，未经公证，仅供个人使用。其他工作树可[自行构建](#构建独立应用)。同级「体验」「联验」使用独立标识和临时资料，可保留本轮受控回环样本地址，不申请系统通知。

1. 按 ⌘, 选择默认保存位置和命名方式，初始位置为系统下载目录下的「链接解析下载器」。按 ⌘L 粘贴获准的视频地址或分享文案。单项可改基名，实际封装决定扩展名，重名自动编号。批量使用模板。设置只影响新任务。
2. 按 ⌘J 管理任务。排队和传输时可暂停，合并和核验时可取消，保存时等待结果。⌘W 收窗不停止任务。⌘Q 确认退出，若未能保存，先检查空间和目录权限。引擎就绪时选「重试保存并退出」，断连时先返回窗口重启引擎，核对未完成任务。下次启动手动继续，不会自动联网重下。
3. 本机版不保存普通媒体直链，重启后需要重新粘贴原链接。部分公开作品可按编号重建来源。不能确认原选择时另建任务。无法确认服务器内容未变、已下载区间或本地材料时，会提示确认从头下载。结果未知时先打开原目录查看并使用「重新核对」，不要直接重下。下载到 100% 仍须等待核验和保存。
4. 按 ⌘Y 查看历史，核对标题、格式、缺片提示与实际路径。历史页已打开时可点「刷新」。打开或定位前会核实文件。移除记录和确认清空都保留成品与未完成的任务。

本机版在用户 Application Support 下的 `io.github.xuandyy.LinkDownloader` 中保存 SQLite 资料库和私有暂存。标题、时间和路径属于本机资料，不承诺加密或物理擦除。不导入 M1 和其他端资料。不要手工清理尚未确认的暂存或将旧快照覆盖现库。

## 重看 Phase 2C 独立应用

下列文件是旧版本，切勿与 Phase 4 交替写同一资料库。旧体验包位于仓库同级的 `link-downloader-acceptance/phase2c/1cd94b4 体验/链接解析下载器.app`。GitHub 保存源码和文档，其他工作树需[自行构建](#构建独立应用)。应用使用本机临时签名，未经公证，限个人体验。

1. 退出开发实例，冷启动独立应用。粘贴获准的公开视频网页，例如 [W3Schools HTML Video](https://www.w3schools.com/html/html5_video.asp)（[样片许可](https://commons.wikimedia.org/wiki/File:Big_Buck_Bunny_Trailer_400p.ogv#Licensing)）。选第一项原画质和保存目录，开始下载。默认保存到系统下载目录下的「链接解析下载器」子目录。
2. 关窗后从 Dock 返回原任务。等确认交付，打开成品核对内容、画面和声音，在 Finder 定位，按 ⌘Q 退出。缺片时留意不完整提示。结果未知时先核对磁盘，勿直接重试。
3. 首次主动下载才询问通知权限。拒绝后仍能下载，前台不提醒。若要复核后台提醒，在已初始化的工作树只运行 `.venv-macos/bin/python -I -B macos/tests/window_samples.py`。从 Finder 打开独立应用，下载终端给出的 `slow.mp4`。出现进度后关窗，在 45 秒内回终端输入 `release` 回车，结束时输入 `quit`。通知应隐藏媒体信息，点击只定位原任务。不要重置系统权限。

目前只支持匿名 HTTP/HTTPS 和普通无认证系统代理及其例外。依赖登录、特定浏览器模拟、认证代理、自动代理或 SOCKS 的场景可能无法使用。独立应用无法安全交付到其他卷。Phase 3 已在受理前检查目标卷，提示另选同卷目录。

## 在仓库根目录运行

以下开发命令从可信的仓库根目录执行。部署目标 macOS 13 及以上，实测 Apple Silicon。开发需要 Git、PATH 中的 `python3`、Python 3.13（含 venv 和 pip）及符合 [go.mod](../pan/go.mod) 的 Go。Mac 专项与完整检查还需 SwiftPM、XCTest、pgrep 和本机回环权限，完整检查另需 Node.js。具备上一版标签时还会核对 [Android 版本基线](../tools/android_baseline.json)。

1. 每个工作树单独运行 `./macos/bootstrap`，首次可联网，准备 Python、Go 模块和媒体工具后自动执行快速检查。不复制虚拟环境，不改原 `.venv`。只读审查无需初始化。
2. 平时用 `./macos/check`，按需单跑子组用 `./macos/check swift`、`./macos/check go` 或 `./macos/check test_<模块名>`，工程专项用 `./macos/check mac`，完整回归用 `./macos/check full`。按[测试规范](TESTING.md#按改动选择验证范围)选择范围，失败先保留[首轮记录](TESTING.md#发现变更与故障处理)。
3. [Python 依赖](../requirements.txt)按[约束](scripts/constraints.txt)安装，可用 `PIP_INDEX_URL` 或 `PIP_FIND_LINKS` 指定包源。解释器不在默认位置时设置 `PYTHON313`。环境损坏或依赖变化时用 `./macos/bootstrap --rebuild-python`，旧环境保留在 `build/macos/previous-*/.venv-macos`，Python 准备失败时自动恢复。
4. Go 模块放在每棵树的 `build/macos/go-mod`。已有完整下载缓存时可用 `GOPROXY="file://$(go env GOMODCACHE)/cache/download" ./macos/bootstrap`。检查按[正式构建标签](../tools/release_check.py)只读运行，禁下载，重建临时构建缓存。
5. 空工作树从 [Martin Riedl](https://ffmpeg.martin-riedl.de/) 获取 arm64 FFmpeg 和 ffprobe，按[固定版本和校验值](scripts/media_tools.py)核对归档、程序、编码与字幕滤镜。已有 `ffmpeg/` 和 `.exe` 链接只验证不覆盖。工具异常先用干净克隆核实，保留旧目录供回退。

## 构建独立应用

在已初始化的工作树中退出上次构建的应用，执行 `./macos/build-app`。默认产物 `build/macos/链接解析下载器.app` 使用本机版标识，启动后会访问个人应用资料根。自动验收时先按[独立应用联验](TESTING.md#独立应用联验)准备独立标识的副本，再从 Finder 冷启动该副本。按[当前签名条件](../AGENTS.md#长期开发条件)，构建脚本只对本机产物临时签名，无需管理员权限、开发者证书或修改钥匙串设置。

- [包内资源](scripts/bundle_runtime.py)需要可移动的独立 arm64 Python 3.13 和仅依赖系统库的扩展。实测使用 uv 管理的 CPython 3.13.18。外链 Homebrew 或 Python.framework 的开发环境可能无法打包。已安装合适解释器时用 `PYTHON313="/独立解释器的绝对路径/python3.13" ./macos/bootstrap --rebuild-python`。运行应用无需 uv。
- [构建入口](scripts/build_app.py)验证新包签名后，将可验证的旧应用保留在同级 `previous-*/`。位置被其他文件或链接占用时先核对。启动时清单或资源缺失请换完整副本。严重回归时先退出，保留成品和待核对材料，按[隔离流程](TESTING.md#独立应用联验)从 Finder 打开使用独立空资料根的旧版副本，勿让旧版接管新版库或未知暂存。回退时将示例的 `source_app` 改为已核实的旧包路径。

## 磁盘空间与清理

接手时用 `git worktree list` 和 `df -h .` 查看工作树及可用空间。大型构建前、并行开发和阶段收尾时，按需在相关工作树对存在的目录运行 `du -sh .venv-macos macos/Swift/.build build/macos ffmpeg`。估算新工作树、组装副本、回退版本、样本和证据的空间，临时卷或输出卷不同时分别检查。空间不足先报告，暂停大量写入。

| 对象 | 何时处理 |
|---|---|
| 本任务创建的临时样本、探针、可再生构建副本 | 任务结束先停进程，核实归属、没有其他使用者、证据已留存，再仅回收这些项目。只读任务不执行清理 |
| 已集成的临时工作树 | 领队核对提交已纳入长期分支、无人使用、工作树干净，另查未跟踪及忽略文件。确认有用材料已保留且获回收授权后，用 Git 正常移除，不强制、不连带删分支 |
| 旧环境、重复依赖、`previous-*/` | 可能仍用于构建或回退。评估用途和代价，按授权处理。`build/macos/` 混有验收证据，禁止整目录清空 |
| 必须保护 | 在用环境、未提交工作、未合并分支、隐私备份、验收原包与校验值、用户下载和归属不明的文件。不要清理系统缓存、其他项目或其他 Agent 的材料 |

大型交付报告已回收、保留及待确认项，释放量按同一口径实测，无法确认就注明。不要把目录估算值当作实际释放量。

## 架构与源码入口

从上游 Windows 和 Android 下载器复用站点能力，Mac 保留原生窗口和独立媒体引擎。先读这一条下载路径，再按工单选择下表中的入口。

1. 用户粘贴分享文案。Swift 窗口通过[媒体协议](#媒体协议与交付契约)请求常驻 Python 引擎解析。解析卡片是临时选择，提交后才有可恢复的任务。
2. Python 复用上游调度，把媒体写入私有暂存。一个任务允许多次尝试，继续时重核身份和材料。SQLite 由引擎单写，重开不会自动重放请求。
3. 收齐字节后还要合并、核验和保存。确认交付才写历史，结果不明先查成品。删除历史不删除文件。见[任务与交付决定](specs/03-design.md#技术决定-4-发布与历史)。

**从问题找入口。** 界面和协议先看前两行，恢复或文件问题看后两行。登录先看 [I2–I5](specs/04-login-subtitles.md#implementation-decisions) 和 [#70](https://github.com/xuandyy/link-downloader/issues/70)，字幕先看 I6 和 [#77](https://github.com/xuandyy/link-downloader/issues/77)。对照[测试入口](specs/04-login-subtitles.md#testing-decisions)，只读相关调用路径和用例。网盘是后续规划。

- [Swift/](Swift/) 放窗口、客户端及其 XCTest，[engine/](engine/) 放 Python 媒体引擎。
- [scripts/](scripts/) 放开发环境、检查和打包工具及依赖约束，[tests/](tests/) 放 Python 测试、回环样本和两端共用的协议示例，[specs/](specs/) 放阶段规格。

新构建的应用在 `Contents/Resources/Runtime/macos/engine/` 查找引擎。切换目录布局后重新构建客户端和应用，勿混用新旧文件。已验收的 M1 应用可照常使用，历史命令和证据按对应提交查阅。

| 路径 | 维护时关注 |
|---|---|
| [SwiftUI 与 AppKit](Swift/Sources/LiveWindow/Launcher.swift) → [窗口会话](Swift/Sources/LiveSession/WindowSession.swift) → [Swift 客户端](Swift/Sources/MediaClient/MediaClient.swift) | 独立应用从 `Contents/Resources/Runtime` 启动，开发窗口使用工作树。一次会话共用引擎和队列。[通知](Swift/Sources/LiveWindow/DownloadNotifications.swift)只传本次会话的任务标识与状态 |
| [Python 协议](engine/media_engine.py) → [匿名环境](engine/media_core.py) → [下载适配](engine/media_download.py) | 导入配置前隔离资料与标准流。复用上游[解析](../app/core/parser.py)、选轨和[调度](../app/core/manager.py)。新操作取[代理快照](engine/media_proxy.py)，在途重试沿用原配置，[重定向逐跳判断](engine/media_requests.py) |
| [直链](engine/media_transfer.py)和[分片](engine/media_fragments.py) → [工具进程组](engine/media_process.py) → [成品核验](engine/media_validation.py) → [排他交付](engine/media_storage.py) | 等待写入者退出，核实独立副本的摘要和全部预期音视频轨，向原选目录发布，重名编号。资料根下的 `.vd-media` 可同时保留分段、完成流与独立核验副本。旧协议使用临时区 |
| [资料库与偏好](engine/media_library.py) → [任务和历史](engine/media_jobs.py) → [选择依据](engine/media_selection.py)与[停稳清单](engine/media_workspace.py) | 启动参数指定资料根，单写者互斥。受理、意图与回执分开落盘。旧尝试不能覆盖当前任务，停稳后才可复用，未知结果须核对。窗口入口见[任务](Swift/Sources/LiveSession/Jobs.swift)和[历史](Swift/Sources/LiveSession/History.swift) |
| [账号与撤销](Swift/Sources/LiveSession/SiteAccounts.swift) → [专用口令](Swift/Sources/LiveSession/CredentialVault.swift) → [认证桥接](Swift/Sources/LiveSession/AuthBridge.swift) → [认证与独立浏览器适配](engine/mac_auth.py) / [mac_browser.py](engine/mac_browser.py) → [私有通道](Swift/Sources/MediaClient/PrivateChannel.swift) → [逐跳授权](engine/media_access.py) | 账号由 Swift 专用口令库管理。B 站电视/网页扫码与自动续期、抖音/小红书/X 独立配置目录 Chromium 登录与 20 分钟静默刷新经 `AuthBridge.swift` 调用 `mac_auth.py` / `mac_browser.py` 复用上游模块（零修改 `app/`）。只在解锁且匹配原站时按需交给当前引擎，旧操作不能覆盖新会话，退出或断连作废未完成的登录，不把账号值放进任务、错误提示或日志 |
| [字幕处理](engine/media_subtitles.py) → [存储与回执](engine/media_storage.py) → [定位](Swift/Sources/LiveSession/Subtitles.swift) | 先核对所选集与语言，再按实际视频基名排他交付。视频、每份 SRT 各有结果。中断后按已有意图核对，不重放未知写入 |
| 后续网盘 | 参考[上游宿主](../app/task_events.py)与 [Android 解析对象](../android/app/src/main/python/parse_results.py)。网盘规划由 Swift 直连 [Go 协议](../pan/protocol.json)。[Darwin 共享补丁](UPSTREAM.md#共享源码修改清单)保护 Go 改名，Python 媒体另验 |

## 重看 Phase 2B 真实窗口

以下沿用 2B 样本。当前窗口增加了任务恢复、历史和设置，精确复现旧版请查[历史记录](#phase-2b-候选核验)。

在已初始化的工作树开两个终端。先运行 `.venv-macos/bin/python -I -B macos/tests/window_samples.py`，再在另一终端启动开发窗口。保存临时目录路径，体验结束退出窗口后按[清理规则](#磁盘空间与清理)核对。开发窗口不申请系统通知。

```sh
sample_dir=$(mktemp -d) &&
printf '%s\n' "$sample_dir" &&
swift run --package-path macos/Swift live-window --downloads-folder "$sample_dir"
```

- `--downloads-folder` 指定已有的绝对父目录，窗口在其下使用「链接解析下载器」子目录。当前开发版同时使用其下的 `.vd-development` 资料根。省略参数则以系统下载目录作父目录，开发资料根每次启动随机分配。复验跨重启必须使用同一隔离目录。
- 粘贴样本终端给出的 `multi.html` 网址，点「全部下载」，核对两秒测试图和三秒青绿色画面。清卡后按 ⌘J 查看任务，按 ⌘Y 查看已交付历史。
- 按 ⌘L 解析 `manifest.mpd`，分别下载推荐画质和仅音频。选「再下载一份」检查编号且原件未覆盖。试听可用 Finder 空格预览，Apple Music 打开音频可能加入资料库。`sample.m3u8` 应提示缺一片、约一秒。
- 下载 `slow.mp4`，按 ⌘Q 选「返回」，⌘W 收窗。在样本终端输入 `release` 回车放行，点 Dock 恢复。重开样本服务后用新网址另试取消，等到「已取消」。输入 `quit` 结束服务。

## 重看 Phase 2A 模拟窗口

仅需 SwiftPM 和系统框架。运行 `swift run --package-path macos/Swift demo-window`，按[冻结步骤](specs/02a-window.md)体验。只用虚构状态，不启动引擎或外部工具，不访问网络、用户文件、历史、剪贴板或凭据，不保存任务。

## 媒体客户端工程验证

以下步骤会启动真实进程，仅用于获准的引擎验证。用临时目录和回环样本，核对终态、磁盘成品、音轨、取消及进程退出。前两条构建并验证自动握手与关机，第三条复走 Phase 1 代表用例。

```sh
swift build --package-path macos/Swift --product media-cli
macos/Swift/.build/debug/media-cli </dev/null
.venv-macos/bin/python -B -m unittest -v macos.tests.test_media_cli.CLITest.test_single_file macos.tests.test_media_selection.SelectionTest.test_dash_audio_then_video macos.tests.test_media_fragments.FragmentTest.test_missing_middle macos.tests.test_media_concurrency
```

以下 CLI 示例使用未协商持久任务的会话。交互时去掉 `</dev/null`。从[协议样例](tests/media_protocol.json)中只取所需的 `request` 对象，每行发一个 JSON，替换为本机样本地址、实际返回的编号和可写的绝对目录。CLI 自动使用 17、23 握手与关机。直接运行 `.venv-macos/bin/python -I -B macos/engine/media_engine.py` 则先发 `hello`。

1. `parse` 每次一链，等 `item` 和 `parse_end`。用同一结果的 `resultId` 和 `formatId` 提交 `download`，按 `taskId` 跟踪，清卡可 `release`。
2. 进度到顶仍须等 `delivered` 并使用回执路径。显示 `missingFragments` 和可用的 `missingSeconds`。`cancel` 受理后仍须等终态。归属变化或 `unknown_outcome` 保留现场，断连后只对未确认项按未知处理，禁止自动重放。
3. 等任务结束再关闭输入，提前关闭会停止在途工作。升级上游或 `yt-dlp` 时按[适配清单](UPSTREAM.md#媒体引擎适配复核)复验。

### 媒体协议与交付契约

[Swift 客户端](Swift/Sources/MediaClient/MediaClient.swift)与 [Python 引擎](engine/media_engine.py)通过标准输入输出传输 UTF-8 单行 JSON。每个请求用整数 `id` 关联一次回复。解析、封面和下载另有异步事件。两端共用[协议样例](tests/media_protocol.json)，含核对目录与成品的 `downloadVerified`。

| 操作 | 请求、事件与限制 |
|---|---|
| 建立和结束会话 | 引擎自检匿名状态，在 `hello` 回复中报告 `major: 1`、能力列表和 `credentials: false`。Swift 校验主版本并解码能力列表。首次握手限 30 秒，普通命令写完后等回复限 10 秒。输入结束或 `shutdown` 会停止在途工作，客户端核实解析和下载终态及引擎退出后才确认关机 |
| 提取、解析与释放 | `resolve` 从分享文本提取单个 HTTP/HTTPS 网址。`parse` 依次发出 `item` 和 `parse_end`，解析限 90 秒。最多保留 64 项，`release` 释放短期选择。清卡不取消已提交任务，选择过期后须重新解析 |
| B 站列表 | 具备 `videoListsV1` 时由 `resolve` 判断来源，`videoList` 异步返回 `list_items` 和一次 `list_end`，每次限 60 秒。窗口收到完整页才发 `confirmList` 推进游标。关面板用 `stopList`，清卡同时释放句柄。列表不写入历史 |
| 请求封面 | `cover` 受理后返回同名事件。`data` 是原图最多 512 KiB 的 Base64 文本，获取失败时为 `null` |
| 下载与取消 | `download` 提交选择，窗口以十进制字符串传入 `directoryDevice` 和 `directoryInode`。最多 [32 个未结束任务](engine/media_download.py)，包含排队项。[调度器](../app/core/manager.py)默认使用 [3 个下载槽](../app/config.py)。`cancel` 按 `taskId` 请求取消 |
| 进度和交付 | `task` 事件用 `taskId` 关联。`progress` 可附阶段、已下载及总字节数、字节每秒、剩余秒数和后处理进度。旧会话终态为 `delivered`、`failed` 或 `cancelled`。交付回执含 `path`、`identity`（设备、inode、大小、纳秒级修改和状态变更时间）、Base64 编码的 `sha256`。缺片另报数量和可估算的时长 |

**持久会话扩展。** 窗口启动时传入 `--library` 和绝对路径。`hello` 返回 `jobsV1` 后显式发送 `openLibrary`，失败时提示用户，不接管损坏或更高版本的资料。未协商会话沿用上表。详见[协议样例](tests/media_protocol.json)。

- `settings` 读取或按版本更新偏好。首次 `download` 附唯一 `operationId` 和可选 `basename`。持久受理后返回 `jobId`、当前 `taskId`、`version`。同任务继续或重试会更换尝试号，旧版本被拒绝。
- `pause`、`cancel` 对活动任务还要核对尝试号。收到 `paused` 才表示该次尝试停稳并保存。`continue`、`retry` 可按需附原链接、目录或显式同意重取的 `fromStart`。未决交付使用 `reconcile`。保存失败时 `shutdown` 返回受影响任务并允许重试保存。
- `jobs` 与 `history` 按游标分页。`removeHistory` 和 `clearHistory` 移除可见记录，保留必要防重标识。已暂停任务和历史不占用活动任务名额。

**Phase 4 扩展。** `credentials: false` 表示上游凭据后端保持关闭。仅协商 `sessionGrantsV1` 后通过单独的本机套接字交付登录，单帧小于 256 KiB。普通 `parse` 和授权任务的 `continue`、`retry` 只附随机 `accessRevision`，授权恢复还须匹配持久化的非秘密身份。旧会话保持匿名。`subtitlesV1` 允许 `download` 附布尔 `subtitles`，缺省关闭。`subtitleResults` 按轨带回语言、类型、结果和已确认的文件回执。

普通任务单帧最多 1 MiB。引擎拒绝重复键、非有限浮点数、超深嵌套与孤立代理字符，合并同一任务的进度，待发队列最多 256 条，单帧写入限 3 秒。受理上限返回 `busy`。跨卷返回 `cross_device`，空间不足返回 `insufficient_space`。遇到 `ownership_changed` 或 `unknown_outcome` 先核对现场。详见[错误提示](Swift/Sources/LiveSession/Downloads.swift)、[文件边界 B1–B3](specs/01-file-safety-draft.md#已确认的文件安全边界)和[缺片及解码决定 D2、D6](specs/01-file-safety-draft.md#已确认的媒体交付决定)。

## 当前验证基线

### 复用整理

维护者授权独立维护批次，分步提交、独审与完整回归通过后合入并推送个人分支，只清理本批临时产物。未开新单、未替换日用包。回退可在独立目录用 `ae6bdd2` 与空资料验证，保留原任务和成品。按提交撤销时先撤 Mac 调用，再撤共享的 `9d10b75`。

- **复用与差异。** [媒体解析](engine/media_core.py) 调用原作者 `Parser._make`，保留无标题时隐藏网址和过滤不支持格式。[字幕](engine/media_subtitles.py) 接回 `pick_subtitles`，保留人工优先、普通中文自动轨、标签和来源去重。下载中刷新与重启恢复共用选轨字段，保留旧记录顺序与不同的地址核对。恢复副本不再计算会被丢弃的摘要，仍逐段回读。分片和直链见[实测](UPSTREAM.md#直链传输复用实测)。
- **账号。** 媒体与认证辅助进程共用系统代理选择。回环测试发现环境例外干扰显式代理，改后按实际主机选路。首次保存的 Swift 只读请求和 Python 复查续期职责不同，用 [13 组虚构响应](tests/bili_nav.json) 固定相同判定。独审发现异常会员资料及未登录响应可能影响续期判定、同名字幕可能丢失原语言轨，已复现、修订并复核。
- **实包。** 隔离签名应用的真实引擎配合发布构建的窗口会话完成双解析、选档、下载、历史重开及音视频完整解码。B 站两条 360p 样本约 82 秒及 60 秒，分别缺字幕、要求登录；抖音 576p 约 229 秒，缺字幕。受控应用引擎另验 SRT 正文、同名保留和重开。第一次脚本误用仅对过期卡片生效的重新解析，改用清卡后再次解析。临时路径重复斜杠导致首个历史无法显示，`1ae6e53` 统一任务、历史和字幕的目录判断，复验两份原资料均可重开。未操作私人账号，未实测真实代理、小红书和 X 本轮下载、完整图形界面或最低系统版本。

- **验证与清理。** 传输专项首轮因误去掉逐轨核验仍用的 Counter 失败 8 项，恢复后 27 项通过。认证、传输与恢复、窗口与字幕分别独审，修订后增量独审及交接检查通过。完整检查从 `e6134cd` 启动，522.38 秒通过，Swift 187、Mac Python 348、上游 Python 677、Go vet 及 15 包，跳过 7 项 Windows 专属，未超时。完整检查的 Swift 组结束后发现上述重复斜杠问题，仅修改 Swift 并在 `1ae6e53` 补跑 `./macos/check swift`，188 项通过。保留本机 `build/macos/reuse-CoZNhC/` 的对照探针和脱敏日志，临时应用、样本及本次 Swift 编译输出已回收。

### Phase 4 后的两批维护

2026-12-21，[#85](https://github.com/xuandyy/link-downloader/issues/85) 包括 `6bcb961` 与 `75ab82e`。保留原资料格式、取消换号时的暂停刷新、独立认证、文件内容核验和有界通信。未修改共享源码。原有文件名与历史不迁移。

- **下载与历史。** 普通问句、Q&A 和常见英文主题词保留在新文件名和历史中。网址、凭据字段、等号、长标识等仍会保守隐藏。首次受理在已有锁内安装下载钩子。字幕按轨区分已授权请求的登录失效、权限受限与普通失败。按任务和路径分别核验视频与字幕，移除记录仍取消整行核验。清卡只隐藏旧批次汇总，未受理项仍防重。
- **账号。** 展示摘要一次读取口令库，逐站检查撤销与记录。授权另行核对。解析与恢复共用授权准备，断连不再误报过期。电视、网页扫码都经随包的上游认证实现。独立浏览器已确认可见时每 15 轮约 12 秒复核进程归属，窗口消失立即复核，探测失败不自动保存。未测整机能耗。
- **取舍。** 本机受控 Requests 探针拦截发送，模拟 macOS 系统代理，B 站续期、复查、退出均选中代理。无需改上游。未验真实代理或自动代理配置，空代理表不能证明离线隔离。AppKit 探针中，主队列回调内运行同步弹窗 12 秒期间，后台同步投递完成 0 次，普通计时器触发时完成 115 次。重名和保存失败重试改用不阻塞主队列的窗口弹窗，保留引擎限流。未证实普通退出确认会导致断连。
- **独审与复测。** agy 提供早期反例，正式复核超时，由未参与实现的独立审查者复核源码和测试。带引号或复合凭据字段漏筛、取消恢复时丢掉已轮换的登录、浏览器更换进程首帧尚不可见就误读，均先以虚构样本复现，再修复并通过增量独审。详见[标题](tests/test_media_library.py)、[续期](Swift/Tests/LiveSessionTests/GrantTests.swift)、[网页登录](Swift/Tests/LiveWindowTests/SiteLoginTests.swift)与[复验方法](TESTING.md#phase-4-复验)。
- **实包。** 换包探针十项通过。领队在独立标识的临时签名副本验证虚构口令设置、锁定和自动聚焦。匿名批量下载含问号的标题，再另存一份，原件保留。两份视频完全解码，中文 SRT 各 40 字节，150–900 毫秒显示「你好」。复验清卡后新卡不显示旧汇总、历史定位字幕及侧栏返回下载。未专项测长列表滚动。包内引擎匿名双解析、实际下载并完整解码 B 站第十集 360p（6 档匹配、字幕需登录）和抖音 576p。首轮两条小红书公开短链跳转 404，未取得笔记。未使用个人资料，真实扫码、换号、长期续期、授权画质和 X 实站未重测。
- **回归与集成。** 首轮完整检查 507.83 秒通过。独审修订后在 `75ab82e` 运行 `GOMAXPROCS=3 nice -n 10 ./macos/check full`，Swift 171 项、Mac Python 318 项、上游 Python 674 项通过，仅跳过 Windows 专属 7 项。按维护者要求在 Go vet 时中断，退出 130。恢复后核对产品和测试未变，`GOMAXPROCS=3 nice -n 10 ./macos/check go` 用时 138.10 秒，Go vet 和 15 个包均通过。同一版本分两次完成全部检查，独立接手检查通过。
- **本机保留项。** 验证日志在 `build/macos/maintenance-85/`，日用包与维护前 `build/macos/previous-35nnkxxm/` 内的回退包均已验签。已回收两份隔离应用及虚构资料、样本、中间包和本轮 Swift 编译产物。清理前后按 `du -sk` 计，隔离副本及中间包等从 592840 KiB 降至 0，Swift 构建目录从 397596 KiB 降至 232 KiB。未测 APFS 实际释放量。
- **回退。** 按[隔离流程](#构建独立应用)保留新资料、成品与待核对文件。需要时用保留的维护前应用在独立空资料根复验。源码按授权依次撤销 `75ab82e`、`6bcb961`，原问题随之恢复。原阶段冻结证据不变。

### Phase 4 验收与集成

[阶段证据与回退](specs/04-login-subtitles.md#阶段验收与回退) · [完整回归和整包](https://github.com/xuandyy/link-downloader/issues/83) · [集成与远端核对](https://github.com/xuandyy/link-downloader/issues/84)。日用版使用个人资料根，验收副本与其分离。

### 测试提速与覆盖复核

2026-12-20，Phase 3 后的工程维护。`92b4018` 稳定了 [Go 限速测试](UPSTREAM.md#go-限速测试)，`d1047e6` 缩短了 [Python 测试服务器关闭等待](UPSTREAM.md#python-测试服务器关闭轮询)。`26aaa73` 为 Swift 客户端和 Python 引擎加入可控时钟等测试接口。此次只补测试和检查登记，未重建或替换日用应用。

- **覆盖。** `6aedb8b` 保留虚拟时钟边界测试，补回真实管道堵写、退出应答后进程滞留和诊断隔离检查。解析超时漏发结束事件会立即失败。续传原测试在进度丢失、稀疏文件仅存 448 KiB 时仍能通过。现在先等已下载量超过 768 KiB，再核对已存区间、重启后的补传请求和成品。
- **完整回归。** `6aedb8b` 执行 `GOMAXPROCS=4 nice -n 10 ./macos/check full`，442.42 秒通过。Swift 105 项、Mac Python 248 项、上游 Python 674 项、Go vet 和 15 个包通过。仅跳过 7 项 Windows 专属测试。较[阶段验收复跑](#phase-3-验收与集成)少约 130 秒，其中上游核心离线套件从 145.49 秒降至 72.63 秒。两轮运行条件有差异，耗时仅供参考。
- **复核与增量。** agy 只读审查超时，由独立 Codex 审查者复核。`08d6c2d` 按意见让续传测试等待进度的所有读取共用 5 秒期限。复测 `./macos/check test_media_library test_bundle_runtime`，36 项通过，47.07 秒。注入漏报、虚报、重复进度和丢失解析结束事件均能检出。本机记录在 `build/macos/timing-coverage-G7VPZOTn/`。如需回退这轮测试修复，按授权依次撤销 `08d6c2d`、`6aedb8b`，原覆盖缺口会重现，应用和任务数据不受影响。

### Phase 3 验收与集成

2026-12-20，Apple M5、16 GiB、macOS 26.6.2。按[原始批准](https://github.com/xuandyy/link-downloader/blob/6265e745ce0415076954fa1885648a2cf93529a3/macos/specs/03-review.md)和[后续委托](specs/03-review.md#验收人变更)，领队验收独立应用 `36ad1e4` 通过。`1cf47e7` 只修正网络测试夹具，已快进合入并推送到个人 `codex/macos`。[规格冻结与实机证据](specs/03-tasks.md#验收记录) · [独立应用联验](https://github.com/xuandyy/link-downloader/issues/66) · [阶段收尾](https://github.com/xuandyy/link-downloader/issues/67)

- **实机与未验项**　包约 191 MiB。联验轮从 Finder 发出打开操作到可读取首窗约 0.84 秒，含工具耗时，此时引擎仍在启动。重开约 36 秒时应用与引擎的 RSS 分别为 118416、106240 KiB，未测峰值。独立标识的验收副本与本机版使用相同运行资源。真实流程走通原生选目录、改名、暂停退出、手动续传、历史定位、同名另存和清空后保留两份文件。移包复测 11 项通过。B 站、抖音各一条匿名样本返回 7、4 个格式，小红书一条提链后解析失败，原因未确定。三站均未下载，另用开放许可样片验证下载和播放画面。真实系统通知、默认播放器内播放、个人资料根、实体外置盘和 macOS 13 实机未验。
- **回归与独审**　首次完整回归仅网络测试用空请求对象失败。换用实际请求并增加 HEAD 探测范围断言，原错误断言保留。候选复跑 572.73 秒通过。合入后首轮 570.64 秒，仅下述 Go 限速用例失败。原样复跑 572.41 秒通过，覆盖 Swift 104 项、Mac Python 245 项、上游 Python 674 项、Go vet 及 15 个包。仅跳过 7 项 Windows 专属测试。agy 只读审查设计和开发片段，后续调用超时，由未参与实现的独立审查者复核稳定候选和增量。换源、过早清理旧材料、退出超时误取消、写入失败误报等反例均已修复并复测。
- **取舍**　同址直链通过 HEAD 和强 ETag 确认资源，按已核实区间补缺。网页重新解析和重定向可能有额外流量。单完整区间复用回读摘要，保留独立核验副本。短测未证实限制解码并行度有整体收益。相同幅度的轨尾差和真实截短无法可靠区分，继续严格逐轨解码。外置卷继续提前拒绝。新证据足以区分安全条件时再评估。
- **上游**　[独立克隆演练](https://github.com/xuandyy/link-downloader/issues/49)从 `e679a19` 试合并原作者 `7d517bf`，无冲突，已回退。试前复测和试后完整回归通过。试前和合入后均复现同一项间歇性限速失败，网盘代码与阶段前一致。
- **Go 限速测试**　原回环用例假定每段末次读取不超过 256 KiB，默认缓冲实际允许 1 MiB。实测曾在 0.863 秒和 1.071 秒结束，改成 1 秒仍会偶发失败。按维护者后续要求，[仅测试改用虚拟时钟](UPSTREAM.md#go-限速测试)。两组均保留 1.2–4 秒断言，并核对总额度、首轮等待和末段欠账。12 轮两组用例均通过，每轮实际用时 0.03–0.06 秒，不含构建启动。对 5 种错误的隔离注入均能报错。真实多连接回环与文件校验保留。该测试增量通过独立复核，`./macos/check go` 复验 Go vet 和 15 包通过，耗时 135.67 秒。接入网盘前仍应区分持续速率和短文件收尾行为。
- **证据与回退**　在本机 `build/macos` 下执行 `shasum -a 256 -c Phase3-1cf47e7.zip.sha256`。正式归档保留首败、复测、独审结论、样本请求区间、成品核对和清理记录。严重回归先退出，保留 Phase 3 资料根、成品和待核对材料，可用 [M1 原包](#重看-phase-2c-独立应用)处理新任务。旧版不能接管 Phase 3 暂存，禁止用旧快照覆盖新资料。

### 第二批日用体验与性能评估

2026-12-20，维护者验收调查结果。基线 `e679a19`，Apple M5、16 GiB。归档核对通过，快速检查 168 项和专项 60 项为调查时记录。未改产品、未重跑完整回归，未验新版 Finder 包。原有严格解码、缺片提示和文件保护继续有效。

- 10 分钟 4K 样本严格核验 32.51–35.21 秒，回环下载首次到 100% 后约 36 秒才确认交付。抽检漏过已知坏包。两部原片分别观察到约 0.400、0.388 秒轨尾差导致拒绝，不能据此认定均为误判。未连续测温。
- 普通直链原型在约 136 MB 样本上把峰值从 3 份降至 2 份，未覆盖全部重试与中断路径。APFS 映像有条件可行，exFAT 映像缺少所需能力，未验实体盘。B 站、抖音各一条匿名解析成功，小红书、X 各一条失败，均未下载站点内容。
- 本地证据用 `build/macos/batch2-e679a19-Riv5HIBW-r2.zip` 和同名 `.zip.sha256`。在 `build/macos` 下运行 `shasum -a 256 -c batch2-e679a19-Riv5HIBW-r2.zip.sha256`。解压目录仍名为 `batch2-e679a19-Riv5HIBW`。从仓库根运行 `.venv-macos/bin/python -I -B build/macos/batch2-e679a19-Riv5HIBW/verify.py` 核对记录。早期无 `-r2` 的包未包含站点偏好修订。

### 第一批工程整理

2026-12-20，接续 [M1](https://github.com/xuandyy/link-downloader/issues/27) 和[文档治理](https://github.com/xuandyy/link-downloader/issues/20)。候选 `37ebca9` 独立复核通过，已快进合入。回退可在独立工作树对照 `2a2fc59`。未改动上游共享代码、存储格式或验收原包。

- **日用行为**　清卡或过期后，即使失败稍后才到也不再给出无效重试。受理下载前检查跨卷，发布时仍处理跨卷错误。响应长度异常时拒绝交付，单格式媒体补回编码和码率。[共享样例](tests/media_protocol.json)覆盖封面、进度、目录与成品身份和摘要。回环与模拟测试未覆盖真实外置卷、长视频、新版 Finder 体验或新增公网场景。
- **完整回归**　`./macos/check full` 复跑用时 492.18 秒。Swift 75 项、Mac Python 200 项、上游 Python 674 项、Go vet 和 15 个包通过，仅跳过 7 项 Windows 专属用例。检查器自身 28 项用时 10.75 秒，保留 Python 136 项和 Swift 29 项关键登记。合入后快速检查 168 项通过（12.90 秒），另跑检查器、网络、存储及窗口协议 70 项通过（26.18 秒）。
- **Go 首败**　`0c7128e` 首轮完整回归 492.11 秒，仅 [TestRateLimit](../pan/internal/engine/download_test.go) 失败，未记录具体断言。按正式构建标签单跑 5 次中 1 次为 1.057 秒，低于 1.2 秒下限。所在包复测通过，原基线单跑 12 次通过。本批 `pan/` 与原基线一致，未放宽断言。检查器现可记录脱敏的限速断言耗时。临时副本观测到末次读取可能超过测试假设的 256 KiB，未确定首败原因。后续若再现或接入网盘前由领队复核[分段结束时的限速行为](../pan/internal/engine/download.go)。本机日志在 `build/macos/batch1-0c7128e-iRSPv4/` 和 `build/macos/batch1-37ebca9-4k90T6/`。

### Phase 2C 验收与集成

**2026-12-20，维护者确认 [M1 整体验收通过](specs/02-m1.md#phase-2c-验收记录)。** [C05](https://github.com/xuandyy/link-downloader/issues/47) 验收对象为 `1cd94b4` 的独立应用，连同交接文档以 `0212048` 快进合入。维护者未逐项反馈所用网页、通知权限、后台投递、点击定位或 Dock 操作，这些细项未单独记为通过。

合入后首次完整回归 545.18 秒通过，Swift 70 项、Mac Python 188 项、上游 Python 674 项、Go vet 和 15 包通过，仅跳过 7 项 Windows 专用用例。重建包签名、合并及解码通过，样本输出逐字节一致，包本身存在差异。见[集成、差异与回退记录](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#phase-2c-验收与集成)。

本机在 `build/macos/phase2c/` 运行 `shasum -a 256 -c Phase2C.zip.sha256` 校验正式证据包。备份与验收应用分别保存在仓库同级 `link-downloader-acceptance/phase2c/` 及其体验目录中。严重回归可在独立工作树对照集成前的 `1c7ee62`，保留用户文件及未确认材料。

### Phase 2C 候选核验

Apple M5、macOS 26.6.2 上从 Finder 启动并解析真实网页，Swift 客户端用同一包内资源下载首项并解码。独立标识副本验证本机合并、并发取消、关窗恢复与退出。受控通知测试不能证明真实投递。缺件弹窗及退出按钮未核实，未新增 B 站、长视频、真实外置卷、其他机型或 macOS 13 实机结论。见[候选数据、独审与未验项](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#phase-2c-候选核验)。

### M1 复盘

Swift 管交互，Python 管媒体队列。按任务号取消并等停止确认，可让另一项继续下载。解释器与工具随包换来独立启动，代价是体积和首次加载时间，只有首次握手延长到 30 秒。短期选择编号不能直接恢复历史任务。保留[完整复盘](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#m1-复盘)和[后续取舍](ROADMAP.md#逐步降低对上游的依赖)。

## 历史验收与复验入口

早期审查和 HTML 草图只供追溯，分别用 `git show 2a2fc59:docs/macos-review/README.md` 和 `git show 2a2fc59:macos/specs/02a-window.html` 查阅。以下链接固定在 M1 交接提交。离线可用 `git show 39814f0:macos/README.md` 查看原记录。历史结论仅适用于当时的版本。

### 交付与缺片复验

2B 后修复发布清单为空时误报可重试、变长 HLS 缺口误判。按实际回执与逐轨缺口核验，保留 [D2、D6](specs/01-file-safety-draft.md#已确认的媒体交付决定)。见[八项回归、首败与完整复测](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#交付与缺片复验)。

### Phase 2B 候选核验

`d49b562` 修复音频重开误判，维护者确认音画、定位及 Dock 恢复。[冻结规格](specs/02-m1.md#phase-2b-验收记录)与[首败、复跑、独审及归档](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#phase-2b-候选核验)保留 Go 限速测试首败原因未定、退出探测修复及实测边界。

### Phase 1 引擎重验

以 [`483414e` 重验](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#phase-1-引擎重验)为准。11 项阻塞均解决，R14 集成与 R15 独立重验通过，原 95 条要求中 94 条通过、1 条条件未触发。文件交付与严格解码继续遵循[冻结决定](specs/01-file-safety-draft.md)。

### Phase 2A 模拟窗口

[维护者验收](specs/02a-window.md#验收记录)仅覆盖模拟交互与隔离。[首败与 Go 复测](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#phase-2a-模拟窗口)不能代替真实引擎验收。

### Phase 1 早期验收

独审已推翻 [`591e44d` 早期通过结论](https://github.com/xuandyy/link-downloader/blob/39814f0ce646b4106e2674c3705d62cdc1e6b0f7/macos/README.md#phase-1-早期验收)。接手请看[正式重验](#phase-1-引擎重验)。
