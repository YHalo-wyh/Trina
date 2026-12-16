# 运行时工具：bash、ssh 与持久化内核

Trina 四个基础公开工具为 `read`、`write`、`edit`、`bash`。它们和 `ssh`、`eval` 一样注册在 `ToolRegistry`，统一走 `ScopeGuard`、参数校验、超时与审计链。

## 基础文件与命令工具

| 公开名 | 内部名 | 行为 |
|---|---|---|
| `read` | `workspace_read` | 有界读取任务目录或项目文件 |
| `write` | `workspace_write` | 原子写入文件 |
| `edit` | `workspace_edit` | 精确替换，必须匹配旧文本 |
| `bash` | `bash` | 前台执行一条 shell 命令（`bash -lc`），返回退出码和输出 |
| `shell` | `terminal_exec` | 保留的 argv 形式命令工具，不经 shell |
| `ssh` | `ssh` | 远程命令、SFTP 上传/下载、sshfs 挂载/卸载 |

`bash` 参数：

- `command`：要执行的命令字符串。
- `cwd`：`project` 或 `run`。
- `timeout`：默认 120 秒。
- `pty`：默认开启；POSIX 下通过伪终端分配，Windows 下回退到 `bash -lc` 管道。

Windows 需要可从 PATH 找到 `bash`（例如 WSL 的 `bash.exe`）。若没有 `bash`，工具会返回不可用信息，不会转而使用 `cmd`/PowerShell 拼接。

## SSH 与 SSHFS

`ssh` 支持以下 `action`：

- `exec`：在目标主机执行 `command`。
- `upload` / `download`：经 SFTP 上传或下载，本地路径限制在当前工作区/项目目录内。
- `mount`：调用外部 `sshfs` 挂载，凭据可以是密码（经 stdin 传递）或私钥。
- `unmount`：调用 `fusermount -u` 或 `umount`。

示例：

```json
{"action": "exec", "host": "10.0.0.5", "username": "root", "command": "uname -a"}
{"action": "mount", "host": "10.0.0.5", "username": "root", "remote_path": "/srv/data", "mount_point": "/mnt/remote"}
```

`sshfs`、`fusermount`（或 `umount`）由系统提供；缺失时工具返回明确的不可用信息。远程主机参数会先经过 `ScopeGuard` 目标检查；`sshfs` 调用经 `run_external`，不拼接 shell 字符串。

## 持久化内核：`eval`

`eval` 有两种语言，每个 `ToolContext` 各保留一条长期进程：

- `python`：优先启动 IPython 交互内核，IPython 缺失时退回标准 `exec` 命名空间。
- `bun`：启动 Bun worker；需要 PATH 中有 `bun`。

每次 `eval` 调用执行一格代码，变量/函数保留在同一个内核进程中。`reset=true` 会重启对应内核，`timeout` 超时会杀掉内核进程，下一次调用会新建会话。

```json
{"language": "python", "code": "lines = open('notes.txt').read().splitlines()\nlen(lines)"}
{"language": "bun", "code": "console.log('hello from bun')"}
```

内核回调 Agent 工具：

```python
# python 内核
res = call_tool("read", {"path": "README.md", "root": "project"})
print(res["ok"])
```

```js
// bun 内核（顶层 await 可自动包进 async 函数）
const res = await callTool("list_goals", {});
console.log(res.ok);
```

回调由宿主用同一个 `ToolContext` 执行 `ToolRegistry.execute`，因此同样经过参数校验和护栏；内核递归调用 `eval` 会被拒绝，避免会话死锁。工具结果以紧凑字典形式回传（`ok`、`summary`、`data`、`error`、`raw` 等）。

## 设计约束与证据

- 命令执行必须经 `run_external` 或 `ctx.guard.check_argv`，并写审计；`sshfs` 也经 `run_external`。
- 内核启动参数经 `ctx.guard.check_argv`；会话状态保存在 `ToolContext.extra["kernel_sessions"]`，不跨任务复用。
- Web 任务默认暴露真实浏览器工具（`browser_*`）。轻量 HTTP 抓取工具 `web_fetch` 已移除；网络取证使用原始文件、浏览器流量与 HTTP 流量库，不以轻量抓取代替浏览器/CDP 证据。
- 内核 stdout 走 JSON 行协议，用户 `print`/`console.log` 会被捕获到工具结果的 `stdout`，不会污染协议。
