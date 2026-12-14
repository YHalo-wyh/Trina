"""Worker 按需读取共享待办、事实索引以及其他 Worker 的执行经验。"""
from __future__ import annotations

from .registry import ParamSpec, Tool, ToolResult, ToolSpec


def _runtime(ctx):
    return ctx.extra.get("coordination_runtime")


class SharedContext(Tool):
    spec = ToolSpec(
        name="shared_context",
        summary="按需查看当前 Swarm 的共享 Todolist、Intent 前沿和已验证事实索引；非 Swarm 会话不可用",
        category="coordination",
        action_level="detect",
        read_only=True,
        params={
            "limit": ParamSpec("int", "最多返回事实和待办条目数", required=False, default=24),
            "include_facts": ParamSpec("bool", "是否返回已验证事实索引", required=False, default=True),
        },
    )

    def run(self, ctx, limit=24, include_facts=True):
        runtime = _runtime(ctx)
        if runtime is None:
            return ToolResult(ok=False, error="当前不是 Swarm Worker，没有共享协作上下文")
        data = runtime.worker_view(limit=limit, include_facts=include_facts)
        return ToolResult(
            summary=(f"Planner {data['planner_rounds']} 轮，待办 {len(data['ready'])} 可执行 / "
                     f"{len(data['running'])} 执行中，事实 {sum(data['fact_counts'].values())} 条"),
            data=data,
        )


class SharedTraceSearch(Tool):
    spec = ToolSpec(
        name="shared_trace_search",
        summary="检索本次 Swarm 其他 Worker 的观察和失败摘要，再用 shared_trace_get 读取必要步骤",
        category="coordination",
        action_level="detect",
        read_only=True,
        params={
            "query": ParamSpec("str", "检索词，可包含工具、错误、资产或技术名称"),
            "limit": ParamSpec("int", "最大命中数", required=False, default=8),
        },
    )

    def run(self, ctx, query, limit=8):
        runtime = _runtime(ctx)
        if runtime is None:
            return ToolResult(ok=False, error="当前不是 Swarm Worker，没有共享执行留痕")
        rows = runtime.search_traces(query, exclude_intent=str(ctx.extra.get("intent_id") or ""), limit=limit)
        return ToolResult(summary=f"命中 {len(rows)} 条其他 Worker 记录", data={"matches": rows})


class SharedTraceGet(Tool):
    spec = ToolSpec(
        name="shared_trace_get",
        summary="按 Intent 和可选步骤号读取其他 Worker 的完整执行记录，用于复用有效观察或避开失败路径",
        category="coordination",
        action_level="detect",
        read_only=True,
        params={
            "intent_id": ParamSpec("str", "来源 Intent ID"),
            "step_ids": ParamSpec("list", "可选步骤号列表", required=False, default=[]),
            "limit": ParamSpec("int", "最大返回数", required=False, default=20),
        },
    )

    def run(self, ctx, intent_id, step_ids=None, limit=20):
        runtime = _runtime(ctx)
        if runtime is None:
            return ToolResult(ok=False, error="当前不是 Swarm Worker，没有共享执行留痕")
        if intent_id == str(ctx.extra.get("intent_id") or ""):
            return ToolResult(ok=False, error="请直接查看当前 Worker 历史；该工具只用于其他 Intent")
        rows = runtime.get_trace(intent_id, step_ids=step_ids or (), limit=limit)
        return ToolResult(summary=f"读取 Intent {intent_id} 的 {len(rows)} 条记录", data={"trace": rows})


