# ADR-0052 · 工具冻结装配、项目约定与工作区读写

依据当前实现整理，适用于本地编程工作区。对应 TR-05-R04 至 R06、TR-25-R03 至 R06。

## 背景与约束

工具需要确定的参数、权限、执行和审计；而项目规范与领域方法（`AGENTS.md`、`CLAUDE.md`、`SKILL.md`）应随仓库迁移而不必为每份文档注册新工具。同时，在长对话中反复增删工具声明会破坏供应商 KV Cache 前缀，大文件读取、行尾兼容、多处局部修改与 `.gitignore` 过滤也会直接决定本地编程体验。

## 选择顺序

1. **常驻核心工具与单调冻结。** [工具路由](../trina/tools/profile.py)在编程路由下常驻 11 个正交核心工具（文件读写编辑、批量读写编辑、文件发现与检索、`bash`、待办及 `list_skills` / `read_skill`；当完整注册表同时提供 `bash` 与 `terminal_exec` 时模型 Schema 收敛重叠的 `terminal_exec` 而保留其执行白名单兼容旧回放，不含 `bash` 的极简注册表保留 `terminal_exec`）。按需引入的编程扩展工具（`workspace_git`、`eval`）统一通过 `FrozenToolSchemas` 在会话内单调追加并冻结顺序以稳定前缀缓存，受控本地预览工具 `browser` 按规约随轮次同步开关模型可见性与执行白名单。目录可展示注册项和内部标识，检查可见性时应比较目录、当前上下文与实际发出的工具 Schema。
2. **项目约定与技能索引注入稳定合同。** [项目约定发现器](../trina/context.py)沿目录树向上至 Git 根或沙箱根收集 `AGENTS.override.md`、`AGENTS.md`、`CLAUDE.md`（跳过符号链接与超限文件），同 [技能发现器](../trina/skills.py) 的简要索引一起写入主会话稳定合同中 `# 可用工具` 之前的 `<project_context>` 区域，不破坏工具名解析，也不覆盖配置与护栏边界。
3. **进程内有界工作区读写与精确编辑。** [工作区工具](../trina/tools/workspace.py) 与 [检索工具](../trina/tools/search.py) 在 Python 进程内直接执行读写和编辑，避免为短文件反复派生辅助子进程带来的开销。`read` 支持流式按行读取任意大文本文件、拦截二进制 NUL、单行与总正文有界截断、返回 `next_line` 与可选 `blake2b` 内容哈希锚点；写入使用同目录随机临时文件加 `fsync` 原子替换并保留原文件 LF/CRLF 行尾；`edit` 支持单文件多 hunk 原子修改并返回统一 diff；`workspace_edit_many` 支持同文件多处顺序替换、任一失配全回滚；`workspace_find` 与 `workspace_search` 优先经 `run_external` 调用系统 `rg` 遵守 `.gitignore`（其中 `workspace_find` 在 Python 侧过滤通配符避免 `--glob` 覆写 `.gitignore`），支持上下文行与仅列文件，并在 `rg` 缺失时自动降级。
4. **保留显式执行边界与技能按需读取。** 用户查看参数时只读元数据，填入命令时保留非空草稿，提交后由既有注册表核对参数与执行条件。技能发现优先显式位置，其次项目、用户、内置目录；解析真实路径去重、同名优先命中，元数据与正文分开读取，每次读取重新校验路径并拒绝符号链接越界，正文与参考文件只作为资料不赋予自动执行权。

![运行中的 read 详情，显示公开名、内部标识和参数](../docs/assets/coding/tools.png)

## 备选方案与后果

每轮按关键词撤回扩展工具虽可微幅缩小单轮 Schema 体积，却会导致供应商前缀缓存频繁失效；全量暴露所有渗透与稀有工具又会增加无关上下文噪声。因此选择“编程核心常驻 + 扩展单调冻结”。只允许内置技能可简化发布，却要求项目复制既有资产；将执行契约留在代码里、把项目规则与方法放在 `AGENTS.md` / `SKILL.md`，兼顾可移植性与确定性护栏。项目覆盖会带来同名遮蔽，排查时先查来源，再看正文。

## 如何证明

执行 `python -m unittest -v tests.test_tool_profile tests.test_skills tests.test_console_panels tests.test_workspace_tools tests.test_workspace_search tests.test_omp_optimizations`。重点观察核心工具集与单调冻结是否保持前缀稳定、项目约定是否不越出沙箱与 Git 根、大文件流式读与多 hunk 原子编辑是否保留行尾、别名是否走相同处理器、链接越界和截断是否可见。现有测试验证行为边界，节省了多少 Token 需另做同模型同输入对照。

[上一项 · 控制台如何区分查看与执行](0051-console-command-routing.md) · [下一项 · 把编程目标拆成有依赖的任务](0053-coding-task-graph.md)
