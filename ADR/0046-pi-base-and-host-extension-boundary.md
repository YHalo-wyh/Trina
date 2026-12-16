# ADR-0046 底座表述与宿主扩展边界

状态：采纳。日期：2026-12-09。取代 [ADR-0020](0020-security-engineer-prompt-and-commander-intelligence.md) 中「omp 后端与固定专职角色」一节的宿主假设。

## 背景

**2026-12-16 补充。** 产品首页统一写“基于 pi 底座”。这里的底座具体指 [pi_core.py](../trina/pi_core.py) 与 [AgentRuntime](../trina/brain/runtime.py) 中的 Python 实现。安装边界、实现归属和对外兼容性分别核对。

| 问题 | 当前决定 | 怎样验证 |
| --- | --- | --- |
| 用户安装 Trina 时需要什么 | 由 Python 包提供事件流、队列和决策循环。用户可以单独配置项目需要的编译器或外部工具 | 核对 [pyproject.toml](../pyproject.toml)，在仓库运行 `python -m unittest tests.test_pi_core` |
| 工具或主题变化会不会改变底座 | 主题负责显示，扩展影响可用能力。运行时仍保留调用回执和预算检查 | 比较 [控制台](../trina/interactive.py) 与[运行时](../trina/brain/runtime.py) 的实际调用位置 |
| 当前保证到什么程度 | 以项目中可复验的事件、队列及调用行为为准。未逐版本验证上游所有接口 | [ADR-0061](0061-pi-runtime-boundaries.md) 列出适配器和例外，[Harness](../harness/pi-runtime.md) 给出复验步骤 |

以下保留 2026-12-09 的归档决定及当时的验证结果。

仓库此前的对外描述是「omp 二开」，仓库根目录还带着 `.omp/`：一个 TypeScript 宿主扩展、若干 CTF 技能和项目级配置，共 767 个文件、约 12 MB。机器规约把这份技能清单写成 `TR-21`（P1，implemented），`tests/test_contract.py` 逐条断言文件存在。

实际运行时不依赖这些文件：`trina` 是纯 Python 包，出网与执行都经 `ctx.guard` / `run_external`；`.omp/` 只在把 Trina 当工具挂进另一个宿主时才用得上。把宿主扩展写进仓库，等于让「可选集成」变成「必需交付物」，也把底座说成了 omp。

## 决定

1. **底座表述统一为 pi。** 介绍、包描述、模块 docstring 一律写「以 pi 为底座」，不再出现「omp 二开」。
2. **`.omp/` 整体移出仓库。** 归档到 `~/.trina/omp-integration`（767 个文件原样保留），仓库不再交付、不再校验。
3. **下线 `TR-21`。** 需求总数 24 → 23；`规约/规约.json` 删除该需求块，`规约/规约.md` 第 11 节改写为归档说明（保留编号，不重排后续章节），`tests/test_contract.py` 删除技能清单测试。
4. **同步改名而非放宽。** 契约里引用的两个测试方法随实现改名（`test_real_registry_schemas_and_default_window`、`test_deepseek_and_confirmed_million_models`），没有删除断言。
5. **保留历史陈述。** `README` 中的 OMP 同机评测链接与「OMP 后端已移除」属于实测记录与版本记录，改名会断链或篡改历史，保留。

## 代价

- 宿主的技能自动加载不再生效；需要时把 `~/.trina/omp-integration/skills` 重新挂回宿主。
- 仓库失去「clone 即带 CTF 方法库」的能力。方法内容仍在归档目录与 git 历史里（`b592593` 之前）。
- 归档目录不在版本控制内，跨机器同步需要自行备份。

## 验证

- `python -m scripts.verify_contract`：需求数与 `需求/需求.md` 标题一致，无悬空测试引用。
- `python -m unittest discover -s tests`：发布提交上 1008 项通过、11 项跳过。
- 全仓检索 `二开` 零命中；`README` 只余两处历史性 OMP 陈述。
