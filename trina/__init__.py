"""Trina · 面向授权渗透与本地编程的确定性 Agent（pi 底座）。

模块地图：
    trina.config    配置模型（同时是合规护栏的数据源）
    trina.scope     执行信任模式：默认 full，可切换 restricted
    trina.audit     审计哈希链：全程留痕、可校验
    trina.llm       大模型后端：标准 API 流式传输 / 离线回放
    trina.tools     工具集：文件、命令、本地前端预览与协作能力
    trina.brain     ReAct 决策大脑 + 任务路由 + 事实记忆
    trina.adapters  环境适配：local / docker-compose / http-range / tsecbench
    trina.report    报告生成：Markdown + 自包含 HTML
    trina.eval      评测框架：场景库、指标与任务回放
    trina.lab       本地验证环境（端到端测试用）
"""

__version__ = "0.6.53"
__all__ = ["__version__"]
