"""交互控制台的命令目录、斜杠补全与增强输入框。

本模块只负责展示和输入，不执行命令。命令最终仍由 ``trina.interactive``
分发到原有控制器、护栏与审计链。
"""
from __future__ import annotations

import asyncio
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterable

from .ui_preferences import PREFERENCES
from .worker_roles import WORKER_ROLES

if TYPE_CHECKING:
    from .terminal import ResponsiveText
    from .transcript import StreamingAnswer

try:
    from prompt_toolkit.completion import Completer as _Completer
except ImportError:  # pragma: no cover - 缺少可选输入库时仍允许普通 input 启动
    class _Completer:  # type: ignore[no-redef]
        pass


_KEY_SEQUENCE_TIMEOUT = .05
_KEY_BINDING_TIMEOUT = .1
_REDRAW_INTERVAL = 1 / 120


def _low_latency_keys(app):
    """缩短 VT 转义序列与多键绑定判定等待，避免方向键/选项确认显得迟钝。"""
    app.ttimeoutlen = _KEY_SEQUENCE_TIMEOUT
    app.timeoutlen = _KEY_BINDING_TIMEOUT
    return app


class _ModalInput:
    """主界面挂起后拒绝迟到的输入回调，由弹窗独占同一终端输入。"""

    def __init__(self, source, app):
        self.source, self.app = source, app

    def __getattr__(self, name):
        return getattr(self.source, name)

    def read_keys(self):
        return [] if self.app._running_in_terminal else self.source.read_keys()

    def flush_keys(self):
        return [] if self.app._running_in_terminal else self.source.flush_keys()


def run_panel(app):
    """嵌套面板复用主 UI 事件循环，避免每次弹窗销毁 Windows 输入执行器。"""
    from prompt_toolkit.application.current import get_app
    parent = get_app()
    loop = getattr(parent, "loop", None)
    if (loop is not None and parent._running_in_terminal
            and threading.current_thread() is not getattr(parent, "_loop_thread", None)):
        return asyncio.run_coroutine_threadsafe(app.run_async(handle_sigint=False), loop).result()
    return app.run()


@dataclass(frozen=True)
class ChoiceSpec:
    """一个可补全的参数值。"""

    value: str
    description: str = ""


SETUP_SECTIONS = (ChoiceSpec("model", "模型与供应商"), ChoiceSpec("context", "上下文窗口"),
                  ChoiceSpec("reasoning", "思考强度"),
                  *(ChoiceSpec(name, spec.label) for name, spec in PREFERENCES.items()))
COMMAND_ICONS = {
    "设置": ("cf", "neutral"),
    "任务": ("tk", "neutral"),
    "工具": ("tl", "neutral"),
    "会话与模型": ("md", "neutral"),
    "并行任务": ("sw", "neutral"),
    "工作区": ("gt", "neutral"),
    "运行控制": ("ct", "neutral"),
    "系统": ("sy", "neutral"),
}
COMMAND_SYMBOLS = {
    # 全部采用主等宽字体原生内置的 2 字符语义短标（零跨字库回退、零重复、像素级笔直对齐）。
    "model": "md", "status": "st", "setup": "cf", "help": "hp",
    "resume": "rs", "new": "nw", "btw": "bw", "goal": "gl",
    "plan": "pl", "grill-me": "gr", "team": "tm", "boost": "bs",
    "compact": "cp", "schedule": "sc", "tasks": "tk", "jobs": "jb",
    "tools": "tl", "skills": "sk", "diff": "df",
    "context": "cx", "usage": "us", "history": "hs", "save": "sv",
    "branch": "br", "repo": "rp", "worktree": "wt", "role": "rl",
    "queue": "qu", "hint": "hn", "pause": "ps", "unpause": "up",
    "stop": "sp", "quit": "qt", "sandbox": "sb",
}
COMMAND_ICON_PALETTE = {
    "gold": ("#dbc19a", "#342b23"),
    "cyan": ("#a2cbd1", "#243236"),
    "blue": ("#aabbdf", "#272f42"),
    "lilac": ("#d1b8e5", "#32283e"),
    "pink": ("#daaeca", "#38293a"),
    "mint": ("#acd0b9", "#263731"),
    "neutral": ("#bcb1c4", "#302936"),
}


@dataclass(frozen=True)
class OptionSpec:
    """命令选项及其值提示。"""

    flags: tuple[str, ...]
    description: str
    value: str = ""
    choices: tuple[ChoiceSpec, ...] = ()
    repeatable: bool = False

    @property
    def primary(self) -> str:
        return self.flags[0]

    def render(self) -> str:
        label = ", ".join(self.flags)
        if self.value:
            label += f" {self.value}"
        return f"{label:<28} {self.description}"


@dataclass(frozen=True)
class CommandSpec:
    """斜杠命令的唯一展示元数据。"""

    name: str
    category: str
    description: str
    usage: str
    options: tuple[OptionSpec, ...] = ()
    positional_choices: tuple[ChoiceSpec, ...] = ()
    examples: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    availability: str = "idle"  # idle | running | always
    needs_text: bool = False


APPROVAL_CHOICES = tuple(
    ChoiceSpec(value, description)
    for value, description in (
        ("off", "关闭逐步审批"),
        ("exploit", "仅利用级动作需要审批"),
        ("verify", "验证及利用级动作需要审批"),
        ("all", "每个工具动作都需要审批"),
    )
)


COMMANDS: tuple[CommandSpec, ...] = (
    CommandSpec("btw", "会话与模型", "独立旁问，可追问，不打断主任务", "btw <问题>", needs_text=True,
                examples=("/btw SQLite WAL 模式怎么强制 checkpoint",), availability="always"),
    CommandSpec("goal", "任务", "查看或设置项目目标", "goal [set <目标>|show|clear]",
                positional_choices=(ChoiceSpec("show", "查看目标"), ChoiceSpec("set", "设置目标"), ChoiceSpec("clear", "清除目标")),
                examples=('/goal 完成鉴权模块重构并跑通全部单测',), availability="always"),
    CommandSpec("plan", "任务", "查看计划，或输入任务预览分工", "plan [任务 | split <任务> | show | choose <编号> | reply <答案> | queue | cancel]",
                positional_choices=(ChoiceSpec("split", "预览分支、前置依赖与委派建议"),
                                    ChoiceSpec("show", "查看计划"), ChoiceSpec("choose", "选择编号"),
                                    ChoiceSpec("reply", "补充答案"), ChoiceSpec("queue", "计划加入待发队列"),
                                    ChoiceSpec("cancel", "取消计划")), availability="always"),
    CommandSpec("grill-me", "任务", "动手前，先让 Trina 追问需求和边界", "grill-me [主题]",
                aliases=("grill",),
                examples=("/grill-me 重构配置加载与持久化方案",), availability="idle"),
    CommandSpec("sandbox", "任务", "查看或切换编程沙箱，命令断网运行", "sandbox [on [bwrap|docker] | off | status]",
                positional_choices=(ChoiceSpec("on", "在项目副本里开启隔离"), ChoiceSpec("off", "保留副本，返回本机"),
                                    ChoiceSpec("status", "查看当前隔离范围")),
                examples=("/sandbox", "/sandbox on", "/sandbox on docker", "/sandbox off"), availability="always"),
    CommandSpec("team", "并行任务", "开启多 Agent 编程，或直接输入目标", "team [目标 | 操作] [--review] [--check 命令]",
                aliases=("teamwork", "subworker", "subagent"),
                positional_choices=tuple(ChoiceSpec(k, v) for k, v in (
                    ("status", "查看进度与产物"), ("check", "设置验收命令，off 切回只读"),
                    ("plan", "执行 JSON 任务清单"), ("cancel", "取消任务或整批"),
                    ("retry", "重试未通过的任务"), ("resume", "恢复运行编号"), ("off", "返回普通对话"))),
                examples=("/team", "/team 梳理配置加载流程", "/team 修复分页并补测试 --review --check python -m unittest",
                          "/team status", "/team off"), availability="always"),
    CommandSpec("boost", "任务", "为这一轮提高思考强度并加强验证", "boost <任务描述>", needs_text=True,
                examples=("/boost 排查并发竞态 Bug 并给出根因修复",), availability="idle"),
    CommandSpec("tasks", "任务", "查看当前会话的实时任务清单", "tasks [show|clear]", aliases=("todo",),
                positional_choices=(ChoiceSpec("show", "查看完整清单"), ChoiceSpec("clear", "清空清单")),
                availability="always"),
    CommandSpec("schedule", "任务", "查看或安排一次性任务", "schedule [add|list|cancel] [选项]",
                aliases=("scheduled", "schedualed"), availability="always",
                positional_choices=(ChoiceSpec("add", "安排任务"), ChoiceSpec("list", "查看任务"), ChoiceSpec("cancel", "取消任务")),
                options=(OptionSpec(("--at",), "开始时间", "<HH:MM|日期时间|+10m>"),
                         OptionSpec(("--target",), "执行目标", "<地址>"), OptionSpec(("--goal",), "任务目标", "<文本>"),
                         OptionSpec(("--max-steps",), "决策步数", "<整数>"), OptionSpec(("--approve",), "审批模式", "<模式>", APPROVAL_CHOICES)),
                examples=('/schedule add --at +10m --target . --goal "运行全量回归测试"',)),
    CommandSpec("status", "任务", "查看工作区、会话用量和任务进度", "status", availability="always"),
    CommandSpec("jobs", "任务", "查看或等待当前后台任务", "jobs [list|wait <any|all> [秒数] [ID …]|unwait|logs <ID>|stop <ID>|message <ID> <文本>]",
                positional_choices=(ChoiceSpec("list", "查看任务"), ChoiceSpec("wait", "等待任务结束"),
                                    ChoiceSpec("unwait", "退出等待"), ChoiceSpec("logs", "查看日志"),
                                    ChoiceSpec("stop", "停止任务"), ChoiceSpec("message", "给 Worker 发送补充")),
                examples=("/jobs wait any 30", "/jobs logs terminal:job-123", "/jobs message worker:tests 请汇总测试结果"),
                availability="always"),
    CommandSpec(
        "tools", "工具", "浏览工具、查看参数或手动调用（Alt+T）", "tools [工具名 | run <工具名> [选项] | --all | --json | --verbose | --route 路由]",
        aliases=("tool",), positional_choices=(ChoiceSpec("run", "手动调用指定工具"),),
        options=(
            OptionSpec(("--verbose", "-v"), "显示完整参数表"),
            OptionSpec(("--json",), "输出 JSON"),
            OptionSpec(("--all",), "显示完整注册表"),
            OptionSpec(("--route",), "按任务类型筛选", "<路由>", (ChoiceSpec("general", "通用"), ChoiceSpec("code", "代码仓库"))),
            OptionSpec(("--target",), "为 run 设置路径或地址", "<目标>"),
            OptionSpec(("--params",), "为 run 传入 JSON 参数对象", "<JSON>"),
            OptionSpec(("--param",), "为 run 传入一个参数", "<键=值>", repeatable=True),
        ),
        examples=("/tools", "/tools workspace_search", "/tools run workspace_search --param query=AgentRuntime"),
    ),
    CommandSpec(
        "skills", "工具", "搜索 SKILL.md，阅读正文和参考文档", "skills [list [关键词] | <名称> [子文档]]",
        positional_choices=(ChoiceSpec("list", "按关键词筛选"),),
        examples=("/skills", "/skills list review", "/skills code-review references/checklist.md"),
        aliases=("skill",),
    ),
    CommandSpec(
        "model", "会话与模型", "搜索、切换与体检模型（Alt+P）", "model [settings|add|edit|remove|check|test|use <供应商>|context auto|500K|1M|list|模型规格]",
        positional_choices=(
            ChoiceSpec("settings", "管理供应商与模型选项"),
            ChoiceSpec("add", "添加供应商配置"),
            ChoiceSpec("edit", "编辑供应商整条配置"),
            ChoiceSpec("check", "全维度模型能力体检（SSE / TTFT / Tools / 思考链）"),
            ChoiceSpec("test", "测试供应商地址连通性"),
            ChoiceSpec("remove", "删除供应商配置"),
            ChoiceSpec("use", "切换供应商"),
            ChoiceSpec("context", "上下文窗口：auto / 500K / 1M / Token 整数"),
            ChoiceSpec("list", "列出模型与供应商"),
        ),
        examples=("/model", "/model add", "/model check", "/model edit", "/model context 500K"),
        aliases=("models",),
    ),
    CommandSpec("diff", "工作区", "查看代码改动，支持暂存区和指定文件", "diff [--staged] [路径 …]",
                options=(OptionSpec(("--staged",), "查看已暂存的改动"),),
                examples=("/diff", "/diff --staged", "/diff src/main.py")),
    CommandSpec("usage", "会话与模型", "查看模型调用、Token 和成本", "usage", availability="always"),
    CommandSpec("role", "会话与模型", "切换当前对话角色和独立上下文", "role [角色]", aliases=("worker",),
                positional_choices=tuple(ChoiceSpec(key, value[0]) for key, value in WORKER_ROLES.items())),
    CommandSpec("branch", "工作区", "查看、切换或创建本地 Git 分支", "branch [分支名|new <名称>]",
                positional_choices=(ChoiceSpec("new", "创建并切换分支"), ChoiceSpec("list", "列出分支"),
                                    ChoiceSpec("switch", "切换分支"), ChoiceSpec("delete", "删除已合并分支"))),
    CommandSpec("repo", "工作区", "仓库状态、Diff、历史、暂存、提交与远端同步", "repo [操作] [参数] [--repo <目录>]",
                positional_choices=tuple(ChoiceSpec(k, v) for k, v in (("status", "查看文件状态"), ("diff", "查看差异"),
                    ("log", "查看提交历史"), ("remotes", "查看远端名称"), ("stage", "暂存指定文件"), ("unstage", "撤销指定文件的暂存"),
                    ("commit", "提交暂存区"), ("branches", "查看分支"), ("worktrees", "查看 worktree"),
                    ("fetch", "获取远端引用"), ("pull", "仅快进拉取"), ("push", "推送当前 HEAD"))),
                options=(OptionSpec(("--repo",), "操作指定仓库目录", "<目录>"), OptionSpec(("--staged",), "查看暂存区差异"),
                         OptionSpec(("--limit",), "历史条数", "<1–100>"), OptionSpec(("--remote",), "已配置远端", "<名称>")),
                examples=("/repo", "/repo diff --staged", '/repo commit "fix: repair parser"', "/repo stage src/main.py")),
    CommandSpec("worktree", "工作区", "列出、创建或移除干净 worktree", "worktree [list|add <路径> [新分支]|remove <路径>] [--base <起点>]",
                aliases=("wt",), positional_choices=(ChoiceSpec("list", "查看工作树"), ChoiceSpec("add", "创建独立目录"),
                                                        ChoiceSpec("remove", "移除干净工作树")),
                options=(OptionSpec(("--base",), "新工作树的提交起点", "<引用>"), OptionSpec(("--repo",), "源仓库", "<目录>"),
                         OptionSpec(("--existing",), "使用已有分支"))),
    CommandSpec("context", "会话与模型", "查看上下文上限、前缀变化和缓存诊断", "context", availability="always"),
    CommandSpec("compact", "会话与模型", "创建继承检查点并保存完整历史", "compact"),
    CommandSpec(
        "history", "会话与模型", "查看最近的对话与工具摘要", "history [条数]",
        examples=("/history 12",),
    ),
    CommandSpec("new", "会话与模型", "清空上下文并开启新会话", "new", aliases=("clear",)),
    CommandSpec("save", "会话与模型", "持久化当前供应商与模型设置", "save"),
    CommandSpec("setup", "设置", "打开模型、界面和通知设置", "setup [项目 [值]]",
                positional_choices=SETUP_SECTIONS,
                examples=("/setup", "/setup model", "/setup theme contrast", "/setup icons off")),
    CommandSpec(
        "hint", "运行控制", "向运行中的 Agent 注入下一步提示", "hint <文本>", needs_text=True,
        examples=("/hint 优先排查缓存失效原因",), availability="running",
    ),
    CommandSpec("queue", "运行控制", "查看、发送或移除待发草稿", "queue [list|add <文本>|send [编号]|drop <编号>]",
                positional_choices=(ChoiceSpec("list", "查看草稿"), ChoiceSpec("add", "留待发送"),
                                    ChoiceSpec("send", "发送草稿"), ChoiceSpec("drop", "移除草稿")),
                availability="always"),
    CommandSpec("pause", "运行控制", "暂停当前任务", "pause", availability="running"),
    CommandSpec("resume", "会话与模型", "查看、搜索和切换历史对话", "resume [list|last|编号|ID]",
                positional_choices=(ChoiceSpec("list", "列出已保存对话"), ChoiceSpec("last", "切换最近对话")),
                examples=("/resume", "/resume list", "/resume last")),
    CommandSpec("unpause", "运行控制", "继续已暂停任务", "unpause", availability="running"),
    CommandSpec("stop", "运行控制", "安全请求停止当前任务", "stop", availability="running"),
    CommandSpec(
        "help", "系统", "显示命令索引或某条命令详情", "help [命令]",
        aliases=("?",), availability="always",
    ),
    CommandSpec(
        "quit", "系统", "退出控制台；运行中第一次会提示先停止", "quit",
        aliases=("exit", "q"), availability="always",
    ),
)

