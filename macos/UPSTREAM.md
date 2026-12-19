# 同步原作者的更新

> **长期维护** · 维护上游同步、回退流程和仍需保留的共享补丁。不写日常进度或完整提交历史。流程变化时替换步骤，每次同步核对并删去已失效的补丁条目。

`upstream` 是原作者 MoyerZhang-Claude 的仓库，`origin` 是个人仓库 xuandyy。让 `main` 只快进到上游，个人开发放在 `codex/macos`。保留合并提交，方便查到每次引入了哪一版上游，以及哪些改动解决了冲突。[原作者不接收 Mac 适配 PR](../使用文档/开发说明.md#平台支持说明)。

## 同步前

在仓库根目录分步执行。先确认工作区干净、其他 Agent 没在同一目录工作。下列命令适用于独占工作目录。若其他 Agent 正在开发，另建独立工作树，从个人分支试合并已核实的上游提交，不要在共用目录切分支。任何一步异常都先停下核实。

```sh
git status -sb
git remote -v
git fetch upstream
git fetch origin
git rev-list --left-right --count main...upstream/main
git rev-list --left-right --count origin/main...upstream/main
git log --oneline codex/macos..upstream/main
git diff --stat codex/macos...upstream/main
```

两行计数左边都应为 0，表示两个 main 没有上游缺少的提交。若已有 `origin/codex/macos`，也检查 `git log --oneline codex/macos..origin/codex/macos`，有同伴提交先整合。即使 Git 合并无冲突，也要按变化检查行为，特别留意测试和发布工作流。

| 上游改动 | 在试合并分支验证 |
|---|---|
| 解析回调、任务字段、Go 协议 | 用实际调用方检查多结果、终态及消息编解码 |
| 文件交付、凭据与存储 | 同名保护、取消清理、匿名隔离。迁移只用测试副本，Git 回退不会还原数据库 |
| Python 依赖 | 在干净的 3.13 环境按新依赖安装，运行 pip check 和 pip freeze，核对差异后更新 Mac 约束。不要套用 Windows 约束 |
| Go 模块 | 检查工具链与正式构建标签，准备新依赖后重跑回归 |

## 先在临时分支验证

```sh
git switch main &&
git merge --ff-only upstream/main &&
git switch codex/macos &&
git log --oneline HEAD..main
```

最后一条无输出就结束。否则先在当前 Mac 分支跑 `./macos/check` 和 `./macos/check full`，记录已有失败、跳过和超时。

```sh
trial="codex/check-$(git rev-parse --short main)" &&
git switch -c "$trial" &&
git merge --no-ff --no-commit main
git status
```

若分支名已存在，先查上次进度。冲突按行为逐项解决，只暂存核对过的文件。检查 `git diff --cached`，普通改动在同一环境重跑两条检查。依赖变化时保留旧环境，用独立干净环境验证新组合。对比具体用例和跳过原因，避免相同失败总数掩盖新问题。上游新功能若需补 Swift 界面，在交接时说明。确认无新增回归且已有问题已说明，再在同一终端完成合并。

```sh
git commit -m "Merge upstream main after macOS checks" &&
git switch codex/macos &&
git merge --ff-only "$trial"
```

交接时用 `git log -1 --merges --oneline` 和 `git merge-base codex/macos upstream/main` 核对合并与共同基线。需要发布到个人远端时再单独推送到 `origin`。

**中止与恢复**　在合并进行中用 `git merge --abort`，再切回 `codex/macos`。若只在临时分支提交，直接切回即可。已合入个人分支后，先确认合并提交第一父提交是原 Mac 版本，再在修复分支评估 `git revert -m 1 <合并提交号>` 并复测。撤销合并会影响后续再次引入同一批改动，优先考虑小范围修复。

## 共享源码修改清单

### Darwin 文件交付

自 v2.9.2 起，上游的 [兜底实现](../pan/internal/fsutil/rename_other.go) 会拒绝 macOS 上的所有安全改名，网盘和种子无法正常交付。将 Darwin 从兜底条件排除，在 [Darwin 实现](../pan/internal/fsutil/rename_darwin.go) 中使用已有的 x/sys/unix 和 `RENAME_EXCL`，让系统原子检查目标并改名。Windows、Linux 的实现不变。文件系统不支持时返回错误，禁止退回先检查再覆盖式改名。此操作只保护目标，源文件归属仍由调用方核实。

每次同步复核 [上游同名测试](../pan/internal/fsutil/rename_test.go) 和 [Mac 并发、目录与失效链接测试](../pan/internal/fsutil/rename_darwin_test.go)。上游提供等价的 Darwin 实现后，先用这些测试验证其行为，再移除本地实现和兜底条件改动。上游覆盖相同场景后再删重复测试。
