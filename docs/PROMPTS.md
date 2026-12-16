# Trina 提示词

## 2026-12-16 · 本地预览与旧工具下线

对话把本地 `browser` 放在可变的工具列表末尾、`finish` 之前。JSON 模式在需要预览时追加工具说明。下文按日期保留历史设计，旧版二进制角色提示和专用工具已下线。详见[本地预览](BROWSER_TOOLS.md)。

## 2026-11-19 · 题型路由与 Worker 交接契约

当前稳定 system 继续只放跨任务规则。任务首条 user 合同根据目标、附件路径和已绑定工具选择一个短路由模块，覆盖 Web/API、Binary/Pwn/Reverse、Crypto、Forensics/Stego、Code/Repository 和 General。路由只提供首个低成本观察、验证重点和收尾方向，不改变 ToolRegistry、ScopeGuard 或 Capability 租约。

原生工具协议用 `_depends_on` 表示对本批前序调用的依赖。参数取决于未知结果时，相关调用留到下一轮。提示词说明独立的本地读取可以并发完成，实际执行顺序见[架构与模块契约](ARCHITECTURE.md)。

Commander 与 Worker 使用版本化结果契约 `contract_version=1`。每个 Worker 终态都必须提供 `status`、`verified_facts`、`evidence_refs`、`failed_paths`、`remaining_questions` 和 `artifacts`。Worker 在返回 `RunState` 前异常时也生成失败契约，避免 Commander 收到空结果。旧的 `facts`、`intelligence`、`counters` 和 `performance` 字段继续保留以兼容报告与恢复。

Tool Policy 明确等待期间的推进方式：耗时命令先用 `terminal_start` 取得 job_id，再分析已有证据、调用独立工具或委派 Worker；有其他工作时不忙轮询，依赖输出时才查询/有界等待，交付前回收真实终态和证据。模型在本轮同步调用返回后才会发起下一次决策。新规则随新会话加载；旧会话使用 `/new` 生效。

Delegation 现在明确调用 `worker_tasks(spawn)` 分派独立分析/编码分支，并用 `result` 回收证据；主 Agent 继续关键路径。请求同时包含两个及以上互不依赖的交付物、目标或验证分支时，应在当前并发额度内主动分别 spawn，不无故串行，也不把单步小事拆成 Worker。仅在本入口真实提供委派宿主时适用，未接受或未完成的子任务不能作为成功结果。模型末尾运行状态列出最多 8 个当前子任务的 ID/状态/模型，保持稳定 system 前缀，避免反复复制完整对话。旧会话保留已有 system，更新需 `/new`。决策见 [ADR-0030](../ADR/0030-commander-delegation-and-live-grid.md) 与 [ADR-0037](../ADR/0037-proactive-workers-and-pluggable-task-modules.md)。

0.4.0（2026-11-14）补充编码与协作要求：先检查当前仓库约定和用户差异，用真实文件/命令工具完成修改与验证；允许在当前 main 分支按用户要求编辑。操作使用当前标准 API，普通正文不手写 DSML。共享 Todo、观察和失败经验可用于减少重复尝试；当前题的事实仍须独立验证。

交互角色来自 `trina/worker_roles.py`。`/worker` 为每个角色建立独立 ChatAgent，仅在初始化时追加简短方向说明，不把角色切换解释为新的权限。角色随历史快照恢复；旧聊天保留已有 system，采用更新提示词需要 `/new`。

2026-11-13：Trina 的稳定 system 定位为通用自主 Agent；具体任务类型只在任务合同中动态路由，涵盖 Web / API、Pwn、逆向、密码、取证、隐写、Misc、移动端、AI / ML 和综合题。题型决定验证方法，已注册工具决定可用能力。存在二进制工具只追加使用说明，不把对话和其他题型改成 Binary Worker。

系统保留 Engineering、Tool Policy、Exploration、Delegation、Workflow、Delivery、Completeness 七个模块。共同原则包括先读题和已有事实、验证一条端到端路径、按实际预算推进、停滞时改变方法、区分候选答案与权威判定，以及保存可复现工件和交接信息。跨题线索保留来源，并在当前题目上重新验证。

对话模式允许自然语言直接回答，普通问候不要求工具动作；分层提示词也不附加任务专用的“只允许工具或结束”协议。原生工具模式和 JSON 回退各自使用相符的运行合同。任务模式继续按工具动作和 final 协议执行。范围、工具 schema、预算和动态事实由现有运行层提供。靶场/比赛平台的临时规则使用 Capability 包中的 `AGENT.md`，只在对应租约的首条 user 任务合同中加载，不进入稳定 system。

## sapper-v2 参考

核对的是官方仓库 `N1nEmAn/sapper-v2` 的公开内容：

- [Commander standing orders](https://github.com/N1nEmAn/sapper-v2/blob/master/docker/commander/SKILL.md)：检查当前事实、按预算分配工作、复用已验证线索、停滞换方向、保存交接信息，以及核对 Flag 提交状态。
- [worker.sh 的 default_mission / general_mission](https://github.com/N1nEmAn/sapper-v2/blob/master/docker/commander/worker.sh)：自主推进、把发现记录为事实、及时验证与提交、明确报告阻塞，并继续可独立完成的替代路径。

这些原则经过改写后适配 Trina。sapper 的硬编码路径、实例和 Worker 数量、模型档位、密钥轮换、提交命令及固定时间表属于其部署，不进入 Trina system。提示词不承诺自动扩大工具、共享跨题状态或恢复旧调试进程。

## 生效与验证

新提示词在新建 Agent / 聊天初始化时加载，进程内已有会话与 `/resume` 保留保存的消息前缀。更新代码后重启 Trina 并使用 `/new`，可使新聊天采用新提示词。

`tests/test_brain.py`、`tests/test_binary.py` 和 `tests/test_tool_protocol.py` 验证任务与聊天定位、能力说明、两种提示词路径和动作协议；`tests/test_interactive.py` 验证控制台调用与错误回显。测试使用回放和本地夹具，不代表多题型实战得分或真实模型的响应时延测量。
