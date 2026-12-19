# Phase 2A 原生模拟窗口

> **阶段规格 · 已完成（冻结）**　2026-12-20，维护者确认 Phase 2A 验收通过。本次仅验收模拟交互。真实接入仍按[引擎现行决定](01-file-safety-draft.md)执行。

[阶段边界](../ROADMAP.md#走到-m1) · [治理规格 #20](https://github.com/xuandyy/link-downloader/issues/20) · [设计 #23](https://github.com/xuandyy/link-downloader/issues/23) · [单项 #24](https://github.com/xuandyy/link-downloader/issues/24) · [双项 #25](https://github.com/xuandyy/link-downloader/issues/25) · [结果 #26](https://github.com/xuandyy/link-downloader/issues/26)

维护者决定按 [Windows 版预览](../../界面设计/电脑版界面预览.png) 复刻本阶段交互，四项合在同一版窗口体验。[早期走查原型](02a-window.html)仅供追溯，验收以 SwiftUI 窗口为准。

## 亲自体验

在仓库根目录运行 `swift run --package-path macos/Swift demo-window`。启动后先展示两条已经解析的虚构样例。标题栏保留 macOS 窗口控制。左侧分区、横向卡片、顶部「全部下载」和底部操作区沿用 Windows 布局。为避免接触真实资料，链接输入改为样例选择，范围外的功能不启用。

1. **双项。** 选好两张卡片的格式，点「全部下载」。在任意一行点取消，先看「取消中」，再确认「已取消」。另一项继续，下载到 100% 后还会处理，最后才显示模拟完成。切换到左侧「下载」核对。重新模拟解析，交换取消对象再试。
2. **单项。** 在底部选择单项样例，点「模拟解析」。没有格式时不能开始。选择仅音频或视频，点卡片上的下载，检查进度、处理阶段和结果都对应自己的选择。
3. **异常。** 每轮用单项样例重新模拟解析，选择格式，在开始前切换「下次模拟结果」。失败时看原因，模拟重试能完成。有限缺片须在最终结果保留片数和大约缺失时长。换成补齐样例后不再显示缺片警告。结果未知须先核对，不自动重试。
4. **断连和重开。** 用双项样例取消一项，等它显示已取消，另一项仍在运行时点「模拟断连」。只有未确认项变成未知。关闭窗口再启动，之前的任务不恢复。

## 设计依据

阶段前已核对[上游正式版 v2.9.2](https://github.com/MoyerZhang-Claude/link-downloader/releases/tag/v2.9.2)、上游 main 和本分支共同基线，均为 `3347acc`。与本次交互相关的两端代码没有版本差异，无需同步。上游更新格式选择、取消或处理进度时再对照。

| 参照 | 上游行为 | Mac 走查方案及取舍 |
|---|---|---|
| [电脑结果卡](../../app/results_page.py)和[手机结果卡](../../android/app/src/main/java/com/videodl/app/VideoCardUi.kt) | 各项可单独选格式，两端也有[全部下载入口](../../使用文档/功能说明.md)。 | 按 Windows 卡片逐项选格式，可以单独下载或全部下载。下载页和结果页共用同一批任务。 |
| [电脑任务行](../../app/task_views.py)和[手机任务行](../../android/app/src/main/java/com/videodl/app/TasksUi.kt) | [新版](../../发布说明/2.9.2.md)显示处理进度和估时。失败原因和完成说明随任务展示。 | 保留一条当前阶段进度条，文字同时标出下载已到 100% 和正在处理。终态用文字区分，不靠颜色或临时通知。 |
| [电脑取消请求](../../app/core/manager.py)和[手机取消请求](../../android/app/src/main/java/com/videodl/app/DownloadRepo.kt) | 两端都要等待停止。[新手帮助](../../使用文档/新手帮助.md)说明手机合并时仍能取消，电脑任务行对普通合并有限制。 | 行内取消先显示取消中，再显示已取消。模拟时允许处理期间取消。实际可取消时机须在 2B 复核。 |

以上依据来自帮助、源码及[电脑进度测试](../../tools/test_gui_smoke.py)和[手机进度测试](../../android/app/src/test/java/com/videodl/app/PostProgressTest.kt)的断言，未实机运行两端。缺片与结果未知遵循[现行决定](01-file-safety-draft.md)，示例数字不参与判定。

## 验收记录

**维护者体验。** 按维护者要求采用 Windows 布局，原型的手动步进改为本地模拟进度。保留逐项选格式、单项或全部开始、逐行取消、原位反馈的流程。维护者统一验收通过，未提出新的修正项。

**窗口实测。** 首轮设计走查发现开始后仍能看到格式菜单，已改为只读格式摘要。

原生窗口首轮实测发现菜单多了一层，已改为直接列出选项，并扩大格式框和解析按钮的点击区域。用临时验证副本操作窗口自身的按钮和菜单，核对两种取消顺序、处理阶段和全部结局。单项分支加速了展示时钟。加速断连时两项都显示未知，该画面无法说明取消已确认。按正常速度等到第一项明确显示已取消后再断连，已取消项保持不变，另一项变为未知。

**展示状态。** [9 项 XCTest](../Swift/Tests/DemoWindowTests/DemoTests.swift) 验证格式选择、单项和双项启动、下载与处理、取消等待、终态保持、模拟重试与断连。在仓库根目录运行 `swift test --package-path macos/Swift --disable-swift-testing --filter DemoWindowTests` 可单独复查。这些测试不操作窗口。

**独立复核。** [SwiftPM 清单](../Swift/Package.swift) 中的 `DemoWindow` 不依赖 `MediaClient`。[窗口入口](../Swift/Sources/DemoWindow/DemoApp.swift) 每次创建新的展示状态，关闭末窗退出。[模拟状态](../Swift/Sources/DemoWindow/Demo.swift) 只随本地操作和计时变化。开发窗口启动后抽查未见子进程或网络连接，抽查只代表该时点。

开发目标只依赖系统框架和内置虚构数据，不启动引擎、工具或真实解析下载，不访问网络、用户文件、历史、剪贴板或凭据，不持久化任务。格式和结局均为样例，不包含选轨、业务调度、归属判断或新协议。体验完成即停止扩展界面，待维护者决定后续安排。
