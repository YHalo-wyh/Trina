# 项目级 Harness

从这里查找 Trina 的工程规则、验收和恢复流程。

| 事项 | 入口 |
|---|---|
| 开发规则与模块契约 | [AGENTS.md](../AGENTS.md) · [架构](../docs/ARCHITECTURE.md) |
| 需求、规约与决策 | [需求](../需求/README.md) · [规约](../规约/README.md) · [ADR](../ADR/README.md) |
| 测试入口、验收与回滚 | [Harness 清单](harness-manifest.md) · [课程验收矩阵](../docs/course/acceptance-matrix.md) · [连续性包](../docs/course/continuity.md) |
| 离线检查的状态、交接与预算 | [项目验证工作单](project-verification.md) |
| 终端底栏与仪表 | [界面说明](../docs/CLI_UI.md#底部仪表066) · [ADR-0047](../ADR/0047-terminal-bottom-bar-information-architecture.md) |
| 首页标志 | [界面说明](../docs/CLI_UI.md#启动与首页) · [ADR-0048](../ADR/0048-home-mark-lotus-and-wordmark.md) |
| 底座与宿主扩展边界 | [ADR-0046](../ADR/0046-pi-base-and-host-extension-boundary.md) |
| 精简提示词与双图持久化 | [ADR-0049](../ADR/0049-lean-system-prompt-and-engagement-persistence.md) · [内置技能库](../skills/CTF_SKILLS_SOURCE.md) |

从仓库根目录运行 `python -m scripts.verify_contract` 和 `python -m scripts.verify_course_pack` 检查规约、测试引用与文档链接。

## 当前版本验收标准

验收版本取自 [pyproject.toml](../pyproject.toml) 的 `project.version`。下表列出预期结果，实际结果以对应提交的验证记录为准。

| 事项 | 命令 | 期望 |
|---|---|---|
| 全量回归 | `python -m unittest discover -s tests` | 0，跳过项只允许环境相关（ELF/r2/GDB 组合） |
| 提示词与双图持久化 | `python -m unittest tests.test_brain tests.test_casebook tests.test_engagement_store tests.test_skills` | 0 |
| 仪表与底栏 | `python -m unittest tests.test_hud tests.test_console_session tests.test_saturn_skin` | 0 |
| 契约一致性 | `python -m scripts.verify_contract` | 0，需求数与 `需求/需求.md` 一致 |
| 版本一致性 | `python -m trina --version` | 与 `pyproject.toml`、`规约/规约.json` 的 `product_version` 相同 |

测试数量随实现变动，验收只以命令退出码为准，不把历史计数写进规则。
