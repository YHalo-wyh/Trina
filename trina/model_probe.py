"""Saturn 风格模型接入与全维度能力体检（连通性 / SSE & TTFT / Native Tools / 思考链 / 排障建议）。

探针严格控制极小 token 开销（max_tokens <= 48）与短超时，支持注入测试替身离线单测。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from .brain.failure import classify_llm_response

_PROBE_TOOL_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "trina_probe_ping",
            "description": "Connectivity probe tool. Call this tool once with echo='ok'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "echo": {"type": "string", "description": "Short echo string"},
                },
                "required": ["echo"],
            },
        },
    }
]


@dataclass
class ModelProbeReport:
    provider_id: str
    model: str
    base_url: str = ""
    api: str = "chat"
    context_window: int = 0
    connectivity_ok: bool = False
    connectivity_detail: str = ""
    catalog_count: int = 0
    streaming_ok: bool = False
    ttft_ms: int | None = None
    total_ms: int = 0
    streaming_error: str = ""
    native_tools_supported: bool | None = None
    native_tools_detail: str = ""
    reasoning_detected: bool = False
    suggestions: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.streaming_ok

    def format_brief(self) -> str:
        if not self.streaming_ok:
            hint = f" · 建议：{self.suggestions[0]}" if self.suggestions else ""
            return f"模型验证失败：{self.streaming_error or self.connectivity_detail}{hint}"
        ttft = f"TTFT {self.ttft_ms}ms" if self.ttft_ms is not None else f"{self.total_ms}ms"
        tools_tag = (
            "Tools ✓" if self.native_tools_supported is True
            else ("Tools ⚠(建议json)" if self.native_tools_supported is False else "Tools —")
        )
        reason_tag = " · Reasoning ✓" if self.reasoning_detected else ""
        return f"模型验证通过 · {self.model} · SSE ✓ ({ttft}) · {tools_tag}{reason_tag}"

    def format_report(self) -> str:
        conn = f"✓ {self.connectivity_detail}" if self.connectivity_ok else f"✗ {self.connectivity_detail or '连接失败'}"
        if self.catalog_count:
            conn += f"（目录 {self.catalog_count} 项）"
        if self.streaming_ok:
            ttft = f"TTFT {self.ttft_ms}ms / " if self.ttft_ms is not None else ""
            sse = f"✓ 流式正常（{ttft}总耗时 {self.total_ms}ms）"
        else:
            sse = f"✗ {self.streaming_error or '流式探针未通过'}"
        if self.native_tools_supported is True:
            tools = f"✓ 支持原生 Tool Calling（{self.native_tools_detail or '1-tool 探针通过'}）"
        elif self.native_tools_supported is False:
            tools = f"⚠ 不支持或未返回原生 Tool Calling（{self.native_tools_detail or '建议切换 tool_protocol=json'}）"
        else:
            tools = "— 未执行（流式探针未通过）"
        reasoning = "✓ 检测到 reasoning_content 思考链" if self.reasoning_detected else "— 未检测到思考链字段"
        window = f"{self.context_window:,} tokens" if self.context_window else "自动推断"
        lines = [
            f"模型全维度体检 · {self.provider_id or '当前配置'} / {self.model} ({self.api})",
            f"  1. 连通与鉴权   {conn}",
            f"  2. SSE 与延迟   {sse}",
            f"  3. 原生工具     {tools}",
            f"  4. 思考链回传   {reasoning}",
            f"  5. 上下文窗口   {window}",
        ]
        if self.suggestions:
            lines.append("  诊断建议：")
            for tip in self.suggestions:
                lines.append(f"    - {tip}")
        return "\n".join(lines)


def _diagnose_error(error: str, base_url: str = "") -> list[str]:
    text = str(error or "")
    low = text.casefold()
    tips: list[str] = []
    if any(tok in low for tok in ("401", "403", "unauthorized", "invalid api key", "incorrect api key")):
        tips.append("检查 API Key 是否有效、是否过期或对应环境变量名称是否正确。")
    elif any(tok in low for tok in ("402", "insufficient", "quota", "balance", "余额")):
        tips.append("账户余额或配额不足，请充值或更换可用供应商。")
    elif any(tok in low for tok in ("404", "not found", "model_not_found")):
        if base_url and "/v1" not in base_url.rstrip("/"):
            tips.append("请求地址可能缺少 /v1 后缀，或所填模型 ID 不在该供应商目录中。")
        else:
            tips.append("模型 ID 可能拼写有误或未被当前供应商开放，可用 /model list 查看目录。")
    elif any(tok in low for tok in ("429", "rate limit", "overloaded", "529")):
        tips.append("供应商当前限流或过载，Trina 已启用断连自动退避重试，也可稍后复检。")
    elif any(tok in low for tok in ("ssl", "certificate", "tls")):
        tips.append("TLS 证书校验失败，检查代理设置或目标 HTTPS 地址。")
    elif any(tok in low for tok in ("timed out", "timeout", "connection refused", "unreachable")):
        tips.append("网络不可达或超时，检查本机外网代理（HTTP_PROXY/HTTPS_PROXY）与地址可达性。")
    return tips


def probe_provider_model(
    backend: Any,
    *,
    provider_id: str = "",
    base_url: str = "",
    model: str = "",
    api: str = "chat",
    context_window: int = 0,
    check_catalog: bool = True,
) -> ModelProbeReport:
    """对指定后端与模型执行 Saturn 风格六维能力体检。"""
    report = ModelProbeReport(
        provider_id=provider_id,
        model=model or str(getattr(getattr(backend, "config", None), "model", "") or ""),
        base_url=base_url or str(getattr(getattr(backend, "config", None), "base_url", "") or ""),
        api=api or str(getattr(getattr(backend, "config", None), "api", "chat") or "chat"),
        context_window=int(context_window or 0),
    )

    # 1. 连通性与目录探测
    if check_catalog and hasattr(backend, "check_connectivity"):
        try:
            ok, msg = backend.check_connectivity()
            report.connectivity_ok = bool(ok)
            report.connectivity_detail = str(msg or ("连接正常" if ok else "连接失败"))
        except Exception as exc:  # noqa: BLE001
            report.connectivity_ok = False
            report.connectivity_detail = str(exc)
    if check_catalog and hasattr(backend, "list_remote_models"):
        try:
            models = backend.list_remote_models()
            if isinstance(models, (list, tuple)):
                report.catalog_count = len(models)
                if not report.connectivity_ok and models:
                    report.connectivity_ok = True
                    report.connectivity_detail = "目录可达"
        except Exception:
            pass

    # 2. SSE 流式 + TTFT + 思考链探针
    started = time.perf_counter()
    first_chunk_at: float | None = None
    saw_reasoning = False

    def _on_event(event: Any) -> None:
        nonlocal first_chunk_at, saw_reasoning
        kind = getattr(event, "type", "") or getattr(event, "kind", "")
        if kind in ("text_delta", "thinking_delta") and first_chunk_at is None:
            first_chunk_at = time.perf_counter()
        if kind == "thinking_delta" and getattr(event, "delta", ""):
            saw_reasoning = True

    messages = [{"role": "user", "content": "Reply with OK."}]
    try:
        if hasattr(backend, "complete_messages"):
            resp = backend.complete_messages(messages, on_event=_on_event, max_tokens=32)
        else:
            resp = backend.complete("", "Reply with OK.", max_tokens=32)
    except Exception as exc:  # noqa: BLE001
        report.streaming_ok = False
        report.streaming_error = str(exc)
        report.total_ms = int((time.perf_counter() - started) * 1000)
        report.suggestions.extend(_diagnose_error(report.streaming_error, report.base_url))
        return report

    report.total_ms = int((time.perf_counter() - started) * 1000)
    if first_chunk_at is not None:
        report.ttft_ms = max(1, int((first_chunk_at - started) * 1000))
    if getattr(resp, "reasoning", ""):
        saw_reasoning = True
    report.reasoning_detected = saw_reasoning

    if not getattr(resp, "ok", False):
        report.streaming_ok = False
        report.streaming_error = str(getattr(resp, "error", "") or "模型返回失败")
        report.suggestions.extend(_diagnose_error(report.streaming_error, report.base_url))
        return report

    report.streaming_ok = True
    if not report.connectivity_ok:
        report.connectivity_ok = True
        report.connectivity_detail = "对话端点可达"

    # 3. 1-Tool 原生 Tool Calling 能力探针
    if hasattr(backend, "complete_messages"):
        tool_messages = [
            {
                "role": "user",
                "content": "Call tool `trina_probe_ping` with echo='ok'. Do not explain.",
            }
        ]
        try:
            tool_resp = backend.complete_messages(
                tool_messages,
                tools=_PROBE_TOOL_SCHEMA,
                max_tokens=48,
            )
            if getattr(tool_resp, "ok", False) and getattr(tool_resp, "tool_calls", None):
                called = tool_resp.tool_calls[0].name
                report.native_tools_supported = True
                report.native_tools_detail = f"已返回 tool_call: {called}"
            else:
                report.native_tools_supported = False
                err = str(getattr(tool_resp, "error", "") or "")
                kind = classify_llm_response(tool_resp)
                if kind == "protocol_unsupported":
                    report.native_tools_detail = "供应商声明不支持原生 tools"
                elif err:
                    report.native_tools_detail = err[:80]
                else:
                    report.native_tools_detail = "模型返回纯文本而非 tool_calls"
                report.suggestions.append(
                    "该模型/中转未通过原生 Tool Calling 探针，如执行工具异常可在配置中设置 llm.tool_protocol=json。"
                )
        except Exception as exc:  # noqa: BLE001
            report.native_tools_supported = False
            report.native_tools_detail = str(exc)[:80]
            report.suggestions.append("原生 Tool Calling 探针异常，必要时可切换 llm.tool_protocol=json。")

    return report


__all__ = ["ModelProbeReport", "probe_provider_model"]
