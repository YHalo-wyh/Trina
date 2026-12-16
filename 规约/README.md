# Trina 行为规约

规约回答三个问题。一次操作接受哪些输入，何时改变状态，失败后还能信任哪些结果。

| 从哪里开始 | 适用场景 | 可核对的材料 |
| --- | --- | --- |
| [pi 底座运行契约](编程运行时.md#pi-底座的运行契约) | 事件顺序、批内转向、并行回执、追加任务和预算 | [ADR-0061](../ADR/0061-pi-runtime-boundaries.md) 和 [离线复验步骤](../harness/pi-runtime.md) |
| [编程运行时](编程运行时.md) | 控制台、工具、技能、任务图、并发、验收与恢复 | [七张本机窗口截图](../harness/evidence.md)和[四任务回放](../harness/coding-verification.md) |
| [总体规约](规约.md) | 入口与历史兼容、事件协议、全部规则编号 | [需求](../需求/需求.md)和[架构](../docs/ARCHITECTURE.md) |
| [机器规则](规约.json) | 每条规则的强度、模块路径、测试方法、六类交付物 | [静态检查器](../scripts/verify_contract.py)与[反例测试](../tests/test_contract.py) |
| [项目验证协议](../harness/project-verification.md) | 建立工作单、预算、预检、实测、证否、移交 | [项目级 Harness](../harness/README.md) |
| [决策索引](../ADR/README.md) | 为什么这样分工，替代方案会丢掉什么 | 逐项 ADR 的取舍、后果和复验条件 |

## 怎样读一条规则

以 TR-27-R07 为例。先在机器规则中找检查失败的约束，再到 [TeamBoard](../trina/team_board.py) 看退回后如何传播阻塞，到 [CodeTeam](../trina/team.py) 看恢复时怎样核对检查命令。执行下列测试，观察第一次失败与重试后的不同。

```bash
python -m unittest -v tests.test_team.TeamIntegrationTests.test_failed_check_blocks_downstream_resume_from_same_base
```

该用例同时核对失败补丁、退出码、审计位置、旧基线、新尝试和下游读取的约定版本。单看最终通过数无法发现中途错误解锁下游的缺陷。

## 变更顺序

1. 先说明谁会观察到行为变化。在需求中给出可判定结果，保留历史编号。
2. 修改具体输入、状态转换和拒绝条件。涉及存储或协议时说明旧数据能否继续读取。
3. 在 JSON 中把规则绑定到实现与具体测试，在[规约第 16 节](规约.md#16-机器可验证规约索引)登记一次。规则互相独立时分别编号。
4. 在 ADR 中记录选择、代价和复议条件。更新对应 Harness 的复验命令与预期。涉及画面时按[截图规范](../harness/evidence.md)重新采集。
5. 运行 `python -m scripts.verify_contract` 后执行命中的行为测试。静态检查能发现断链，只有运行用例才能看到实际状态。
