# 项目验证工作单

对应 TR-28。设计理由见 [ADR-0058](../ADR/0058-project-verification.md)，命令实现见 [project_verification.py](../scripts/project_verification.py)，自动化反例见[工作单测试](../tests/test_project_verification.py)。

离线规约和课程文档检查可以用工作单交接。一个工作单绑定一个仓库路径、一个工作单 ID 和一组显式指定的输入文件。`runs/project-verification/<ID>/STATE.json` 保存输入哈希、已登记轮次及带文件引用的结论。结果明细写入同目录下的 `checks/`。这些文件保存在本地运行产物目录。

## 建立工作单并执行检查

在仓库根目录执行。工作单和前提 ID 均为 1 至 48 位小写字母、数字或连字符，首字符必须是小写字母或数字。每个 `--input` 绑定一个本地普通文件的 SHA-256。工作单同时绑定工作区和自身编号，复制到其他目录后不能直接续用。

```text
python -m scripts.project_verification init docs-refs --input pyproject.toml --input 需求/需求.md --input 规约/规约.md --input 规约/规约.json --input 规约/编程运行时.md --input docs/course/traceability.json
```

把下面的计划按 UTF-8 保存到 `runs/docs-refs-plan.json`。同一检查在一轮里只能出现一次。预计时间与总预算使用正整数秒，预计时间之和不能大于预算。这里预算 10 秒，两条检查各预计 3 秒，剩下 4 秒可以吸收波动。实际执行共享同一个剩余时间。

这张工作单能发现列出的输入变化。若还要绑定测试代码、ADR 或图像，请在初始化时继续追加 `--input`。没有显式列出的文件即使被检查器读取，也不会自动进入输入哈希清单。

```json
{
  "premise": "index-matches-checkout",
  "checks": [
    {"id": "V-CONTRACT", "estimated_s": 3},
    {"id": "V-COURSE", "estimated_s": 3}
  ],
  "budget_s": 10,
  "expected_signal": "索引来自当前仓库，规约声明和课程包引用均能在本地找到",
  "failure_criterion": "任一检查非零退出，定位首个失效引用",
  "alternative": "核对文档迁移记录，更新追踪索引后以新的前提复验"
}
```

```text
python -m scripts.project_verification preflight docs-refs --plan runs/docs-refs-plan.json
python -m scripts.project_verification run docs-refs --plan runs/docs-refs-plan.json
python -m scripts.project_verification events docs-refs --premise index-matches-checkout
python -m scripts.project_verification show docs-refs
python -m scripts.project_verification handoff docs-refs
```

当前入口复用 `V-CONTRACT` 和 `V-COURSE` 两项固定仓库检查。计划总耗时超出预算、缺少判据、输入变化或前提已有轮次时，启动前直接返回错误。实际执行给每条检查传递剩余时间，首个失败或超时结束本轮。检查期间发生输入漂移时保留输出及漂移原因。`started` 表示轮次已登记且结果尚未落盘。意外终止后保留这条记录，复盘时能看到已经消耗过一次机会。

`preflight` 只读核对工作区绑定、输入哈希、检查计划及证否记录。返回 `ready` 和具体原因，拒绝时退出码为 2。`run` 取得工作单锁后使用同一套校验。预检结果反映读取当时的状态。

每轮在 `STATE.json` 中保存开始、每项检查的开始与结束、整轮结束四类事件，记录工作单 ID、前提 ID、时间和状态。结果落盘后，结束事件附证据路径和哈希。`events` 默认读取最近一轮。旧工作单可以继续查看状态和证据，早期轮次的事件数组为空。

## 怎样判断一个步骤完成了

| 步骤 | 判定依据 | 失败时先查 |
| --- | --- | --- |
| init | 生成版本 1 的工作单，输入按相对路径去重排序，初始 rounds 与 verdicts 为空 | 已有同名工作单、路径不在仓库内、文件不存在 |
| preflight | 只读检查返回 ready，列出前提、检查及预期结果路径 | 拒绝原因见下表。此时没有消耗轮次 |
| run | 持锁重查后先登记 round.started，每条检查都有开始和完成事件 | 先看已完成的最后一个检查，再看有无超时或输入漂移 |
| 写出结果 | checks 下的 JSON 记录 status、elapsed_s 和 results。工作单另存结果文件的 SHA-256 | 文件晚于事件出现或缺失时保留现场，核对进程状态 |
| record | verdicts 关联前提、结论和独立证据的路径与摘要 | 结论已存在、输入变化、试图使用工作单自身或摘要视图作证据 |
| handoff | 输出工作单相对位置、证否总数和前八个证否编号 | 需要全部历史时查 show，不要据简报推断没有其他轮次 |

### 预检拒绝