CATEGORY_ORDER = ("任务", "工具", "并行任务", "工作区", "会话与模型", "设置", "运行控制", "系统")
# 旧输入仍可解析，不占用菜单、帮助索引和推荐位。
_LEGACY = (
    CommandSpec("approve", "设置", "调整动作审批", "approve <模式>", positional_choices=APPROVAL_CHOICES, needs_text=True),
    CommandSpec("engagement", "任务", "历史记录", "engagement [操作]", aliases=("eng",)),
    CommandSpec("grant", "运行控制", "恢复授权", "grant <ID>", needs_text=True),
    CommandSpec("revoke", "运行控制", "撤销授权", "revoke <ID>", needs_text=True),
    CommandSpec("footer", "设置", "底栏设置", "setup footer"),
    CommandSpec("notify", "设置", "完成提醒", "setup notify"),
)
# 点击打开页面。写入、退出和切换模式等操作需要用户按 Enter 确认。
PANEL_COMMANDS = frozenset({
    "model", "tools", "skills", "setup", "role", "branch", "repo", "worktree", "diff",
    "help", "status", "usage", "context", "history", "tasks", "jobs", "queue", "goal",
    "schedule", "plan", "theme", "footer", "sandbox",
})
COMMAND_BY_NAME = {spec.name: spec for spec in (*COMMANDS, *_LEGACY)}
for _spec in (*COMMANDS, *_LEGACY):
    for _alias in _spec.aliases:
        COMMAND_BY_NAME[_alias] = _spec


def command_names() -> set[str]:
    """返回命令和别名集合，供自然语言/命令分流复用。"""
    return set(COMMAND_BY_NAME)


def find_command(name: str) -> CommandSpec | None:
    return COMMAND_BY_NAME.get((name or "").lstrip("/").strip())


def command_help_sections() -> list[tuple[str, str]]:
    """生成分类帮助页，和补全菜单共享同一目录。"""
    sections: list[tuple[str, str]] = [("常用工作流",
        "开始对话：直接输入任务\n切换模型：Alt+P 或 /model\n多 Agent 编程：/team · /team off 返回对话\n"
        "审阅计划：/plan <任务>，完成后 /plan show\n运行中补充：直接输入后排队，或 !文本 立即发送\n"
        "中断/继续：/pause · /unpause · /stop\n命令导航：Ctrl+K 或输入 /"),
        ("常用快捷键", "Ctrl+G 查看帮助 · Ctrl+T 切换终端原生选取\n"
         "Ctrl+O 展开或收起全部工具 · Ctrl+X 切换工具显示模式\n"
         "Ctrl+L 查看记录 · Ctrl+Y 复制工具输出 · Alt+A 查看团队")]
    for category in CATEGORY_ORDER:
        specs = [item for item in COMMANDS if item.category == category]
        if not specs:
            continue
        body = "\n".join(f"/{item.name:<13} {item.description}" for item in specs)
        sections.append((category, body))
    return sections


def command_detail_sections(spec: CommandSpec) -> list[tuple[str, str]]:
    """生成单条命令的用法、选项和示例。"""
    sections = [("用途", spec.description), ("用法", f"/{spec.usage}")]
    if spec.positional_choices:
        sections.append(("可选值", "\n".join(f"{item.value:<20} {item.description}" for item in spec.positional_choices)))
    if spec.options:
        sections.append(("选项", "\n".join(item.render() for item in spec.options)))
    if spec.examples:
        sections.append(("示例", "\n".join(spec.examples)))
    return sections


def command_hint(text: str) -> str:
    """根据输入中的命令生成底栏提示；没在输入斜杠命令时不占一行。"""
    line = (text or "").strip()
    if not line.startswith("/"):
        return ""
    body = line[1:].strip()
    if not body:
        return "继续输入筛选命令 · ↑↓ 选择 · Tab 补全 · Enter 确认"
    spec = find_command(body.split(None, 1)[0])
    if spec is None:
        matches = [item for item in COMMANDS if item.name.startswith(body)]
        if matches:
            return "匹配 " + " · ".join(f"/{item.name} {item.description}" for item in matches[:3])
        return "未找到命令；继续输入筛选，或使用 /help"
    options = " ".join(item.primary for item in spec.options[:4])
    option_hint = f" · 选项 {options}" if options else ""
    return f"/{spec.usage}{option_hint}  ·  {spec.description}"


DynamicValues = Callable[[str, list[str]], Iterable[ChoiceSpec]]


class SlashCommandCompleter(_Completer):
    """prompt_toolkit 补全器；库缺失时仍可安全导入本模块。"""

    def __init__(
        self,
        *,
        running: Callable[[], bool] | None = None,
        dynamic_values: DynamicValues | None = None,
    ) -> None:
        self.running = running or (lambda: False)
        self.dynamic_values = dynamic_values or (lambda _command, _args: ())
        self.recent: list[str] = []

    def _visible_commands(self) -> list[CommandSpec]:
        running = self.running()
        wanted = "running" if running else "idle"
        return [item for item in COMMANDS if item.availability in (wanted, "always")]

    def remember(self, text: str) -> None:
        parts = text.split(maxsplit=1)
        spec = find_command(parts[0]) if parts and parts[0].startswith("/") else None
        if spec is not None:
            self.recent = [spec.name, *(item for item in self.recent if item != spec.name)][:5]

    def _matching_commands(self, query: str) -> list[CommandSpec]:
        ranked = []
        if self.running():
            priority = ("team", *self.recent, "status", "stop", "jobs", "queue", "help")
        else:
            priority = (*self.recent, "model", "team", "status", "setup", "help", "resume", "new")
        for spec in self._visible_commands():
            names = (spec.name, *spec.aliases)
            if not query:
                score = priority.index(spec.name) if spec.name in priority else len(priority)
            elif query in names:
                score = 0
            elif any(name.startswith(query) for name in names):
                score = 1
            elif any(query in name for name in names):
                score = 2
            elif query in (spec.description + " " + spec.category).casefold():
                score = 3
            else:
                if not any(self._matches_in_order(query, name) for name in names):
                    continue
                score = 4
            ranked.append((score, spec))
        return [spec for _, spec in sorted(ranked, key=lambda entry: (entry[0], len(entry[1].name) if query else 0))]

    @staticmethod
    def _matches_in_order(query: str, value: str) -> bool:
        chars = iter(value)
        return all(char in chars for char in query)

    @classmethod
    def _matching_values(cls, query: str, choices: Iterable[ChoiceSpec]) -> list[ChoiceSpec]:
        needle = query.casefold()
        ranked = []
        seen = set()
        for choice in choices:
            value, description = choice.value.casefold(), choice.description.casefold()
            if choice.value in seen:
                continue
            seen.add(choice.value)
            if not needle or value == needle:
                score = 0
            elif value.startswith(needle):
                score = 1
            elif needle in value or needle in description:
                score = 2
            elif cls._matches_in_order(needle, value):
                score = 3
            else:
                continue
            ranked.append((score, choice))
        return [choice for _, choice in sorted(ranked, key=lambda entry: entry[0])]

    @staticmethod
    def _choice_completion(choice: ChoiceSpec, prefix: str):
        import shlex
        from prompt_toolkit.completion import Completion

        return Completion(
            shlex.quote(choice.value),
            start_position=-len(prefix),
            display=choice.value,
            display_meta=choice.description,
        )

    def get_completions(self, document, _complete_event):  # prompt_toolkit 协议
        try:
            from prompt_toolkit.completion import Completion
        except ImportError:  # pragma: no cover - 正式依赖缺失时由普通 input 降级
            return
        import shlex

        text = document.text_before_cursor
        if (not text.startswith("/") or "\n" in document.text or
                document.text_after_cursor and not document.text_after_cursor[0].isspace()):
            return
        body = text[1:]
        if not any(ch.isspace() for ch in body):
            for spec in self._matching_commands(body.casefold()):
                yield Completion(spec.name, start_position=-len(body), display=f"/{spec.name}",
                                 display_meta=spec.description)
            return

        # 只拆已经输入的 token，允许最后一个参数的引号尚未闭合。
        tokens = list(re.finditer(r"""(?:[^\s'"\\]|\\.|'[^']*'?|"(?:[^"\\]|\\.)*"?)+""", body))
        if not tokens:
            return
        command = tokens[0][0]
        spec = find_command(command)
        if spec is None or spec.availability not in ("always", "running" if self.running() else "idle"):
            return
        tail = tokens[1:]
        pending = tail.pop()[0] if tail and tail[-1].end() == len(body) else ""
        try:
            completed_args = shlex.split(body[tokens[0].end():tail[-1].end()]) if tail else []
        except ValueError:
            return
        try:
            prefix = shlex.split(pending)[0] if pending else ""
        except ValueError:
            if not pending.startswith(("'", '"')):
                return
            prefix = pending[1:]

        # 支持 --approve=v 这类等号形式。
        if prefix.startswith("--") and "=" in prefix:
            flag, value_prefix = prefix.split("=", 1)
            value_token = pending.split("=", 1)[1]
            option = next((item for item in spec.options if flag in item.flags), None)
            if option:
                for choice in option.choices:
                    if choice.value.startswith(value_prefix):
                        yield Completion(
                            choice.value,
                            start_position=-len(value_token),
                            display=choice.value,
                            display_meta=choice.description,
                        )
            return

        previous = completed_args[-1] if completed_args else ""
        value_option = next((item for item in spec.options if item.value and previous in item.flags), None)
        if value_option is not None:
            choices = list(value_option.choices) or list(self.dynamic_values(spec.name, completed_args))
            for choice in self._matching_values(prefix, choices):
                yield self._choice_completion(choice, pending)
            return

        if not prefix.startswith("-"):
            dynamic = list(self.dynamic_values(spec.name, completed_args))
            positional = list(spec.positional_choices) if not completed_args else []
            if spec.name == "help" and not completed_args:
                positional.extend(ChoiceSpec(item.name, item.description) for item in COMMANDS)
            choices = positional + dynamic
            if choices:
                for choice in self._matching_values(prefix, choices):
                    yield self._choice_completion(choice, pending)
                return

        if prefix and not prefix.startswith("-"):
            return
        used = {arg.split("=", 1)[0] for arg in completed_args}
        for option in spec.options:
            if spec.name == "tools":
                running_tool = completed_args[:1] == ["run"] or command == "tool" and bool(completed_args)
                if running_tool != (option.primary in {"--target", "--params", "--param"}):
                    continue
            if not option.repeatable and any(flag in used for flag in option.flags):
                continue
            if prefix and not any(flag.startswith(prefix) for flag in option.flags):
                continue
            yield Completion(
                option.primary,
                start_position=-len(pending),
                display=option.primary + (f" {option.value}" if option.value else ""),
                display_meta=option.description,
            )


