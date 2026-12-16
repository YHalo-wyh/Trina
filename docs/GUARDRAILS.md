# 执行信任模式

Trina 0.3.0 不再默认把模型的工具申请交给目标白名单和风险等级逐项裁决。默认配置为：

```yaml
scope:
  trust_mode: full
```

这表示当前任务中的已注册工具默认可信，不弹人工审批，也不因目标、公网属性、动作等级、破坏性方法、载荷内容或尝试规模被 `ScopeGuard` 拒绝。

## 1. 两种模式

| 模式 | 默认 | 行为 |
|---|---:|---|
| `full` | 是 | 合法格式的目标和已注册工具直接执行；授权类规则只作为兼容配置保留 |
| `restricted` | 否 | 恢复 0.2.0 的目标白名单、动作等级、破坏性开关、禁止模式、同源重定向和爆破规模限制 |

临时切换：

```bash
trina run --target <目标> --set scope.trust_mode=restricted
```

永久切换：修改 `configs/trina.yaml` 中的 `scope.trust_mode`。

## 编程任务的隔离范围

**Trina 默认在启动它的环境中执行命令。** 从 Windows 启动，命令就在 Windows 运行。从 WSL 启动，命令就在该 WSL 发行版内运行。`/team` 不会为每名 Worker 创建独立容器。

| 机制 | 隔离或限制的内容 | 仍需注意 |
| --- | --- | --- |
| [Git 工作树](../trina/team_git.py) | 每次执行和验收各用一份检出的文件和索引 | 工作树共享 Git 对象库，操作系统的文件权限和网络权限仍由运行环境决定 |
| [Worker 工具集](../trina/tools/team.py) | 按角色提供读取、写入和协作工具，写入受任务清单约束 | 验收时由 Trina 在候选工作树中运行用户指定的 `--check` 命令。检查脚本可能执行项目代码 |
| [信任模式](../configs/trina.yaml) | `full` 是默认值，`restricted` 会增加应用层的范围和动作检查 | 两种模式都不会自动建立独立文件系统、网络或进程空间 |
| [历史配置](BINARY_TOOLS.md) | `binary.sandbox` 为旧版配置保留，仍可解析 `bwrap` 和 `none` | 原工具已下线。设置该字段或安装 Bubblewrap 不会隔离编程 Worker 和验收命令 |
| [Dockerfile](../Dockerfile) | 构建托管评测镜像，默认入口为 `python -m trina bench` | [Compose 适配器](../trina/adapters/docker.py)管理外部环境，普通对话和 `/team` 均不会因此进入容器 |

要运行不受信任的仓库或测试脚本，建议把 Trina、项目副本和验收命令一起放进一次性虚拟机或受限容器。使用普通用户，仅提供任务所需的文件和网络访问，避免挂载个人主目录、宿主 Docker 套接字或无关凭据。需要分别隔离各个 Worker 时，还要为它们单独提供执行环境。将整个团队放入一个容器，团队内部仍共享这个容器。

### 项目级容器沙箱模式

需要把整个项目放进隔离边界时，使用**项目级容器沙箱**：镜像内同时准备 Trina、项目副本和验收命令，工作区、运行目录与临时文件都在同一个一次性容器或 VM 内，只挂载任务所需的目录和最小网络权限。它隔离的是整个项目和团队，不是每个 Worker；容器内的 Worker 仍共享同一个文件系统、进程空间和网络。这是部署方式，当前没有内置 CLI 或配置开关，进入方式就是在该容器或 VM 内启动 Trina。

项目级容器沙箱是部署层隔离，不改变 `full` / `restricted` 的应用层授权判据，也不等同于 `Dockerfile` 的托管评测入口或 Compose 靶场适配器。需要 Worker 级隔离时，应为每个 Worker 提供独立容器或虚拟机，而不是依赖项目级沙箱。

## 2. full 模式的实际裁决

`full` 不是只改提示文字，而是改变 `trina/scope.py` 的真实执行判据：

- 任意格式合法的 IP、域名、URL、CIDR 均放行；公网和特殊地址不再查授权网段。
- DNS 预解析失败不拒绝，真实连接结果由工具返回。
- `detect`、`verify`、`exploit` 均放行，`exploit_level` 不作为上限。
- `destructive` 和 `destructive_hosts` 不作为闸门。
- 旧的参数与载荷禁止模式不参与拒绝，包括 `--os-shell`、写文件、数据修改等模式。
- `max_brute_attempts` 不作为拒绝上限。
- HTTP 跨源重定向可继续执行，每一跳仍记录执行信息。

## 3. 始终保留的执行机制

完全信任不等于删除工具封装。以下机制在两种模式下都保留：

- `ToolRegistry` 的工具名、参数类型、必填项、枚举值和可用性校验。
- `trina/scope.py` 作为 HTTP 与外部进程的统一执行入口。
- 工具超时、取消信号和执行租约；超时后的晚到线程不能提交状态或发起新的受控 I/O。
- `max_qps` 与单主机并发控制，避免实现层失控；它们只节流，不要求人工确认。
- `tool.start/tool.end/guard.allow` 等审计事件及 SHA-256 哈希链。
- URL/目标的基本格式校验，以及 HTTP 出口只接受 `http(s)`。
- TSecBench 控制面独立白名单。控制面涉及题目领取与提交，不继承渗透目标的 full trust。
- `AuthorizationController` 的预算、停止合同和显式撤权；默认 `policy.mode=free`，没有预装注册表限制。

## 4. restricted 兼容模式

切换到 `restricted` 后，下列字段重新参与拒绝：

- `authorized_cidrs`、`authorized_hosts`、`deny_cidrs`、`allow_paths`
- `allow_public`、`allow_loopback`、`resolve_dns`
- `exploit_level`
- `destructive`、`destructive_hosts`
- `max_brute_attempts`
- 参数和载荷禁止模式

受限模式用于需要复现旧评测、课堂演示边界或对特定任务主动收紧的场景。它不再是默认行为。

## 5. 人工审批

`scope.trust_mode` 与人工审批是两个独立开关：

- 默认 `approve=off`：控制台、`play`、裸 `run` 和定时任务都不等待确认。
- 只有显式使用 `--approve exploit|verify|all` 或控制台 `/approve` 才会出现审批。
- full 模式下显式开启审批仍然有效，因为这是使用者主动选择的人机闸门。

## 6. 本地页面预览

`browser` 只接受项目内 HTML 相对路径。路径解析后必须仍位于项目中，并通过 `ScopeGuard.check_workspace_path`。即使在 `full` 下也拒绝外部地址和项目外文件。`restricted` 或 `browser.enabled=false` 会阻止启动。

预览由 `run_external` 启动固定驱动，使用独立的离线浏览器上下文。页面脚本、外部请求、服务工作线程和下载均关闭。视口有尺寸上限，图片落在当前任务目录。详见[本地 HTML 预览](BROWSER_TOOLS.md)。

旧的原生二进制工具和调试会话已经下线，详见[迁移说明](BINARY_TOOLS.md)。

## 7. 验证

```bash
python -m trina guard check 8.8.8.8
python -m unittest tests.test_scope tests.test_registry tests.test_brain -v
python -m unittest discover -s tests
```

测试必须同时覆盖默认 full 的直接放行和显式 restricted 的旧拒绝路径。
