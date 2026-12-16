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
| [编程沙箱](../trina/sandbox.py) | 通过 `/sandbox` 显式开启。文件工具只操作副本，每次命令和验收使用独立的 Linux 临时目录及网络命名空间 | Trina、模型连接、Git 管理和审计留在宿主。每个 Worker 仍由同一个 Trina 进程调度 |
| [历史配置](BINARY_TOOLS.md) | `binary.sandbox` 为旧版配置保留，仍可解析 `bwrap` 和 `none` | 原工具已下线。设置该字段或安装 Bubblewrap 不会隔离编程 Worker 和验收命令 |
| [Dockerfile](../Dockerfile) | 构建托管评测镜像，默认入口为 `python -m trina bench` | [Compose 适配器](../trina/adapters/docker.py)管理外部环境，普通对话和 `/team` 均不会因此进入容器 |

要运行不受信任的仓库或测试脚本，建议把 Trina、项目副本和验收命令一起放进一次性虚拟机或受限容器。使用普通用户，仅提供任务所需的文件和网络访问，避免挂载个人主目录、宿主 Docker 套接字或无关凭据。需要分别隔离各个 Worker 时，还要为它们单独提供执行环境。将整个团队放入一个容器，团队内部仍共享这个容器。

### 控制台中的编程沙箱

在项目目录启动 Trina，输入 `/sandbox`。开启和关闭都会新开对话、重置团队模式。完成正在运行的工作、处理队列草稿后再切换。控制台在沙箱期间暂停领取定时任务。其他进程、另一个终端里的 `trina run` 和 `trina team run` 不继承此开关。

| 后端 | 本机要求 | 执行边界 |
| --- | --- | --- |
| `/sandbox on` 或 `/sandbox on bwrap` | Linux 或 Windows 默认 WSL 发行版，需要可用的非特权用户命名空间、支持 `--disable-userns` 的 `/usr/bin/bwrap`、Python 3、GNU tar 和 coreutils。Windows 临时目录需能通过 `/mnt/<盘符>` 访问 | 分离网络、进程等命名空间，清空继承环境，移除 capabilities。只读挂载 Linux 的 `/usr` 和输入快照，临时盘上限 512 MiB。此后端不单独限制 CPU、内存总量或进程数 |
| `/sandbox on docker` | 本地 Docker Linux 容器引擎，预先准备 `python:3.12-slim`。使用本地管道或 Unix 套接字，禁止自动拉取镜像 | 禁用容器网络，根文件系统只读，使用 UID/GID 65534，禁用提权并移除 capabilities。临时盘 512 MiB，内存 1 GiB，最多 128 个进程、1 个 CPU |

两个后端都需要宿主 Git。启动时用随机标记核验挂载、只读输入、临时工作目录和回环网络接口。自检失败会暂停执行，使用 `/sandbox on` 重试或 `/sandbox off` 显式恢复。运行期间引擎出错时，当次命令失败，后续命令仍走选定后端。

1. **准备副本。** 在运行目录的 `sandbox-<id>/project` 新建独立仓库。Git 项目只复制当前目录下已跟踪、仍存在的普通文件，取工作区内容。非 Git 项目按目录复制。跳过链接、目录联接、原 Git 元数据、运行产物和常见的依赖、密钥、环境文件。最多 25,000 个文件、256 MiB。文件名过滤无法识别写进源码的秘密。打开前应检查项目内容，尤其是非 Git 目录。
2. **编辑文件。** `read`、`write`、`edit`、批量读写、查找和搜索只访问副本。文件工具在宿主上工作，禁止跳出副本或读取 Git 元数据。既有的 `restricted` 动作限制仍然生效。沙箱内只挂载这七个文件工具和同步 `shell`，不提供后台终端、扩展工具和浏览器。
3. **执行和验收。** 每次只读挂载当前副本或候选工作树的普通文件，复制到 `/tmp/project` 后执行。原始 argv 和启动器都经护栏检查。测试结果、退出码和审计留存，命令生成的文件随临时环境释放。依赖需要在执行环境里预装。多个阶段若要共用命令产生的文件，须在同一次调用内完成。
4. **审阅改动。** 用 `/sandbox status` 查看副本路径，关闭后也会显示路径。可在该目录运行 `git status --short` 和 `git diff`，另行查看未跟踪的新文件。团队补丁用 `/team status` 定位。系统不会把代码自动写回原项目，副本和运行记录会保留在本机。

### 整个项目的部署隔离

如果还要隔离模型客户端、宿主 Git、日志和 Trina 自身，请在一次性容器或虚拟机里启动整个项目。每个 Worker 需要独立操作系统边界时，应分别提供执行环境。控制台开关、历史字段 `binary.sandbox`、托管评测镜像和 Compose 适配器分别独立。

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