def enhanced_input_available() -> bool:
    """只有真实双向 TTY 才启用索引输入，重定向继续使用普通 input。"""
    if not bool(getattr(sys.stdin, "isatty", lambda: False)()):
        return False
    if not bool(getattr(sys.stdout, "isatty", lambda: False)()):
        return False
    try:
        import prompt_toolkit  # noqa: F401
    except ImportError:
        return False
    return True


_PASTE_TOKEN_RE = re.compile(r"\[Pasted #(\d+) · [^\]]+\]")


class PasteStore:
    """OMP 风格大段粘贴折叠胶囊：超长粘贴在输入框缩成内联标记，提交时无损展开。"""

    def __init__(self, *, line_threshold: int = 8, char_threshold: int = 400) -> None:
        self._line_threshold = max(2, int(line_threshold))
        self._char_threshold = max(64, int(char_threshold))
        self._next_id = 0
        self._items: dict[int, str] = {}

    def capture(self, text: str) -> str:
        normalized = str(text).replace("\r\n", "\n").replace("\r", "\n")
        line_count = normalized.count("\n") + 1
        if line_count <= self._line_threshold and len(normalized) <= self._char_threshold:
            return normalized
        self._next_id += 1
        pid = self._next_id
        self._items[pid] = normalized
        if line_count > 1:
            return f"[Pasted #{pid} · {line_count} lines]"
        return f"[Pasted #{pid} · {len(normalized)} chars]"

    def expand(self, text: str) -> str:
        if not self._items or "[Pasted #" not in text:
            return text

        def _replace(match: re.Match[str]) -> str:
            pid = int(match.group(1))
            return self._items.get(pid, match.group(0))

        return _PASTE_TOKEN_RE.sub(_replace, text)

    def clear(self) -> None:
        self._items.clear()


