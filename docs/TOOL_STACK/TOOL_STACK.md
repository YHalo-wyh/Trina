# 工具、成果与复测

Trina 将通用脚本、HTTP 和浏览器结果接入统一成果链。实现独立于 ARTEX；参考其“观察—发现—流量—复测”分工，不引入其源码或角色系统。

## 编程工具设计

控制台开启 [`/sandbox`](../CLI_UI.md#编程沙箱) 后，普通对话固定使用 `read`、`workspace_read_many`、`workspace_find`、`workspace_search`、`write`、`edit`、`workspace_edit_many` 和 `shell`。手动 `/tools run` 共用该注册表。文件工具保存副本，命令只改变本次临时目录。`/team` 继续使用角色工具，验收命令进入同一后端。

用 `trina tools --route code` 查看编程路由的常驻工具。`trina tools --all --route code --json` 还会列出本轮未挂载的注册工具及原因。对话中的 `/tools` 显示当前实际清单。

| 使用场景 | 工具选择 |
| --- | --- |
| 定位和阅读 | `workspace_find` 查文件名，`workspace_search` 查内容，`read` 和 `workspace_read_many` 支持单文件与批量读取 |
| 文件修改 | `edit` 精确替换，`workspace_edit_many` 先校验一组编辑，`write` 新建或覆盖 |
| 执行与跟踪 | `shell` 运行参数数组，`todo` 记录当前会话待办 |
| 按轮加载 | 用户提到 Git 操作时挂载 `workspace_git`，明确需要 Bash 或 PTY 时挂载 `bash`，提到 Jupyter 等交互内核时挂载 `eval`，询问技能时挂载 `list_skills` 和 `read_skill` |
| 本地页面 | 前端渲染需求继续按[浏览器配置](../BROWSER_TOOLS.md)加载 `browser` |

普通编程对话保留批量读取与批量编辑，减少反复调用和多文件编辑到一半才发现匹配失败的情况。五个扩展工具从常驻清单移出。每轮开始时同步更新模型声明和执行白名单，恢复对话会清除上一轮的临时挂载。核心工具定义保持相同的字节顺序。

在 v0.6.44 的默认注册表上，编程工具从 14 项降为 9 项。以 `tool_schemas(..., include_finish=False)` 的 UTF-8 紧凑 JSON 字节计，14 项共 14,219 字节，9 项共 8,833 字节，减少约 38%。此项只测量工具声明，未测量模型实际计费或任务通过率。

### 编程 Worker 的局部注册表

团队用 `task(action=context|files|search)` 查看前置任务的验收摘要、筛选文件名、按字面量定位源码。内容搜索每个文件返回首个命中和行号，每页最多 30 个命中。按 `next_offset` 续查，读取源码时按 `next_line` 翻页。单次搜索扫描至多 500 个文件，达到 8 MB 读取预算后停止打开下一个文件。跳过链接、二进制和超过 1 MB 的文件。

多任务协作才向执行者提供 `agent` 和 `memory`。前者发送、收取和确认定向消息，后者读取约定或提交带版本号的提议。只读审查者只获得 `task` 和 `read`。写任务可以在分配给自己的文件中使用 `edit` 与 `write`，覆盖旧文件前必须先读，文件内容已变化时要求重读。验收命令由用户指定，Worker 没有通用命令执行或递归委派工具。

### 参考依据

- [Claude Code Agent Teams](https://code.claude.com/docs/en/agent-teams) 介绍共享任务、独立上下文与验收钩子。Trina 将验收结果绑定到具体 Git 提交。
- [OpenCode 工具](https://opencode.ai/docs/tools/)和[角色权限](https://opencode.ai/docs/agents/)分别说明路径搜索、文本搜索和只读复核。Trina 按角色构造不同的注册表。
- [Oh My Pi 的 read](https://github.com/can1357/oh-my-pi/blob/main/docs/tools/read.md) 与 [task](https://github.com/can1357/oh-my-pi/blob/main/docs/tools/task.md) 提供续读位置和批量派发设计。Trina 把续查位置放入返回值，批量分工由任务图表示。
- [DeepSeek Harness 的跨会话消息](https://deepseek-harness.github.io/deepseek-harness/en/guide/session-control)区分消息投递和处理。Trina 通过收件箱明确确认已读，任务验收另行记录。
- [sapper-v2 的协作说明](https://github.com/N1nEmAn/sapper-v2)区分直接消息和按需查阅的历史。Trina 将定向消息、工程约定与任务事件分别保存。

## 安装

Windows PowerShell：

```powershell
./scripts/install-tools.ps1
```

此入口安装 Windows Playwright CLI/Chromium，并在 Ubuntu-24.04 WSL 内安装完整工具栈。
WSL 中从仓库运行 `source .venv-tools/bin/activate`，然后执行 `trina doctor` / `trina`。
Windows 的 Trina 继续使用本机程序；不会把缺失的 nmap 自动转发到 WSL。

Ubuntu/Debian：

```bash
bash scripts/install-tools.sh
source .venv-tools/bin/activate
trina doctor
```

安装项包括 nmap、dig/nslookup、curl/wget、jq、rg、nc、telnet、whois、GDB、GCC、bubblewrap、radare2、Playwright CLI 和 Chromium。
Node 低于20时从官方发行包安装固定 Node 22.21.1并校验 SHA-256；Playwright CLI固定0.1.24，浏览器由该版本安装，避免版本错配。
已有radare2时复用；缺失时构建固定5.9.8。系统包采用发行版版本；安装需要包仓库、npm、Node和GitHub下载可达。
核心 Python 包不增加新的必需依赖。ScopeSentry 是外部服务，不会在本机启动服务器或自动配置密钥。

## 成果工具

| 工具 | 行为 |
|---|---|
| `record_fact` / `record_intelligence` | 引用已有证据登记观察、推断、后续路线 |
| `report_finding` | 将脚本或浏览器发现写入 RunState 与报告；默认 detected，verified 需要独立验证证据与解释 |
| `insert_assets` / `list_assets` / `list_untested_assets` | 合并资产、方法、参数样本并查询覆盖 |
| `mark_asset_tested` | 引用已执行检查的证据记录覆盖；不表示没有问题 |
| `list_goals` / `prove_goal` | 复用任务关键词条件检查实际状态；不能解析的自定义目标仍依赖原始验收器 |
| `traffic_search` / `traffic_get` / `traffic_blob` | 搜索、读取元数据、分页读取正文 |
| `bind_finding_traffic` / `get_finding_traffic` | 给发现绑定流量编号，不自动提升确认状态 |
| `get_finding_retest_context` | 取得完整发现、关联流量、历史复测和证据版本token |
| `record_finding_retest_result` | 登记 reproduced/fixed/inconclusive，检查新证据、一次性token、版本、环境和正常对照 |

`terminal_exec`（公开名 `shell`）与 `bash` 返回稳定 `evidence_id`，原始命令结果保存为 JSON，并记录 SHA-256；修改工件后不能沿用旧证明。

## 运行时与扩展工具

| 工具 | 行为 |
|---|---|
| `bash` | `bash -lc` 前台命令；POSIX 优先 PTY，Windows 回退到已安装的 bash，经 `run_external` 与审计链 |
| `ssh` | paramiko 远程命令、SFTP 上传/下载；`action=mount/unmount` 走 sshfs/fusermount（外部依赖） |
| `eval` | 持久化 IPython 与 Bun 内核；`call_tool`/`callTool` 回调 Agent 工具，递归 `eval` 被拒绝 |

公开基础工具为 `read`、`write`、`edit`、`bash`。项目内 HTML 可使用[本地预览](../BROWSER_TOOLS.md)。旧原生二进制工具已[下线](../BINARY_TOOLS.md)。

`terminal_exec` 返回稳定 `evidence_id`，原始命令结果保存为 JSON，并记录 SHA-256；修改工件后不能沿用旧证明。
后台命令使用 `terminal_start`；指定 job_id 查询 `terminal_status` 时，仅在进程及输出流收尾后归档稳定 `evidence_id`。工件包含真实终态、退出码和每路最多 16000 字符的输出尾部，明确标记 `output_is_tail`，完整输出事件仍在任务事件库。重复查询复用证据；运行中不生成完成证据，失败/超时/取消工件不能作为成功证明。
证据必须存在于当前任务，不能用任意路径或模型自造编号代替。本地预览截图使用 `data.screenshot`，HTTP 使用 `traffic_id`。
verified与复测结论仍由 Agent 判断语义，程序约束的是来源、版本和比较条件，不是任意结论的通用自动证明器。
失败路径继续保存在步骤与审计中；工具失败、请求未命中不能当修复或安全证明。

既有 `worker_tasks` 已覆盖 ARTEX 的 add_intent/steer_work/kill_work 对应行为：分别使用 spawn/message/cancel。
查询与回收用 list/result/wait，不另造一套队列或递归 Worker。

## HTTP 留痕范围

`ToolRegistry` 执行窗口内经 `ctx.http.request/get/post` 与 `arequest` 发出的交互写入
`runs/<run_id>/traffic.sqlite3`，包括同步重定向的实际各跳；HTTP结果携带 `traffic_id`。
请求和响应正文各最多保存200000字符（异步响应最多200000字节解码），超过上限返回截断标记；它不是无限保存的原始PCAP。正文、截图和大型事件载荷以内容寻址方式写入任务目录的 `blobs/`，SQLite 只保留结构化字段、短摘要、SHA-256 与 blob 相对路径，通过 `traffic_get` / `traffic_blob` 或事件重放读取时自动校验还原。
SQLite 连接首先安装 `PRAGMA busy_timeout`，再分步启用 WAL 与 Schema；`SQLITE_BUSY` 族有界退避重试。`engagement.sqlite3`、`events.sqlite3`、`traffic.sqlite3` 均支持 `:memory:` 内存后端用于压测与单测。
SQLite 按任务和工具调用编号隔离，可在历史运行目录中读取，不恢复旧进程。

本地预览仅渲染传入的 HTML，不采集网络流量。
任意外部子命令、额外线程、第三方扫描器及浏览器的全部流量不会自动进入这份 HTTP SQLite，当前没有全局 MITM 代理。
常用认证头不进入元数据摘要，但本地流量库及原始浏览器工件可能包含敏感数据，按运行工件管理。

## API 侦察与浏览器

`api_recon_static(url,max_requests,max_depth)` 有界抓取同源 HTML/MPA、脚本、相对 chunk 与 manifest 链接，提取API候选、路由树及权限字段线索。
跨源资源只跳过，不自动跟随；表单不提交，API候选不盲发写请求。动态拼接、压缩运行时映射和复杂webpack chunk名称不能保证穷尽。

浏览器接口详见[本地 HTML 预览](../BROWSER_TOOLS.md)。持久会话及运行时采集入口已移除。

## ScopeSentry 外置模块

清单与说明位于 `capabilities/scopesentry/`，可移出仓库，通过 `TRINA_CAPABILITY_DIRS` 临时发现。
配置完整 `/mcp` 地址和密钥：

```powershell
$env:TRINA_SCOPESENTRY_URL='http://your-instance:8082/mcp'
$env:TRINA_SCOPESENTRY_KEY='<your-key>'
```

Worker按需领取 `scopesentry.query` / `scopesentry.manage`，先 `list_tools` 获取实时schema再call。
查询和创建扫描分开允许列表，远端写操作只在full模式执行。原生Streamable HTTP使用 `ctx.http`，JSON/SSE响应匹配JSON-RPC ID，调用后回收MCP会话。
没有实例和凭据时标为不可用；模块AGENT.md只进本任务user合同，不进入system。
本仓库的回环MCP测试不证明用户真实ScopeSentry服务已连接。

## 验证

```bash
python -m unittest tests.test_casebook tests.test_browser tests.test_registry tests.test_capabilities -q
python -m unittest discover -s tests -q
```

本地 Chromium 验证方法见[预览示例](../BROWSER_TOOLS.md#快速试用)。
架构取舍见 [ADR-0038](../../ADR/0038-tool-evidence-and-retest.md)。
