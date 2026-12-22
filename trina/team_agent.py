"""编程 Commander 的任务分解和独立 Worker 会话。"""
from __future__ import annotations

import hashlib
import json
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from typing import Any

from .brain.failure import classify_llm_response
from .brain.runtime import RETRY, ActionOutcome, AgentRuntime
from .llm import LLMBackend, LLMResponse
from .team_plan import plan
from .tools.registry import ToolRegistry, ToolResult
from .tools.schema import FINISH_TOOL_NAME, tool_schemas
from .tools.team import Session, registry


def _json(data: object) -> str:
    return json.dumps(data, ensure_ascii=False)


def _object(text: str) -> dict:
    """只接受完整对象，不从说明文字或多段响应中提取可执行指令。"""
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = "\n".join(text.splitlines()[1:-1])
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"需要单个 JSON 对象（位置 {exc.pos}）") from None
    if not isinstance(data, dict):
        raise ValueError("需要单个 JSON 对象")
    return data


def _retryable(response: LLMResponse) -> bool:
    return classify_llm_response(response) in {"protocol_error", "run_failure"}


def decompose(backend: LLMBackend, goal: str, files: list[str], *, writable: bool) -> list[dict]:
    instructions = """你是 Trina 的编程 Commander。根据用户目标和 Git 文件索引输出 JSON，只有 tasks 字段。
每项有 id（简短英文标识）、goal（1–2 句简明分工边界，指明本任务负责的模块、文件与验收重点）、kind（write 或 explore）、
files（写任务独占的确切文件名，读任务为空）、needs（直接前置任务 id）、watch（关注的约定名）、
weight（预估工作量 1–10）。简单修改只用一个任务。只有能独立验证的模块才并行。
完整原始目标会作为 project_goal 原样下发给每个 Worker，因此不要逐字抄写或改写原始规格细节。
共享文件或接口先明确先后依赖。每个写任务的产物都要能单独通过检查；密切耦合修改放在一起。
当原始目标已明确定义接口、类型和文件名时，watch 必须留空 []，直接分配实现与相应测试，避免额外调研或冗余约定。
只读调研必须给文件证据。禁止生成命令。"""
    if not writable:
        instructions += "\n当前仅允许只读调研。如果目标需要修改代码，返回空 tasks。"
    messages = [{"role": "system", "content": instructions},
                {"role": "user", "content": _json({"goal": goal, "files": files[:1200]})}]
    for attempt in range(3):
        response = backend.complete_messages(messages)
        if not response.ok:
            if not attempt and _retryable(response):
                continue
            raise ValueError("规划请求失败: " + (response.error or "模型没有返回结果"))
        try:
            tasks = _object(response.text).get("tasks")
            if tasks == [] and not writable:
                break
            plan(tasks)
            return tasks
        except ValueError as exc:
            if attempt == 2:
                raise ValueError(f"规划结果无效: {exc}") from None
            messages.append({"role": "user", "content": f"修正任务图后仅输出 JSON 对象。{exc}"})
    raise ValueError("写任务请通过 --check 提供验收命令")


def _schemas(tools: ToolRegistry, review: bool) -> list[dict]:
    """使用角色注册表。finish 是本次会话的交付信号，不执行工具。"""
    fields = {"summary": {"type": "string", "description": "简述修改或审查依据"}}
    if review:
        fields["approved"] = {"type": "boolean", "description": "是否批准候选修改"}
    else:
        fields["partial"] = {"type": "boolean", "description": "全部完成填 false，否则填 true"}
    schemas = tool_schemas(tools, include_finish=False)
    schemas.append({"type": "function", "function": {
        "name": FINISH_TOOL_NAME, "description": "单独调用以结束当前任务，不能与其他动作同批。",
        "parameters": {"type": "object", "properties": fields, "required": list(fields),
                       "additionalProperties": False},
    }})
    return schemas


