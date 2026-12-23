# 统一运行事件与断点续流

## 先确定要查哪条记录

| 问题 | 记录与定位方式 | 能得出的结论 |
| --- | --- | --- |
| 模型提出的动作有没有被调度 | [pi 生命周期](../trina/pi_core.py) 的 `turn`、`payload.position` 和 `payload.call_id` | 对照 `tool_execution_start` 和 `tool_execution_end`，区分已交给入口和批内跳过 |
| 工具在运行时经历了什么 | [EventBus](../trina/events.py) 中的 `stream_id`、`seq` 和调用编号 | 从已提交的申请、校验、开始、输出和终态记录恢复过程。拒绝可能发生在工具启动前 |
| 这次变更是否通过验收 | [团队任务板](../trina/team_board.py) 的运行编号、任务 ID、认领版本、候选提交及回执 | 核对已接受的集成版本，定位实际测试输出与补丁 |

例如模型要求先读后写，读取完成后用户要求暂停写入。写入位置仍会得到一条带原调用 ID 的失败回执。内核没有把这个写入交给工具注册表，因此也不应期待数据库里有一次实际写文件的开始记录。内核的事件订阅只在当前进程内生效。具体例子见[批内转向复验](../harness/pi-runtime.md#2-重现一次批内转向)。

## 持久化事件

模型请求、工具调用、后台作业、任务调度和协作图变更使用 `trina.events.EventBus`。每次独立运行在 `runs/<run-id>/events.sqlite3` 保存事件；Swarm 的 Worker 共同写入所属 Commander 的事件库，`run_id/task_id/worker_id` 保留具体来源。原有 JSONL 哈希链审计、状态文件和报告继续保存。

## 事件溯源原理

[![工具申请、校验、开始、结束和状态变化的时间线。每次事件提交后，读者可实时订阅、按序重放或接着上次的位置读取。](assets/trina-events.png)](assets/trina-events.svg)

按 `call_id` 找到同一次工具调用，再按 `seq` 排序。`tool.requested` 表示收到请求，`tool.started` 才表示开始执行。若结果是 `denied` 且没有开始记录，先查拒绝原因。若出现 `tool.started`，再看 `tool.finished` 中的状态和输出。只有产出事实或证据时，才会额外发布 `state.updated`。

[EventBus.publish](../trina/events.py) 每收到一条事件就写入数据库，事务提交后才通知订阅者。程序中断后，终端可以按游标重读记录。编程团队重试时，[CodeTeam](../trina/team.py) 从 TeamBoard 读取当前任务状态和集成版本，历史工具回执仅用于核对。

## 事件信封

| 字段 | 含义 |
|---|---|
| `version` | 当前协议版本为 1 |
| `stream_id` | 事件库所属运行；重开同一事件库必须匹配 |
| `seq` | SQLite 事务分配的单调序号；在同一事件流中比较 |
| `run_id` | 生产事件的具体运行 ID，包括 Worker 尝试号 |
| `kind` | 事件类型 |
| `time` | 生产时间，Unix 秒 |
| `source` | runtime、worker、commander、executor、background 或 recovery |
| `task_id/worker_id` | Swarm 来源；普通聊天为空 |
| `call_id` | 一次工具或后台作业的关联 ID |
| `payload` | 独立 JSON 快照；敏感字段按配置脱敏 |

事件身份是 `(stream_id, seq)`。不同事件库的数字序号不能互相替代。订阅者获得的对象与生产者原参数相互独立，订阅者修改对象不改变已提交记录。

## 生命周期

```text
model.started → model.connected → model.text_delta / model.thinking_delta → model.tool_call → model.finished
             ↘ model.retry → model.connected（收到响应头前断连，同一 request_id）
             ↘ model.error → model.finished（ok=false）→ model.retry（仅可恢复故障）
user.message → assistant.delta（同一 message_id，delta 为新增正文）→ assistant.message（终稿）

tool.requested
  → tool.approval_requested（显式启用审批时）
  → tool.validated → tool.started → tool.output（stdout/stderr/log）
  → tool.finished
  → state.updated（产出事实或证据时）

job.started → job.output → job.finished
task.started → task.finished
coordination.* → runtime.checkpoint / runtime.finished
```

参数错误、未知工具、不可用、控制器拒绝、人工拒绝和护栏拒绝均产生终态；未获执行许可的调用没有 `tool.started`。终态包含 `completed/failed/denied/invalid/unavailable/timed_out/cancelled/interrupted`。原生模型调用 ID 另存于 `model.tool_call.native_call_id`，工具执行使用本地 `call_id`。

从 v0.6.61 起，注册表发布的 `tool.finished` 随工具结果保留 `category`。等待线程超时或工作线程先检测到 `run.tool_timeout` 到期时，`category` 和 `status` 均为 `timed_out`。主动停止记为 `cancelled`，普通执行异常记为 `failed`。读取旧事件或没有工具结果的事件时，以 `status` 判断终态。

终端重放时按 `message_id` 累积 `assistant.delta`。带 `final=false` 的 `assistant.message` 可替换尚未确认的正文，并兼容旧版累计快照。带 `final=true` 的事件保留完整终稿，空终稿清除临时正文。

一条用户消息可能对应多段正文。`final=true` 表示这段正文已经结束，后面仍可能出现工具调用和新的模型回复。对话把随工具返回的公开说明写入历史，终端依次显示说明、工具卡和后续答复。模型没有返回公开正文时，终端不会用 `model.thinking_delta` 填补空白。

主对话中，`EventTranscript` 每累计四次没有随附正文的 `tool.finished` 就显示一行「工具进度」。统计按工具名和真实终态分组，跳过后台作业和其他 Worker。新的用户消息或非空正文终稿会重置计数。实时显示和完整重放使用同一规则，事件库里没有额外的 `assistant.message`。

`model.error` 在本次模型请求确定失败时发布。收到响应头前连接关闭时，重连沿用同一 `request_id`。交互对话的重连次数由 `llm.connection_retries` 决定。传输层的 `model.retry` 包含 `attempt/delay/failure_kind` 和 `max_attempts`。取消重连时，`model.finished` 的 `finish_reason` 为 `retry_cancelled`。终端按 `(stream_id, request_id)` 对错误去重。鉴权和额度错误直接返回。`model.connected` 表示已经收到响应头。

模型的网络分片不等于持久事件分片：`ModelEventStream` 将同类增量按约 30Hz 合并，首块立即投递，4096 字符阈值、类型切换、终态和异常均强制刷新，暂停中的尾块也由定时器刷新。重放时拼接增量仍可还原相同文本。`visible_text` 标记正文是否由事件投影直接负责，避免与 Chat 的已过滤正文重复。思考字段单列展示，不能混入正文或事实图。同进程订阅可直接使用已提交的独立事件快照；发现序号缺口或投递失败时仍使用原有持久重放路径。SQLite 的事务、FULL 同步及命名消费者确认规则保持。

工具输出仍受执行租约约束。调用超时后，迟到线程不能追加输出事件或提交隔离状态。前台命令通过原有 `run_external` 放行后，在 `scope.execute_streamed` 读取两个输出管道并处理取消和进程树回收。后台作业有独立生命周期，启动调用返回后仍可继续产生 `job.output`；会话关闭会等待作业终态事件完成。

终端按 `call_id` 原位更新工具状态、输入、输出、stderr、错误、耗时和退出码。普通说明、原生调用前的正文及最终回答直接在主内容区排版。正文流、工具窗口和历史重放都使用相同的事件投影，工具参数不会作为回答正文显示。

## 持久化与消费确认

SQLite 连接创建后的第一条语句固定为 `PRAGMA busy_timeout=5000`，之后才在独立步骤中启用 WAL 并逐条执行 Schema；`SQLITE_BUSY` 族（包括 `_RECOVERY`、`_SNAPSHOT`、`_TIMEOUT`）做有界指数退避重试，重试耗尽时错误信息带出 DB 路径。WAL 事务先提交，再通知订阅者；订阅者异常不会回滚已经执行的动作，错误保存在 `EventBus.errors`。回放与实时消费都从同一份事件表读取，不在两种模式之间切换临时队列。

大于内联阈值的事件字段和大状态会外置到 `blobs/<sha256[:2]>/<sha256>`，事件行只保留结构化字段、短摘要、SHA-256 和相对路径；`replay` / `runtime_payload` 读取时校验并还原。重放遇到被截断、损坏或缺少 blob 的事件行时跳过该行并把原因记入 `EventBus.recovery_warnings`，继续恢复后续有效事件，不中断整场任务。`EventBus(":memory:", stream_id)` 可切换到纯内存后端，供压测与单测使用。

公开事件及 CLI 输出按配置脱敏；`state.updated` 和 `runtime.checkpoint` 在同一事务的内部状态表保留完整快照，供 Commander 投影与恢复使用。内部状态与原有 `state.json/swarm.json` 保存同等完整的任务数据，避免脱敏后的凭据改变事实身份或失去可用性。事件库按运行工件保管，公开重放不导出内部状态表。

`replay(after=N)` 严格读取 `seq > N`。`subscribe(...).poll()` 维护本地游标；带 `name` 的消费者调用 `ack()` 后，游标才持久化。进程在处理后、确认前退出时，该批次会再次投递，因此消费者应按事件身份去重。命名消费者需要固定筛选条件；更换用途或筛选条件时使用新的名称。

回调订阅在本进程生产事件时顺序投递；跨进程订阅使用 `poll(timeout=...)`。同进程通知使用条件变量，跨进程最多每 100ms 检查新提交。事件表保留全部记录，显示缓冲和协作 trace 的裁剪不删除事件。

```powershell
# 重放成与控制台一致的正文和工具窗口
python -m trina events runs/<run-id>/events.sqlite3

# 从序号 120 之后继续，持续输出 JSONL
python -m trina events runs/<run-id>/events.sqlite3 --after 120 --follow --json

# 命名消费者保存进度，下次使用同一命令接续
python -m trina events runs/<run-id>/events.sqlite3 --consumer inspector --follow --json

# 仅查看一个 Worker 任务的工具事件
python -m trina events runs/<swarm-id>/events.sqlite3 --task main --kind 'tool.*' --json
```

用 `python -m trina events runs/<run-id>/events.sqlite3 --latency` 从已有事件库读取延迟分布。加 `--json` 输出以秒为单位的 p50、p95 和样本数。报告区分响应头、首段思考或正文、首段正文，以及同轮最后一个工具终态到下次请求起点。跨用户消息、运行和 Worker 的事件独立配对。现有 `model.started` 在聊天中早于上下文准备，因此到响应头的时间包含本地准备、连接和供应商等待。首段输出使用实际记录的思考或正文增量，缺少对应事件时该指标跳过这一请求。

流式后端返回传输计时时，`model.finished` 同时保存到响应头、到首个模型数据事件及连接复用字段。延迟报告单列 HTTP 阶段，新建连接统计只采纳明确标记为未复用的样本。旧日志继续提供事件级计时。

## Commander 调度与恢复

Commander 在自己的线程消费 Worker 的 `tool.finished/state.updated`，验证任务、Worker 和尝试运行 ID 后更新 Trace 和事实图。真实事实在 Worker 返回前即可进入协作平面；新事实触发图修订，下一轮 Planner 读取最新图。依赖仍按任务终态解锁，普通输出和重复事实不增加规划轮。

Future 完成、Intent 变更和事实发布通过同一事件流唤醒 Commander。200ms 超时只用于检查外部暂停、停止等信号。任务 DAG、能力租约和独立 Worker 状态继续遵循原有执行规则。

检查点先作为 `runtime.checkpoint` 事务提交，再原子替换 `swarm.json`。检查点保存 `commander_cursor` 和协作投影。恢复时先读取较新的已提交事件快照，再接收尚未消费的 Worker 事实；原在途 Intent 回收到新尝试。旧工具调用没有完成记录时标记 `interrupted`。

事件重放恢复显示、观察和调度投影，不重新发起历史网络请求或执行历史命令。Swarm 执行恢复仍以任务为单位，旧原生进程及在途模型请求不复活。Planner 保持确定性的 DAG 调度，不从任意模型文本自动生成研究分支。

## 验证入口

`tests/test_events.py` 覆盖并发顺序、深层快照、字段脱敏、确认与未确认游标、跨进程续流、重放和实时衔接、订阅异常重试、工具终态、真实命令增量、迟到线程拒绝、终端去重及实时事实调度。`test_runtime_status.py`、`test_registry.py`、`test_swarm.py` 和 `test_chat_resume.py` 检查既有取消、护栏、租约与恢复规则。