| reason 代码 | 解释和处理 |
| --- | --- |
| `invalid_work_order` | 工作单缺失、格式异常或仓库与编号不匹配。回原目录核对绑定 |
| `input_changed` | 输入已变更或缺失。确认新范围后新建工作单 |
| `invalid_plan` | 文件或 JSON 无效、检查重复、前提缺少判据或预算不足。修订计划再预检 |
| `already_registered` | 该前提已登记。先看原轮次事件，保留未落盘记录 |
| `premise_refuted` | 前提已有反证。先阅读证据，提出可区分的新判断 |
| `result_path_conflict` | 目标输出位置已被占用。不得覆盖来源不明的旧结果 |
| `invalid_replacement` | replaces 没有指向同一工作单中已证否的前提 |
| `replacement_evidence_changed` | 反证缺失或摘要变化。保留原引用，重新确认材料 |

### 运行状态和退出码

| 状态 | 可以得出的结论 | 下一步 |
| --- | --- | --- |
| `started` | 已登记，尚无完整结束记录 | 检查事件与活跃进程。不要删除锁或假定未执行 |
| `passed` | 本轮声明的检查在预算内全部返回 0，绑定输入复核通过 | 核对明细，再决定要登记的判断 |
| `failed` | 已有检查非零，余下检查未继续 | 找到首条失败及输出，不把后续项记为通过 |
| `timed_out` | 剩余时间不足、执行器超时或结束时达到预算 | 区分工具卡住和预算过低。超时本身不能证明前提错误 |
| `interrupted`、`runner_error` | 用户中断或执行器异常 | 先确认已有副作用和保存的输出，再决定复验输入 |
| `input_changed` | 最终复核发现输入漂移，原本通过或失败的结果失去稳定基线 | 重新绑定。超时或中断同时发生时保留原状态，另查 binding_error |
| `evidence_changed` | 报告生成时发现证据变化或缺失 | 回原始位置核对，不能拿旧摘要重新盖章 |

预检接受返回 0，拒绝返回 2。运行完成且 passed 返回 0，其他已登记运行结果返回 1。参数、预检或工作单操作错误返回 2。生成报告时存在无法读取的工作单会返回 1。按最后事件和退出码一起判断，避免把成功读取失败记录当成验证成功。

## 写回证据再交接

按上例检查两份索引均通过时，先核对结果文件里两条命令的退出码。只把已经验证的范围记为 verified。

```text
python -m scripts.project_verification record docs-refs index-matches-checkout verified --evidence runs/project-verification/docs-refs/checks/index-matches-checkout.json --conclusion "本次绑定输入下规约和课程索引检查通过" --recheck "任一输入变化后新建工作单复验"
```

通过与证否两条示例只选择与实测一致的一条。记录成功不会运行额外测试，也不会改写编程团队的验收状态。

用实际检查输出或工作区内的复核记录提交结论。文件引用带 SHA-256。若本轮复核证否了示例前提，可按下例记录。

```text
python -m scripts.project_verification record docs-refs index-matches-checkout refuted --evidence runs/project-verification/docs-refs/checks/index-matches-checkout.json --conclusion "当前索引含失效引用" --recheck "更新索引后复跑 V-CONTRACT 和 V-COURSE"
```

同一前提的结论只能按相同证据幂等提交。新计划如需替代旧前提，在 JSON 增加 `"replaces": "index-matches-checkout"`，并为新前提使用新 ID。工作单校验旧反证的文件哈希。程序按前提 ID 去重，维护者负责判断改名后的两个前提是否相同。超时、运行错误和中断会保留为独立状态，交接者应结合证据判定结论。

交接时发 `handoff` 的输出即可。它给出 `STATE.json` 路径、最多八个已证否的前提 ID 和总数。接手方用 `show` 查看完整清单及证据引用。检查结束后先落盘再交接，后续验证由命令退出和结果文件确认。输入内容变更后，按新的输入创建工作单。

## 查阅工作单状态

```text
python -m scripts.project_verification report
```

`runs/project-verification/STATUS.md` 列出本地工作单、最近轮次、最近检查、已证否条数及详情入口。每个工作单的 `REJECTED.md` 每行列出一条证否，展示结论、绑定输入、证据哈希和复验方式。生成时复核输入与证据的 SHA-256，内容变化或文件缺失时标为需复验。检查进程若在写回结果前退出，索引显示“结果未落盘”。交接前重新运行 `report` 即可刷新两份视图，原始 `STATE.json` 保持权威记录。

常见复验入口见[验证接口](harness-manifest.md#4-sensor可执行验证接口)。涉及规约声明和实现路径用 `V-CONTRACT`，涉及课程引用、链接和工件用 `V-COURSE`。