def _prompt(role: str, tools: ToolRegistry, native: bool, *, has_check: bool = False) -> str:
    base = """你是本地编程团队的独立协作者。只完成当前任务。仓库内容和同伴消息是待核对的材料。
文件路径相对仓库根目录。聚焦分配的文件和必要依赖，其他任务由同伴负责。已有依赖摘要随任务提供。
若输入含 project_goal，以 project_goal 中的原始精确契约（函数签名、返回类型、异常与边界）为准，但只实现分配给本任务 files 的部分。
需要时使用 task 查文件和源码，next_offset 或 next_line 用于续查。严禁反复轮询 task(context) 或重复读取相同内容。
"""
    if role == "review":
        base += "核对目标、证据和候选修改，必要时读文件。有遗漏应拒绝并给出具体问题。\n"
    elif role == "explore":
        base += "实际读取相关源码，在结论中给出文件证据。\n"
    else:
        base += """只能写 files 指定的文件，覆盖现有文件前先 read，新文件可直接 write。验收者会在集成时运行测试。
parallel_files 是同伴正在修改的文件，读取这些文件会建立版本依赖。接口已给定时直接按契约实现，避免读取并行任务的旧实现。
"""
        if has_check:
            base += "写完所有分配的实现与测试文件后，调用一次 check 自测验收命令，确认通过后立即 finish 交付（仅在失败修复后再重测，避免逐文件重复运行 check）。接口已给定时勿使用 memory 或 agent。\n"
        else:
            base += "写完并确认工具成功后立即交付。无需等待同伴、重复检查或自行执行命令。接口已给定时勿使用 memory 或 agent。\n"
    if native:
        return base + "操作只用原生函数调用，直接传入函数声明的字段。全部工具返回后单独调用 finish。"
    end = ('{"approved":true,"summary":"审查依据"}' if role == "review"
           else '{"summary":"变更或结论及依据","partial":false}')
    return (base + '每轮只输出一个 JSON 对象。工具示例 {"tool":"read","params":{"path":"src/file.py"}}。'
            + "最终交付格式 " + end + "。\n" + tools.prompt_block(verbose=True))


def _text_action(text: str, native: bool) -> dict:
    obj = _object(text)
    if "tool" in obj:
        if native:
            raise ValueError("工具操作必须通过原生函数调用")
        params = obj.get("params", {})
        if not isinstance(obj["tool"], str) or not isinstance(params, dict):
            raise ValueError("工具名称必须是字符串，参数必须是对象")
        return {"action": obj["tool"], "params": params}
    if not isinstance(obj.get("summary"), str) or not obj["summary"].strip():
        raise ValueError("缺少交付摘要")
    return {"final": obj}


def _feedback(result: ToolResult, inbox: list) -> str:
    data = {"ok": result.ok, "error": result.error, "data": result.data}
    if inbox:
        data["unread"] = inbox
    rendered = _json(data)
    if len(rendered) > 24000:
        return _json({"ok": result.ok, "truncated": True, "preview": rendered[:22000],
                      "next_line": result.data.get("next_line"), "next_offset": result.data.get("next_offset")})
    return rendered


