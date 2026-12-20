# Mac 测试编写与管理

[开发入口](../AGENTS.md) 规定协作边界，[开发手册](README.md) 记录环境和实测基线。这里规定如何选择、编写和维护测试。命令均在仓库根目录运行。

## 按改动选择验证范围

| 范围 | 何时运行 | 命令 | 建议耗时 |
|---|---|---|---|
| 单项 | 每次红绿循环 | `.venv-macos/bin/python -B -m unittest macos.test_runner.RunnerTests.test_failed_start` | 1–5 秒 |
| 模块 | 一个行为完成后 | `.venv-macos/bin/python -B -m unittest macos.test_runner` | 单模块 30 秒以内 |
| 快速 | 小改动交付前，与相关用例一起跑 | `./macos/check` | 30 秒以内 |
| 完整 | 集成、阶段验收、同步上游，或涉及下载、依赖、进程、并发、文件和数据时 | `./macos/check full` | 10 分钟以内 |

多个工程模块一起验证可用 `./macos/check mac`。它运行环境检查、Swift 构建与 XCTest、Mac 自研 Python 套件，不跑上游回归或 Go。快速检查只选入轻量媒体工具模块，完整检查包含快速范围、全部 Mac 模块、Swift XCTest 和上游完整回归，每个模块只执行一次。运行完整检查后无须为同一版本再跑一次 Mac 专项。单项和模块命令便于定位失败，不能替代交付验收。

单独运行 Swift 套件用 `swift test --package-path macos/Swift --disable-swift-testing`。此开关只停用另一套 Swift Testing 运行器，项目使用 XCTest。检查器按 XCTest 完整类名、方法名和每套起止记录核对汇总，并检查媒体客户端、真实窗口会话、文件身份、批量受理和退出等关键行为。增加另一种框架前，先接入它的发现、失败和跳过检查。

运行 `.venv-macos/bin/python -B -m unittest macos.test_media_cli` 前先用 `swift build --package-path macos/Swift --product media-cli` 更新可执行文件。真实进程测试需要访问本机回环和查询自己启动的进程。套件会构造视频、慢速响应与分离流，用真实成品验证交付，并在独立工具目录暂停或故意中断合并。不要并行运行两轮完整检查。

临时诊断可用环境变量 `MAC_CHECK_TIMEOUT` 限制每条命令的秒数，仅接受 1 至 999999 的整数，只能缩短内置时限。正常回归保持未设置。超时测试用该上限驱动真实阻塞命令，不替换执行器。

耗时是本机反馈目标，不作为通过条件。检查器用单调时钟记录每条命令（含启动与回收）和总耗时。比较同机、同版本依赖和同缓存条件的多次结果。先找重复工作、固定等待和昂贵的环境初始化，再评估缓存和并行。禁止因超预算跳过验证、缩短必要等待或放宽断言。

### 真实窗口联验