class EnhancedConsoleInput:
    """可滚动内容区与固定底部的活动、输入、索引和会话用量。"""

    def __init__(self, *, status, running, dynamic_values, plain: bool = False, usage=None, activity=None, context=None,
                 motion: str = "full", output_palette="trina", activity_detail=None, cancel_wait=None,
                 command_icons: Callable[[], bool] | None = None, tasks=None, tool_activity: str = "detailed",
                 team_rows=None, team_panel: Callable[[str], None] | None = None,
                 pending_draft: Callable[[], int | None] | None = None,
                 pop_draft: Callable[[], str | None] | None = None) -> None:
        from prompt_toolkit import Application
        from prompt_toolkit.buffer import Buffer
        from prompt_toolkit.history import InMemoryHistory
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import Layout, HSplit, VSplit, Window, ConditionalContainer, FloatContainer, Float
        from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
        from prompt_toolkit.layout.dimension import Dimension
        from prompt_toolkit.layout.processors import AfterInput, BeforeInput
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.styles import Style
        from prompt_toolkit.output import ColorDepth
        from prompt_toolkit.keys import Keys
        from .ui_theme import ascii_mode, ui_style

        self.status = status
        self.context = context
        self._frame_context = None
        self._frame_tasks = None
        self._task_rows_cache = (None, [])
        self._btw_preview = ""
        self.usage = usage or (lambda _width, _compact=False: "")
        self.activity = activity or (lambda: ("processing", "运行中", 0) if running() else ("idle", "就绪", 0))
        self.activity_detail = activity_detail or (lambda: "")
        self.tasks = tasks or (lambda: {})
        self._team_rows = team_rows or (lambda: [])
        self._team_panel = team_panel
        self._team_frame: list[tuple[str, str]] = []
        self._pending_draft = pending_draft or (lambda: None)
        self._pop_draft = pop_draft
        self._paste_store = PasteStore()
        self._tools_expanded_all = False
        self._selected_tool = ""
        self.tool_activity = tool_activity
        self._handler = None
        self._dispatching = False
        self._queue = None
        self._interrupt_exit_armed = False
        self._chunks: list[str | StreamingAnswer] = []
        self._stream_index: int | None = None
        self._stream_format_lock = asyncio.Lock()
        self._tool_indices: dict[str, int] = {}
        self._thinking_indices: dict[str, int] = {}
        self._thinking_started: dict[str, float] = {}
        self._plain = plain
        self._output_palette = output_palette
        self._command_icons = command_icons or (lambda: True)
        self._home_animation = False
        self._home_frame = -1
        self._update_notice: tuple[str, str] | None = None
        self._toast_message = ""
        self._toast_level = "success"
        self._toast_token = 0
        self._motion = motion
        self._mouse_enabled = True
        self._char_count = 0
        self._content_lock = threading.RLock()
        self._fragments = None
        self._fragment_width = 0
        self._line_count = 1
        #: 最近一次渲染出的真实行数；光标越界会直接把 prompt_toolkit 的滚动逻辑打崩。
        self._rendered_lines = 1
        self._scrollback = 0
        self._wheel_lines = 0
        # 只有用户主动上翻历史时才暂停尾随；不能用残留选区猜测用户意图。
        self._follow_latest = True
        self.running = running
        self.completer = SlashCommandCompleter(running=running, dynamic_values=dynamic_values)
        self.dismissed = False
        self._menu_cache = (None, [])
        self._menu_selected = 0
        self._menu_start = 0
        self._menu_navigated = False
        self.buffer = Buffer(history=InMemoryHistory(), completer=self.completer,
                             complete_while_typing=False, multiline=True)
        self.buffer.on_text_changed += lambda _: self._reopen()
        bindings = KeyBindings()

        @bindings.add("c-space", filter=Condition(lambda: not self.buffer.text or self.buffer.text.startswith("/")))
        @bindings.add("c-k", filter=Condition(lambda: not self.buffer.text or self.buffer.text.startswith("/")))
        def open_commands(event):
            if not self.buffer.text:
                self.buffer.insert_text("/")
            else:
                self.dismissed = False

        @bindings.add("tab")
        def complete(event):
            self._accept_menu(add_space=True)

        @bindings.add("up")
        @bindings.add("s-tab")
        @bindings.add("c-p")
        def previous(event):
            self._move(-1)

        @bindings.add("down")
        @bindings.add("c-n")
        def next_item(event):
            self._move(1)

        @bindings.add("escape")
        def dismiss(event):
            if self._selected_tool and not self.buffer.text:
                self._selected_tool = ""
                self.transcript_control.clear_selection()
                return
            if not self._menu_height() and cancel_wait is not None and cancel_wait():
                return
            self.buffer.cancel_completion()
            self.dismissed = True
            self.transcript_control.clear_selection()

        @bindings.add("enter")
        def submit(event):
            self._interrupt_exit_armed = False
            if not self.buffer.text and self._selected_tool and self._open_tool_log(selected_only=True):
                return
            if self._complete_before_submit():
                return
            self._submit_input(event.app)

        @bindings.add("c-q")
        def queue_followup(event):
            """Ctrl+Q：将当前输入加入 Follow-up 尾随队列（当前轮完成后自动续跑）。"""
            raw_text = self.buffer.text
            value = self._paste_store.expand(raw_text).strip()
            if not value or self._handler is None:
                return
            self._paste_store.clear()
            self.buffer.append_to_history()
            self.buffer.reset()
            self._queue.put_nowait(f"/queue followup {value}")

        @bindings.add("escape", "up")
        def pop_queued_draft(event):
            """Alt+Up：弹出最近一条排队草稿/Follow-up 回到输入框继续编辑。"""
            if self.buffer.text.strip() or self._pop_draft is None:
                return
            draft = self._pop_draft()
            if draft:
                self.buffer.text = self._paste_store.capture(draft)
                self.buffer.cursor_position = len(self.buffer.text)
                event.app.invalidate()

        @bindings.add("escape", "enter")
        def insert_newline(event):
            """Alt+Enter 插入换行；普通 Enter 始终提交整段输入。"""
            self.buffer.insert_text("\n")

        @bindings.add(Keys.BracketedPaste)
        def bracketed_paste(event):
            """OMP 风格大段粘贴：超长内容折叠为 [Pasted #N · X lines]，提交时无损展开。"""
            event.current_buffer.insert_text(self._paste_store.capture(str(event.data)))

        @bindings.add("c-c")
        @bindings.add(Keys.SIGINT)
        def cancel(event):
            if self.transcript_control.copy_selection():
                return
            if self._handler is None:
                event.app.exit(exception=KeyboardInterrupt())
                return
            if self._interrupt_exit_armed:
                event.app.exit()
                return
            self._interrupt_exit_armed = True
            if self.running() or self._dispatching or not self._queue.empty():
                self._queue.put_nowait("/stop")
            self.write("再按 Ctrl+C 退出 Trina")

        @bindings.add("c-t")
        def native_selection(event):
            self._mouse_enabled = not self._mouse_enabled
            self.scrollbar_control.cancel_drag()
            self.transcript_control.clear_selection()
            self.app.invalidate()

        @bindings.add("c-o")
        def toggle_all_tool_outputs(event):
            expanded = self.toggle_all_tools()
            if self.tool_activity == "hidden":
                message = "工具已隐藏，按 Ctrl+X 显示后再展开"
            else:
                message = "工具输出已展开" if expanded else "工具输出已收起"
            self.show_notification(message, seconds=1.5, desktop=False)

        has_tools = Condition(lambda: bool(self._tool_indices))

        @bindings.add("c-y", filter=has_tools)
        def copy_tool_output(event):
            self._tool_action(copy=True)

        @bindings.add("c-l", filter=has_tools)
        def tool_log(event):
            self._open_tool_log()

        # 支持 CSI-u 与 modifyOtherKeys 的终端可以区分 Ctrl+Shift+O。
        from prompt_toolkit.input.ansi_escape_sequences import ANSI_SEQUENCES
        ANSI_SEQUENCES.setdefault("\x1b[111;6u", Keys.ControlX)
        ANSI_SEQUENCES.setdefault("\x1b[27;6;111~", Keys.ControlX)

        @bindings.add("c-x", eager=True)
        @bindings.add("escape", "o")
        def cycle_tools(event):
            mode = self.cycle_tool_activity()
            label = {"detailed": "详细", "concise": "简洁", "hidden": "隐藏"}[mode]
            self.show_notification(f"工具显示 · {label}", seconds=1.5, desktop=False)

        @bindings.add("escape", "a", filter=Condition(lambda: self._team_panel is not None))
        def agents(event):
            self._show_team()

        ready = Condition(lambda: self._queue is not None and not self._dispatching)
        idle = ready & Condition(lambda: not self.running())

        @bindings.add("escape", "p", filter=idle)
        @bindings.add("escape", "t", filter=idle)
        def open_directory(event):
            command = "/model" if event.data == "p" else "/tools"
            self._queue.put_nowait(command)

        @bindings.add("c-g", filter=ready)
        def show_command_help(event):
            parts = self.buffer.text.lstrip().split(maxsplit=1)
            spec = find_command(parts[0]) if parts and parts[0].startswith("/") else None
            if spec is None and (items := self._items()):
                spec = find_command(items[self._menu_selected].display_text)
            self.dismissed = True
            self._scroll_to_latest()
            self._queue.put_nowait(f"/help {spec.name}" if spec else "/help")

        @bindings.add("c-d")
        def eof(event):
            if not self.buffer.text:
                event.app.exit(exception=EOFError())
            else:
                self.buffer.delete()

        @bindings.add("pageup")
        def page_up(event):
            if self._items():
                self._move(-self._menu_limit())
            else:
                self._scroll_by(self._page_size())

        @bindings.add("pagedown")
        def page_down(event):
            if self._items():
                self._move(self._menu_limit())
            else:
                self._scroll_by(-self._page_size())

        @bindings.add("c-up")
        def line_up(event):
            self._scroll_by(1)

        @bindings.add("c-down")
        def line_down(event):
            self._scroll_by(-1)

        @bindings.add("c-home")
        def oldest(event):
            self._scroll_to_oldest()

        @bindings.add("c-end")
        def follow_latest(event):
            self._scroll_to_latest()

        styles = ui_style(output_palette, plain=plain)
        if not plain and not ascii_mode(output_palette):
            styles.update({f"command.icon.{tone}": ink for tone, (ink, _) in COMMAND_ICON_PALETTE.items()})
            styles["selected"] = "noreverse bg:#252033 #f4f1fa"
            styles["command.accent"] = "noreverse bold #c4b5fd bg:#252033"
            styles.update({f"command.badge.{tone}": "#9aa4b2"
                           for tone in COMMAND_ICON_PALETTE})
            styles["command.badge.active"] = "noreverse bold #c4b5fd bg:#252033"
        style = Style.from_dict(styles)
        control = BufferControl(buffer=self.buffer, input_processors=[
            BeforeInput(self._input_label),
            AfterInput(self._input_hint),
        ])
        self.input_control = control
        from .transcript import TranscriptControl

        self.transcript_control = TranscriptControl(self)

        owner = self

        # transcript 已按脏块缓存成物理行；关闭 Window 二次折行并直接给出视口偏移。
        from .scrollbar import ScrollbarControl

        self.output_window = Window(
            self.transcript_control,
            wrap_lines=False,
            always_hide_cursor=True,
            get_vertical_scroll=lambda _window: self.transcript_control.viewport_start(),
        )
        self.scrollbar_control = ScrollbarControl(
            self._scroll_viewport, self._seek_viewport, lambda direction: self._wheel_scroll(direction * 3),
            thumb_style="class:scrollbar.thumb", track_style="class:scrollbar.track",
            hide_when_fits=True, on_press=self._cancel_wheel_scroll,
        )
        self.scrollbar_window = Window(self.scrollbar_control, width=1, wrap_lines=False, always_hide_cursor=True)
        self.activity_window = Window(FormattedTextControl(self._activity), height=1, wrap_lines=False)
        self.tasks_window = Window(FormattedTextControl(self._tasks), wrap_lines=False,
                                   dont_extend_height=True, height=self._tasks_height)
        self.input_window = Window(control, wrap_lines=True, height=Dimension(min=1, max=5), dont_extend_height=True)
        # 输入区用圆角矩形包住：左右两列竖线由 Window(char=…) 逐行铺满，
        # 上下边框随终端宽度重算，状态行留在框内右侧对齐。窄屏不加边框，
        # 避免两列竖线把本来就紧张的底栏内容挤掉。
        self.input_frame_left = Window(char="│" if not plain else "|",
                                       width=lambda: 1 if self._framed() else 0, style="class:frame.border")
        self.input_frame_right = Window(char="│" if not plain else "|",
                                        width=lambda: 1 if self._framed() else 0, style="class:frame.border")
        self.input_frame_pad_left = Window(width=lambda: 1 if self._framed() else 0)
        self.input_frame_pad_right = Window(width=lambda: 1 if self._framed() else 0)
        self.usage_window = Window(
            FormattedTextControl(self._usage), wrap_lines=False, dont_extend_height=True,
            height=lambda: self._usage_height(),
        )
        content = HSplit([
                ConditionalContainer(
                    Window(FormattedTextControl(self._update_banner), height=1, wrap_lines=False),
                    Condition(lambda: self._update_notice is not None),
                ),
                VSplit([self.output_window, self.scrollbar_window]),
                ConditionalContainer(
                    Window(FormattedTextControl(self._btw_line), height=1, wrap_lines=False),
                    Condition(lambda: bool(self._btw_preview)),
                ),
                ConditionalContainer(Window(FormattedTextControl(self._team_fragments), wrap_lines=False,
                                             height=lambda: len(self._team_frame)),
                                     Condition(lambda: bool(self._team_frame))),
                ConditionalContainer(self.tasks_window, Condition(lambda: self._tasks_height() > 0)),
                self.activity_window,
                Window(FormattedTextControl(self._rail), height=1, wrap_lines=False),
                Window(FormattedTextControl(self._input_frame_top), height=lambda: 1 if self._framed() else 0,
                       wrap_lines=False),
                VSplit([
                    self.input_frame_left,
                    self.input_frame_pad_left,
                    HSplit([
                        self.input_window,
                        ConditionalContainer(
                            Window(FormattedTextControl(self._menu), wrap_lines=False, dont_extend_height=True,
                                   height=lambda: self._menu_height()),
                            Condition(lambda: self._menu_height() > 0)),
                    ]),
                    self.input_frame_pad_right,
                    self.input_frame_right,
                ]),
                Window(FormattedTextControl(self._input_frame_bottom), height=lambda: 1 if self._framed() else 0,
                       wrap_lines=False),
                Window(FormattedTextControl(self._status), height=self._status_height, wrap_lines=False),
                ConditionalContainer(self.usage_window, Condition(lambda: self.context is None)),
            ])
        toast = ConditionalContainer(
            Window(FormattedTextControl(self._toast), height=1, wrap_lines=False,
                   width=Dimension(min=12, preferred=42, max=60)),
            Condition(lambda: bool(self._toast_message)),
        )
        self.app = Application(
            layout=Layout(FloatContainer(content=content, floats=[Float(top=1, right=1, content=toast)]),
                          focused_element=control),
            key_bindings=bindings, style=style, full_screen=True,
            paste_mode=True,
            refresh_interval=0.2 if motion == "full" else None,
            min_redraw_interval=_REDRAW_INTERVAL, max_render_postpone_time=0,
            mouse_support=Condition(lambda: self._mouse_enabled),
            color_depth=None if plain else ColorDepth.DEPTH_24_BIT,
        )
        _low_latency_keys(self.app)
        # Windows 的句柄通知可能已排队，detach 之后才送达旧应用。
        # 包装仅属于主界面；嵌套表单继续使用 AppSession 的原始输入。
        self.app.input = _ModalInput(self.app.input, self.app)
        self.app.before_render += self._before_render
        self.app.after_render += self._after_render

    def _before_render(self, _app) -> None:
        if self._wheel_lines:
            self._scroll_by(0, invalidate=False)
        self.scrollbar_control.begin_frame()
        self._animate_home()
        if self.context is not None:
            self._frame_context = self.context()
        self._frame_tasks = self.tasks()
        room = max(0, self.app.output.get_size().rows - self._tasks_height() - self._menu_height() - 14)
        self._team_frame = self._team_rows()[:min(room, 4)]

    def _show_team(self, task_id: str = "") -> None:
        from prompt_toolkit.application import run_in_terminal
        async def show():
            await run_in_terminal(lambda: self._team_panel(task_id), in_executor=True)
        if self._team_panel:
            self.app.create_background_task(show())

    def _team_fragments(self):
        from prompt_toolkit.mouse_events import MouseButton, MouseEventType
        from .console_state import _fit_cells

        def click(task_id):
            def handle(event):
                if event.button == MouseButton.LEFT and event.event_type == MouseEventType.MOUSE_UP:
                    self._show_team(task_id)
            return handle
        width = max(1, self.app.output.get_size().columns)
        return [("class:todo.header" if not key else "class:context.task",
                 ("\n" if i else "") + _fit_cells(text, width), click(key))
                for i, (key, text) in enumerate(self._team_frame)]

    def _after_render(self, _app) -> None:
        self.transcript_control.remember_viewport()
        self.scrollbar_control.finish_frame(_app, self.scrollbar_window)
        self._frame_context = None
        self._frame_tasks = None

    def _context_view(self):
        """一帧内共享底栏快照，避免重复读取用量和 Worker 状态。"""
        return self._frame_context if self._frame_context is not None else self.context()

    def fill_command(self, command: str) -> None:
        """只向空输入框填入草稿，不提交，也不覆盖打开目录前的文字。"""
        def fill() -> None:
            if self.buffer.text:
                self.show_notification("已保留输入框里的草稿", "清空后可重新选择命令")
                return
            self.buffer.insert_text(command)
            self.app.invalidate()

        if self.app.loop and self.app.loop.is_running():
            self.app.loop.call_soon_threadsafe(fill)

    def show_update_notice(self, tag: str, command: str) -> None:
        """把后台检查结果交给界面线程绘制。"""
        def apply() -> None:
            if self.app.is_running and not self.app.is_done:
                self._update_notice = (tag, command)
                self.app.invalidate()

        loop = self.app.loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(apply)
            except RuntimeError:
                return  # 检查结果可能恰好赶上界面关闭。

    def _update_banner(self) -> list[tuple[str, str]]:
        from .console_state import _cells, _fit_cells

        if self._update_notice is None:
            return []
        tag, command = self._update_notice
        width = self.app.output.get_size().columns
        text = f" 新版本 {tag} · {command}"
        if _cells(text) > width:
            text = f"{tag} {command}"
        if _cells(text) > width:
            text = f"更新 {tag}"
        return [("class:update.notice", _fit_cells(text, width))]

    def _toast(self):
        from .console_state import _fit_cells
        from .terminal import clean_text
        width = max(12, min(60, self.app.output.get_size().columns - 2))
        marker = "!" if self._toast_level == "error" else "✦"
        style = "class:toast.error" if self._toast_level == "error" else "class:toast.success"
        return [(style, _fit_cells(f" {marker} {clean_text(self._toast_message).replace(chr(10), ' ')} ", width))]

    def show_notification(self, title: str, body: str = "", *, level: str = "success", seconds: float = 5,
                          desktop: bool = True) -> None:
        """线程安全地显示短时通知条，并向支持通知协议的终端发送桌面提醒。"""
        from .notifications import notification_sequence
        from .terminal import clean_text

        message = " · ".join(part for part in (clean_text(title), clean_text(body)) if part)

        def apply() -> None:
            self._toast_token += 1
            token = self._toast_token
            self._toast_message = message[:240]
            self._toast_level = "error" if level == "error" else "success"
            if desktop and self.app.is_running:
                self.app.output.write_raw(notification_sequence(title, body))
                self.app.output.flush()
            self.app.invalidate()
            loop = getattr(self.app, "loop", None)
            if loop is not None and loop.is_running():
                loop.call_later(max(.5, float(seconds)), lambda: self._clear_notification(token))

        loop = getattr(self.app, "loop", None)
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(apply)
        else:
            apply()

    def _clear_notification(self, token: int) -> None:
        if token != self._toast_token:
            return
        self._toast_message = ""
        self.app.invalidate()

    def set_theme(self, value: str) -> None:
        """原地切换主题，不重建 Application、转录缓存或输入 Buffer。"""
        from prompt_toolkit.styles import Style
        from .ui_theme import ascii_mode, ui_style

        self._output_palette = value
        styles = ui_style(value, plain=self._plain)
        if not self._plain and not ascii_mode(value):
            styles.update({f"command.icon.{tone}": ink for tone, (ink, _) in COMMAND_ICON_PALETTE.items()})
            styles["selected"] = "noreverse bg:#252033 #f4f1fa"
            styles["command.accent"] = "noreverse bold #c4b5fd bg:#252033"
            styles.update({f"command.badge.{tone}": "#9aa4b2"
                           for tone in COMMAND_ICON_PALETTE})
            styles["command.badge.active"] = "noreverse bold #c4b5fd bg:#252033"
        self.app.style = Style.from_dict(styles)
        self.app.invalidate()

    def show_home(self) -> None:
        from .terminal import render_home
        self.write(render_home(color=not self._plain, palette=self._output_palette,
                                rows=self.app.output.get_size().rows))
        self._home_animation = not self._plain and self._motion == "full"

    def _animate_home(self) -> None:
        """只在首页等待输入时更新唯一字标块；发送后冻结，历史滚动不重排。"""
        frame = int(time.monotonic() * 3)
        if not self._home_animation or frame == self._home_frame or self._scrollback or len(self._chunks) != 1:
            return
        from .terminal import render_home
        self._home_frame = frame
        with self._content_lock:
            chunk = render_home(color=True, phase=frame * .3, palette=self._output_palette,
                                rows=self.app.output.get_size().rows)
            self._chunks[0] = chunk
            self._char_count = len(chunk)
            self.transcript_control.invalidate_from(0)

    def _page_size(self) -> int:
        """按内容视口翻页；首次渲染前退回到半屏。"""
        info = getattr(getattr(self, "output_window", None), "render_info", None)
        if info is not None:
            return max(1, info.window_height - 1)
        return max(1, self.app.output.get_size().rows // 2)

    def _wheel_scroll(self, lines: int) -> None:
        """把下一帧前到达的鼠标刻度合并，视口只提交最新位置。"""
        self.scrollbar_control.cancel_drag()
        loop = getattr(self.app, "loop", None)
        if loop is None or not loop.is_running():
            self._scroll_by(lines)
            return
        maximum = self.transcript_control.max_scrollback()
        target = min(maximum, max(0, self._scrollback + self._wheel_lines + lines))
        first = self._wheel_lines == 0
        self._wheel_lines = target - self._scrollback
        if first and self._wheel_lines:
            self.app.invalidate()
        elif not self._wheel_lines and lines < 0:
            self._scroll_by(lines)

    def _cancel_wheel_scroll(self) -> int:
        lines = self._wheel_lines
        self._wheel_lines = 0
        return lines

    def _scroll_by(self, lines: int, *, invalidate: bool = True) -> None:
        """正数向历史滚动，负数向最新输出滚动。"""
        old_start = self.transcript_control.viewport_start()
        maximum = self.transcript_control.max_scrollback()
        pending = min(maximum, max(0, self._scrollback + self._cancel_wheel_scroll()))
        updated = min(maximum, max(0, pending + lines))
        if updated == self._scrollback:
            if lines < 0 and updated == 0:
                self._follow_latest = True
                self.transcript_control.clear_selection()
            return
        self._scrollback = updated
        self._follow_latest = updated == 0
        if self._follow_latest:
            self.transcript_control.clear_selection()
        if old_start != self.transcript_control.viewport_start():
            self.transcript_control.mark_drag_seek()
        if invalidate:
            self.app.invalidate()

    def _scroll_to_oldest(self) -> None:
        self.scrollbar_control.cancel_drag()
        self._cancel_wheel_scroll()
        old_start = self.transcript_control.viewport_start()
        updated = self.transcript_control.max_scrollback()
        if updated == self._scrollback:
            return
        self._scrollback = updated
        self._follow_latest = False
        if old_start != self.transcript_control.viewport_start():
            self.transcript_control.mark_drag_seek()
        self.app.invalidate()

    def _scroll_to_latest(self) -> None:
        self.scrollbar_control.cancel_drag()
        self._cancel_wheel_scroll()
        selected = self.transcript_control.anchor is not None
        if not self._scrollback and not selected:
            return
        old_start = self.transcript_control.viewport_start()
        self._scrollback = 0
        self._follow_latest = True
        self.transcript_control.clear_selection()
        if old_start != self.transcript_control.viewport_start():
            self.transcript_control.mark_drag_seek()
        self.app.invalidate()

    def _scroll_viewport(self) -> tuple[int, int, int]:
        control = self.transcript_control
        return control.viewport_height, control.max_scrollback(), control.viewport_start()

    def _seek_viewport(self, offset: int, drag_maximum: int) -> None:
        maximum = self.transcript_control.max_scrollback()
        updated = 0 if offset == drag_maximum else max(0, maximum - offset)
        if updated != self._scrollback:
            self.transcript_control.mark_drag_seek()
        self._scrollback = updated
        self._follow_latest = self._scrollback == 0
        if self._follow_latest:
            self.transcript_control.clear_selection()

    def update_btw(self, text: str) -> None:
        """旁问单独预览，主任务的流式块和输入焦点保持原样。"""
        self._btw_preview = text[-512:]
        self.app.invalidate()

    def _btw_line(self):
        from .console_state import _cells, _fit_cells
        width = self._frame_width()
        prefix = _fit_cells("/btw · Esc 取消", width)
        return [("class:context.task", prefix), ("class:status", "  " + _fit_cells(
            self._btw_preview, width - _cells(prefix) - 2, tail=True))]

    def _tasks_snapshot(self) -> dict:
        value = self._frame_tasks if self._frame_tasks is not None else self.tasks()
        return value if isinstance(value, dict) else {}

    def _task_rows(self) -> list[tuple[str, str]]:
        """生成固定任务卡；任务多时折叠，完整清单由 ``/tasks`` 展示。"""
        snapshot = self._tasks_snapshot()
        tasks = snapshot.get("tasks", [])
        size = self.app.output.get_size()
        cache_key = (snapshot.get("revision"), size.rows, size.columns)
        if cache_key == self._task_rows_cache[0]:
            return self._task_rows_cache[1]
        if not isinstance(tasks, list) or not tasks:
            self._task_rows_cache = (cache_key, [])
            return []
        counts = snapshot.get("counts", {}) if isinstance(snapshot.get("counts"), dict) else {}
        active = int(counts.get("in_progress", 0) or 0)
        pending = int(counts.get("pending", 0) or 0)
        blocked = int(counts.get("blocked", 0) or 0)
        completed = int(counts.get("completed", 0) or 0)
        abandoned = int(counts.get("abandoned", 0) or 0)
        parts = [f"{active} 进行中", f"{pending} 待处理"]
        if blocked:
            parts.append(f"{blocked} 阻塞")
        if not (active or pending or blocked):
            parts = [f"{completed} 已完成"]
            if abandoned:
                parts.append(f"{abandoned} 已取消")
        rows: list[tuple[str, str]] = [("class:todo.header", "≡ 任务  " + " · ".join(parts) + "  ▾")]
        open_tasks = [row for row in tasks if isinstance(row, dict) and row.get("status") in
                      {"in_progress", "blocked", "pending"}]
        visible = open_tasks if open_tasks else [row for row in tasks if isinstance(row, dict)][-1:]
        order = {"in_progress": 0, "blocked": 1, "pending": 2, "completed": 3, "abandoned": 4}
        ordered = sorted(enumerate(visible), key=lambda pair: (order.get(str(pair[1].get("status")), 9), pair[0]))
        limit = max(2, min(6, size.rows // 4))
        shown = [row for _, row in ordered[:limit]]
        markers = {"in_progress": "◉", "pending": "○", "blocked": "!", "completed": "✓", "abandoned": "–"}
        styles = {"in_progress": "class:todo.active", "pending": "class:todo.pending",
                  "blocked": "class:todo.blocked", "completed": "class:todo.closed",
                  "abandoned": "class:todo.closed"}
        for row in shown:
            status = str(row.get("status") or "pending")
            phase = str(row.get("phase") or "").strip()
            label = f"{phase} · " if phase else ""
            rows.append((styles.get(status, "class:todo.pending"),
                         f"  {markers.get(status, '○')} {label}{str(row.get('text') or '').strip()}"))
        hidden = len(visible) - len(shown)
        if hidden:
            rows.append(("class:todo.more", f"    … 另有 {hidden} 项，输入 /tasks 查看完整清单"))
        self._task_rows_cache = (cache_key, rows)
        return rows

    def _tasks(self):
        from .console_state import _fit_cells
        width = max(1, self.app.output.get_size().columns)
        fragments = []
        for index, (style, value) in enumerate(self._task_rows()[:self._tasks_height()]):
            fragments.append((style, ("\n" if index else "") + _fit_cells(value, width)))
        return fragments

    def _tasks_height(self) -> int:
        count = len(self._task_rows())
        menu_height = self._menu_height() if count else 0
        if not menu_height:
            return count
        # 为正文、活动栏、横线和输入框上下边框留出空间。
        reserved = (menu_height + self._status_height() + self._usage_height() + 8
                    + int(self._update_notice is not None) + int(bool(self._btw_preview)))
        return max(0, min(count, self.app.output.get_size().rows - reserved))

    def _frame_width(self) -> int:
        """输入框整宽：左右各一格竖线，中间是内容区。"""
        return max(8, self.app.output.get_size().columns)

    def _framed(self) -> bool:
        """窄屏不加边框：两列竖线会把底栏内容挤掉，此时保持原样。"""
        return self.app.output.get_size().columns >= 40

    def _input_frame_top(self):
        if not self._framed():
            return []
        width = self._frame_width()
        if self._plain:
            return [("class:frame.border", "+" + "-" * (width - 2) + "+")]
        return [("class:frame.border", "╭" + "─" * (width - 2) + "╮")]

    def _input_frame_bottom(self):
        if not self._framed():
            return []
        width = self._frame_width()
        if self._plain:
            return [("class:frame.border", "+" + "-" * (width - 2) + "+")]
        return [("class:frame.border", "╰" + "─" * (width - 2) + "╯")]

    def _status(self):
        from .terminal import clean_text
        # 左右各留一格：左边与输入框内容对齐，右边避免写满最后一格。
        inner = max(1, self._frame_width() - 2)
        if self.context is not None:
            # 与输入框内容同一起点：左侧留两格。
            fragments = [("", "  ")] + self._context_view().footer(inner)
            if not self._mouse_enabled:
                from .console_state import _fit_cells
                fragments += [("class:context.label", "\n" + _fit_cells("原生选取模式 · Ctrl+T 恢复滚动", inner))]
            return fragments
        native = " · 原生选取模式 · Ctrl+T 恢复滚动" if not self._mouse_enabled else ""
        return [("class:status", clean_text(self.status()).replace("\n", " ") + native)]

    def _status_height(self) -> int:
        return "".join(text for _, text in self._status()).count("\n") + 1

    def _rail(self):
        if self.context is None:
            from .ui_theme import ascii_mode
            rule = "-" if ascii_mode(self._output_palette) else "─"
            return [("class:rail", rule * max(1, self.app.output.get_size().columns))]
        return self._context_view().rail(self.app.output.get_size().columns)

    def _activity_height(self) -> int:
        return 1

    def _usage(self):
        size = self.app.output.get_size()
        import re
        return [("class:usage.value" if index % 2 else "class:usage", part)
                for index, part in enumerate(re.split(r"([≥]?\d[\d.,]*(?:[kM%])?)", self.usage(size.columns, size.rows < 16)))
                if part]

    def _usage_height(self) -> int:
        """没有实际用量字段时不为底栏保留空白行。"""
        if self.context is not None:
            return 0
        size = self.app.output.get_size()
        text = self.usage(size.columns, size.rows < 16)
        return 1 if text else 0

    def _activity(self):
        from .terminal import clean_text
        from .ui_theme import ascii_mode
        phase, label, seconds = self.activity()
        if phase == "idle" and self._dispatching:
            phase, label = "processing", "准备中"
        if phase == "idle":
            return self._with_task([])
        compatible = ascii_mode(self._output_palette)
        if phase == "thinking" and not compatible:
            frame = int(time.monotonic() * 4) % 4
            marker = ("·", "✧", "✦", "✧")[frame]
            style = "class:thinking" if frame == 2 else "class:thinking.dim"
        else:
            symbols = ({"waiting": "o", "background_wait": "o", "responding": ">", "tool": "*", "background": "~",
                        "retry": "~", "processing": "+", "approval": "?", "paused": "||", "stopping": "#",
                        "error": "!"} if compatible else
                       {"waiting": "◌", "background_wait": "◌", "responding": "▸", "tool": "◆", "background": "↻",
                        "retry": "↻", "processing": "◇", "approval": "?", "paused": "Ⅱ", "stopping": "■",
                        "error": "!"})
            marker = symbols.get(phase, "." if compatible else "·")
            style = "class:status" if phase in {"tool", "background", "responding"} else "class:hint"
        if phase == "waiting" and seconds >= 15:
            label = "等待供应商响应"
        elapsed = f"  {seconds:.1f}s" if phase not in ("idle", "paused", "approval") else ""
        fragments = [(style, f" {marker} {clean_text(label).replace(chr(10), ' ')}{elapsed}")]
        if phase == "tool" and (detail := self.activity_detail()):
            fragments.append(("class:context.progress", f"  ↳ {clean_text(detail).replace(chr(10), ' ')}"))
        return self._with_task(fragments)

    def _with_task(self, fragments: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """活动和任务始终共用一行；窄窗口省略标题及较长状态。"""
        from .console_state import _cells, _fit_cells
        width = max(1, self.app.output.get_size().columns)
        right = ""
        if self.context is not None and width >= 12:
            from .ui_theme import ascii_mode
            marker = "> " if ascii_mode(self._output_palette) else "▣ "
            right = _fit_cells(marker + self._context_view().task, width * 2 // 5 if fragments else width)
        remaining = width - _cells(right) - (2 if right and fragments else 0)
        shown: list[tuple[str, str]] = []
        for style, text in fragments:
            if remaining <= 0:
                break
            size = _cells(text)
            if size > remaining:
                prefix = text[:len(text) - len(text.lstrip())]
                if len(prefix) >= remaining:
                    break
                text = prefix + _fit_cells(text[len(prefix):], remaining - len(prefix))
                size = _cells(text)
            shown.append((style, text))
            remaining -= size
        if right:
            shown.extend([("", " " * (remaining + (2 if fragments else 0))), ("class:context.task", right)])
        return shown

    def write(self, text: str) -> None:
        """后台只追加内容并请求重绘，不打印到终端或覆盖输入缓冲。"""
        if not text:
            return
        from .terminal import ResponsiveText
        source = text
        initial = str(source).rstrip("\n") + "\n\n"
        if hasattr(source, "at_width"):
            chunk = ResponsiveText(initial, lambda width, item=source:
                                  item.at_width(width).rstrip("\n") + "\n\n",
                                  lambda width, item=source: (fragments + [("", "\n\n")]
                                  if hasattr(item, "fragments_at_width") and
                                  (fragments := item.fragments_at_width(width)) is not None else None))
        else:
            chunk = initial
        with self._content_lock:
            self._chunks.append(chunk)
            self._char_count += len(chunk)
            pruned = False
            while len(self._chunks) > 1 and self._char_count > 250_000:
                self._char_count -= len(self._chunks.pop(0))
                self._tool_indices = {key: index - 1 for key, index in self._tool_indices.items() if index > 0}
                self._thinking_indices = {key: index - 1 for key, index in self._thinking_indices.items() if index > 0}
                if self._stream_index is not None:
                    self._stream_index = self._stream_index - 1 if self._stream_index else None
                pruned = True
            if len(self._chunks[0]) > 250_000:
                self._chunks[0] = str(self._chunks[0])[-250_000:]
                self._char_count = len(self._chunks[0])
                pruned = True
            self.transcript_control.invalidate_from(0 if pruned else len(self._chunks) - 1)
            if pruned:
                self.transcript_control.clear_selection()
                if self._selected_tool not in self._tool_indices:
                    self._selected_tool = ""
        self.app.invalidate()

    def clear_transcript(self) -> None:
        """切换对话时替换内容，保留输入区与应用生命周期。"""
        with self._content_lock:
            self.scrollbar_control.cancel_drag()
            self._cancel_wheel_scroll()
            self._chunks.clear()
            self._tool_indices.clear()
            self._selected_tool = ""
            self._thinking_indices.clear()
            self._stream_index = None
            self._char_count = self._scrollback = 0
            self._follow_latest = True
            self._rendered_lines = self._line_count = 1
            self.transcript_control.clear_selection()
            self.transcript_control.invalidate_from(0)
        self.app.invalidate()

    def update_tool(self, call_id: str, card: str) -> None:
        """工具生命周期更新同一个块；保留输入草稿、其他窗口和滚动位置。"""
        from .terminal import ResponsiveText
        with self._content_lock:
            index = self._tool_indices.get(call_id)
            if hasattr(card, "expanded"):
                card.activity = self.tool_activity
                card.global_expanded = self._tools_expanded_all
            if index is None:
                if hasattr(card, "expanded"):
                    card.expanded = self._tools_expanded_all
                self.write(card)
                self._tool_indices[call_id] = len(self._chunks) - 1
                if isinstance(self._chunks[-1], ResponsiveText):
                    self._chunks[-1].tool_card = card
                return
            previous = getattr(self._chunks[index], "tool_card", None)
            if hasattr(card, "expanded"):
                card.expanded = getattr(previous, "expanded", self._tools_expanded_all)
            chunk = ResponsiveText(str(card).rstrip("\n") + "\n\n",
                                   lambda width: card.at_width(width).rstrip("\n") + "\n\n",
                                   lambda width: (fragments + [("", "\n\n")]
                                   if hasattr(card, "fragments_at_width") and
                                   (fragments := card.fragments_at_width(width)) is not None else None))
            chunk.tool_card = card
            self._char_count += len(chunk) - len(self._chunks[index])
            self._chunks[index] = chunk
            self.transcript_control.invalidate_from(index)
        self.app.invalidate()

    def _visible_tool(self, *, folding: bool = False, selected_only: bool = False):
        """以调用编号保持焦点。移出视口后不再操作后台的卡片。"""
        control = self.transcript_control
        start = control.viewport_start()
        end = start + control.viewport_height
        candidate = None
        for key, index in reversed(self._tool_indices.items()):
            if index >= len(self._chunks):
                continue
            card = getattr(self._chunks[index], "tool_card", None)
            if not hasattr(card, "expanded"):
                continue
            if index < len(control.starts):
                first = control.starts[index]
                last = control.starts[index + 1] if index + 1 < len(control.starts) else len(control.rows)
                if first >= end or last <= start or first == last:
                    continue
            if key == self._selected_tool:
                return key, index, card
            if candidate is None and (not folding or getattr(card, "foldable", True)):
                candidate = key, index, card
        self._selected_tool = ""
        return None if selected_only else candidate

    def select_tool_row(self, row: int) -> None:
        from bisect import bisect_right
        with self._content_lock:
            starts = self.transcript_control.starts
            index = bisect_right(starts, row) - 1
            self._selected_tool = next((key for key, i in self._tool_indices.items() if i == index), "")
            if self._selected_tool and starts[index] == row:
                self._tool_action(copy=False)

    def _tool_action(self, *, copy: bool) -> bool:
        from .text import clean_text
        from .transcript import copy_to_terminal

        with self._content_lock:
            target = self._visible_tool(folding=not copy)
            if not target:
                return False
            self._selected_tool, index, card = target
            control = self.transcript_control
            if copy:
                text = clean_text(str(card)).strip()
                self.app.clipboard.set_text(text)
                copy_to_terminal(text, self.app.output)
                card.copied = True
            elif getattr(card, "foldable", True):
                card.expanded = not card.expanded
                control.clear_selection()
            else:
                return False
            control.invalidate_from(index)
        self.app.invalidate()
        return True

    def _open_tool_log(self, *, selected_only: bool = False) -> bool:
        from prompt_toolkit.application import run_in_terminal
        from .console_panels import show_tool_log
        with self._content_lock:
            target = self._visible_tool(selected_only=selected_only)
            if not target or not hasattr(target[2], "log_text"):
                return False
            self._selected_tool, _, card = target

        async def open_log():
            await run_in_terminal(lambda: show_tool_log(*card.log_text(), plain=self._plain,
                                                        theme=self._output_palette), in_executor=True)
        self.app.create_background_task(open_log())
        return True

    def _refresh_tool_cards(self) -> None:
        self.transcript_control.clear_selection()
        for index in self._tool_indices.values():
            if index >= len(self._chunks):
                continue
            card = getattr(self._chunks[index], "tool_card", None)
            if hasattr(card, "expanded"):
                card.expanded = self._tools_expanded_all
                card.global_expanded = self._tools_expanded_all
                card.activity = self.tool_activity
                self.transcript_control.invalidate_from(index)
        self.app.invalidate()

    def toggle_all_tools(self) -> bool:
        """一次重绘全部受影响的卡片，保持当前活动模式。"""
        with self._content_lock:
            if self.tool_activity == "hidden":
                return False
            self._tools_expanded_all = not self._tools_expanded_all
            self._refresh_tool_cards()
            return self._tools_expanded_all

    def cycle_tool_activity(self) -> str:
        with self._content_lock:
            self.tool_activity = {"concise": "detailed", "detailed": "hidden", "hidden": "concise"}[self.tool_activity]
            self._tools_expanded_all = False
            self._selected_tool = ""
            self._refresh_tool_cards()
            return self.tool_activity

    def update_thinking(self, request_id: str, text: str, *, final: bool = False) -> None:
        """思考和正文使用独立块，只在显示帧排版当前变化部分；秒数紧贴思考标题显示。"""
        from .terminal import ResponsiveText, render_thinking
        with self._content_lock:
            started = self._thinking_started.setdefault(request_id, time.monotonic())
            elapsed = max(0.0, time.monotonic() - started)
            if final:
                self._thinking_started.pop(request_id, None)
            chunk = ResponsiveText(text, lambda width, e=elapsed: str(render_thinking(
                text, final=final, elapsed=e, width=width, color=not self._plain, palette=self._output_palette)) + "\n\n")
            index = self._thinking_indices.get(request_id)
            if index is None:
                if not text:
                    return
                index = len(self._chunks)
                self._thinking_indices[request_id] = index
                self._chunks.append("")
            self._char_count += len(chunk) - len(self._chunks[index])
            self._chunks[index] = chunk
            self.transcript_control.invalidate_from(index)
        self.app.invalidate()

    def update_stream(self, text: str, *, final: bool = False) -> None:
        """接收正文更新，长草稿复用已排版行，长终稿在后台排版。"""
        from .terminal import ResponsiveText, streaming_answer
        from .transcript import StreamingAnswer

        loop = getattr(self.app, "loop", None)
        defer_format = final and len(text) > StreamingAnswer.MARKDOWN_PREVIEW_CHARS and loop is not None and loop.is_running()
        with self._content_lock:
            if self._stream_index is None:
                if final and not text:
                    return
                self._stream_index = len(self._chunks)
                self._chunks.append("")
            index = self._stream_index
            previous = self._chunks[index]
            old_length = len(previous)
            if final and not text:
                self._chunks.pop(index)
                self._tool_indices = {key: (value - 1 if value > index else value)
                                      for key, value in self._tool_indices.items() if value != index}
                self._thinking_indices = {key: (value - 1 if value > index else value)
                                          for key, value in self._thinking_indices.items() if value != index}
                self._char_count -= old_length
            else:
                if final and not defer_format:
                    source = streaming_answer(text, color=not self._plain, palette=self._output_palette)
                    chunk = ResponsiveText(text, lambda width: source.at_width(width).rstrip("\n") + "\n\n",
                                           lambda width: source.fragments_at_width(width) + [("", "\n\n")])
                elif isinstance(previous, StreamingAnswer):
                    previous.replace(text)
                    chunk = previous
                else:
                    chunk = StreamingAnswer(text, color=not self._plain, palette=self._output_palette)
                self._chunks[index] = chunk
                self._char_count += len(chunk) - old_length
            self.transcript_control.invalidate_from(index)
            if final:
                self._stream_index = None
        if defer_format:
            ready_source = streaming_answer(text, color=not self._plain, palette=self._output_palette)
            loop.call_soon_threadsafe(self._schedule_final_markdown, chunk, ready_source)
        self.app.invalidate()

    def _schedule_final_markdown(self, preview: StreamingAnswer, source: ResponsiveText) -> None:
        if self.app.is_running:
            self.app.create_background_task(self._finish_final_markdown(preview, source))

    async def _finish_final_markdown(self, preview: StreamingAnswer, source: ResponsiveText) -> None:
        from .terminal import ResponsiveText

        async with self._stream_format_lock:
            with self._content_lock:
                if preview not in self._chunks:
                    return
            try:
                fragments = await asyncio.to_thread(source.fragments_at_width, 1)
            except Exception:
                return  # 排版失败时保持已显示的字面正文。
        with self._content_lock:
            try:
                index = self._chunks.index(preview)
            except ValueError:  # 会话切换或历史裁剪已移除此块。
                return
            self._chunks[index] = ResponsiveText(preview.text, lambda width: source.at_width(width).rstrip("\n") + "\n\n",
                                                 lambda _width: fragments + [("", "\n\n")])
            self.transcript_control.invalidate_from(index)
        self.app.invalidate()
    @staticmethod
    def _chunk_text(chunk, width: int) -> str:
        """每块至少以换行收尾，避免相邻两条输出粘在同一行。"""
        text = chunk.at_width(width) if hasattr(chunk, "at_width") else str(chunk)
        return text if not text or text.endswith("\n") else text + "\n"

    def _cursor_line(self) -> int:
        """行数在内容变动时缓存；滚动和活动动画无需扫描历史。"""
        return max(0, self._rendered_lines - 1 - self._scrollback)

    def _transcript(self):
        """兼容文本检查入口；实际 UI 通过 create_content 按需读取缓存行。"""
        self.transcript_control.sync(max(1, self.app.output.get_size().columns))
        if self._fragments is None:
            fragments = []
            for index, row in enumerate(self.transcript_control.rows):
                if index:
                    fragments.append(("", "\n"))
                fragments.extend(row)
            self._fragments = fragments or [("", "")]
        return self._fragments

    def pick_option(self, title: str, choices: list[ChoiceSpec], *, subtitle: str) -> str | None:
        """命令线程只在选择器打开时挂起主界面，随后继续后台读取历史。"""
        from prompt_toolkit.application import run_in_terminal

        async def choose():
            return await run_in_terminal(lambda: select_option(title, choices, subtitle=subtitle), in_executor=True)

        return asyncio.run_coroutine_threadsafe(choose(), self.app.loop).result()

    async def _consume(self) -> None:
        from prompt_toolkit.application import run_in_terminal
        from prompt_toolkit.eventloop import run_in_executor_with_context
        while True:
            text = await self._queue.get()
            self._dispatching = True
            try:
                call = lambda: self._handler(text)
                words = text.strip().lstrip("/").split(maxsplit=2)
                command = words[0] if words else ("help" if text.strip() == "/" else "")
                spec = find_command(command)
                command = spec.name if spec is not None else command
                modal = command in PANEL_COMMANDS and (
                    not self.running() or spec is not None and spec.availability == "always")
                if command == "team":
                    modal = words[1:2] == ["status"]
                if len(words) > 1 and words[0] in {"subworker", "subagent"} and words[1] != "status":
                    modal = words[1] in {"grid", "list", "model", "thinking", "provider", "settings"}
                keep = await run_in_terminal(call, in_executor=True) if modal else await run_in_executor_with_context(call)
                if not keep:
                    self.app.exit()
                    return
            except SystemExit as exc:
                if exc.code not in (None, 0):
                    from .terminal import render_message
                    self.write(render_message(f"命令退出码 {exc.code}", label="错误"))
            except Exception as exc:
                from .terminal import render_message
                self.write(render_message(str(exc), label="错误"))
            finally:
                self._dispatching = False
                self._queue.task_done()

    def run(self, handler) -> None:
        """保持同一个应用存活，回车提交后底栏与输入区不退出。"""
        self._handler = handler
        self._queue = asyncio.Queue()
        try:
            self.app.run(pre_run=lambda: self.app.create_background_task(self._consume()))
        finally:
            self.scrollbar_control.cancel_drag()
            self._cancel_wheel_scroll()
            self._handler = None
            self._interrupt_exit_armed = False


    def _reopen(self) -> None:
        self._interrupt_exit_armed = False
        self.dismissed = False
        self._menu_selected = self._menu_start = 0
        self._menu_navigated = False

    def _input_label(self):
        from .ui_theme import ascii_mode
        label = "补充" if self.running() else "Trina"
        if self.buffer.text.startswith("/"):
            label = "命令"
        marker = ">" if ascii_mode(self._output_palette) else "›"
        return [("class:prompt", f" {label} {marker} ")]

    def _input_hint(self):
        from .console_state import _cells
        from .model_picker_view import key_hints

        if self.buffer.text:
            return []
        width = self.app.output.get_size().columns - _cells(self._input_label()[0][1]) - (5 if self._framed() else 1)
        if self.running():
            number = self._pending_draft()
            pairs = [("Enter", f"发送草稿 #{number}"), ("/queue", "查看")] if number is not None else [
                ("Enter", "提交到队列"), ("!", "立即补充"),
            ]
        else:
            pairs = [("Ctrl+K", "命令"), ("Ctrl+G", "帮助"), ("Alt+Enter", "换行"), ("Alt+P", "模型")]
        if self._tool_indices:
            mode = {"detailed": "详细", "concise": "简洁", "hidden": "隐藏"}[self.tool_activity]
            pairs = [("Ctrl+X", "工具·" + mode), ("Ctrl+L", "记录"), ("Ctrl+Y", "复制"), ("Alt+A", "团队"), *pairs]
            if self.tool_activity != "hidden":
                pairs.insert(0, ("Ctrl+O", "全部收起" if self._tools_expanded_all else "全部展开"))
        return key_hints(pairs, width, key_style="class:hint", label_style="class:hint")

    def _items(self):
        if self.dismissed or not self.buffer.text.startswith("/"):
            return []
        key = (self.buffer.text, self.buffer.cursor_position, self.running(), tuple(self.completer.recent))
        if key != self._menu_cache[0]:
            self._menu_cache = key, list(self.completer.get_completions(self.buffer.document, None))
            self._menu_selected = self._menu_start = 0
            self._menu_navigated = False
        return self._menu_cache[1]

    def _menu_limit(self) -> int:
        return max(1, min(8, self.app.output.get_size().rows - 10))

    def _menu_has_footer(self) -> bool:
        return self.app.output.get_size().rows >= 12

    def _menu_height(self) -> int:
        items = self._items()
        return min(len(items), self._menu_limit()) + 1 + self._menu_has_footer() if items else int(self._unmatched_command())

    def _unmatched_command(self) -> bool:
        text = self.buffer.text
        return (not self.dismissed and self.buffer.cursor_position == len(text) and text.startswith("/")
                and len(text) > 1 and not any(ch.isspace() for ch in text))

    def _accept_menu(self, *, add_space: bool = False) -> None:
        items = self._items()
        if not items:
            return
        item = items[self._menu_selected]
        self.buffer.apply_completion(item)
        if add_space and not self.buffer.document.text_after_cursor:
            self.buffer.insert_text(" ")
        self.dismissed = not add_space

    def _submit_input(self, app) -> None:
        self._home_animation = False
        raw_text = self.buffer.text
        value = self._paste_store.expand(raw_text)
        self._paste_store.clear()
        self.completer.remember(raw_text)
        if self._handler is None:
            app.exit(result=value)
        else:
            self.buffer.append_to_history()
            self.buffer.reset()
            self._scroll_to_latest()
            self._queue.put_nowait(value)

    def _complete_before_submit(self) -> bool:
        """选定斜杠命令按 Enter 时：无必填参数直接执行，仅必填参数命令补空格停留输入。"""
        items = self._items()
        if not items:
            return False
        text = self.buffer.document.text_before_cursor
        if self.buffer.document.text_after_cursor:
            return False
        has_args = any(ch.isspace() for ch in text)
        exact = find_command(text)
        if not self._menu_navigated and exact and exact.needs_text:
            self.buffer.insert_text(" ")
            return True
        if not self._menu_navigated and (has_args or exact):
            return False
        item = items[self._menu_selected]
        if text[len(text) + item.start_position:] == item.text:
            return False
        if not has_args:
            spec = find_command(item.text)
            needs_required_arg = bool(spec and spec.needs_text)
            self._accept_menu(add_space=needs_required_arg)
            return needs_required_arg
        self._accept_menu()
        return not self._opens_detail(text, item.text)

    @staticmethod
    def _opens_detail(text: str, choice: str) -> bool:
        """只读参数行选中即打开，run、参数选项和写入动作只补全。"""
        if choice.startswith("-"):
            return False
        tokens = text.split()
        if not text[-1:].isspace():
            tokens = tokens[:-1]
        if not tokens:
            return False
        if tokens[0] in ("/skills", "/skill"):
            return len(tokens) <= 2 and "list" not in tokens and choice != "list"
        if tokens[0] == "/sandbox":
            return len(tokens) == 1 and choice == "status"
        return len(tokens) == 1 and (tokens[0] == "/help" or tokens[0] == "/tools" and choice != "run")

    def _move(self, direction: int) -> None:
        items = self._items()
        if items:
            self._menu_selected = (self._menu_selected + direction) % len(items)
            self._menu_navigated = True
        else:
            (self.buffer.auto_down if direction > 0 else self.buffer.auto_up)()

    def _menu(self):
        from prompt_toolkit.mouse_events import MouseEventType
        from .console_state import _cells, _fit_cells
        from .model_picker_view import key_hints, marked_text, padded

        items = self._items()
        width = min(108, self.app.output.get_size().columns)
        if not items:
            hint = _fit_cells("没有匹配命令 · Ctrl+G 查看帮助", width - 1)
            return [("class:hint", " " + hint)] if self._unmatched_command() else []
        selected, limit = self._menu_selected, self._menu_limit()
        # 提前 1 行平滑视口跟随（scrolloff=1），上下切换时始终预留上下文预览。
        scrolloff = 1 if limit >= 4 else 0
        if selected < self._menu_start + scrolloff:
            self._menu_start = max(0, selected - scrolloff)
        elif selected >= self._menu_start + limit - scrolloff:
            self._menu_start = min(max(0, len(items) - limit), selected - limit + 1 + scrolloff)
        self._menu_start = max(0, min(self._menu_start, max(0, len(items) - limit)))
        typed = self.buffer.document.text_before_cursor
        arguments = any(ch.isspace() for ch in typed)
        icons = not arguments and width >= 20 and self._command_icons()
        badges = icons and not self._plain and width >= 32
        icon_width = 5 if badges else 3 if icons else 0
        name_room = max(0, width - 6 - icon_width)
        name_width = min(max(_cells(item.display_text) for item in items),
                         min(name_room, width * 2 // 5) if width >= 42 else name_room)
        query = typed[1:] if not arguments else ""
        pattern = re.compile(re.escape(query), re.IGNORECASE) if query else None

        def mouse(position):
            def handle(event):
                if event.event_type == MouseEventType.MOUSE_UP:
                    self._menu_selected = position
                    spec = find_command(items[position].text)
                    opens = not self.buffer.document.text_after_cursor and (
                        (not arguments and spec and (spec.name in PANEL_COMMANDS or spec.name == "resume"))
                        or (arguments and self._opens_detail(typed, items[position].text)))
                    self._accept_menu(add_space=not opens)
                    if opens:
                        self._submit_input(self.app)
                elif event.event_type in (MouseEventType.SCROLL_UP, MouseEventType.SCROLL_DOWN):
                    self._move(-1 if event.event_type == MouseEventType.SCROLL_UP else 1)
                else:
                    return NotImplemented
            return handle

        if width < 8:
            return [("class:hint", _fit_cells("命令", width))] + [
                ("class:hint", "\n" + _fit_cells(item.display_text, width))
                for item in items[self._menu_start:self._menu_start + limit]
            ] + ([("", "\n")] if self._menu_has_footer() else [])
        heading = "参数" if arguments else "命令"
        spec = find_command(typed.split(maxsplit=1)[0]) if arguments else find_command(items[selected].display_text)
        if spec:
            heading += f" · {'/' + spec.name if arguments else spec.category}"
        count = f" {selected + 1}/{len(items)} " if width >= 16 else ""
        title = " " + _fit_cells(heading, width - len(count) - 5) + " "
        result = [
            ("class:command.rule", "╭─"), ("class:command.key", title),
            ("class:command.rule", "─" * (width - _cells(title + count) - 3)),
            ("class:hint", count), ("class:command.rule", "╮"),
        ]
        for pos in range(self._menu_start, min(self._menu_start + limit, len(items))):
            item = items[pos]
            focus = pos == selected
            style = ("reverse" if self._plain else "class:selected") if focus else ""
            detail_width = name_room - name_width
            description = _fit_cells(item.display_meta_text, detail_width - 2) if detail_width >= 6 else ""
            marker = "┃ " if focus else "  "
            marker_style = ("reverse" if self._plain else "class:command.accent") if focus else ""
            name = padded(item.display_text, name_width)
            meta = "  " + padded(description, detail_width - 2) if description else " " * detail_width
            handle = mouse(pos)
            result.extend([("", "\n"), ("class:command.rule", "│ ", handle), (marker_style, marker, handle)])
            if icons:
                command = find_command(item.display_text)
                glyph, tone = COMMAND_ICONS.get(command.category, ("--", "neutral")) if command else ("--", "neutral")
                if command:
                    glyph = COMMAND_SYMBOLS.get(command.name, glyph)
                glyph = f"{glyph:<2}"[:2]
                if badges:
                    badge_style = "class:command.badge.active" if focus else f"class:command.badge.{tone}"
                    result.extend([(badge_style, f" {glyph} ", handle), (style, " ", handle)])
                else:
                    icon_style = style if self._plain else f"{style} class:command.icon.{tone}"
                    result.append((icon_style, glyph + " ", handle))
            result.extend((tone, value, handle) for tone, value in marked_text(
                name, pattern, style, "underline" if self._plain else "class:command.match",
            ) if value)
            result.extend([(style if focus else "class:command.description", meta + " ", handle),
                           ("class:command.rule", "│", handle)])
        if self._menu_has_footer():
            hints = key_hints([("Enter", "执行"), ("Tab", "补全"), ("↑↓", "浏览"), ("Esc", "收起")],
                              width - 6, key_style="class:command.key", label_style="class:hint")
            result.append(("class:command.rule", "\n╰" + ("─ " if hints else "")))
            result.extend(hints)
            used = 3 + sum(_cells(value) for _, value in hints) if hints else 1
            result.append(("class:command.rule", (" " if hints else "") + "─" * (width - used - 1 - bool(hints)) + "╯"))
        return result

    def read(self) -> str:
        from prompt_toolkit.patch_stdout import patch_stdout
        self.buffer.reset()
        with patch_stdout(raw=True):
            result = self.app.run()
        self.buffer.append_to_history()
        return result


@dataclass(frozen=True)
class SettingsRow:
    """目录项的内容与动作分开，只有明确选择才会保存。"""
    key: str
    label: str
    group: str = ""
    detail: str = ""
    value: Callable[[], str] | None = None
    cycle: Callable[[], str] | None = None


@dataclass
class SettingsCursor:
    """同一次打开设置期间，进入子页后保留分类、筛选和选中位置。"""
    group: str = ""
    query: str = ""
    index: int = 0
    notice: str = ""


def select_option(title: str, choices: list[ChoiceSpec], *, subtitle: str = "", plain: bool = False,
                  active: str = "", theme: str = "dark") -> str | None:
    """复用设置页的搜索、分页和鼠标操作，只返回选项标识。"""
    items = [SettingsRow(c.value, c.description or c.value) for c in choices]
    index = next((i for i, c in enumerate(choices) if c.value == active), 0)
    return select_settings(title, items, subtitle=subtitle, plain=plain, theme=theme,
                           cursor=SettingsCursor(index=index))


def select_settings(title: str, items: list[SettingsRow], *, subtitle: str = "", plain: bool = False,
                    theme: str = "dark", cursor: SettingsCursor | None = None) -> str | None:
    """普通目录按行选择。设置按分类浏览，输入时跨分类查找。"""
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.document import Document
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Window
    from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl, UIContent, UIControl
    from prompt_toolkit.layout.processors import BeforeInput
    from prompt_toolkit.mouse_events import MouseEventType
    from .console_state import _cells, _fit_cells
    from .model_picker_view import directory_header, padded
    from .terminal import clean_text, _wrap

    state = cursor or SettingsCursor()
    groups = list(dict.fromkeys(item.group for item in items if item.group))
    if groups and state.group not in groups:
        state.group = groups[0]
    search = Buffer(document=Document(state.query, cursor_position=len(state.query)), multiline=False)
    page = 1
    keys = KeyBindings()

    def matches():
        terms = search.text.casefold().split()
        if not terms:
            return [item for item in items if item.group == state.group] if groups else items
        rows = []
        for item in items:
            content = " ".join((item.key, item.label, item.group, item.detail,
                                item.value() if item.value else "")).casefold()
            if all(term in content for term in terms):
                rows.append(item)
        return rows

    def move(position):
        state.index = max(0, min(len(matches()) - 1, position))
        state.notice = ""

    def switch(group):
        state.group = group
        search.text = ""
        move(0)

    def finish(result=None):
        app = get_app()
        if app.is_running and not app.is_done:
            state.query = search.text
            app.exit(result=result)

    def activate():
        rows = matches()
        if not rows or get_app().is_done:
            return
        item = rows[state.index]
        if item.cycle is None:
            finish(item.key)
            return
        try:
            updated = item.cycle()
        except (OSError, ValueError) as exc:
            state.notice = clean_text(str(exc))
        else:
            move(state.index)
            state.notice = f"已保存 · {item.label} · {updated}"

    class Choices(UIControl):
        def create_content(self, width, height):
            nonlocal page
            page = max(1, height)
            rows = matches()
            start = max(0, min(len(rows) - page, state.index - page // 2))

            def row(i):
                if not rows:
                    return [("class:dim", _fit_cells("  没有匹配项，试试更短的关键词", width))]
                item = rows[start + i]
                focus = start + i == state.index
                style = "class:model.row" if focus else ""
                badge = clean_text(item.value()) if item.value else ""
                room = min(width // 2, _cells(badge))
                label = item.label if not (groups and search.text) else f"{item.group} · {item.label}"
                suffix = "  ›" if not item.cycle else "   "
                left = padded(label, max(0, width - room - 6))
                return [(style + " class:model.accent", " › " if focus else "   "),
                        (style, left), (style + " class:model.accent", _fit_cells(badge, room)),
                        (style + " class:dim", suffix)]
            self.start = start
            self.count = min(len(rows), page)
            return UIContent(get_line=row, line_count=max(1, self.count), show_cursor=False)

        def mouse_handler(self, event):
            if event.event_type == MouseEventType.MOUSE_UP and 0 <= event.position.y < self.count:
                move(self.start + event.position.y)
                activate()
            elif event.event_type in (MouseEventType.SCROLL_DOWN, MouseEventType.SCROLL_UP):
                move(state.index + (1 if event.event_type == MouseEventType.SCROLL_DOWN else -1))
            else:
                return NotImplemented

    state.index = max(0, min(state.index, len(matches()) - 1))
    search.on_text_changed += lambda _: move(0)

    @keys.add("up")
    @keys.add("down")
    @keys.add("pageup")
    @keys.add("pagedown")
    def navigate(event):
        key = event.key_sequence[-1].key.value
        move(state.index + {"up": -1, "down": 1, "pageup": -page, "pagedown": page}[key])

    if groups:
        @keys.add("left")
        @keys.add("right")
        @keys.add("tab")
        @keys.add("s-tab")
        def tab(event):
            key = event.key_sequence[-1].key.value
            if search.text and key in ("left", "right"):
                if key == "left":
                    search.cursor_left()
                else:
                    search.cursor_right()
                return
            delta = -1 if key in ("left", "s-tab") else 1
            switch(groups[(groups.index(state.group) + delta) % len(groups)])

        @keys.add(" ")
        def space(event):
            if search.text:
                search.insert_text(" ")
            else:
                activate()

    @keys.add("enter")
    def enter(event):
        activate()

    def back():
        if groups and search.text:
            search.text = ""
        else:
            finish()

    @keys.add("escape")
    @keys.add("c-c")
    @keys.add("c-d")
    def cancel(event):
        back()

    def click(action):
        def handle(event):
            if event.event_type == MouseEventType.MOUSE_UP:
                action()
        return handle

    def width():
        return max(1, get_app().output.get_size().columns - 4)

    def header():
        count = len(matches())
        return directory_header("◇", title, f"{state.index + 1 if count else 0}/{count}", width())

    def tabs():
        selected = [("class:model.accent", " 全部结果 ")] if search.text.strip() else []
        return selected + [("class:model.row bold" if group == state.group and not selected else "class:dim",
                             f" {group} ", click(lambda g=group: switch(g))) for group in groups]

    def detail():
        rows = matches()
        text = state.notice or (rows[state.index].detail if rows else "清空搜索可返回分类")
        return [("class:dim", _fit_cells(text, width()))]

    def intro():
        limit = max(1, get_app().output.get_size().rows // 4)
        return [("class:dim", "\n".join(_wrap(subtitle, width()).splitlines()[:limit]))]

    def hints():
        label = " Esc 清空 " if groups and search.text else " Esc 返回 "
        hint = "←→ 分类 · ↑↓ 选择 · Enter 修改" if groups else "↑↓ 选择 · Enter 打开 · 直接输入搜索"
        return [("class:model.key", label, click(back)), ("class:dim", _fit_cells(hint, width() - _cells(label)))]

    control = BufferControl(buffer=search, input_processors=[BeforeInput(" 搜索 › ")])
    parts = [Window(FormattedTextControl(header), height=1)]
    if groups:
        parts.append(Window(FormattedTextControl(tabs), height=1))
    if subtitle:
        parts.append(Window(FormattedTextControl(intro), dont_extend_height=True))
    parts.extend([Window(control, height=1, style="class:model.search"), Window(Choices())])
    if groups:
        parts.append(Window(FormattedTextControl(detail), height=1))
    parts.append(Window(FormattedTextControl(hints), height=1))
    return run_panel(_panel_app(HSplit(parts), title, keys, control, expanded=True, plain=plain, theme=theme))


def _panel_app(body, title: str, bindings, focused, *, completion_menu: bool = False, plain: bool = False,
               expanded: bool = False, theme: str = "dark"):
    """目录和配置页共用面板样式，退出后恢复主控制台。"""
    from prompt_toolkit import Application
    from prompt_toolkit.application.current import get_app
    from prompt_toolkit.layout import Float, FloatContainer, Layout, Window
    from prompt_toolkit.layout.menus import CompletionsMenu
    from prompt_toolkit.styles import Style
    from prompt_toolkit.output import ColorDepth
    from prompt_toolkit.widgets import Frame, Box
    from .terminal import clean_text, use_color
    from .ui_theme import ui_style

    color = use_color(plain=plain)
    if expanded:
        panel = Frame(Box(body, padding=0, padding_left=1, padding_right=1))
        floats = [Float(content=panel, left=0, right=0, top=0, bottom=0)]
    else:
        panel = Frame(Box(body, padding=1), title=clean_text(title), style="class:panel")
        floats = [Float(content=panel, width=lambda: max(4, min(96, get_app().output.get_size().columns - 2)))]
    if completion_menu:
        floats.append(Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=5)))
    layout = Layout(FloatContainer(Window(), floats), focused_element=focused)
    app = Application(layout=layout, key_bindings=bindings, full_screen=True, erase_when_done=True,
                      mouse_support=expanded,
                      min_redraw_interval=1 / 120, max_render_postpone_time=0,
                      color_depth=ColorDepth.DEPTH_24_BIT if color else None,
                      style=Style.from_dict(ui_style(theme, plain=not color)))
    return _low_latency_keys(app)


def edit_field(title: str, default: str = "", *, secret: bool = False) -> str:
    """独立字段输入；密码处理器遮住显示，内容不进入命令历史。"""
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.document import Document
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Window
    from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
    from prompt_toolkit.layout.processors import PasswordProcessor, BeforeInput

    value = Buffer(document=Document(default, cursor_position=len(default)), multiline=False)
    processors = [BeforeInput("› ")]
    if secret:
        processors.append(PasswordProcessor())
    control = BufferControl(buffer=value, input_processors=processors)
    bindings = KeyBindings()
    @bindings.add("enter")
    def accept(event):
        event.app.exit(result=value.text.strip())
    @bindings.add("escape")
    @bindings.add("c-c")
    @bindings.add("c-d")
    def cancel(event):
        # 子应用与主界面共用 asyncio 循环，不能让 KeyboardInterrupt 逃出子任务。
        event.app.exit(result=None)
    result = run_panel(_panel_app(HSplit([Window(control, height=1), Window(FormattedTextControl(
        "Enter 保存 · Esc 取消"), height=1)]), title, bindings, control))
    if result is None:
        # 仅在同步调用方恢复原有取消语义。空字符串仍是合法输入。
        raise KeyboardInterrupt
    return result


__all__ = [
    "COMMANDS", "ChoiceSpec", "CommandSpec", "EnhancedConsoleInput", "OptionSpec",
    "SlashCommandCompleter", "command_detail_sections", "command_help_sections",
    "command_hint", "command_names", "enhanced_input_available", "find_command",
]
