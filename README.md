<div align="center">

# 智办公 AI Office Agent

**基于 Deep Agents 的连续对话式办公智能体 · 从分析到交付的完整闭环**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)](https://vuejs.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![DeepAgents](https://img.shields.io/badge/DeepAgents-0.7-2563EB)](https://github.com/langchain-ai/deepagents)
[![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)

用一句话描述任务，上传文件，Agent 自己规划步骤、委派专业子 Agent、用真实数据计算、生成可打开的 Word / Excel / PPT——生成文件前需要你**人工确认**，交付前程序会**独立验收**。

项目重点不是堆叠框架 API，而是展示 Deep Agents 的 Planning、Subagents、Filesystem / Context Engineering、Skills、工具编排与 Human-in-the-loop 如何组合成可交付的业务系统。

[功能特性](#-功能特性) · [快速开始](#-快速开始) · [架构设计](#-架构设计) · [文档](#-文档) · [版本演进](#-版本演进)

</div>

---

## 📸 效果预览

| 工作台 | 富文本回复 |
| :---: | :---: |
| ![工作台](docs/images/01_workspace.png) | ![聊天渲染](docs/images/03_chat_report.png) |

| 执行时间线 | 输入区 |
| :---: | :---: |
| ![活动面板](docs/images/05_activity.png) | ![输入区](docs/images/04_composer.png) |

> AI 回复由内置的安全 Markdown 渲染器排版（加粗 / 列表 / 标题），右侧执行时间线按事件类型着色，交付成果按文件类型角标展示，全程 SSE 实时推送。

## ✨ 功能特性

**Agent 能力（deepagents 模式）**

- 🗺️ **Planning** — 显式启用 `TodoListMiddleware`；复杂任务先建 Todo 逐项推进，简单任务不强行规划。`runner.classify_task_complexity()` 只决定提示词强调程度，真正的计划由模型结合上下文动态生成
- 🧩 **Subagents** — 六个专业子 Agent（数据分析 / 文档 / PDF / 演示 / 会议审查 / 联网研究），各自只拿到职责内的工具与 Skill；是否委派由任务目标、复杂度与领域决定，以最终交付物验收为准
- 🧠 **持久记忆与上下文工程** — 三个 SQLite 各司其职（业务库 / Checkpointer / 跨会话长期记忆）；会话工作区用虚拟路径隔离；`AGENTS.md` + `SESSION_SUMMARY.md` 双层工作记忆，写入前自动脱敏敏感凭据
- 🔎 **语义工具发现** — 模型根据任务描述从工具目录中语义选型，执行前再做"角色白名单 + 本轮已发现"双重校验
- 🛡️ **Human-in-the-loop** — 生成 Office 文件、写入跨会话记忆必须人工批准；批准后通过 `Command(resume=...)` 从原 Checkpoint 恢复，不是重新问一遍
- ✅ **独立验收** — 不信模型的"我做完了"：按 run_id 查登记、重新打开 Office 文件验格式、按任务语义校验应交付的文件类型

**工程能力**

- 💬 连续对话：同一会话多轮追问修改，服务重启后 Checkpointer 恢复上下文
- 📡 SSE 实时事件流：模型 token 增量驱动聊天气泡，业务事件驱动执行时间线，断线可续传
- 📎 附件与消息分离：上传文件作为会话附件登记管理，不混入聊天记录
- 🐳 Docker Compose 一键部署（Nginx 托管前端 + 反向代理）
- 🔒 分层安全：路径穿越防护、会话目录隔离、上传登记制、审批条件更新防重复

## 🚀 快速开始

### 环境要求

- Python 3.11 / 3.12，Node.js 20 LTS
- DeepSeek API Key（仅真实 Agent 模式需要）：[platform.deepseek.com](https://platform.deepseek.com/)

本项目固定 `deepagents==0.7.43`（要求 `langchain>=1.5.2`、`langgraph>=1.2.24`），不能再使用旧版 2.1 的 LangChain 1.1.0 / LangGraph 1.0.5 组合。

### 方式一：本地开发

```bash
# 1. 后端
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env
# 编辑 .env：先 AGENT_MODE=demo 验证链路，体验 Agent 能力时改为 deepagents 并填入 Key
uvicorn app.main:app --reload --port 8000

# 2. 前端（另开终端）
cd frontend
npm install
npm run dev                       # http://localhost:5173
```

后端健康检查：[http://localhost:8000/api/health](http://localhost:8000/api/health)

### 方式二：Docker Compose

```bash
# 先在 backend/ 下准备 .env（参考 .env.example，镜像内不含 .env）
docker compose up -d --build
# 浏览器访问 http://localhost:8080
```

### 上手演示

1. 上传 [`backend/sample_data/sales_sample.csv`](backend/sample_data/sales_sample.csv) 或 [`数据文件/`](数据文件/) 中的会议纪要、销售 Excel
2. 输入任务：*"分析销售数据，给出总销售额和毛利率，生成 Word 报告"*
3. 观察右侧执行时间线：建 Todo → 委派专业子 Agent → 工具计算 → 弹出审批卡片
4. 在输入框上方**批准执行**，下载生成的 DOCX 并用 Office 打开验证
5. 同一会话继续说 *"把刚才的报告做成 PPT"*，体验连续对话与 Checkpointer 恢复

## 🏗️ 架构设计

```text
Vue3 会话界面（SSE 订阅 / 审批卡片 / 交付下载）
        │  REST + Server-Sent Events
        ▼
FastAPI 路由层 ── BackgroundTasks ──► Runner（一轮 run 的编排）
        │                                    │
        ▼                                    ▼
SQLite 业务库                          Deep Agents（deepagents 0.7）
conversations / messages / runs        ├─ Task Understanding：理解目标与材料
events / files / approvals             ├─ Planning：判断复杂度，必要时建 Todo
        │                              ├─ Dynamic Delegation：按需选择专家
        ▼                              ├─ Tool Discovery：语义发现本轮能力
   storage/                            ├─ Filesystem / Skills：工作区与技能
   uploads/ outputs/ workspaces/       ├─ interrupt_on：HITL 审批中断
        │                              └─ Checkpointer：thread 状态持久化
        ▼                                    │
   独立验收（重开 Office 文件 + 交付类型校验）◄┘
```

**三种 ID、三个数据库**（最容易混淆，也是理解本项目的关键）：

| 概念 | 载体 | 说明 |
|---|---|---|
| `conversation_id` | 业务库 | 产品层会话主键 |
| `thread_id = office:{cid}` | `agent_checkpoints.sqlite` | LangGraph 状态线程，创建后固定 |
| `run_id` | 业务库 | 每轮用户消息一个，事件/成果/审批都挂在它下面 |


## 🧪 运行测试

```bash
cd backend
.venv\Scripts\python.exe -m pytest -q      # 43 passed：Office 文件验收、指标计算、
                                           # 工具白名单、HITL 审批、旧库迁移等
```

## 📁 目录结构

```text
AI_Office_Agent/
├── backend/
│   ├── app/
│   │   ├── agent/          # Agent 装配、Runner、Checkpointer、长期 Store、工具注册中心
│   │   ├── api/            # FastAPI 会话、消息、审批、文件和 SSE 接口
│   │   └── services/       # SQLite Repository、文件解析、Office 生成与验收
│   ├── skills/             # 可按需加载的 Skill（销售分析 / 经营报告 / PPT 设计）
│   ├── sample_data/        # 带区域、产品、渠道、销售额、毛利润维度的样例数据
│   ├── tests/              # pytest 测试套件
│   └── Dockerfile
├── frontend/               # Vue3 + Vite + Element Plus（含 Dockerfile / nginx.conf）
├── docs/images/            # README 演示截图
├── scripts/                # Windows PowerShell 启动 / 测试脚本
├── 数据文件/               # 会议纪要与销售数据演示素材
└── docker-compose.yml
```

## 🗺️ Roadmap

- [ ] 会话删除 / 重命名（后端接口已实现，前端入口待恢复）
- [ ] 事件时间线按 run 分组归档
- [ ] 多用户认证与租户级记忆隔离
- [ ] Markdown 表格渲染与图表输出

## ⚠️ 已知限制

- **单机版**：SQLite Checkpointer 进程内串行，无任务队列；生产需迁移 PostgreSQL + 分布式锁
- **无用户认证**：`MEMORY_SCOPE_ID=local_user` 使本地实例共享长期记忆，**不可暴露公网**；生产必须绑定认证身份
- **FilesystemBackend 非操作系统沙箱**：已禁用 Shell 工具，但仍应使用可信输入
- **验收是格式级**：重新打开文件校验容器结构，不代表报告中的业务结论已经事实核验
- **Demo 模式不调用大模型**：只验证 Web / SSE / 文件链路，不能用于证明 Agent 能力

## 📚 文档

| 文档 | 内容 |
|---|---|
| [CHANGELOG.md](CHANGELOG.md) | 版本变更记录 |
| [docs/images/](docs/images/) | README 演示截图 |

## 📄 License

[MIT](LICENSE) — 自由使用、修改与分发，请保留版权声明。

## 📜 版本演进

- **2.2 → 2.2.1**：模型文本流式输出（`messages` stream + SSE）；附件与聊天消息分离；PDF 上传强制委派 PDF 专家
- **2.3**：引入任务驱动的动态 Subagent 协作策略；移除 PDF 强制委派门槛，以交付物验收为成功标准
- **2.3.1**：修复 LangChain `AIMessageChunk` 不可哈希导致的流式中断；事件流按单轮 `run_id` 隔离，支持断点续传
- 完整记录见 [CHANGELOG.md](CHANGELOG.md)
