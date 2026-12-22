# 个人 Mac 版开发手册

## 当前交接

- **本机日用包**　从 Finder 打开仓库的 `build/macos/链接解析下载器.app`。保留版本 `41dfded`，仅供本机使用。更新源码不会自动换包。当前原作者基线为 v2.9.2（`3347acc`）。
- **源码进度**　下载与交付精简版 `3d19a60` 已在本机独立标识的验收包验证。保留 Swift 原生窗口、任务库和专用口令。止于本轮维护，不自动换包、同步上游、发布或进入 Phase 5。下一批由维护者决定。
- **B 站列表**　[公开收藏夹](https://github.com/xuandyy/link-downloader/issues/87#issuecomment-7916240455)已验证到成品，[本人收藏夹](https://github.com/xuandyy/link-downloader/issues/92#issuecomment-7916361667)已由维护者确认目录和条目。主页匿名账号检查返回 `-101`，登录后投稿请求返回 HTTP 412。领队待访问条件变化再补验 [#88](https://github.com/xuandyy/link-downloader/issues/88) 和 [#93](https://github.com/xuandyy/link-downloader/issues/93)，无需本人反复尝试。X 待 M2 实站复验。
- **接手**　先查[架构与源码入口](#架构与源码入口)，按[测试规范](TESTING.md)验证受影响路径。工作状态、依赖和实测结论查[个人工单](https://github.com/xuandyy/link-downloader/issues)。[旧手册与验收证据](https://github.com/xuandyy/link-downloader/blob/2a45a9c287bdb6b2f858282d6cadce6997ce50cd/macos/README.md#当前验证基线)和[各阶段规格](https://github.com/xuandyy/link-downloader/tree/2a45a9c287bdb6b2f858282d6cadce6997ce50cd/macos/specs)仅供追溯，阶段授权和旧实现限制不自动延续。

**本轮验证**　两条 B 站公开视频和一条抖音视频经发布构建的窗口会话连接隔离包，完成双解析、选档、下载、完整音视频解码和历史重开。字幕分别为无轨或需登录，受控样本另验 SRT 与同名保留。实包冷启、重开、断点恢复及模拟第二次暂停时提交中断已验。未操作私人账号，未重验小红书和 X 实站、外置盘或手动点击全流程。证据保留在本机 `build/macos/lighter-MWvuJb/`，必要时可用 `2a45a9c` 在隔离目录回退，保留原资料与成品。

首轮完整检查发现 5 项失败，涉及拒绝与过期处理、文件换入错误归类。修订后区分明确拒绝和地址过期，保留选档核对与旧断点。按独审意见补验空音轨、分片内部截断、稀疏复制和写库中断。最终独审及增量复核通过。`3d19a60` 完整回归 519.63 秒，Swift 188、Mac Python 353、上游 Python 678、Go vet 及 15 包通过，7 项 Windows 专属跳过，无超时。

## 下载、恢复与历史

1. 按 ⌘L 粘贴一个获准的 HTTP/HTTPS 地址、单链接分享文案或 B 站 BV 号，点「解析」。每项结果可选推荐档、其他画质或仅音频。选择过期后重新解析。清空卡片保留已受理的任务。
2. 按 ⌘, 设置默认目录及命名方式。初始目录是系统下载目录下的「链接解析下载器」。单项可改基名，实际封装决定扩展名，重名自动编号。设置只影响新任务。当前源码和日用包实际支持与资料库同卷的目录。其他卷需另验，遇到保存位置不可用时改选目录。
3. 按 ⌘J 查看任务。可同时下载不同格式，排队或传输时可暂停，取消要等最终结果。下载到 100% 后仍可能在合并、核验或保存。有限缺片时留意不完整提示。⌘W 收窗后任务继续，可从 Dock 返回。通知需首次主动下载时授权，拒绝不影响下载。
4. ⌘Q 退出时可返回窗口处理任务。保存失败先检查空间和目录权限，再选「重试保存并退出」。断连时重启引擎，核对任务。重开后手动继续，普通直链需再粘贴。作品、分集或档位无法确认时另建任务，不能可靠续传时确认后从头下载。
5. 交付结果未知时先查原目录并用「重新核对」，避免重复下载。按 ⌘Y 查看历史，打开或在 Finder 定位已交付的文件。移除和清空历史都保留成品与未完成任务。

源码版日常用 ffprobe 抽查媒体包、格式和轨道，必要轨道在样本中缺失时单独核对。轻量检查可能漏掉局部坏帧和轻微尾损。合并要求工具报告成功，允许跳过的有限缺片会明确标为不完整。

本机版在 Application Support 下的 `io.github.xuandyy.LinkDownloader` 保存 SQLite 资料库和私有暂存。标题、时间和路径属于本机资料，不承诺加密或物理擦除。勿将旧快照覆盖现库或手工删除尚待核对的材料。支持普通无认证系统 HTTP/HTTPS 代理及其例外，自动代理、认证代理和 SOCKS 可能无法使用。

## 使用 B 站列表

1. 粘贴一条主页、收藏夹、合集或系列链接，点「解析」。本人收藏及稍后再看需要先在「网站账号」解锁并登录 B 站，勾选「使用登录」，再主动打开「我的 B 站收藏夹」，点击一个来源才显示视频。失败时可用提示中的步骤、HTTP 状态及站点码排查，无需提供账号、链接或截图。站点拒绝访问时停止读取，仍可单独粘贴视频或指定分集。
2. 主页可点「查看其他来源」。在已读标题中搜索，全选、反选、全不选仅影响筛选结果。列表聚焦时用上下键定位，⌘↩ 切换勾选。停止读取或关闭面板保留勾选，点列表卡上的「选择视频」返回。换列表、清卡或重启会放弃原列表。
3. 核对数量、推荐档、字幕和目录。默认确认后只下载本次选择，取消「解析后下载」可逐条选档。多分集不确定时请先核对卡片，其他分集粘贴带 `?p=` 的原链接。点「查看逐项结果」区分解析失败、待受理和已加入。达到容量后可释放已处理结果再继续。已加入的任务在「下载」管理，结果不明先核对下载和历史。

## 网站账号

未解锁时可匿名下载公开内容。在「网站账号」设置至少 12 个字符的独立强口令，重开或换包后需先解锁并勾选「使用登录」才能使用账号。忘记口令只能清除全部登录后重设。口令保护应用账号库，同一用户下的其他程序仍能删除或回滚文件。

- **B 站**　可选「电视端扫码」或「网页扫码」，在手机上核对显示的客户端。站点决定有效期和权限，登录后重新解析以查看实际画质，按需勾选[外挂字幕](#外挂字幕怎么用)。
- **抖音、小红书等**　点「网页登录」，用本机 Chrome、Edge 或 Brave 的应用专属配置完成认证，关掉该浏览器窗口或点「我已登录，读取保存」。无法确认窗口状态时会重试。尚未检测到窗口就退出时，须手动确认或点「重新打开」。读取失败可重新打开浏览器。要放弃请在应用内取消。也可手选 Netscape Cookie 文件，核对站点再导入，原文件由自己保管。待验证表示尚未确认权限。
- **本机资料**　浏览器自己管理的独立配置保留在资料库相邻的 `io.github.xuandyy.LinkDownloader.accounts/browser/`，不受应用口令加密。解锁且启用登录时才自动刷新。取消重新登录会保留原记录并暂停本站自动刷新，重新确认后恢复。快速取消后若新窗口也随之关闭，点「重新打开」重试。取消后浏览器仍可能保留本站资料，可用「清除网页登录」或「退出并清除」。B 站退出还会尝试向站点注销当前会话。
- **清除失败**　关闭独立窗口、检查曾用浏览器是否仍安装及目录权限，重试清除。若无法记录撤销，重启后旧会话可能再次可用。若浏览器已卸载，可恢复它后重试，或确认放弃所有站点后清除全部登录。归属不明的目录保留待核对。原登录任务必须匹配原身份，无法确认时请重新解析另建。

### 外挂字幕怎么用

下载前勾选「外挂字幕」，默认关闭，仅音频不带字幕。优先中文和原语言，人工轨优先，自动或翻译轨须由来源提供。B 站 CC 还取决于所选分集与登录权限。

在「下载」或「历史」查看逐轨结果并「定位字幕」。SRT 与视频同目录，重名另存，例如 `课程.zh (2).srt`。播放器没有自动显示时手动加载实际文件。缺轨或失败不影响已保存的视频及其他字幕，结果未知时先核对原目录。

## 在仓库根目录运行

以下开发命令从可信的仓库根目录执行。部署目标 macOS 13 及以上，实测 Apple Silicon。开发需要 Git、PATH 中的 `python3`、Python 3.13（含 venv 和 pip）及符合 [go.mod](../pan/go.mod) 的 Go。Mac 专项与完整检查还需 SwiftPM、XCTest、pgrep 和本机回环权限，完整检查另需 Node.js。具备上一版标签时还会核对 [Android 版本基线](../tools/android_baseline.json)。

1. 每个工作树单独运行 `./macos/bootstrap`，首次可联网，准备 Python、Go 模块和媒体工具后自动执行快速检查。不复制虚拟环境，不改原 `.venv`。只读审查无需初始化。
2. 平时用 `./macos/check`，按需单跑子组用 `./macos/check swift`、`./macos/check go` 或 `./macos/check test_<模块名>`，工程专项用 `./macos/check mac`，完整回归用 `./macos/check full`。按[测试规范](TESTING.md)选择范围，保留首败记录。
3. [Python 依赖](../requirements.txt)按[约束](scripts/constraints.txt)安装，可用 `PIP_INDEX_URL` 或 `PIP_FIND_LINKS` 指定包源。解释器不在默认位置时设置 `PYTHON313`。环境损坏或依赖变化时用 `./macos/bootstrap --rebuild-python`，旧环境保留在 `build/macos/previous-*/.venv-macos`，Python 准备失败时自动恢复。
4. Go 模块放在每棵树的 `build/macos/go-mod`。已有完整下载缓存时可用 `GOPROXY="file://$(go env GOMODCACHE)/cache/download" ./macos/bootstrap`。检查按[正式构建标签](../tools/release_check.py)只读运行，禁下载，重建临时构建缓存。
5. 空工作树从 [Martin Riedl](https://ffmpeg.martin-riedl.de/) 获取 arm64 FFmpeg 和 ffprobe，按[固定版本和校验值](scripts/media_tools.py)核对归档、程序、编码与字幕滤镜。已有 `ffmpeg/` 和 `.exe` 链接只验证不覆盖。工具异常先用干净克隆核实，保留旧目录供回退。

## 构建独立应用

`./macos/build-app` 会替换当前工作树中的 `build/macos/链接解析下载器.app`。若该位置已有日用包，只在获准换包且应用已退出时执行。单独验收可在另一个已初始化的工作树构建。默认产物使用本机版标识，启动会访问个人资料根。自动验收先按[独立应用联验](TESTING.md#独立应用联验)准备独立标识的副本，再从 Finder 冷启动该副本。按[当前签名条件](../AGENTS.md)，构建脚本只对本机产物临时签名，无需管理员权限、开发者证书或修改钥匙串设置。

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

1. [原生窗口](Swift/Sources/LiveWindow/Launcher.swift) 通过 [WindowSession](Swift/Sources/LiveSession/WindowSession.swift) 和 [MediaClient](Swift/Sources/MediaClient/MediaClient.swift) 连接常驻 [Python 引擎](engine/media_engine.py)。开发窗口从工作树启动，应用从 `Contents/Resources/Runtime/` 启动。不要混用不同版本的客户端和运行时。
2. [媒体解析](engine/media_core.py) 使用原作者的[解析与选档](../app/core/parser.py)。[列表读取](engine/media_bili.py) 复用[单页与来源](../app/bili_lists.py)，[会话](engine/media_lists.py) 等窗口确认整页后再推进游标。[批量选择](Swift/Sources/LiveSession/VideoBatch.swift) 只提交勾选作品。
3. [媒体下载](engine/media_download.py) 复用原作者[调度器](../app/core/manager.py)。按问题跟进[直链](engine/media_transfer.py)、[分片](engine/media_fragments.py)、[工具进程](engine/media_process.py)、[核验](engine/media_validation.py)、[交付](engine/media_storage.py)或[字幕](engine/media_subtitles.py)。平台差异见[上游手册](UPSTREAM.md)。
4. [资料库](engine/media_library.py) 由引擎单写。[任务和历史](engine/media_jobs.py) 区分受理、尝试和交付，不自动重放未知结果。[恢复](engine/media_workspace.py) 前检查[原选择](engine/media_selection.py)、账号身份、目录和材料，旧回复不能覆盖新尝试。
5. [账号管理](Swift/Sources/LiveSession/SiteAccounts.swift) 使用[口令库](Swift/Sources/LiveSession/CredentialVault.swift)，通过[认证桥](Swift/Sources/LiveSession/AuthBridge.swift) 调用[认证](engine/mac_auth.py)和[专属浏览器](engine/mac_browser.py)。只有协商授权的会话才经[私有通道](Swift/Sources/MediaClient/PrivateChannel.swift)按站授权，[引擎](engine/media_access.py)逐跳核对目标。普通消息、任务及诊断不含凭据。
6. 网盘尚未接入，后续按[路线图](ROADMAP.md)使用 [Go 协议](../pan/protocol.json)。

### 媒体协议与交付契约

标准输入输出传输 UTF-8 单行 JSON，每个整数 `id` 关联一次回复。先发 `hello` 核对主版本和能力，再按[双方共用的样例](tests/media_protocol.json)操作。旧客户端保持匿名。协商 `jobsV1` 后显式打开资料库，`operationId` 用于防重，`jobId` 标识任务，`taskId` 和 `version` 区分尝试。

- `parse` 逐项返回 `item`，以 `parse_end` 结束。`download` 使用同一结果的 `resultId` 和 `formatId`，清卡以 `release` 释放选择。列表需 `videoListsV1`，字幕需 `subtitlesV1`，登录需 `sessionGrantsV1`。
- 进度、暂停或取消请求的回复不代表终态。等 `paused` 后才视为停稳，`delivered` 后按回执路径和文件身份定位，缺片显示数量与可估时长。`unknown_outcome` 用 `reconcile` 核对。断连保留已确认结果，退出等待受管工具与引擎结束。

## 开发窗口与命令行

在已初始化的工作树开两个终端。先运行 `.venv-macos/bin/python -I -B macos/tests/window_samples.py`，在另一终端执行以下命令。跨重启复验沿用同一临时目录，开发窗口不申请系统通知。

```sh
sample_dir=$(mktemp -d) &&
printf '%s\n' "$sample_dir" &&
swift run --package-path macos/Swift live-window --downloads-folder "$sample_dir"
```

粘贴样本服务给出的 `multi.html` 测多结果，`manifest.mpd` 测合并，`sample.m3u8` 测缺片，`slow.mp4` 测暂停和取消。样本终端输入 `release` 放行，`quit` 结束服务。核对输出后按[清理规则](#磁盘空间与清理)回收临时目录。

仅验证客户端时用 `swift build --package-path macos/Swift --product media-cli`，再用 `macos/Swift/.build/debug/media-cli </dev/null` 检查握手与关机。去掉输入重定向可按协议逐行发送请求，CLI 自动使用编号 17、23 握手与关机。只体验虚构数据可运行 `swift run --package-path macos/Swift demo-window`。
