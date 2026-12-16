# 离线验证 pi 底座

在仓库根目录执行。需要 Python 3.10 以上版本和项目依赖。第一组测试使用固定的模型响应和内存回调，无需模型密钥、网络、容器或真实业务项目。测试直接运行 [AgentRuntime](../trina/brain/runtime.py) 和 [pi 事件流](../trina/pi_core.py)。

[行为要求](../规约/编程运行时.md#pi-底座的运行契约) · [决策依据](../ADR/0061-pi-runtime-boundaries.md) · [项目级 Harness](README.md)

## 1. 先核对加载的是哪个版本

```bash
git rev-parse --short HEAD
python -m trina --version
python -c "import trina.pi_core as p, trina.brain.runtime as r; print(p.__file__, r.__file__)"
python -m unittest -v tests.test_pi_core tests.test_agent_runtime
```

先确认模块来自当前工作区。两份文件分别覆盖生命周期、队列和批量动作。运行结果需保留测试名、退出码、跳过原因和首个失败断言。公开材料中将绝对路径换成仓库相对路径。

## 2. 重现一次批内转向

场景为先读文件再写入。读取时，用户改口要求先给结论。实验用两个固定调用和一个记录器代替实际文件操作。它可以验证运行时是否把写入交给执行器，文件权限和工作区隔离另由[沙箱用例](README.md#编程沙箱复验)验证。

用仓库环境运行下面的 Python 代码。可以在根目录执行 `python -` 后粘贴，Linux 用 Ctrl+D 结束输入，Windows 用 Ctrl+Z 再按回车。

```python
from trina.brain.runtime import ActionOutcome, AgentRuntime
from trina.llm.base import LLMResponse, ToolCall

messages, executed, events = [], [], []
responses = iter([
    LLMResponse(tool_calls=[
        ToolCall("c1", "read", '{"path":"sample.txt"}'),
        ToolCall("c2", "write", '{"path":"sample.txt","content":"new"}'),
    ]),
    LLMResponse(text="只汇总读取结果"),
])

def execute(action, step, response, *, call_id, **kwargs):
    executed.append(call_id)
    if call_id == "c1":
        runtime.steer("先别写")
    return ActionOutcome(observation="read-ok")

runtime = AgentRuntime(
    max_steps=4, messages=messages, request=lambda *_: next(responses),
    execute=execute, decode_text=lambda _: None, native=lambda: True,
)
runtime.subscribe(events.append)
outcome = runtime.run()
receipts = [row for row in messages if row["role"] == "tool"]
ends = [(e.payload["call_id"], e.payload["ok"])
        for e in events if e.type == "tool_execution_end"]
print("executed", executed)
print("receipts", ends)
print("rounds", runtime.rounds, "steps", runtime.steps)
assert executed == ["c1"]
assert [row["tool_call_id"] for row in receipts] == ["c1", "c2"]
assert "未执行" in receipts[1]["content"]
assert ends == [("c1", True), ("c2", False)]
assert (runtime.rounds, runtime.steps) == (2, 1)
assert outcome.answer == "只汇总读取结果"
```

预期输出如下。

```text
executed ['c1']
receipts [('c1', True), ('c2', False)]
rounds 2 steps 1
```

核对时先看 `executed` 判断实际提交，再看 `receipts` 检查配对，最后看轮数和动作步数。若两条调用都进入执行器，说明转向检查太晚。若只返回一条回执，下一轮模型会缺少 `c2` 的结果。若步数为 2，说明跳过动作也占用了执行预算。

## 3. 每次只改变一个条件

以下方法位于 [TestPiCore](../tests/test_pi_core.py)。用 `python -m unittest -v tests.test_pi_core.TestPiCore.方法名` 定位单个场景。

| 改变的条件 | 观察点 | 失败时先查 |
| --- | --- | --- |
| `test_history_limit_does_not_limit_delivery` 将历史容量设为 0 或 2 | 连发三条，监听器都收到三条，历史分别保留零条或最后两条。两次退订后不再收到事件 | `PiEventStream.emit` 中历史截断和监听器快照的顺序 |
| `test_request_exception_closes_lifecycle_and_propagates` 让请求抛错 | 异常仍交给调用方，末条事件为 `agent_end` | `AgentRuntime.run` 的 `finally`，以及入口对异常的处理 |
| `test_steer_preserves_submitted_parallel_group` 允许两项并发 | 收取第一份结果时前两项均已提交。两项均收齐，第三项跳过，共三条回执 | 组建并行组、遍历 `pending` 和重新检查队列的位置 |
| `test_followup_queue_continues_without_restarting_agent` 预先放一条追加消息 | 一个生命周期、两轮请求、零个动作，答复来自第二轮 | 文本收尾分支、`_drain_followup` 与下一轮入口 |
| `test_retry_and_followup_share_round_budget` 将预算设为 2，首轮要求重试 | 两轮请求，零个动作。第二轮注入追加消息后没有第三轮请求 | `rounds` 增加的位置及循环入口的两个上限 |

## 4. 分别验证真实入口

```bash
python -m unittest -v tests.test_interactive.TestAgentHumanHooks.test_steering_queue_reaches_agent tests.test_omp_ux.TestOmpUx.test_followup_queue_and_pop_latest_draft
python -m unittest -v tests.test_parallel_tool_calls.ParallelToolCallTests.test_failure_isolated_and_call_ids_stay_in_model_order tests.test_agent_runtime.AgentRuntimeTests.test_stop_cancels_remaining_calls_but_keeps_protocol_complete
python -m unittest -v tests.test_team_protocol
python -m unittest -v tests.test_events.EventTests.test_acknowledged_cursor_survives_reopen_unacked_delivery_repeats tests.test_events.EventTests.test_recovery_marks_open_call_interrupted_without_reexecuting
python -m unittest -v tests.test_team.TeamIntegrationTests.test_failed_check_blocks_downstream_resume_from_same_base
```

- **控制台**检查人工补充到达任务入口、尾随消息入队和撤回。直接调用内核的队列测试无法代替键盘和会话测试。
- **批量动作**检查一个调用失败后其余回执仍按模型顺序交付，停止后保留原生调用配对。
- **编程 Worker**检查错误协议、重复调用 ID、传输重试、调研读集与审查结论。该层会接触临时工作树。
- **持久化事件**检查游标确认前后重开数据库的差别，以及中断恢复不重跑原工具。
- **团队验收**在临时 Git 仓库中确认失败补丁没有推进集成指针，下游仍受阻，正确重试后才放行。需要 Git。

## 5. 记录一次可交接的结果

记录版本和提交、入口、固定输入、预算、实际提交 ID、逐项回执、`rounds`、`steps`、停止原因与命令退出码。涉及持久化时再加事件流标识、序号和确认点。涉及团队时再加任务 ID、候选提交、补丁摘要和验收结果。日志中的用户指令与源码只保留必要的脱敏片段。

最后运行 `python -m scripts.verify_contract` 和 `python -m scripts.verify_course_pack`，确认新增文档、机器规则、用例声明和课程链接仍相互对应。工作单只收录已允许的结构检查。行为测试结果按[项目验证协议](project-verification.md)另外保留。
