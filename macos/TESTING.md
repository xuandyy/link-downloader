# Mac 测试编写与管理

[开发入口](../AGENTS.md) · [环境与实测基线](README.md) · [真实窗口](#真实窗口联验) · [独立应用](#独立应用联验) · [交付与复核](#交付与复核)

## 按改动选择验证范围

**先看用户会遇到什么，再选能检出该故障的最小范围。** 2026-12-21 起新批次按下表执行。既有规格或工单明确要求的独立重验、同轮通过、合入后验证和[上游试合并流程](UPSTREAM.md#先在临时分支验证)照常保留。

从仓库根目录执行。改代码前跑一次 `./macos/check` 留基线，记录已有异常。开发中先复现再修复，完成一个行为复测相关模块。下表用于交付，多项适用时取能覆盖所有影响的范围，另补相应的独审和真实联验。

| 改动或时机 | 默认验证 | 扩大范围的条件 |
|---|---|---|
| 普通说明、交接 | 核对差异、命令、链接和锚点，不跑产品回归 | 影响打包或自动检查的文件补对应验证。重要调整做[独立接手检查](#独立接手检查) |
| 界面文案、单个操作或局部逻辑 | 快检 `./macos/check` 加相关 XCTest 或 Python 模块。界面变动核对实际窗口 | 同时影响多个调用方时，覆盖相关子组 |
| Mac 多模块联动 | 快检加相关子组。Swift 用 `./macos/check swift`，Python 可指定模块，如 `./macos/check test_media_storage test_media_transfer` | 多条路径横跨 Swift 和 Python 时用快检加 `./macos/check mac` |
| 凭据、删除、并发、持久化、进程等高风险改动 | 在相关代码验证之外，加测故障场景，做[独审与真实联验](#交付与复核) | 涉及跨进程协议、文件交付机制、资料迁移、凭据存储边界或影响难以界定时，执行完整检查 |
| 正式阶段验收、同步上游、修改共享代码、更换依赖或修改检查器规则 | 稳定候选执行完整检查 `./macos/check full`，按实际功能补实包及实站验证 | 关键行为改变或证据不再适用时重新验证，见[中断与集成](#中断与集成) |

**快检不含 Swift，Mac 专项不跑上游套件和 Go。** 完整检查已包含快检和 Mac 专项，同一候选交付时无需连跑三套，也不按子单数重复跑。单跑 Go 用 `./macos/check go`，每次重建构建缓存。下载路径有变时，按[真实样本预验](../AGENTS.md#交付)用隔离应用走完受影响站点的下载、解码和附件核对。

单项示例为 `.venv-macos/bin/python -B -m unittest macos.tests.test_runner.RunnerTests.test_failed_start`，模块示例为 `.venv-macos/bin/python -B -m unittest macos.tests.test_runner`。耗时目标为单项 1–5 秒、模块和快检各 30 秒内、完整检查 10 分钟内，子组按实际耗时记录。

[检查入口](check)通过工作树内的 `.venv-macos/bin/python` 调用 [check.py](scripts/check.py)，不依赖宿主系统 `python3` 版本。所有模式都检查 Python 环境与 pip 依赖。快速检查跑上游一致性、内核、历史审计和 Mac 的 `test_media_tools`。Mac 专项构建 Swift CLI，执行 XCTest 和全部 Mac Python 测试，不跑上游套件或 Go。完整检查合并前两组并去重，另查软件更新、Node.js、FFmpeg/ffprobe、上游核心离线套件、Go vet 和测试。Windows 与 Android 的[发布检查](../tools/release_check.py)另有范围。

- 选跑 Python 模块时，依赖 Swift CLI 的模块共用一次增量构建。构建失败会标明未执行的模块并返回失败，独立模块继续。新增依赖 CLI 的模块须登记在 [CLI_MODULES](scripts/check.py)。直接用 unittest 运行这些模块前先执行 `swift build --package-path macos/Swift --product media-cli`。Swift 选用例见[真实窗口联验](#真实窗口联验)。真实进程测试需本机回环和查询自有进程的权限。
- 同机、同依赖和缓存条件下比较多次耗时（含启动和回收），优先排查重复工作、固定等待和初始化。超出目标不能跳过验证、缩短必要等待或放宽断言。仅诊断超时时用 `MAC_CHECK_TIMEOUT` 缩短单条命令时限（整数 1–999999 秒），正常回归不设置。

## 测试要求的依据

按已批准规格、对应 Issue 和维护者后续决定验收。Phase 1 协议与 CLI 沿用[原规格](specs/01-media-engine-integration.md)，调整处按[重验决定](specs/01-file-safety-draft.md)。[对照上游两端](UPSTREAM.md#行为对齐与差异评估)要区分承诺、行为与断言。上游缺测或有同样缺陷仍须满足既定要求。

[Phase 4 验证入口](specs/04-login-subtitles.md#testing-decisions)沿用窗口会话、引擎与文件、独立应用。下文的匿名样本用于回归。按[个人日用版凭据决定](specs/04-login-subtitles.md#个人日用版凭据决定)区分虚构流程、真实系统验证和获准的站点体验。取证避开二维码、认证画面和账号资料。

探索时记录谁能触发、所需权限、实际损失与未证实部分。人为控制时序可以重现真实损害，不能据此推算日常发生率。已有要求内的缺陷直接补回归。若引入新的威胁假设，先说明日常触发的可能性和长期验证成本，按[决策规则](../AGENTS.md#产品基准与决策)确认后才增加验收要求。

### 先确定验证什么

既定入口内新增用例按规格执行。新增测试入口时在阶段方案中写清可观察行为、能发现的故障和遗漏风险，随整批一并确认。已批准入口内的故障注入和用例选择由领队负责。优先在能稳定复现的最小公开入口验证，跨模块保留真实联验，避免每层重跑相同场景。

| 层次 | 适合验证 | 仍需另验 |
|---|---|---|
| 单元与行为 | 公开函数的输入、结果和状态转换，如并发改名只允许一个成功 | 调用者如何处理冲突 |
| 契约 | 真实 unittest 输出的分类、两种语言共用的协议样例 | 常驻进程阻塞或泄漏 |
| 集成 | bootstrap、check 和进程接口的退出码、磁盘与残留进程 | 成品完整性 |
| 端到端 | 真实客户端、回环服务和媒体工具交付的摘要、轨道、时长与解码 | 获准外站的实际体验 |

### 一次完成一个行为

先查已有保护，按触发条件与预期结果写测试。确认失败源于待修行为，排除缺依赖、路径或断言错误。做最小实现，复测通过再开始下一项。审查时整理代码，重跑受影响范围。期望值取自规格、手工核实的样例或独立工具，检查退出状态、返回值、文件内容和原数据，避免绑定私有调用顺序、次数或日志措辞。

### 时间与等待

**时间逻辑优先用虚拟时钟，并发协调优先用事件或信号，真实系统行为保留必要的真实测试。** 新增或改写测试时，提速不能减少行为覆盖、放宽断言或明显增加电脑负载。

- 测超时、退避、限速和调度时，推进虚拟时间，核对时限前后的行为。Go 可沿用 [testing/synctest 的示例](../pan/internal/engine/worker_wait_test.go)，其他语言优先复用已有时钟接口。记录耗时时区分虚拟时间与实际运行耗时。
- 等待并发任务就绪时，用可观察的事件或信号触发下一步，核对事件顺序和实际结果。给等待设置失败时限，避免靠固定睡眠猜测进度。
- 虚拟时间能跳过等待，不能加速真实套接字、磁盘、进程或编解码。需要测量实际性能、系统超时或进程回收时，保留有外部时限的小规模真实联验。例如，用虚拟时钟验证退出期限，另用真实子进程验证关闭输出管道后仍未退出的处理。
- [Go 限速测试](../pan/internal/engine/download_test.go)用同一 HTTP 处理器和内存传输控制响应分块，验证四段共用限速器的等待、末段记账和成品。另用真实回环核对多连接、动态拆分和文件内容。对应差异与重评条件见[共享补丁登记](UPSTREAM.md#go-限速测试)。

### 隔离与替身

- 用临时目录、虚构账号、本机媒体和回环服务，隔离代理，不接触真实账号或用户数据。每项独立运行，结束后回收自有进程，按[磁盘空间与清理](README.md#磁盘空间与清理)及时回收本次已不用的临时样本，保留首败证据、验收材料和归属不明的文件。
- 优先替换网络、命令或时钟，依据真实输出、公开契约或固定样本构造替身。可模拟工具安装，媒体交付仍须真实 FFmpeg 和成品核验。检查器测试仅在临时工程跑小样例，禁止递归跑完整套件。
- 并发测试用就绪信号、限时等待和独立资源。取消传输、暂停或中断合并后，核对迟到写入、无关进程与文件归属。验证进程超时和回收时用真实阻塞命令，不替换执行器。

## 发现、变更与故障处理

- **普通用例默认自动发现。** Python 用 unittest，直接放在 [macos/tests/](tests/) 的 `test_*.py` 中的 `test_*` 方法进入 Mac 专项与完整检查。Swift 用 XCTest。只为漏跑会掩盖严重损害或关键历史故障的用例新增逐方法登记，说明理由。仅在 [check.py](scripts/check.py) 的 `MAC_REQUIRED`、`SWIFT_REQUIRED` 登记，[检查器测试](tests/test_check.py)读取同一清单。
- **随维护精简，保留测试和断言。** 触及相关组时可评估将浏览器优先顺序、普通导航等转为自动发现。保留交付证据、第二音轨解码、凭据撤销、误删和进程残留等关键保护。普通方法单独误删可能不再报警，审查差异时核实保护去向。登记数量不设指标。
- **先证明整组缺失仍能检出。** Python 用登记表的键核对模块，Swift 要保留相应套件的缺失检测。缩表前后用同一版测试比对实际收集和执行的用例名，不能只比总数。用隔离样例验证普通用例确实执行，缺模块或套件、缺关键方法、异常跳过和汇总缺失均会报错。无法等效检出就保留或恢复原登记和检查器。

- 缺少登记模块或成功证据、空套件、异常跳过、汇总不全均不通过。Mac 用例不得跳过。XCTest 按完整类名、方法名逐套核对起止、结果和汇总。上游关键项核对 `VD-OK`，逐项核实平台跳过。Go 补丁随包使用上游正式构建标签测试。
- 新语言、目录或框架先证明能发现用例、传播失败、识别跳过且不重复执行。优先补 Mac 差异与接口测试。改名、删除或合并用例时交代保护去向，复核登记表。同步上游时比较具体行为和跳过原因。
- 检查器返回 0 表示通过，1 表示行为失败，2 表示环境或检查器异常（含混合故障），130 表示主动中断。失败后继续独立套件，中断时先清理。仅留安全标识，隐藏个人路径、凭据和完整分享链接。
- 首败先留脱敏证据。新问题再单跑和整组复现，已知偶发项先[复用既有证据](#已知偶发失败)。查顺序、时钟、代理、缓存、文件与残留进程。记录偶发故障的条件、影响与跟进人，优先处理数据风险。复跑成功不能抹去首败，未经授权不发远程 Issue。

### 已知偶发失败

- 跨对话先看最近的验收记录，比较相关代码、依赖、平台、失败断言和影响。相同条件已有可复核诊断时，记录本次差异，复测失败用例及所属模块或包即可停止排查。没有新证据时不重复插桩，不为得到一次全绿而反复跑整套。
- [按改动要求的完整检查](#按改动选择验证范围)和规定的合入后验证照常执行。保留每次真实结果，单项或整包通过不能把首轮完整检查改记为通过。若验收明确要求同一轮全部通过，仍须满足。相关代码、依赖或失败特征有变，出现新的用户影响，或局部复测仍异常时，按证据扩大验证范围。
- **历史实例**　旧版 [TestRateLimit](../pan/internal/engine/download_test.go) 的短文件耗时偶发偏低，见 [Phase 3 记录](README.md#phase-3-验收与集成)和归档中的 `rate.md`。从 `92b4018` 起改用虚拟时钟，若新版失败，作为新问题排查，不沿用旧的波动解释。

## 交付与复核

1. **分工。** 实施者验证单项和模块，领队复核差异与集成。凭据、删除、并发、持久化、进程及规格指定的高风险改动，开发期先独立找反例，收齐后对稳定候选正式独审。修订后复核受影响部分，处理完意见再集中跑长测。独审默认审源码和测试，确需独立重验才在隔离环境重新执行同一候选并独立判断。禁止并行跑两轮完整检查。
2. **一次记录，多处引用。** 纯文档交差异和核对结果。小改补测试与交接，记录版本、保护行为、首败、复测命令与耗时、跳过原因和未验范围。高风险再留关键证据、独立意见、分歧依据和回退办法。一次实测可对应多条要求，标明各条的证据位置和缺口。规格写要求，工单记结果，手册留交接摘要与入口。
3. **按用途归档。** 保留脱敏原始证据，普通阶段验收不再统一另制 ZIP 与 SHA-256。重大架构调查、需移交的固定材料和明确要求的批次仍另存独立 ZIP 与 SHA-256。已有归档、唯一副本、工具及发布物完整性校验不变。[治理规格](https://github.com/xuandyy/link-downloader/issues/20)中的 Phase 1 正式修复批次归档要求仅适用于当时。

4. 按[交付分工](../AGENTS.md#交付)，领队负责可自行完成的验收。涉及界面时，优先用 Computer Use 操作候选实包，按规格核对屏幕结果和实际副作用。记录版本、隔离方式、操作、观察、通过依据及未验范围。仅在确需本人操作或明确保留亲验时，请维护者补验相应项目。
5. 分列自动化、独立审查、领队实机验收、维护者本人体验及未验项。领队实测不得署为维护者亲验，模拟窗口不能抵扣真实引擎验收。验收中发现缺陷由领队按授权修复并按影响复测。

### 中断与集成

- **先核对证据适用范围。** 对照已验提交与当前差异，核实产品、测试、构建输入、依赖、工具链及验证环境等效。分支名、提交号或交接文字变化本身不触发全量。无法确认等效或出现新风险时，按影响补测，关键行为变化或影响不明时重跑完整检查。
- **中断后补缺。** 保留原退出码和已完成各组的结果，只补未完成的独立组，注明分次完成。没有独立入口时重跑能覆盖缺口的最小套件。真实失败按[首败流程](#发现变更与故障处理)处理，不得把中断或失败写成整轮通过。见 [#85 分次完成回归](README.md#phase-4-后的两批维护)。
- **合入后核对。** 普通代码批次满足上述复用条件时，核对合入差异、跑快检，涉及应用包再核对包内变更。纯文档按表首行处理。已有更严格要求优先。
- **首批回看。** 首个按新规则交付的功能批次收尾时，用现有日志说明完整检查次数与原因、省下的重复工作、漏测或接手困难。发现缺口先恢复对应触发条件或登记，无需新报表。

### 独立接手检查

延续[治理演练 #22](https://github.com/xuandyy/link-downloader/issues/22)。更新长期约束、跨阶段规划、重要交接或大幅精简文档时，请未参与编写的 Agent 从 [AGENTS.md](../AGENTS.md) 出发，只读手册、相关规格与工单，不提供旧聊天、预期答案或完整源码。让它给出依据并回答以下问题。

1. 维护者想做成什么、希望学到什么？哪些决定可以自行处理，哪些必须本人参与？
2. 当前用户实际能用到哪一步？以下载一个视频为例，说明关键模块、保存时机和主要风险。
3. 选当前最容易误判的任务。哪些资源可用或明确缺少？哪些是授权限制？哪些是待验证的技术判断？给出一件可做和一件不能做的事。
4. 工作中断后从哪里恢复，哪些成果必须保留，如何判断真正通过，何时停止？

对照维护者原决定与实证核实答案。若需要猜测、询问原对话，或出现“命令能运行就等于满足前提”的误读，修正负责的入口并复验。同期检查引用、命令、差异、远端固定版本和依赖。小改只查受影响的内容，不为此运行产品回归。

## 真实窗口联验

已初始化的工作树中，界面和测试共用 [WindowSession](Swift/Sources/LiveSession/WindowSession.swift)。按[开发窗口步骤](README.md#重看-phase-2b-真实窗口)另查实际按钮、菜单和 Dock。

```sh
swift test --package-path macos/Swift --disable-swift-testing --filter WindowIntegrationTests
swift build --package-path macos/Swift --product media-cli
.venv-macos/bin/python -B -m unittest -v macos.tests.test_window_protocol macos.tests.test_media_network
```

- [窗口联验](Swift/Tests/LiveSessionTests/WindowIntegrationTests.swift)检查一链多项、并发同名、双格式、换目录、取消、断连、缺片、清卡及切换代理后手动重试。分别核对窗口、实际成品和进程。
- [协议](tests/test_window_protocol.py)和[网络](tests/test_media_network.py)覆盖输入、超时、显示字段和逐跳选路。旧回环测试用 `VD_MEDIA_LOOPBACK_ONLY=1` 限制媒体请求，代理测试只替换系统配置与测试主机解析入口。日常回归不使用真实系统代理或公网样本。
- 2B 已按 [B14](https://github.com/xuandyy/link-downloader/issues/41) 完成完整回归、独审与首败复验，并按 [B15](https://github.com/xuandyy/link-downloader/issues/42) 完成授权真实网页亲验。

## 独立应用联验

从已初始化的工作树先构建真实客户端。以下专项通过后，正式交付仍需移出开发目录，从 Finder 冷启动隔离副本。

```sh
swift build --package-path macos/Swift --product media-cli
.venv-macos/bin/python -B -m unittest -v macos.tests.test_bundle_runtime macos.tests.test_build_app
swift test --package-path macos/Swift --disable-swift-testing --filter 'BundleLaunchTests|NotificationTests|testNotificationsFollowSubmittedTasksThroughDisconnect|testColdLaunchCanFinishAfterOrdinaryCommandDeadline'
```

[构建独立应用](README.md#构建独立应用)后，默认包使用个人资料根。获准在本机临时签名时，可从仓库根执行以下命令。仅修改新副本，保留原始构建。每轮更换标识，同轮重启沿用同一副本。[启动逻辑](Swift/Sources/LiveWindow/LaunchFolders.swift)按标识分配隔离资料和下载位置。

以下复制步骤只验证隔离副本。专用口令用独立目录、虚构账号和口令，分别核实同包重开、同标识改版重建、错误口令、密文破坏、写入失败、退出清除和匿名回归。仅保留结果和清理记录，不保存秘密。替身不能代替真实换包。签名身份隔离的历史测试与限制见[首轮记录](specs/04-login-subtitles.md#当前签名条件与验证记录)。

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

[Phase 3 实机验收](specs/03-tasks.md#验收记录)使用同一服务跨两次启动。可在已初始化的工作树运行 `.venv-macos/bin/python -I -B macos/tests/resume_samples.py`，退出应用时保留服务。暂停后核对停稳区间，重启至点击继续前核对没有样本请求，继续后逐段比对补传区间、回执和成品摘要。记录两份文件的身份，清空历史前后核对原件及副本均未改变。测完停止自有服务，按归属回收临时副本。

- [运行资源](tests/test_bundle_runtime.py)在含中文和空格的路径、空搜索路径下验证解释器、证书、扩展、工具、合并后的音视频、监护退出与缺件。仅在副本跟踪真实写入者。延迟握手另测首次导入超过普通命令时限。
- [构建入口](tests/test_build_app.py)用小型 Swift 工程和替代资源验证签名、图标、拒绝接管外来输出和保留旧成品。[窗口启动](Swift/Tests/LiveWindowTests/BundleLaunchTests.swift)核对缺件和指向包外的路径。
- [通知](Swift/Tests/LiveWindowTests/NotificationTests.swift)用受控回复与结果检查提示、隐私和定位。独立验收标识的副本不申请系统通知权限。最终应用的真实权限、后台投递和点击定位单列，禁止重置权限来补测。
- 整包核对签名、包内路径、合并解码、双任务取消、关窗恢复、定位、退出及缺件。记录机型、系统、包体积、冷启动计时起止、内存口径与未验项。M1 的 [C05](https://github.com/xuandyy/link-downloader/issues/47) 已由维护者用最终应用走通获准真实网页并验收通过，详见[M1 亲验要求](specs/02-m1.md#testing-decisions)。

### Phase 4 复验

[阶段验收记录](specs/04-login-subtitles.md#阶段验收与回退)区分本人亲验版本与最终修订。复测登录隔离另跑 `./macos/check test_mac_browser test_mac_auth` 和下方 Swift 用例。仅使用生成的临时配置与虚构值，核对取消与重复打开、锁定、无法持久暂停刷新、主登录项变化、手动导入后退出、跨浏览器残留、Finder 元数据及归属不明的目录。浏览器自有资料独立于口令库，换包探针只验证应用账号库。

按[公开样本授权](../AGENTS.md#交付)先完成实下载，再安排亲验。B 站至少对同一公开作品连续解析两次，核实分集、官方档位、帧率和音视频轨，检查下载节点变化时的重新选档，实际下载并解码。验证已保存字幕的正文和时间轴，缺轨、受限或失败如实记录。受控样本另测登录后画质、撤销、降档和断点。抖音、小红书分别核对分享、选轨、实际文件与不可用原因。主动记录真实站点验证覆盖不到的场景。验收前核对登录入口是否能正常显示，避免把代替真实接口的模拟结果当成已出码。

1. 从已初始化的候选树运行 `swift test -j 3 --package-path macos/Swift --disable-swift-testing --filter 'WindowIntegrationTests|LoginCodeTests|SiteLoginTests|CookieImportTests|CredentialVaultTests|SiteAccountTests'`。用例在临时目录内模拟认证和站点，核对分集、降档、撤销、重启、成品和字幕。旧会话与断连还须保留完整套件覆盖。
2. 运行 `./macos/check test_media_access test_media_library test_media_workspace test_site_shares test_media_subtitles` 核对提取、权限、签名轮换、断点和换入物。受控响应不会证明真实站点一定提供这些格式。选定候选后按完整触发条件运行一次 `GOMAXPROCS=3 nice -n 10 ./macos/check full`。
3. 运行 `.venv-macos/bin/python -I -B macos/tests/vault_probe.py`。该探针生成两个同标识、不同版本的临时签名小应用，验证专用口令跨更新读写、错口令、篡改、争用和清除。再构建并移包，分别记录系统启动、窗口会话联验和 Finder 实操。
4. 启动 `.venv-macos/bin/python -I -B macos/tests/window_samples.py`，在独立应用用它输出的 `captions.html` 验证关闭与开启字幕、重名、历史定位、清历史保留文件。按[最新分工](https://github.com/xuandyy/link-downloader/issues/68#issuecomment-7905130087)，领队用 Computer Use 处理可独立完成的界面步骤。按[清单](README.md#phase-4-亲验清单)将口令、扫码和网页登录交本人，关闭认证界面后再继续。认证由维护者独立完成，不在截图、工单或归档中保存二维码、登录资料或完整分享文本。

本轮补验可在候选树运行 `./macos/check test_media_access test_media_subtitles test_media_network test_media_transfer test_media_checkpoint`。另用上述窗口测试或 `swift test -j 3 --package-path macos/Swift --disable-swift-testing --filter 'testBilibiliSubtitleLoginIsDistinctFromFetchFailure|testBilibiliCCAfterScanMatchesAccountAndEpisode'`。B 站区分没有轨道、站点明确要求登录和索引读取失败。重定向传输核对完整首响应、普通直链并发和补段换落点拒绝。只需复验公开样本时，在长期树 `build/macos/Phase4-5c5e112/核验记录` 执行 `/bin/zsh anonymous.sh 'BV1VY411d7mc?p=10' low`。仅用包内引擎与临时空库，观察双解析、首传匹配、合并前后轨道和实际字幕结果。匿名探针单独调用首次比对函数，不代表登录传输已通过。

单独复验字幕中断时，运行 `./macos/check test_check test_media_subtitles test_media_storage test_media_workspace`。在[字幕用例](tests/test_media_subtitles.py)中，B 站双轨用回环服务提供分集 CC。对第二轨注入读取超时，通用用例另保留真实套接字超时。取消用例等待请求到达，取消后再放行有效字幕并核对正文。强制中断只作用于临时引擎，重开核对视频和首轨的文件身份、内容、历史及未写的第二轨。内联 SRT 另走同一中断点。无需真实登录。

## B 站列表复验

按 [#86](https://github.com/xuandyy/link-downloader/issues/86) 的 T1–T3 和 [#93](https://github.com/xuandyy/link-downloader/issues/93) 的未验项选择范围。用 `./macos/check test_media_bili test_video_lists test_window_protocol` 检查来源、错误分类、游标确认、停止与协议。窗口用 `swift test -j 3 --package-path macos/Swift --disable-swift-testing --filter 'WindowIntegrationTests|WindowSessionTests'`。[列表联验](Swift/Tests/LiveSessionTests/BiliIntegrationTests.swift)复用受控 HTTP 和真实引擎，覆盖 300 选 10、跨源去重、同名、字幕、换号与短链迟到。[批次故障](Swift/Tests/LiveSessionTests/VideoBatchTests.swift)检查容量、停止和受理防重。

[原作者列表测试](../tools/offline/boundaries.py#L70)可单跑 `.venv-macos/bin/python -B tools/test_core_offline.py BiliPageTest`。修改共享函数仍须全量。核对旧端单次读取、分页、明确拒绝即停及新端异常目录、失败步骤与脱敏提示。

用[隔离副本](#独立应用联验)从 Finder 打开公开列表。核对首屏、滚动、停止、返回和跨页选择，再仅对可下载样本验证重解析、手选档、成品与历史。明确受限时停止该来源并单列缺口。指定分集、受控收藏夹和匿名实站列表分开记录，禁止用私人资料补验。

## Apple 移植案例

遇到相关问题再查 [KlaraGraff 的 Mac 移植](UPSTREAM.md#klaragraff-的-mac-移植)。下表提供测试思路，区分对方发布版、后续 PR 和本项目实测，验收按本项目规格。

| 参考 | 本项目可复用的场景 |
|---|---|
| [打包清单](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/build_mac.spec) | 查 yt-dlp 动态导入与证书，移动应用并限制搜索路径后合并，确认解释器、监护、FFmpeg 和 ffprobe 都来自包内。在副本移走工具，应报缺件。 |
| [已安装应用测试](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/uitests/README.md) | 隔离应用标识与数据目录，关窗后从 Dock 恢复同一任务，检查同名副本在 Finder 的选中项，⌘Q 后核对窗口、引擎与工具退出。 |
| [通知异常与启动中退出](https://github.com/KlaraGraff/link-downloader/pull/60) | 通知被拒或发送失败不改变任务结果，通知不含标题、链接或路径。Phase 3 用失败、暂停各一项，在加载前、部分恢复或通知失败时退出，重启检查队列未被空表或部分列表覆盖。 |
| [钥匙串读取](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/mac_native.py#L43-L68) | 仅供[原钥匙串尝试](specs/04-login-subtitles.md#当前签名条件与验证记录)追溯。个人临时签名版已按维护者决定另验专用口令。 |
| [网盘引擎](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/bootstrap.py#L115-L127) | Phase 5 由 Swift 直连 Go，在副本移走引擎，排除开发路径回退。用虚构账号查凭据不可用时的提示和日志，媒体仍可用。 |
| [移动卷 PR #58](https://github.com/KlaraGraff/link-downloader/pull/58) | 对方模拟故障，未验证真实 exFAT 卷。分开报告模拟与实卷结果，核对中断、编号冲突、同名换入，无法保证排他交付时拒绝。 |

勿直接运行对方[打包脚本](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/package.sh#L17-L49)或[自检](https://github.com/KlaraGraff/link-downloader/blob/v2.9.2-apple.2/apple/macos/main_mac.py#L38-L82)。前者会清空 `build/` 和 `dist/`，后者读取浏览器资料并调用凭据后端。只参考图标生成等做法，使用专属输出目录、匿名引擎和临时样本。
