# CHANGELOG

## 2.2.0 — Deep Agents 架构落地

### Planning
- 显式启用 `TodoListMiddleware()`，提供 `write_todos` 任务清单能力。
- 增加简单/复杂任务策略：复杂任务要求先规划，简单任务不为展示而强制创建 Todo。
- 文档明确区分业务侧复杂度规则、TodoListMiddleware 和模型动态规划，不把它们混称为独立 Planner Agent。

### Subagents
- 配置五个专业 Subagent：数据分析、文档、PPT、会议审查、研究。
- 为每个角色分配独立工具集合和专业系统提示词。
- 使用 `GeneralPurposeSubagentProfile(enabled=False)` 关闭默认通用 Subagent，避免出现未审查的额外角色。

### Context / Memory / Skills
- `FilesystemBackend` 启用 `virtual_mode=True`，工作区路径使用 POSIX 虚拟路径。
- Skills 路径修正为 `/skills/`，相对于 Backend root。
- 使用 `memory=["/AGENTS.md"]` 在 Agent 启动时注入稳定的会话工作规则。
- `SESSION_SUMMARY.md` 由 Runner 在每轮成功后更新，Agent 按系统提示通过 Filesystem 工具读取；Runner 独占写入，避免双写冲突。
- 增加 `StoreBackend + CompositeBackend + SqliteStore`，`/memories/AGENTS.md` 支持跨 conversation/thread 长期记忆。
- 显式声明 `sqlite-vec` 依赖，满足 SqliteStore 模块导入要求（当前不启用向量索引）。
- `/memories/AGENTS.md` 写入设置 `FilesystemPermission(mode="interrupt")`，共享记忆变更需人工审批。
- Checkpointer、业务消息表、会话工作区、会话摘要和共享长期 Store 的职责在代码与文档中明确区分。
- 写入 SESSION_SUMMARY 前对常见 API Key、密码、Bearer Token、GitHub Token 和 AWS Key 模式做脱敏；明确该兜底不是完整 DLP。
- 增加 `MEMORY_SCOPE_ID` namespace；当前默认单用户 `local_user`，生产环境必须绑定认证用户/租户。

### Dynamic Tool Discovery
- 增加 LLM 语义工具发现：模型根据任务描述和工具说明选择候选工具。
- 增加纯逻辑注册中心 `tool_registry.py`，负责 JSON 解析、去重、候选数量限制和白名单过滤。
- 主 Agent 与专业 Subagent 使用不同工具发现目录。
- 业务工具执行前再次检查本轮发现状态和角色白名单；发现状态按 run_id 持久化，支持 HITL 恢复。
- 明确这是应用层本地 Tool Registry，不等于 MCP Server 自动发现或远程热加载。

### Guardrails / HITL
- 使用 `HarnessProfile` 排除 `execute` / `delete`，并关闭默认 general-purpose 子 Agent。
- 使用 `FilesystemPermission` 限制 Agent 内置文件工具写入路径。
- Office 文件生成通过 Deep Agents `interrupt_on` 暂停。
- 增加待审批查询、批准/拒绝 API、前端审批卡片和 `Command(resume=...)` 原线程恢复。
- 审批记录采用条件更新，防止同一审批重复处理。

### Reliability / Business Validation
- Office 成果登记绑定 run_id，只验收本轮成果。
- 修复“空成果也可能 completed”的逻辑：本轮明确要求的 DOCX/XLSX/PPTX 缺失时验收失败。
- 修复“把历史报告做成 PPT”误要求本轮重做 DOCX 的验收判断。
- 文件重新打开校验：DOCX 段落/表格、XLSX 工作表/数据行、PPTX 幻灯片。
- 销售样例数据包含月份、区域、产品、渠道、销售额、订单数、客户数和毛利润。
- 增加确定性 KPI、区域/产品/渠道维度分析与趋势汇总。
- 文件列表和下载接口只允许访问当前会话登记的交付成果。
- 同会话任务创建使用 SQLite `BEGIN IMMEDIATE`，并将 waiting_approval 视为活动任务。
- 增加旧版 2.1 SQLite 数据库迁移，自动补齐 thread_id 和文件 size_bytes。
- 会话摘要写入前对常见 API Key、Bearer Token、密码和云密钥格式做基础脱敏。

### Documentation / Tests
- 增加工具注册、业务指标、Office 文件、任务验收、会话与审批 Repository 自动化测试。
- 更新 Windows 安装、启动、测试和故障排查说明。


## 2.2.1 功能修复

- 增加 LangGraph `messages + updates` 双模式流式事件，模型文本通过现有 SSE 实时推送。
- 上传附件不再作为聊天消息/附件卡片显示，聊天记录只保留文字和正式回复。
- 新增 `pdf-document-specialist` 专业子 Agent，PDF 任务要求主 Agent 通过 `task` 委派，并增加委派事件审计。
- SSE 活跃轮询间隔由 600ms 降至 120ms，减少 token 显示延迟。


## 2.3 架构修正：任务驱动的动态 Subagent 协作

- 移除基于 PDF 附件的强制 Subagent 路由。
- 移除 `has_pdf` 参数及 PDF 上传后必须出现 `subagent_dispatch` 的硬性成功条件。
- 保留 PDF 专家，但将其作为专业能力池中的可选角色。
- 在主 Agent 系统策略中增加按任务目标、复杂度、专业领域、并行性和上下文隔离需求进行动态规划与委派的规则。
- 明确主 Agent 对子任务拆解、结果校验、冲突消解和最终交付负责。
- 保留 2.2.1 的消息流式输出、SSE、附件与聊天消息分离改造。


## 2.3.1 - 流式输出与事件面板可靠性修复

- 修复 `AIMessageChunk` 被错误用于集合成员判断导致的流式中断。
- 统一拆解 LangGraph messages / updates / subgraphs 流事件。
- 主 Agent 文本流与 Subagent 内部输出隔离。
- 执行事件按 `run_id` 过滤，新增最近一轮任务恢复接口。
- SSE 支持 `Last-Event-ID` 断点续传。
- 事件面板不再展示每个 token 事件，避免 token 刷屏。
- 失败时向聊天区明确反馈，不伪装为成功。
- 增加不可哈希消息对象、Subagent 事件和 run 隔离回归测试。
