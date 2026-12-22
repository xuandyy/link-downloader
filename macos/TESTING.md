# Mac 测试与验收

[开发入口](../AGENTS.md) · [环境和构建](README.md) · [上游对照](UPSTREAM.md)

## 按改动选择验证范围

从仓库根目录执行。改代码前跑 `./macos/check` 记录基线。开发时先确认一个可观察的失败，再做最小改动并复测。交付时按影响选择能检出故障的最小组合，完整检查已包含快检和 Mac 专项，无需按子单重复执行。

| 影响 | 验证 |
|---|---|
| 说明、交接 | 核对命令、差异、链接、锚点。重要调整做[独立接手检查](#独立接手检查) |
| 单一行为 | 快检加相关用例。界面变化核对实际窗口。单项示例为 `.venv-macos/bin/python -B -m unittest macos.tests.test_runner.RunnerTests.test_failed_start` |
| 多模块 | 快检加 `./macos/check swift` 或相关模块，如 `./macos/check test_media_storage test_media_transfer`。多条路径横跨 Swift 与 Python 时用快检加 `./macos/check mac` |
| 凭据、删除、并发、持久化、进程 | 补故障场景、[独审](#交付与复核)与真实联验。涉及协议、文件交付机制、资料迁移、凭据存储边界或影响难界定时跑完整检查 |
| 正式阶段验收、吸收上游代码、修改共享代码、依赖或检查器规则 | 收齐修改和复核意见，对稳定候选执行 `GOMAXPROCS=3 nice -n 10 ./macos/check full`，按实际影响补[实包和实站验证](#独立应用联验) |

[检查器](scripts/check.py)使用工作树内的 Python，隔离代理和资料。快检不含 Swift，Mac 专项不含上游套件与 Go。单跑 Go 用 `./macos/check go`。选跑模块时按 `CLI_MODULES` 共用一次构建，直接用 unittest 跑依赖客户端的用例前执行 `swift build --package-path macos/Swift --product media-cli`。临时诊断单条命令超时可设 `MAC_CHECK_TIMEOUT`（秒），正常回归不设置。

## 测试要求的依据

以当前用户承诺、任务要求和维护者最新决定为准。[旧规格与样本背景](https://github.com/xuandyy/link-downloader/tree/2a45a9c287bdb6b2f858282d6cadce6997ce50cd/macos/specs)只供追溯。用同一批样本对照原作者 Windows、Android 的实际调用与 Mac 候选，核对文件、返回值和用户可见结果。可用独立工具或人工确认的期望值，避免依赖私有调用顺序。上游有同样的严重缺陷也须处理。

- **日常下载**检查传输完整性、文件有效性、格式、预期音视频轨和必要的工具结果。对明确异常做针对性核验。结合来源和各轨特点判断正常时长差异，轻微疑点可提示，不设统一时差拒绝值。接受可能漏检来源局部坏帧或轻微尾损。明确截断、错拼、必要轨道缺失或已知损坏不得报正常成功。保留原作者合理的有限缺片处理与明确提示，核对补齐后清除提示。
- **正式回归、重点故障测试和必要的真实样本验收**保留完整解码。对可区分的单文件、分离流、仅音频和多音轨按需核对成品，检查所有预期轨道，包括第二音轨。可用下方命令检查隔离目录的成品，先将 `file` 设为其绝对路径。可选映射允许仅音频，仍须按实际选档确认轨道齐全。
- **文件与恢复**检查并发同名、改目录、取消、重试、工具中断、文件移动替换及目录失效。对照原件和成品，确保不覆盖、不误删、不混用资源。核对作品、分集、格式、账号与材料归属。无法可靠续传时明确告知并重新下载，未知交付先核对。按需复验空间不足、拔盘、重新挂载和目标卷排他保存，优先实测 APFS。模拟与实盘分别报告，只声明已验证范围。
- **精简实现**可调整或移除仅约束旧方案的测试，如固定副本数、强制全轨日常解码、指定校验组合、精确竞争窗口或持续外部改写私有工作区。保留有价值的故障样本与日常可复现的安全回归。比较维护难度、成功率、等待时间、CPU、磁盘和重复读写，按实际收益取舍。

```sh
ffmpeg/ffprobe -v error -show_format -show_streams "$file"
ffmpeg/ffmpeg -nostdin -v error -xerror -i "$file" -map '0:v?' -map '0:a?' -f null -
```

### 时间与等待

超时、退避、限速和调度优先推进虚拟时钟，核对时限两侧行为，参考 [Go 示例](../pan/internal/engine/worker_wait_test.go)。并发用就绪信号和有限等待。实际性能、套接字、磁盘、工具进程和解码保留小规模真实联验。区分虚拟时间与实耗，同机同缓存比较时计入启动和回收。先排查重复初始化和固定等待，避免靠增大并发或放宽断言提速。

### 隔离与替身

离线测试用临时目录、虚构账号、本机媒体和回环服务，隔离代理，避免接触私人资料。替换外部输入，媒体交付仍核对真实 FFmpeg 输出，进程故障用真实阻塞程序检查退出与残留。用虚构敏感字段检查日志、历史、通知和诊断输出。结束后只回收本次创建、无人使用且无保留价值的进程与文件。

## 发现、变更与故障处理

- 普通 Python 用例放在 [tests/](tests/) 的 `test_*.py`，Swift 用 XCTest。自动发现为主，漏跑会掩盖严重问题的关键用例才加入现有 `MAC_REQUIRED` 或 `SWIFT_REQUIRED`。改名、合并、移除时同步处理登记，说明仍有效的保护由谁覆盖。无需保持历史数量。
- 改检查器时用隔离小工程验证发现与退出码，比较实际执行的用例名。缺模块、套件或关键成功证据、空套件、汇总不全、重复执行、Mac 跳过或上游异常跳过均须查明。逐项核实平台跳过。检查器测试不递归运行完整套件。
- 退出码 0 表示通过，1 表示行为失败，2 表示环境或检查器异常（含混合故障），130 表示主动中断。保留脱敏首败，复测不能抹去首败。独立项目可继续，可能造成损害的路径先暂停。

### 已知偶发失败

先核对现有诊断、版本、依赖、平台、失败断言和影响。条件一致时复测失败用例和所属模块即可。出现新特征、用户影响或持续失败时，排查顺序、时钟、代理、缓存、文件与残留进程，再按影响扩大验证。避免反复跑整套碰运气。

## 交付与复核

高风险改动在选方案时就请独立审查者提出意见，稳定候选由未参与实现者复核代码、测试和用户操作。按[独审原则](../AGENTS.md#验证与交付)比较现有实现与最简单可行方案。职责是否清晰，新增逻辑是否解决实际问题，用户能否顺利完成或从失败恢复？指出可删除的实现、可复用的能力和取舍，再结合反例判断能否交付。领队核实意见，修订后复核受影响部分。确需独立重跑时在隔离环境验证同一候选。不得并行跑两轮完整检查。

领队完成授权内验收，界面操作优先用 Computer Use。分列自动化、独审、实机、维护者亲验和未验范围。把版本、命令、结果、耗时、首败处理、跳过原因、风险和必要回退依据记在现有工单或交接中，同一份证据只引用一次。保护原始证据和唯一副本，避免重复打包。日志不含私人路径、凭据或完整分享链接。

### 中断与集成

对照产品、测试、构建输入、依赖、工具链和环境复用等效证据。中断保留退出码，只补未完成的独立组，注明分次完成。改动影响明确时补测相关部分，关键行为变化或无法确认影响时重跑完整检查。当前批次有明确同轮要求时按其执行。普通代码合入后核对差异、跑快检，涉及应用再查包内变更。

### 独立接手检查

重要交接、长期条件变动或大幅精简文档后，请未参与编写者从 [AGENTS.md](../AGENTS.md) 和当前手册、工单独立核对，无需旧聊天。确认能说明产品目标、当前能用的版本、关键调用与落盘、实际限制、操作权限、验收依据、保留项及停止点。按实证修正容易误读的入口。

## 真实窗口联验

```sh
swift test -j 3 --package-path macos/Swift --disable-swift-testing --filter WindowIntegrationTests
./macos/check test_window_protocol test_media_network
```

[窗口会话](Swift/Tests/LiveSessionTests/WindowIntegrationTests.swift)与真实客户端联验一链多项、选档、同名、只取消一项、暂停恢复、清卡、断连与代理变更。核对实际文件和受管进程，另验按钮与菜单。协议改动覆盖握手、异常帧、版本不兼容、停读、迟到结果和退出。模拟窗口不能证明真实引擎或控件接线正确。

## 独立应用联验

`./macos/check test_bundle_runtime test_build_app` 检查移包和构建。按[构建手册](README.md)取得本轮候选，核实源码版本。日用包可能仍是旧版，未经授权不替换。以下命令适用于所示位置已是候选且获准本机临时签名的情形，其他情况将首行改为候选路径。只修改副本，每轮用新标识，同轮重启沿用副本。

```sh
source_app="build/macos/链接解析下载器.app"
trial=$(mktemp -d) &&
app="$trial/链接解析下载器.app" &&
identifier="io.github.xuandyy.LinkDownloader.acceptance.$(uuidgen)" &&
codesign --verify --deep --strict "$source_app" &&
ditto "$source_app" "$app" &&
plutil -replace CFBundleIdentifier -string "$identifier" "$app/Contents/Info.plist" &&
codesign --force --sign - --timestamp=none "$app" &&
codesign --verify --deep --strict "$app" &&
diff -qr "$source_app/Contents/Resources" "$app/Contents/Resources" &&
open -R "$app"
```

- **移包和真实样本。** 从 Finder 冷启隔离副本，验证包内工具、关窗后 Dock 恢复、定位、退出与必要的缺件处理。受影响站点选公开且允许下载的小样本，走完解析、重新解析、选档、下载、完整解码及附件核对。B 站另核对分集、官方档位和帧率。明确受限即停。按[启动逻辑](Swift/Sources/LiveWindow/LaunchFolders.swift)，隔离副本使用单独资料目录，不申请系统通知权限。真实通知、最低系统与其他机型单列。
- **恢复。** 运行 `.venv-macos/bin/python -I -B macos/tests/resume_samples.py`，保持服务跨两次启动。暂停后退出，重启到主动继续前无请求。用请求记录、成品内容和回执区分续传与重新下载。检查历史、同名另存和清历史保留文件。
- **账号。** 用 `./macos/check test_mac_browser test_mac_auth test_media_access test_site_shares` 验证虚构登录、按站授权、逐跳选路、换号、撤销和断连。用 `.venv-macos/bin/python -I -B macos/tests/vault_probe.py` 验证同标识临时签名应用改版后读写专用口令库，覆盖错口令、篡改、争用、清除和旧资料保全。独立浏览器残留另查。真实账号操作限明确授权，不记录口令、二维码或认证画面。
- **字幕。** 运行 `.venv-macos/bin/python -I -B macos/tests/window_samples.py`，用输出的 `captions.html` 核对字幕开关、同名保护、历史定位和 SRT 正文、时间轴。[受控样本](tests/test_media_subtitles.py)另验自动与人工轨、B 站 CC、第二轨超时、取消和重启后保留已交付项。区分无轨、需登录与读取失败。

## B 站列表复验

`./macos/check test_media_bili test_video_lists test_window_protocol` 验证来源、错误、游标、停止与协议。原作者入口可单跑 `.venv-macos/bin/python -B tools/test_core_offline.py BiliPageTest`。[窗口联验](Swift/Tests/LiveSessionTests/BiliIntegrationTests.swift)覆盖 300 选 10、跨源去重、换号和短链迟到，[批次故障](Swift/Tests/LiveSessionTests/VideoBatchTests.swift)检查容量、停止和受理防重。用隔离应用另查公开列表首屏、跨页选择和所选作品到成品与历史的路径。受控、匿名、登录结果分开记录，参见 [#93](https://github.com/xuandyy/link-downloader/issues/93)。

## Apple 移植案例

参考 KlaraGraff 的[打包清单](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/build_mac.spec)、[已安装应用测试](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/uitests/README.md)、[通知异常与启动中退出](https://github.com/KlaraGraff/link-downloader/pull/60)和[移动卷模拟](https://github.com/KlaraGraff/link-downloader/pull/58)。区分对方发布版、后续改进和本机实测。避免直接运行会清空构建目录、读取浏览器资料或访问凭据的第三方脚本。