在已初始化的工作树根目录执行。界面测试和窗口都调用 [WindowSession](Swift/Sources/LiveSession/WindowSession.swift)。下面的联验使用临时目录、受控系统代理替身、本机网页、真实媒体工具和磁盘成品。另用[手册中的步骤](README.md#重看-phase-2b-真实窗口)核对实际按钮、菜单和 Dock。

```sh
swift test --package-path macos/Swift --disable-swift-testing --filter WindowIntegrationTests
swift build --package-path macos/Swift --product media-cli
.venv-macos/bin/python -B -m unittest -v macos.test_window_protocol macos.test_media_network
```

- [窗口联验](Swift/Tests/LiveSessionTests/WindowIntegrationTests.swift)核对一链多项、并发同名、双格式轨道、换目录、取消、断连、缺片、清空与切换代理后的手动重试。窗口状态、实际成品和受管进程分别核对。
- [协议](test_window_protocol.py)和[网络](test_media_network.py)覆盖输入边界、超时、显示字段及逐跳选路。旧回环测试通过 `VD_MEDIA_LOOPBACK_ONLY=1` 限制媒体请求，受控代理测试只替换系统配置和解析测试主机的入口。不得把真实系统代理、个人资料或公网样本带入日常回归。
- 正式阶段在同一候选运行 `./macos/check full`。按 [B14](https://github.com/xuandyy/link-downloader/issues/41) 留存独审与首败证据，修复后复验再按 [B15](https://github.com/xuandyy/link-downloader/issues/42) 授权试真实网页。只有维护者可以确认亲验通过。

### 独立应用联验

从已初始化的工作树根目录执行。先构建真实客户端，再分别检查运行资源、构建入口和窗口。正式交付还需用[完整应用](README.md#构建独立应用)从 Finder 验证。

```sh
swift build --package-path macos/Swift --product media-cli
.venv-macos/bin/python -B -m unittest -v macos.test_bundle_runtime macos.test_build_app
swift test --package-path macos/Swift --disable-swift-testing --filter 'BundleLaunchTests|NotificationTests|testNotificationsFollowSubmittedTasksThroughDisconnect|testColdLaunchCanFinishAfterOrdinaryCommandDeadline'
```

- [运行资源](test_bundle_runtime.py)在含中文和空格的路径中以空搜索路径调用 Swift 客户端。分别查解释器、证书、原生扩展、工具、合并后的音视频、监护进程退出和缺件。仅在测试副本中给工具加跟踪脚本，核对真实写入者。独立的延迟握手用例模拟新副本首次加载用时超过普通命令时限。
- [构建入口](test_build_app.py)使用小型 Swift 工程和替代资源验证签名、图标、拒绝接管其他输出以及保留上次成品。[窗口启动](Swift/Tests/LiveWindowTests/BundleLaunchTests.swift)核对缺件和错误指向包外的路径。只有正式构建才能证明这些部分一起工作。
- [后台通知](Swift/Tests/LiveWindowTests/NotificationTests.swift)以受控授权回复和任务结果核对提示与定位。实包走查用临时目录、[本机样本](window_samples.py)及独立标识的本地签名副本，可在不触发正式身份授权的情况下检查下载。副本不验证系统通知。最终应用的真实权限、后台投递及点击定位单列，禁止重置权限来补测。
- 正式候选移出开发目录，核对应用签名、包内运行路径、合并与解码、双任务取消、关窗与恢复、定位、退出和缺件。记录冷启动计时的起止点与内存口径，保留实测范围。按 [C05](https://github.com/xuandyy/link-downloader/issues/47) 由维护者在最终应用中复走真实网页并核对成品。

### Apple 移植案例

以下是从 [KlaraGraff 的 Mac 移植](UPSTREAM.md#klaragraff-的-mac-移植)整理的测试思路，按对应阶段取用。阶段范围和验收仍看批准的规格。对方的发布说明、构建成功和本机亲验分别记录。

| 何时用 | 值得复用的场景 | 在本项目如何验证 |
|---|---|---|
| 2C · 运行资源 | [打包清单](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/build_mac.spec)记录依赖版本，显式收集动态导入、证书和数据文件 | 对照实际用到的 yt-dlp 模块及证书资源。把应用移出项目，路径含中文和空格，限制搜索路径后做一次真实合并。确认解释器、工具监护、FFmpeg 和 ffprobe 都来自应用包。在副本中移走必需工具，应明确报缺件。 |
| 2C · 应用与退出 | [已安装应用测试](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/uitests/README.md)每次使用独立数据目录 | 选用独立的应用标识，避免与同名移植版混淆。从 Finder 启动最终应用。关窗后任务应继续，从 Dock 回到同一会话。下载同名副本后核对 Finder 实际选中的文件。按 ⌘Q 后同时检查窗口、引擎和工具进程。保留 [C05 真实网页亲验](https://github.com/xuandyy/link-downloader/issues/47)。 |
| 2C 通知、Phase 3 恢复 | [通知异常与启动中退出](https://github.com/KlaraGraff/link-downloader/pull/60)曾导致队列只保留一部分，成品仍在磁盘 | 通知被拒或发送失败不能改变任务结果。通知不含标题、路径或链接。实现持久化后，用失败和暂停各一项，分别在加载前、只恢复一项、通知失败后退出再启动，核对任务没有被空表或部分列表覆盖。 |
| Phase 4 · 登录 | [钥匙串读取](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/mac_native.py#L43-L68)区分首次使用和暂时不可读 | 先用虚构资料和替身分别模拟条目不存在、拒绝、锁定。后两种情况下保留旧资料，恢复访问后仍可读取。应用标识、资料目录和钥匙串服务名与其他移植版分开。 |
| Phase 5 · 网盘 | [网盘引擎启动适配](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/bootstrap.py#L115-L127)区分开发目录和应用包 | 沿用 Swift 直连 Go 的设计。在独立应用副本中移走网盘引擎，确认没有借用开发目录下的程序。用虚构账号检查凭据不可用时的提示和日志，核对媒体任务仍能独立运行。 |
| 评估移动卷时 | [后续 PR #58](https://github.com/KlaraGraff/link-downloader/pull/58)模拟了文件系统不支持排他操作，未验证真实 exFAT 卷 | 复用中断、编号冲突、同名换入的反例。沿用本项目的排他发布要求，无法保证安全交付时拒绝。模拟故障与真实卷结果分列。 |

构建时使用专属输出目录。[对方的脚本](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/package.sh#L17-L49)有图标留边和生成多尺寸资源的示例，但会清空整个 `build/` 和 `dist/`，直接运行会波及本地验收资料。其[自检入口](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/main_mac.py#L38-L82)会读取浏览器资料并调用凭据后端。这里继续使用匿名引擎和临时样本。

## 测试要求的依据

正式验收以已批准的阶段规格、对应 Issue 的验收条件及维护者明确决定为据。对照[上游两端](UPSTREAM.md#行为对齐与差异评估)时，分清公开承诺、实际行为和测试断言。上游缺少用例或存在相同缺陷，不免除已有要求。

探索性实验用于查明机制和风险。记录触发条件、观察到的后果和未证明的部分。人为安排时序可以稳定复现已有要求覆盖的错误，不能因使用了注入就排除缺陷，也不能由此推算日常发生率。

评估额外安全用例时，说明谁能触发、需要什么权限、正常使用能否遇到、用户损失和长期验证成本。若保护已有要求，按现有流程补回归。若依赖新的威胁假设，先作为研究证据保留，按[决策规则](../AGENTS.md#产品基准与决策)确认边界或验收变更后再纳入正式门槛。

## 先确定验证什么

按行为选层次，按风险选运行范围。两者相互独立。每次新增测试边界前写清调用者使用的公开入口、能发现的故障和覆盖不到的风险，与维护者确认。沿用已确认的边界时，按规格和 Issue 的验收条件执行。

| 层次 | 适合验证 | 不能单独证明 |
|---|---|---|
| 单元与行为 | 通过公开函数验证输入、结果和状态转换，如并发改名只允许一个成功 | 真实调用者一定正确处理冲突 |
| 契约 | 真实 unittest 输出经检查入口得到预期分类，或两种语言读写同一组协议样例 | 长期运行不会阻塞或泄漏 |
| 集成 | 调用 bootstrap、check 或进程执行接口，观察退出码、磁盘内容和残留进程 | 最终媒体成品完整 |
| 端到端 | 经真实客户端、回环服务器和媒体工具交付文件，验证摘要、轨道、时长及解码 | 外部站点当前可用 |

不要在每层重复同一组场景。缺陷优先选择能稳定复现它的最小公开入口，涉及跨模块交互时保留真实集成验证。Phase 1 的协议和 Swift CLI 验收沿用[原规格](specs/01-media-engine-integration.md)的条款，明确调整处按[现行决定](specs/01-file-safety-draft.md)执行。

## 一次完成一个行为

1. 先找现有保护，写出触发条件与可观察结果。测试名描述行为，例如 `test_cancel_preserves_existing_file`。
2. 写一个失败测试并运行，核对失败原因。缺依赖、路径错误或错误断言不能充当复现证据。
3. 做最小实现并重跑同一项，转绿后再开始下一个行为。整理代码放在审查阶段，整理后重跑受影响范围。
4. 交付说明保护了什么、首次失败原因、复测命令与耗时、跳过原因、未验证风险。重大改动按开发入口安排独立审查。

期望值来自规格、手工核实的例子或独立工具。优先断言退出状态、返回值、文件内容和原有数据是否完好。避免断言私有方法、内部调用顺序、日志措辞或无业务意义的调用次数。

## 隔离与替身

- 使用临时目录、虚构账号、本地媒体和回环服务。隔离代理，禁止碰真实登录和用户数据。测试自己回收进程和文件，不能依赖运行顺序。
- 优先替换网络、外部命令或时间来源。验证工具安装可模拟下载和媒体探测；媒体交付必须保留真实 FFmpeg 和成品检查。替身输出要有真实命令、公开契约或固定样本作依据。
- 进程与并发测试用就绪信号、限时等待和独立资源。取消后检查迟到写入、无关进程和文件归属。不得把重试成功当作首次通过。
- 检查器的测试只在临时工程运行小型样例，禁止递归运行工作区完整套件。模拟故障不能替代真实程序的正常路径。

## 发现、变更与故障处理

- 自研 Python 模块放在 `macos/test_*.py` 顶层，使用 unittest 和 `test_*` 方法。新增模块自动进入 mac 和 full。关键模块在 [check](check) 的 `MAC_REQUIRED` 登记独立的关键方法名，并同步检查器的临时样例。自动发现无法识别整个文件已被删除，不用固定总数代替关键行为保护。
- 缺少已登记模块或关键成功证据、空套件、异常跳过和不完整汇总都不能通过。Mac 模块不接受静默跳过。上游关键测试沿用 VD-OK，平台跳过需逐项核实理由。Go 补丁测试随对应包执行，完整检查沿用上游正式构建标签。新语言或新目录接入时，先证明入口能发现用例、传播失败且不会重复执行。
- 上游已有充分覆盖时，优先保护 Mac 特有行为和接口交接。改名、删除或合并测试时说明原行为是否取消、由何处继续保护，复核关键清单。同步上游时对比具体行为和跳过原因。
- 失败先保存脱敏的首轮证据。分别单跑和整组复现，排查顺序、时钟、代理、缓存、文件和残留进程。记录偶发失败的复现条件、影响与跟进人，涉及数据安全优先处理。未经授权不发远程 Issue。
- 返回 0 表示通过，1 表示行为失败，2 表示环境或检查器异常（含混合故障），130 表示主动中断。独立套件继续执行；中断时先清理。汇总仅保留安全标识，隐藏个人路径、凭据和完整分享链接。

## 交付与复核

- 纯文档核对命令、链接、锚点和差异。小型开发补相关测试和交接。高风险修改保留关键证据、回退办法和独立意见。重大架构调查、正式阶段验收和当前 Phase 1 正式修复批次另存独立 ZIP 及 SHA-256。详见[治理规格](https://github.com/xuandyy/link-downloader/issues/20)。
- 一次实测可支撑多条要求，逐条注明证据位置和未覆盖部分。独立重验须在同一候选的独立环境重新执行并判断。保留首轮失败及存在分歧的依据。长测按相关风险与正式验收安排，不把探索参数变成每次小改的门槛。
- 每阶段给维护者一项可亲自体验的结果，简述问题、取舍、学到的原理、限制和下一步。体验、自动化验证和独立审查分别记录，未做的保持未验。模拟窗口验证交互和无真实副作用，不能抵扣真实引擎验收。
