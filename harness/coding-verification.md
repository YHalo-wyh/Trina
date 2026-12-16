# 四任务离线实验

用一份故意失败的补丁验证调度、退回、单项重试和最终交付。模型回复使用固定 JSON。Git 建树、文件操作、生成补丁、运行检查、写回任务板和导出差异均由本地 Trina 实际执行。实验不会访问在线模型，也不会自动应用补丁。

## 1. 先看清单和期望

| 任务 | 文件与依赖 | 第一次结束 | 指定重试后 |
| --- | --- | --- | --- |
| inspect | 只读 `base.py`，无前置 | accepted，尝试 1 次 | accepted，仍为 1 次 |
| core | 写 `core.py`，等待 inspect | changes_requested，返回 0 的实现不符合默认值 1 | accepted，第 2 次实现返回 1 |
| cli | 写 `cli.py`，等待 core | blocked，尝试 0 次 | accepted，尝试 1 次 |
| docs | 写 `docs.py`，等待 core | blocked，尝试 0 次 | accepted，尝试 1 次 |

[计划](fixtures/team/plan.json)声明依赖和权限。[第一次回放](fixtures/team/first.json)让调研者读取源码，再写一个错误实现。[重试回放](fixtures/team/retry.json)纠正实现并生成两个下游文件。回放按任务名和角色匹配，验收角色给出固定批准。真实检查命令仍须成功，模型批准无法替代命令。

## 2. 建立独立仓库并执行

适用于 Windows PowerShell，从 Trina 源码根目录开始，要求 Python 3.10+、已装项目依赖和 Git。下面整个代码块可以一次粘贴。脚本把产品源码加到本次进程的模块路径，将 Git 示例仓库、配置和运行数据放到全新 `tmp/team-demo-…` 目录。配置放在示例仓库外，避免把运行产物当成未跟踪源码。

```powershell
$root = (Get-Location).Path
$fixtures = Join-Path $root 'harness/fixtures/team'
$box = Join-Path $root ('tmp/team-demo-' + [guid]::NewGuid().ToString('N'))
$repo = Join-Path $box 'project'
New-Item -ItemType Directory -Path $repo -Force | Out-Null
$py = (Get-Command python.exe).Source
$oldPath = $env:PYTHONPATH
$oldUtf8 = $env:PYTHONUTF8
$env:PYTHONPATH = $root
$env:PYTHONUTF8 = '1'
$config = Join-Path $box 'demo.yaml'
Set-Content -LiteralPath $config -Value 'llm: {backend: replay, max_steps: 8}' -Encoding ascii
Push-Location $repo
try {
    git init -q -b main
    Set-Content -LiteralPath base.py -Value 'a = 1' -Encoding ascii
    Set-Content -LiteralPath check.py -Encoding ascii -Value @'
from core import default
ok = default() == 1
print("PASS" if ok else "FAIL: expected 1")
raise SystemExit(0 if ok else 1)
'@
    git add -- base.py check.py
    git -c user.name=Harness -c user.email=dev@example.invalid -c commit.gpgSign=false commit -qm base
    if ($LASTEXITCODE -ne 0) { throw 'baseline' }
    $base = git rev-parse HEAD
    $check = @('--check', $py, '-B', 'check.py')
    $raw = & $py -m trina team run --config $config --plan "$fixtures/plan.json" --review --replay "$fixtures/first.json" @check
    if ($LASTEXITCODE -ne 1) { throw 'expected first run to return 1' }
    $first = ($raw -join [Environment]::NewLine) | ConvertFrom-Json
    $first.tasks | Format-Table id, status, attempt
    if ($first.metrics.accepted -ne 1 -or $first.head -ne $base) { throw 'first run' }
    $id = $first.run_id
    $raw = & $py -m trina team resume $id --config $config --retry core --replay "$fixtures/retry.json" @check
    if ($LASTEXITCODE -ne 0) { throw 'resume' }
    $last = ($raw -join [Environment]::NewLine) | ConvertFrom-Json
    $last.tasks | Format-Table id, status, attempt
    if ($last.metrics.accepted -ne 4 -or (git rev-parse HEAD) -ne $base -or (git status --porcelain)) { throw 'delivery' }
    git apply --check -- $last.patch
    if ($LASTEXITCODE -ne 0) { throw 'patch' }
    git diff --stat $base $last.head
} finally {
    Pop-Location
    $env:PYTHONPATH = $oldPath
    $env:PYTHONUTF8 = $oldUtf8
}
```

