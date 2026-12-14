# ADR-0049 精简系统提示词、ARTEX 风格双图持久化与代理自环隔离

状态：采纳。日期：2026-12-14。版本：`v0.6.28`。

## 背景

1. **系统提示词约束过重**：原有 `TRINA_SYSTEM_PROMPT` 包含 7 个大节、近 45 条高密度禁令，存在与 `ToolSpec` JSON Schema、代码级护栏（`ScopeGuard` / `ToolRegistry`）及领域路由/`skills/` 三重重复的问题，既稀释模型注意力又增加首轮 token 开销。
2. **跨会话状态割裂**：此前状态分散在 `state.json`（结束整包覆盖）、`traffic.sqlite3`、`events.sqlite3`、`chats.sqlite3` 与 Swarm `checkpoint.json` 中，缺少以目标/工作区为边界的统一结构化双图持久化（Asset Graph + Exploration Graph），难以在进程中断后增量保留进度或在跨会话重启时检索历史资产与已排除死路。
3. **宿主外网代理被误拦**：`HttpClient` 此前无条件设置 `trust_env = False` 以防止 `TaskHttpProxy` 自环，导致宿主机显式配置的 `HTTP_PROXY`/`HTTPS_PROXY`（如 Clash/V2Ray）也被忽略。

## 决定

1. **四段式极简核心系统提示词**（参考 `sapper-v2`、`oh-my-pi`、`Saturn`、`dsh`）：
   - 将 `TRINA_SYSTEM_PROMPT` 合并压缩为 4 个正面导向短节：`# Identity & Principles`、`# Execution & Tools`、`# Exploration & Delegation`、`# Evidence & Delivery`（字符数缩减约 60%，并在 `tests/test_brain.py` 增加 `< 1000` 字符防膨胀守护）。
   - 删除与工具 Schema 和代码护栏重复的微操禁令，明确引导通过 `list_skills` / `read_skill` 按需加载领域技能；完整保留防目标输出 Prompt Injection、独立复核、`inconclusive` 与证据版本契约。
   - 同步精简 `CORE_PROTOCOL`、`NATIVE_TOOL_CONTRACT` 与 `NATIVE_CHAT_CONTRACT`。
2. **零外部依赖的 ARTEX 风格 SQLite WAL 双图持久化**（`trina/engagement_store.py`）：
   - 在 `<workspace_dir>/engagement.sqlite3` 以 `PRAGMA journal_mode=WAL` 维护 5 张规范化表：`engagements`、`assets`、`exploration_nodes`、`findings`、`edges`。
   - `PentestAgent` 与 `ChatAgent` 在状态保存时自动幂等增量同步（`sync_from_run_state` / `sync_from_coordination`），崩溃不丢进度；同目标再次启动时按需注入精炼历史摘要到首轮动态上下文（不污染 `system` KV Cache 前缀，可通过 `engagement_auto_resume` 关闭）。
   - 提供只读工具 `query_engagement`（`read_only=True`，支持并发预取）和控制台 `/engagement [list|show|resume|clear]` 命令，支持 `hydrate_run_state` 跨重启断点续跑。
3. **精准过滤 Trina 自身回环代理**（`trina/tools/http_proxy.py` + `trina/tools/http.py`）：
   - 追踪活跃 `TaskHttpProxy` 监听端口与 `tp-` 凭证标识，`HttpClient` 仅过滤指向 Trina 自身回环透明代理的条目，其余宿主环境代理正常生效。

## 代价

- 历史提示词测试若硬编码旧 7 节标题（如 `# Engineering`、`# Tool Policy`、`# Delivery`）需同步迁移到新版 4 节标题。
- 同目标再次运行默认注入精炼历史摘要，若做隔离对照实验需在测试目录使用独立 `workspace_dir` 或关闭 `engagement_auto_resume`。

## 验证

- `tests/test_brain.py`、`tests/test_casebook.py`、`tests/test_cache_runtime.py`、`tests/test_interactive.py`、`tests/test_tool_protocol.py`：精简提示词结构、长度守护与证据契约回归通过。
- `tests/test_engagement_store.py`：WAL 持久读写、跨重启 `hydrate_run_state`、双图同步、摘要生成、`query_engagement` 与代理自环过滤全部通过。
- `python -m scripts.verify_contract` 与 `python -m scripts.verify_course_pack`：规约、链接与文档一致性通过。
