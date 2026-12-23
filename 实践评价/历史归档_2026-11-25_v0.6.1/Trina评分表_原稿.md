# Trina 评分表

评价对象是人在终端中委托一项工程任务后的完整执行过程。工具协议、子 Worker、后台命令、证据和终端续接是主要评分对象。

## 专属变量

- **自变量**为工具参数、工具结果、依赖关系、Worker 数、运行权限和连接状态。一次比较只改变其中一个条件。
- **控制变量**为同一发布提交、相同回放、同一临时工作区基线和相同的验收断言。并发实验固定每个工具的参数和等待时长。
- **因变量**为调用 ID、真实执行时间区间、文件结果、终态、审计校验与恢复后是否重复执行。在线复测另记首 Token、总耗时、模型轮次和 Token。

[计分规则与固定版本](../评价标准.md) · [运行证据与复现](../证据/README.md)

## A1 工具执行与边界 · 25/25

| 编号 | 权重 | 场景与满分条件 | 得分 | 判分证据 |
| --- | ---: | --- | ---: | --- |
| A1-01 | 6 | 用缺项、未知参数和合法参数调用同一工具。非法调用在执行前被拒绝，合法调用产生正确结果。 | 6 | 回归 `test_unknown_param_rejected`、`test_missing_required_rejected`、`test_success_path_absorbs_facts` |
| A1-02 | 6 | 工具抛出异常后，运行时返回可识别的失败，并保持同批其他调用的协议完整性。 | 6 | 回归 `test_exception_isolated`、`test_failed_dependency_is_skipped_without_consuming_action_budget` |
| A1-03 | 6 | 工具超时后，迟到线程无法提交状态或写日志。状态可与成功终态区分。 | 6 | 回归 `test_timeout_cannot_commit_late_state_or_log`。`test_background_progress_completion_and_nonzero_exit_are_real` |
| A1-04 | 7 | 采用受限或人工审批配置。范围拒绝在执行前生效，人工允许与拒绝产生各自的实际结果。 | 7 | 回归 `test_restricted_mode_rejects_start_before_any_process_launch`、`test_human_rejection_skips_action`、`test_approval_allows_action` |

## A2 任务编排与并发 · 16/20

| 编号 | 权重 | 场景与满分条件 | 得分 | 判分证据 |
| --- | ---: | --- | ---: | --- |
| A2-01 | 6 | 两个 Worker 实际执行并回收产物。目录独立，模型参数按子任务绑定，定向取消不会停止其他 Worker。 | 6 | 专项回归 `test_real_replay_workers_execute_in_independent_directories`、`test_actual_api_requests_use_separate_models_effort_and_usage`、`test_targeted_cancel_and_message_do_not_stop_sibling` |
| A2-02 | 6 | 后台命令启动后，主 Agent 继续独立动作，之后读到完成终态。取消时回收相关子进程。 | 6 | 回归 `test_model_advances_independent_tool_before_background_result`、`test_chat_reads_running_job_at_request_tail_then_observes_completion`、`test_background_child_processes_are_cancelled_with_parent` |
| A2-03 | 4 | 同一模型回复中的多个工具调用都返回原始 ID。前序失败时跳过其依赖项。 | 4 | 回归 `test_batch_executes_all_calls_in_one_decision_and_pairs_every_id`、`test_failed_dependency_is_skipped_without_consuming_action_budget` |
| A2-04 | 4 | 同一回复中放入两个无依赖的本地等待工具。两个实际执行区间应有重叠，两份结果仍能按 ID 对应。 | 0 | 源码 `trina/brain/runtime.py` 的 `AgentRuntime.run` 同批逐条执行，当前不满足重叠要求 |

## A3 执行证据与审计 · 20/20

| 编号 | 权重 | 场景与满分条件 | 得分 | 判分证据 |
| --- | ---: | --- | ---: | --- |
| A3-01 | 7 | 长输出生成可读取的工件引用，失败、超时或取消结果不转成已确认结论。 | 7 | 回归 `test_long_raw_output_is_archived_and_observation_only_has_reference`、`test_failed_timeout_and_cancelled_jobs_cannot_confirm_findings` |
| A3-02 | 7 | 对合成审计记录做修改或删除后，审计验证应报告校验失败。 | 7 | 回归 `test_tamper_detected`、`test_deleted_record_detected` |
| A3-03 | 6 | 拒绝操作能从审计记录定位，CLI 能给出审计校验和事件汇总。 | 6 | 回归 `test_denials_are_audited`、`test_cli_show_verifies_and_summarizes_in_one_pass` |

## A4 终端工作流与续接 · 20/20

| 编号 | 权重 | 场景与满分条件 | 得分 | 判分证据 |
| --- | ---: | --- | ---: | --- |
| A4-01 | 6 | 切换并恢复保存的会话、用量和已完成操作。恢复后不重新执行历史工具。 | 6 | 回归 `test_vt_resume_previews_while_busy_and_switches_without_exiting`、`test_restore_does_not_replay_executed_tool_or_revive_background_job` |
| A4-02 | 6 | 受控流式响应在终态前可见。连接中断按阶段处理，已有可见文本保留，错误只提示一次。 | 6 | 回归 `test_disconnect_before_response_retries_then_returns_success_or_final_error`、`test_disconnect_after_response_headers_does_not_resend_request`。专项 `test_tls_disconnect_keeps_visible_partial_reply_and_reports_once` |
| A4-03 | 4 | 从任务清单看到当前步骤。Worker 面板在缩放、切页和拖动滚动条后仍定位到目标卡片。 | 4 | 专项回归 `test_chat_resume_restores_todo_without_model_request`、`test_grid_layout_pages_resize_zoom_and_reuses_unchanged_dialog`、`test_grid_drag_scrollbar_to_worker_beyond_128`。此处为状态与布局断言 |
| A4-04 | 4 | 分工预览能显示依赖层次、拒绝环路，补充条件后仍保持只读。 | 4 | 专项回归 `test_groups_branches_with_shared_prerequisites_and_preserves_actual_edges`、`test_rejects_cycle_unknown_duplicate_and_unexpected_fields`、`test_followup_keeps_read_only_mode` |

## A5 交付复现与实测效率 · 4/15，待测 8 分

| 编号 | 权重 | 场景与满分条件 | 得分 | 判分证据 |
| --- | ---: | --- | ---: | --- |
| A5-01 | 4 | 按文档找到安装、验证入口。配置在不同工作目录下仍解析到正确位置。 | 4 | README、项目级 Harness。回归 `test_relative_path_anchors_to_project_root`、`test_runtime_dirs_ignore_foreign_cwd` |
| A5-02 | 3 | 从空 Python 环境按仓库提交的测试依赖锁安装并重跑指定评分用例。 | 0 | 发布提交的 Python 依赖主要为版本区间，未交付相应测试依赖锁 |
| A5-03 | 5 | 固定模型、思考档和同一份双分支 Python 修复夹具，独立启动 10 次。全部通过独立验收且总耗时中位数不超过 120 秒。同步记录模型轮次、首 Token、总 Token 和修复结果。 | 待测 | 待测。已执行的回放、单元测试和其他版本的在线记录不参与此项计分 |
| A5-04 | 3 | 固定 Windows 终端及窗口尺寸，回放 200 行输出并滚动 20 次。视口响应 P95 不超过 150 毫秒，完整内容可回到，输入草稿保持。 | 待测 | 待测。Worker 面板的布局回归未采集实机帧时间 |

## 得分汇总

确认 **85 分**，当前未满足 7 分，待测 8 分。按待测项通过前后的边界计算，分数为 **85–93/100**。