def _build_fgs_seed(state: Any, target: str) -> str:
    """从父任务状态提取紧凑只读 FGS 事实种子，供短命战术 Worker 免重复枚举直接切入。"""
    lines: list[str] = []
    for host, host_state in sorted((getattr(state, "hosts", None) or {}).items()):
        ports = [
            f"{port}/{info.get('service') or 'tcp'}"
            for port, info in sorted((host_state.ports or {}).items())[:12]
        ]
        if ports:
            lines.append(f"- 主机 {host} 已知开放端口: {', '.join(ports)}")
        if host_state.technologies:
            lines.append(f"- 主机 {host} 技术栈: {', '.join(host_state.technologies[:8])}")
        if host_state.web_paths:
            lines.append(f"- 已发现路径: {', '.join(host_state.web_paths[:12])}")
    verified_creds = [
        f"{c.username}@{c.service or c.target}"
        for c in (getattr(state, "credentials", None) or [])
        if getattr(c, "verified", False) and getattr(c, "username", "")
    ]
    if verified_creds:
        lines.append(f"- 已验证凭据身份: {', '.join(verified_creds[:8])}")
    confirmed = [
        f"[{f.vuln_class}] {f.title} @ {f.url or f.target}"
        for f in (getattr(state, "findings", None) or [])
        if f.status in {"verified", "exploited"}
    ]
    if confirmed:
        lines.append(f"- 已确认突破点: {'；'.join(confirmed[:6])}")
    if not lines:
        return ""
    header = f"## FGS 上游已确认事实（目标 {target}；直接复用以下事实，专注验证当前战术假设）"
    return header + "\n" + "\n".join(lines)


