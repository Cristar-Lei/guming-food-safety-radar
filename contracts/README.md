# 数据结构契约

- `agent-task.schema.json`：区域分析任务包结构。
- `push-insight.schema.json`：日报与实时告警分析结果必须满足的严格 JSON 结构。
- `chat-archive-task.schema.json`：聊天归档任务的输入结构。
- `chat-archive-summary.schema.json`：聊天归档总结的结构化输出。
- `ping.schema.json`：最小连通性校验结构。

这些契约供代码中保留的可选分析适配器使用。本地 Demo 默认直接使用确定性规则建议，不读取模型凭据；任务包与结果也不得包含凭据。
