# ADR-0050 纯 Python `pi-agent-core` 内核底座与 Saturn 风格六维模型能力体检

状态：采纳。日期：2026-12-14。版本：`v0.6.30`。

## 背景

1. **内核底座标准化**：Trina 是纯 Python 运行时（77 个内置工具、确定性 `ScopeGuard`、`EngagementStore` WAL 双图与 1000+ 项 Python 单测），需要一套 1:1 对齐 `@mariozechner/pi-agent-core` 的生命周期事件流与实时转向/尾随双队列原语，同时保持零 Node/IPC 开销与 `< 0.7s` 冷启动。
2. **模型接入门禁不足**：原 `/model test` 仅验证纯文本 `"Reply with OK."`，无法提前发现中转站不支持原生 Tool Calling、流式 SSE 异常、首字延迟（TTFT）过高或思考链缺失等问题。

## 决定

1. **纯 Python `pi-agent-core` 内核抽象（`trina/pi_core.py` + `trina/brain/runtime.py`）**：
   - 新增 `PiEvent` / `PiEventStream`（`agent_start` → `turn_start` → `message_start/end` → `tool_execution_start/end` → `steering_injected` / `followup_injected` → `turn_end` → `agent_end`）。
   - 新增 `SteeringQueue`（批内工具边界检查，收到转向指令立即注入并跳过后续冗余工具）与 `FollowUpQueue`（准备收尾前检查并无缝续跑下一轮）。
   - `AgentRuntime` 暴露 `subscribe()`、`steer()`、`follow_up()`，完全保持既有调用方与单测向后兼容。
2. **Saturn 风格六维模型能力体检（`trina/model_probe.py` + `trina/model_ui.py` + `/model check`）**：
   - 一次体检覆盖：连通性与 `/v1/models` 目录、SSE 流式与 TTFT 首字延迟、极轻量 1-Tool 原生 Tool Calling 探针（`trina_probe_ping`）、`reasoning_content` 思考链检测、上下文窗口识别与中文排障建议。
   - 接入 `/model check [profile]`（别名 `/model probe`）、供应商添加/编辑表单与 `test_model()` 摘要。

## 验证

- `tests/test_pi_core.py`、`tests/test_model_probe.py` 与核心回归套件（130 项）全部通过。
- `python -m scripts.verify_contract` 与 `python -m scripts.verify_course_pack` 通过。
