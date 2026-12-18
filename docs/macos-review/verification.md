# 验证记录与优先级

> **历史归档** · 保存初次验证的环境和结果。不用后续通过结果覆盖当时的失败。仅在原记录有误时注明勘误，新基线写入 [开发手册](../../macos/README.md)。

基线 fa17df1，Mac arm64，Xcode 27.3，Go 1.27.5，仓库已有 .venv Python 3.13.18。未安装或升级依赖。主要依据为源代码、Git 本地记录、构建和下列测试。三名子代理分别审查媒体核心、桌面与平台、工程工具，主审交叉核对关键路径并运行回归。未逐行证明全部代码正确，未用真实账号或真实站点验收，未构建 Windows、Android 或 Swift 应用，未发布、未同步远端。

## 实测

| 检查 | 结果 |
|---|---|
| .venv/bin/python -m pip check | 没有发现损坏的依赖关系 |
| .venv/bin/python -B tools/test_consistency.py | 48 项通过。核对版本、跨语言接口和模块清单等 |
| 在 pan/ 运行 go build -mod=readonly -o 临时路径 ./cmd/pan-engine | 本机成功。使用临时数据目录和一次性随机密钥收到 ready，版本 1.1.0，shutdown 请求收到 true。只验证进程通信，未尝试网盘账户或实际传输 |
| 在 pan/ 运行 go test -mod=readonly ./internal/... ./cmd/pan-engine | 15 个有测试的包通过，另 2 个无测试，部分使用本轮临时缓存。GOPROXY=off，依赖来自已有缓存 |
| tools/test_core_offline.py | 分组汇总 370 项，327 通过，39 跳过，3 失败，1 未完成。不是全绿。另有未关闭 socket 的 ResourceWarning，尚未定位归属 |

首次沙箱运行禁止监听本机端口，Python 91 个 PermissionError、Go 9 个包报监听失败。随后允许本机测试服务器后重跑，以上统计只采用后者。Python 用临时 HOME、APPDATA，QT_QPA_PLATFORM=offscreen。整套在手机模拟断网阶段长时间无进展，中断后按类分组。排除 PhoneOfflineTest 的 343 项中有 2 失败、39 跳过。该类排除一项后另跑 26 项，1 失败。重复尝试只计一次。

## 先处理哪些问题

1. **真实登录前必须处理。** 虚构 Cookie 导入确认无后端时仍存明文且删除输入文件。见 [Mac 附录](mac.md)。先阻止迁移和写入。任务快照还能留住签名链接参数，不能只给 cookies.bin 上锁。
2. **首个下载前确认工具。** 系统有 Homebrew 的 ffmpeg 和 ffprobe，但 tools/testkit.py:17–18,53–60 寻找仓库内的 .exe。39 项中有 32 项因此跳过，其余 7 项为 Windows 行为。让产品和测试共用可注入的工具路径，重跑并用 ffprobe 查成品。不要通过取消跳过标记宣称支持。
3. **宣称可靠续传前排查以下四项。** 同样是“没网”，系统、HTTP 库和测试替身可能给出不同错误。应先记录模拟服务器收到的请求、异常类型和状态顺序，比较上游支持平台，确认是测试环境差异还是实现缺口。不要先改断言。

| 单独复测时传给 tools/test_core_offline.py 的参数 | 本机观察 |
|---|---|
| FragFixTest.test_header_segment_is_not_repeated | tools/offline/fragments.py:319 期待暂停、暂停、完成，实际失败、失败、完成。还不能断言成品头部重复 |
| FragFixTest.test_lost_network_is_not_missing | 同文件 278 行，模拟 DASH 断网时未进入预期的等待函数。不能据此断言实际丢片 |
| PhoneOfflineTest.test_network_never_comes_back_then_retry | tools/offline/phone.py:223 期待网络连接失败，实际被归为网站服务器错误 |
| PhoneOfflineTest.test_header_segment_is_not_repeated | 单独分组也发生长等待。65 秒采样时位于 bridge_download.py:104 的重试循环，整个手机组 100 秒上限被触发。android_bridge.py 中网络等待配置为 180 秒。未确认死循环或根因，属于 Android 桥接测试 |

另有可控输入下播放列表先出结果再报错、任务编号重开后改变两项发现，复现和建议见 [核心附录](core.md)。这类问题要在确定 Swift 消息格式前考虑，避免界面误删成功结果或把新任务当旧任务。