运行结束后会回到原目录，保留 `$box`、`$first` 和 `$last` 供检查。本实验故意让第一次 CLI 退出码为 1。若在首次运行前就收到 2，先查目录、参数、解释器和文件编码。先保存第一份 JSON，再恢复相同运行。后续报告会反映最新状态。

## 3. 从失败输出确定重试范围

![首次结果，inspect 通过，core 被退回，cli 与 docs 阻塞](../docs/assets/coding/retry.png)

在同一个 PowerShell 会话执行。原始命令参数和文件路径留在本机，下面只投影必要字段。

```powershell
$before = $first.tasks | Where-Object id -eq 'core'
$after = $last.tasks | Where-Object id -eq 'core'
$before.last_failure | Select-Object exit_code, seconds
$after.receipt | Select-Object exit_code, approved
$first.run_id -eq $last.run_id
$before.last_failure.exit_code -eq 1
$after.receipt.exit_code -eq 0
$after.result.patch_sha256 -eq $after.receipt.patch_sha256
$last.metrics | Select-Object accepted, total, rework, conflicts
```

前四个布尔判断均应为 True。首次 `head` 等于原始 `base`，说明失败候选未进入集成版本。`core` 的 `last_failure` 和 `receipt` 分别说明失败与通过。检查两个后继时，用任务名匹配记录，别依赖两个末端的先后顺序。

## 4. 核对交付

![单项重试后四项通过，集成提交和补丁路径已遮盖](../docs/assets/coding/accepted.png)

1. `$last.metrics.accepted` 应为 4，`total` 为 4，`rework` 为 1。`$last.tasks` 中仅 core 的 `attempt` 为 2。
2. `git diff --stat` 的范围是初始提交到最终集成提交。应只出现 `core.py`、`cli.py`、`docs.py`，共新增 4 行。`base.py` 和 `check.py` 仍是原内容。
3. `git apply --check` 在示例仓库只验证可应用性。`git rev-parse HEAD` 保持初始值，`git status --porcelain` 为空。总补丁文件名使用集成提交摘要，单项补丁有各自的 SHA-256，二者不要混用。
4. 检查 `$box/runs/<run_id>/state.json`、`$box/reports/` 与 `$box/logs/`。快照关联主控、执行和验收日志。工作树清理异常时搜索 `team.worktree_retained`，不要强制移除未知文件。

## 5. 改一个条件再验证

| 只改变一项 | 预期观察 | 独立自动化用例 |
| --- | --- | --- |
| 省略写计划的检查命令 | 创建阶段拒绝，无候选补丁 | `BoardTests.test_validation_and_modes` |
| 在首次失败后改变检查参数 | 恢复被拒绝，原任务保留 | `TeamIntegrationTests.test_failed_check_blocks_downstream_resume_from_same_base` |
| 已读取的文件被其他提交更新 | 过期候选不能直接进入 head | `TeamIntegrationTests.test_outdated_read_does_not_promote_otherwise_clean_patch` |
| 送审后补丁字节变化或独立复核拒绝 | 不更新集成版本 | `TeamIntegrationTests.test_changed_patch_and_negative_independent_review_are_rejected` |
| 取消后迟到写回 | 旧租约不能改变状态 | `BoardTests.test_release_and_cancel_are_fenced` |

```bash
python -m unittest -v tests.test_team tests.test_team_protocol
```

## 6. 如何解释结果

测试脚本只验证默认值和三个文件的交付范围。它不判断帮助文本质量，也不衡量在线模型、延迟或并行加速。两个下游具备并行条件，若要证明运行时间实际重叠，需进一步比对事件时间。

上面两张图截自本机 WSLg 的 Xfce 终端。要看到同样的变化，在首次运行后、执行 `resume` 前暂停。在同一示例仓库另开终端，用相同的模块路径和配置启动 `python -m trina console --config <配置路径>`，输入 `/team status <运行编号>`。保留这个页面，执行完重试后按 Enter 刷新。具体环境见[取证记录](evidence.md)。