def _extract_verified_facts(task_id: str, item: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """将子 Worker 经工具确认的客观 verified_facts 转换为父 RunState.absorb 标准格式。"""
    result = item.get("result") if isinstance(item.get("result"), dict) else {}
    verified = result.get("verified_facts") if isinstance(result.get("verified_facts"), list) else []
    evidence_refs = list(item.get("evidence_refs") or result.get("evidence_refs") or [])
    facts: dict[str, list[Any]] = {}
    for entry in verified:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        if kind == "asset" and entry.get("host"):
            facts.setdefault("hosts", []).append({"host": entry["host"], "alive": bool(entry.get("alive", True))})
        elif kind == "port" and entry.get("port") is not None:
            facts.setdefault("ports", []).append({
                "host": entry.get("host", item.get("target", "")),
                "port": int(entry["port"]),
                "service": entry.get("service", ""),
                "version": entry.get("version", ""),
            })
        elif kind == "technology" and entry.get("value"):
            facts.setdefault("services", []).append({
                "host": entry.get("host", item.get("target", "")),
                "technology": entry["value"],
            })
        elif kind == "path" and entry.get("value"):
            facts.setdefault("paths", []).append({
                "host": entry.get("host", item.get("target", "")),
                "url": entry["value"],
            })
        elif kind == "credential" and entry.get("username"):
            facts.setdefault("credentials", []).append({
                "target": entry.get("target", item.get("target", "")),
                "service": entry.get("service", ""),
                "username": entry["username"],
                "verified": bool(entry.get("verified", True)),
                "source": f"worker:{task_id}",
            })
        elif kind == "flag" and entry.get("value"):
            facts.setdefault("flags", []).append({
                "value": entry["value"],
                "source": entry.get("source") or f"worker:{task_id}",
            })
        elif kind == "finding" and entry.get("title") and entry.get("class"):
            f_refs = list(entry.get("evidence_refs") or evidence_refs[:4])
            if f_refs:
                facts.setdefault("findings", []).append({
                    "title": entry["title"],
                    "vuln_class": entry["class"],
                    "target": entry.get("target", item.get("target", "")),
                    "url": entry.get("target", "") if str(entry.get("target", "")).startswith(("http://", "https://")) else "",
                    "status": entry.get("status", "verified"),
                    "confidence": "high",
                    "tool": f"worker:{task_id}",
                    "evidence": [{"id": ref, "kind": "subworker_ref", "worker_task": task_id} for ref in f_refs],
                })
    evidence: list[dict[str, Any]] = []
    if facts or evidence_refs:
        artifacts = result.get("artifacts") if isinstance(result.get("artifacts"), dict) else {}
        evidence.append({
            "id": f"worker-{task_id}",
            "kind": "subworker",
            "worker_task": task_id,
            "subworker_run_id": result.get("run_id", ""),
            "workspace": artifacts.get("workspace", ""),
            "evidence_refs": evidence_refs[:50],
            "successful": item.get("status") == "completed",
        })
    return facts, evidence


class WorkerTasks(Tool):
    """Commander 的异步委派工具；没有宿主会话时明确不可用。"""
    TACTICAL_DEFAULT_STEPS = 8
    TACTICAL_DEFAULT_SECONDS = 180

    spec = ToolSpec(
        name="worker_tasks", category="delegation", action_level="exploit",
        summary="向独立 Worker 委派分支（支持 tactical 短命轻装战术验证与事实回填）；查看结果、最多等待10秒、发送补充或取消指定任务",
        params={
            "action": ParamSpec("str", "操作", enum=["spawn", "list", "result", "wait", "message", "cancel"]),
            "task_id": ParamSpec("str", "唯一任务名称", required=False, default=""),
            "target": ParamSpec("str", "目标或附件路径", required=False, default=""),
            "goal": ParamSpec("str", "完整任务与停止条件。明确独立方向可写：独立任务：A；B。带依赖可写：任务计划：1. A；2. B [依赖:1]", required=False, default=""),
            "mode": ParamSpec("str", "standard 常规委派；tactical 短命轻装战术验证（自动注入 FGS 事实种子并收敛步数）", required=False, default="standard", enum=["standard", "tactical"]),
            "max_steps": ParamSpec("int", "可选单任务最大步数（0 使用默认预算；tactical 模式默认收敛至 8 步）", required=False, default=0),
            "absorb_facts": ParamSpec("bool", "读取完成结果时是否将子任务已验证的客观事实并入当前任务状态（tactical 任务默认吸收）", required=False, default=False),
            "deliverable": ParamSpec("str", "交付物及验收条件", required=False, default=""),
            "context_key": ParamSpec("str", "输入版本或研究上下文；同目标不同输入时区分任务", required=False, default=""),
            "depends_on": ParamSpec("list", "依赖的任务名称", required=False, default=[]),
            "model": ParamSpec("str", "空则继承子模型设置", required=False, default=""),
            "reasoning_effort": ParamSpec("str", "空则继承；实际支持档位由模型校验", required=False, default=""),
            "profile": ParamSpec("str", "已保存供应商名称", required=False, default=""),
            "max_attempts": ParamSpec("int", "Worker 异常后的最大执行尝试次数", required=False, default=1),
            "text": ParamSpec("str", "给指定任务的补充", required=False, default=""),
            "wait_seconds": ParamSpec("float", "有界等待秒数，最多10", required=False, default=1),
        },
    )

    def required_level(self, params):
        return "detect" if params.get("action") in {"list", "result", "wait"} else "exploit"

    def run(self, ctx, action, task_id="", target="", goal="", depends_on=None, model="", reasoning_effort="",
            profile="", max_attempts=1, text="", wait_seconds=1, deliverable="", context_key="",
            mode="standard", max_steps=0, absorb_facts=False):
        manager = ctx.extra.get("subworkers")
        if manager is None:
            return ToolResult(ok=False, error="此入口没有 Commander 委派宿主；不可递归创建子 Worker")
        try:
            tactical_registry: set[str] = ctx.extra.setdefault("_tactical_worker_tasks", set())
            if action == "spawn":
                from ..swarm import TaskSpec, task_llm
                from ..llm import make_backend
                if not task_id or not target or not goal.strip() or len(goal) > 12000:
                    raise ValueError("spawn 必须提供 task_id、target 和不超过12000字的完整 goal")
                if int(max_steps) < 0 or int(max_steps) > 200:
                    raise ValueError("max_steps 必须在 0..200 之间")
                budget = ctx.config.subworker
                effective_goal = goal
                step_cap = int(max_steps) if int(max_steps) > 0 else budget.max_steps
                sec_cap = budget.max_seconds
                if mode == "tactical":
                    if int(max_steps) == 0:
                        step_cap = min(self.TACTICAL_DEFAULT_STEPS, budget.max_steps) if budget.max_steps > 0 else self.TACTICAL_DEFAULT_STEPS
                    sec_cap = min(self.TACTICAL_DEFAULT_SECONDS, budget.max_seconds) if budget.max_seconds > 0 else self.TACTICAL_DEFAULT_SECONDS
                    seed = _build_fgs_seed(ctx.state, target)
                    if seed and "## FGS 上游已确认事实" not in effective_goal:
                        effective_goal = f"{effective_goal.rstrip()}\n\n{seed}"
                        effective_goal = effective_goal[:12000]
                task = TaskSpec(task_id, target, effective_goal, depends_on=tuple(depends_on or ()),
                                max_steps=step_cap, max_seconds=sec_cap,
                                model=model, reasoning_effort=reasoning_effort, profile=profile,
                                max_attempts=max(1, int(max_attempts)), deliverable=deliverable,
                                context_key=context_key, tactical=(mode == "tactical"))
                accepted = manager.submit(ctx.config, task, backend_factory=ctx.extra.get("subworker_backend_factory") or make_backend)
                if accepted and mode == "tactical":
                    tactical_registry.add(task_id)
                if accepted and (inbox := ctx.extra.get("completion_inbox")) is not None:
                    inbox.watch_worker(manager, task_id)
                requested_llm = None if accepted else task_llm(manager.runtime.config, task)
                return ToolResult(summary="已接收委派，尚未完成" if accepted else "等价任务已存在，未重复执行",
                                  data={"accepted": accepted, "mode": mode, "max_steps": step_cap,
                                        "task_id": task_id if accepted else next(
                                      (t.id for t in manager.runtime.tasks if t.target == target
                                       and t.goal.strip().casefold() == effective_goal.strip().casefold()
                                       and t.context_key == context_key
                                       and manager.runtime._task_llms[t.id] == requested_llm
                                       and (t.aggregate or t.depends_on == tuple(depends_on or ()))
                                       and (not deliverable or t.deliverable == deliverable)), task_id),
                                        "run_id": manager.runtime.run_id})
            if action in {"message", "cancel"}:
                manager.task_control(task_id, action, text)
                return ToolResult(summary="补充已入队，下个决策点读取" if action == "message" else "已请求取消，等待真实终态")
            if action == "wait":
                if not 0 <= wait_seconds <= 10:
                    raise ValueError("wait_seconds 必须在0..10之间")
                import time
                from ..scope import ensure_execution_active
                deadline = time.monotonic() + wait_seconds
                while manager.running and time.monotonic() < deadline:
                    ensure_execution_active()
                    item = manager.task_result(task_id) if task_id else None
                    if item and item["status"] not in {"pending", "running"}:
                        break
                    manager.thread.join(timeout=min(.1, max(0, deadline - time.monotonic())))
            if action in {"result", "wait"} and task_id:
                item = manager.task_result(task_id)
                if item is None:
                    raise ValueError("未找到任务；先用 list 查看实际名称")
                settled = item.get("status") not in {"pending", "running"}
                if settled and (inbox := ctx.extra.get("completion_inbox")) is not None:
                    inbox.acknowledge(item.get("stream_id") or manager.runtime.event_bus.stream_id, task_id)
                absorbed_set: set[str] = ctx.extra.setdefault("_absorbed_worker_tasks", set())
                should_absorb = settled and (bool(absorb_facts) or task_id in tactical_registry) and task_id not in absorbed_set
                merged_facts: dict[str, Any] = {}
                merged_evidence: list[dict[str, Any]] = []
                if should_absorb:
                    merged_facts, merged_evidence = _extract_verified_facts(task_id, item)
                    if merged_facts or merged_evidence:
                        absorbed_set.add(task_id)
                        ctx.audit.append("worker.facts_absorbed", worker_task=task_id,
                                         fact_keys=sorted(merged_facts), evidence_count=len(merged_evidence))
                return ToolResult(
                    summary=f"{task_id} · {item['status']}" + (f"（已回填 {len(merged_facts)} 类客观事实）" if merged_facts else ""),
                    data={**item, "facts_absorbed": bool(merged_facts)},
                    facts=merged_facts,
                    evidence=merged_evidence,
                )
            return ToolResult(summary=manager.badge or "暂无任务", data={"tasks": manager.rows(), "running": manager.running})
        except (ValueError, RuntimeError, TimeoutError) as exc:
            return ToolResult(ok=False, error=str(exc))


TOOLS = [SharedContext(), SharedTraceSearch(), SharedTraceGet(), WorkerTasks()]