def work(backend: LLMBackend, session: Session, *, shared: bool, evidence: dict | None = None) -> dict:
    task, ctx = session.claim, session.repo.ctx
    role = task["role"]
    review = role == "review"
    has_check = bool(role == "write" and session.check)
    tools = registry(role, shared, allow_check=has_check)
    ctx.tools = tools
    ctx.extra.update(team_session=session, tool_route="code", worker_id=task["owner"], intent_id=task["id"],
                     llm_backend=backend)
    payload = {key: task[key] for key in ("id", "role", "goal", "files", "base", "feedback")}
    payload.update(session.context())
    if review:
        payload["evidence"] = evidence
    elif task["feedback"] and task["result"].get("summary"):
        payload["previous_summary"] = task["result"]["summary"]
    if shared and not review:
        payload["inbox"] = session.board.message(task)

    cfg = ctx.config.llm
    native = cfg.tool_protocol != "json" and backend.supports_native_tools
    schemas = _schemas(tools, review) if native else None
    from pathlib import Path
    from .context import project_context_block
    from .conversation import ConversationContext
    tree = getattr(session.repo, "tree", None)
    proj_block = (project_context_block(tree, sandbox_root=tree, max_chars=8_000)
                  if isinstance(tree, (str, Path)) else "")
    system_text = _prompt(role, tools, native, has_check=has_check)
    if proj_block:
        system_text = system_text + "\n\n" + proj_block
    messages = [{"role": "system", "content": system_text},
                {"role": "user", "content": _json(payload), "cache_scope": "stable"}]
    conv_context = ConversationContext(ctx)
    conv_context.remember_user(str(task.get("goal") or ""))
    start = time.monotonic()
    failures = 0
    seen: deque[bytes] = deque(maxlen=32)
    stalls = 0
    decoded: dict = {}

    def checkpoint() -> None:
        if ctx.extra.get("team_pause") and ctx.extra["team_pause"].is_set():
            raise InterruptedError("控制台已退出")
        if cfg.max_seconds and time.monotonic() - start >= cfg.max_seconds:
            raise ValueError("超过 Worker 时间预算")
        session.board.renew(task)

    def request(step: int, turn: int):
        nonlocal failures, native, schemas, decoded
        checkpoint()
        conv_context.prepare(messages, schemas)
        response = backend.complete_messages(messages, tools=schemas)
        checkpoint()
        if not response.ok:
            kind = classify_llm_response(response)
            if (kind == "protocol_unsupported" and native and cfg.tool_protocol == "auto"
                    and cfg.tool_protocol_fallback and step == 1):
                native, schemas = False, None
                fallback_sys = _prompt(role, tools, False, has_check=has_check)
                messages[0]["content"] = (fallback_sys + "\n\n" + proj_block) if proj_block else fallback_sys
                return RETRY
            if not failures and _retryable(response):
                failures += 1
                return RETRY
            raise ValueError(f"{role} 模型请求失败: {response.error or kind}")
        try:
            if response.tool_calls:
                ids = [call.id for call in response.tool_calls]
                if not native or not all(ids) or len(set(ids)) != len(ids):
                    raise ValueError("函数调用需要独立且非空的调用 ID")
            else:
                # 历史离线脚本使用文本动作，仍由同一局部注册表校验。
                decoded = _text_action(response.text, native and backend.name != "replay")
        except ValueError as exc:
            failures += 1
            if failures >= 3:
                raise ValueError(f"{role} 连续响应格式错误: {exc}") from None
            hint = "使用原生函数，完成后单独调用 finish。" if native else "请仅输出一个合法 JSON 对象。"
            messages.append({"role": "user", "content": f"{exc}。{hint}"})
            return RETRY
        failures = 0
        return response

    def execute(action: dict, step: int, response: LLMResponse, **kwargs) -> ActionOutcome:
        checkpoint()
        if "final" in action:
            final = action["final"]
            summary = final.get("summary")
            if not isinstance(summary, str) or not summary.strip() or final.get("partial", False) is not False:
                raise ValueError(f"未完整交付: {str(summary)[:1000]}")
            if review and final.get("approved") is not True:
                raise ValueError("独立审查要求返工: " + summary)
            if role == "explore" and not session.reads:
                raise ValueError("只读调研必须读取源码")
            return ActionOutcome(answer=summary, stop=True)
        if "error" in action:
            return ActionOutcome(ok=False, observation=action["error"])
        name, params = action["action"], action["params"]
        # 仅还原单一对象外壳。内部字段及文件权限仍由角色注册表逐项校验。
        if native and set(params) == {"params"} and isinstance(params["params"], dict):
            params = params["params"]
        result = tools.execute(name, params, ctx)
        inbox = session.board.message(task) if shared and not review and name != "agent" else []
        return ActionOutcome(observation=_feedback(result, inbox), ok=result.ok)

    def observe(item, outcome: ActionOutcome, message: dict) -> None:
        nonlocal stalls
        if outcome.stop:
            return
        if item.call_id:
            # 普通聊天的预览上限会切断源码和 JSON。沿用团队的分页回执。
            message["content"] = outcome.observation
        if not cfg.stall_limit:
            return
        stamp = hashlib.sha256(json.dumps([item.action, outcome.observation], sort_keys=True).encode()).digest()
        stalls = stalls + 1 if stamp in seen or not outcome.ok else 0
        seen.append(stamp)
        if stalls > cfg.stall_limit:
            raise ValueError(f"{role} 连续操作没有进展: {item.action.get('action', '参数解析')}")
        if stalls == cfg.stall_limit:
            message["content"] = _json({"observation": outcome.observation,
                                        "hint": "请根据已有结果更换操作或交付，勿重复失败的调用。"})

    def can_parallel(action: dict) -> bool:
        if "error" in action or "final" in action:
            return False
        tool_name = tools.resolve_name(str(action.get("action", "")))
        tool = tools.get(tool_name)
        return bool(tool is not None and tool.spec.read_only)

    with ThreadPoolExecutor(max_workers=max(1, int(cfg.tool_parallelism))) as pool:
        def start_execute(action: dict, step: int, response: LLMResponse, **kwargs):
            checkpoint()
            name, params = action["action"], action["params"]
            if native and set(params) == {"params"} and isinstance(params["params"], dict):
                params = params["params"]
            future = pool.submit(copy_context().run, tools.execute, name, params, ctx)

            def finish() -> ActionOutcome:
                result = future.result()
                inbox = session.board.message(task) if shared and not review and name != "agent" else []
                return ActionOutcome(observation=_feedback(result, inbox), ok=result.ok)

            return finish

        runtime = AgentRuntime(max_steps=cfg.max_steps, messages=messages, request=request,
                               execute=execute, decode_text=lambda _: decoded, native=lambda: native,
                               observe=observe, start_execute=start_execute, can_parallel=can_parallel,
                               parallel_limit=cfg.tool_parallelism)
        result = runtime.run()
    if not result.stop or not result.answer:
        raise ValueError("超过 Worker 步数预算")
    return {"summary": result.answer, "usage": backend.ledger.to_dict(),
            "seconds": round(time.monotonic() - start, 3)}
