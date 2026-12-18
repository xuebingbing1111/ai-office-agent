"""Agent 执行编排器：负责一轮运行、HITL 中断恢复、会话记忆和业务验收。

重要概念：
- conversation_id：产品业务会话 ID；thread_id：LangGraph Checkpointer 线程 ID；run_id：单轮任务 ID。
- Checkpointer 保存 Agent 状态；messages 表保存前端聊天记录；SESSION_SUMMARY.md 保存可读工作摘要。
- Agent 返回文本不是成功证据；本模块按 run_id 查询真实成果登记，并重新打开 Office 文件验收。
- Human-in-the-loop 使用 Deep Agents 的 interrupt_on + LangGraph Command(resume=...) 原生恢复机制。
"""
import json
import re
from pathlib import Path
from typing import Any

from app.config import settings, OUTPUT_DIR, WORKSPACE_DIR
from app.services.repository import (
    add_event, update_run, save_message, list_files, get_conversation, get_run, get_events,
    touch_conversation, get_run_artifacts, create_approval,
)
from app.services.office_service import make_docx, validate_office_file


# 把不同模型消息内容结构统一转换为普通文本，供日志、摘要和最终回复使用。
def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "\n".join(parts)
    return str(content or "")


# 轻量业务规则只决定是否强调规划，不负责生成 Todo 计划；真正的计划由 Agent/Middleware 完成。
def classify_task_complexity(prompt: str) -> str:
    """用轻量业务规则判断是否需要强制规划，不把规则误称为 LLM Planner。

    该判断只决定 system prompt 的执行要求。具体 Todo 由 Deep Agents 的 TodoListMiddleware
    和模型根据实际任务动态拆解、更新；规则本身不生成任务计划。
    """
    text = prompt.lower()
    action_words = ("分析", "生成", "制作", "整理", "比较", "审查", "提取", "汇总", "修改", "优化", "导出")
    action_count = sum(1 for word in action_words if word in text)
    cross_artifact = sum(1 for word in ("word", "docx", "ppt", "pptx", "excel", "xlsx", "报告") if word in text)
    return "complex" if len(prompt) >= 100 or action_count >= 2 or cross_artifact >= 2 else "simple"


# 从用户本轮指令推断必须交付的文件类型，避免只提到“报告”就误判必须新建 Word。
# 成果验收先确定“用户到底要求生成什么”，再与真实登记文件类型对照。
def expected_artifact_types(prompt: str) -> set[str]:
    """从本轮明确的生成/修改/导出动作中识别预期交付文件。

    文件名词可能出现在输入材料描述中，因此必须同时有动作词。
    “在已有 PPT 末尾增加一页”要求本轮 PPTX；“基于上次报告制作 PPT”只要求 PPTX，
    不会因为句子里出现“报告”就错误要求重新生成 DOCX。
    """
    import re
    text = prompt.lower().replace(" ", "")
    action_pattern = r"生成|撰写|输出|创建|制作|修改|改写|重写|调整|替换|完善|更新|增加|添加|导出|做成|改成|转换成"
    has_action = bool(re.search(action_pattern, text))
    if not has_action:
        return set()

    has_ppt = bool(re.search(r"pptx?|演示文稿|幻灯片", text))
    has_excel = bool(re.search(r"excel|xlsx|工作簿|表格", text))
    explicit_word = bool(re.search(r"(生成|撰写|输出|创建|制作|修改|改写|重写|调整|替换|完善|更新).{0,15}(word|docx)", text))
    mentions_report = bool(re.search(r"报告|文档|会议纪要|方案", text))
    report_creation = bool(re.search(r"(生成|撰写|输出|创建|制作|修改|改写|重写|调整|替换|完善|更新|改成).{0,15}(报告|文档|会议纪要|方案)", text))

    expected: set[str] = set()
    if has_ppt:
        expected.add("pptx")
    if has_excel:
        expected.add("xlsx")
    # “生成报告并制作 PPT”两种都要；“把上次报告制作成 PPT”只要求 PPT。
    if explicit_word or report_creation or (mentions_report and not has_ppt and not has_excel):
        expected.add("docx")
    return expected


# 把 LangGraph updates 事件转换成产品事件流水，让前端能展示节点和工具调用轨迹。
def _unwrap_stream_event(chunk: Any) -> tuple[tuple, str | None, Any]:
    """安全拆解 LangGraph stream 事件。

    多模式 + subgraphs=True 的标准结构为 (namespace, mode, data)。
    data 在 messages 模式下通常是 (message_chunk, metadata)，在 updates 模式下是 dict。
    关键约束：只有确认首元素是字符串模式名后，才允许与模式集合比较；
    AIMessageChunk 等消息对象可能不可哈希，绝不能直接拿它做 set/dict 键判断。
    """
    if not isinstance(chunk, tuple):
        return (), None, chunk
    if len(chunk) == 3 and isinstance(chunk[0], (tuple, list)) and isinstance(chunk[1], str):
        return tuple(chunk[0]), chunk[1], chunk[2]
    if len(chunk) == 2 and isinstance(chunk[0], (tuple, list)):
        # 兼容单模式 subgraph 事件 (namespace, data)。
        return tuple(chunk[0]), None, chunk[1]
    if len(chunk) == 2 and isinstance(chunk[0], str) and chunk[0] in {"messages", "updates"}:
        return (), chunk[0], chunk[1]
    # 普通消息元组 (AIMessageChunk, metadata) 不是事件 envelope。
    return (), None, chunk


def _message_delta_text(chunk: Any) -> str:
    """只提取主 Agent 的 messages 流文本；忽略 updates、metadata 和子图内部文本。"""
    namespace, mode, payload = _unwrap_stream_event(chunk)
    if mode == "updates":
        return ""
    if mode == "messages":
        if namespace:
            return ""  # 子 Agent 的内部 token 不混入主聊天气泡
        chunk = payload
    elif mode is None and namespace:
        # 旧版/单模式子图 envelope：保持隔离，不向用户主气泡泄漏。
        return ""
    elif mode is None and isinstance(payload, tuple) and len(payload) == 2:
        # 普通 messages payload: (BaseMessageChunk, metadata)。
        first, metadata = payload
        if isinstance(metadata, dict) and (hasattr(first, "content") or type(first).__name__ in {"AIMessageChunk", "AIMessage"}):
            chunk = first
    if isinstance(chunk, tuple):
        # 不递归遍历 metadata，只有标准 (message_chunk, metadata_dict) 结构才提取。
        if len(chunk) == 2 and isinstance(chunk[1], dict) and hasattr(chunk[0], "content"):
            chunk = chunk[0]
        else:
            return ""
    if type(chunk).__name__ not in {"AIMessageChunk", "AIMessage"} and not hasattr(chunk, "content"):
        return ""
    return _content_to_text(getattr(chunk, "content", ""))


def _log_update(conversation_id: str, run_id: str, chunk: Any) -> None:
    """只记录 updates 模式中的节点、工具调用和工具结果，绝不把 messages 当 updates。"""
    namespace, mode, data = _unwrap_stream_event(chunk)
    if mode != "updates" or not isinstance(data, dict):
        return
    location = "/".join(str(x) for x in namespace) if namespace else "主 Agent"
    for node_name, update in data.items():
        add_event(conversation_id, run_id, "node", f"{location} 节点完成：{node_name}")
        if not isinstance(update, dict):
            continue
        messages = update.get("messages", []) or []
        if not isinstance(messages, (list, tuple)):
            messages = [messages]
        for message in messages:
            for call in getattr(message, "tool_calls", []) or []:
                tool_name = call.get("name", "unknown")
                call_args = call.get("args") or {}
                if not isinstance(call_args, dict):
                    call_args = {}
                event_type = "subagent_dispatch" if tool_name == "task" else "tool_call"
                specialist = call_args.get("subagent_type") or call_args.get("name") or "由框架解析"
                detail = (f"{location} 委派专业 Subagent：{specialist}"
                          if tool_name == "task" else f"{location} 调用工具：{tool_name}")
                add_event(conversation_id, run_id, event_type, detail,
                          json.dumps({"tool": tool_name, "args": call_args}, ensure_ascii=False, default=str))
            if type(message).__name__ == "ToolMessage":
                tool_name = getattr(message, "name", "未知工具")
                tool_status = getattr(message, "status", "success")
                if tool_status == "error":
                    add_event(conversation_id, run_id, "tool_error", f"工具 {tool_name} 执行失败")
                else:
                    add_event(conversation_id, run_id, "tool_result", f"工具 {tool_name} 已返回结果")


# 从 Checkpointer 当前快照读取 interrupt 数据；这是判断 Agent 是否暂停等待审批的依据。
def _snapshot_interrupts(agent, config) -> list[dict]:
    """读取 LangGraph 暂停点。Interrupt.value 是框架提供的审批请求数据。"""
    snapshot = agent.get_state(config)
    found: list[dict] = []
    for task in getattr(snapshot, "tasks", ()) or ():
        for interrupt in getattr(task, "interrupts", ()) or ():
            value = getattr(interrupt, "value", interrupt)
            if isinstance(value, dict):
                found.append(value)
            else:
                found.append({"value": str(value)})
    return found


# 把框架中断请求落到业务审批表，并将 run 状态切换为 waiting_approval。
def _create_pending_approval(agent, conversation_id: str, run_id: str, config) -> bool:
    """如果 Agent 在敏感工具前暂停，保存审批请求并把 run 标记为 waiting_approval。"""
    interrupts = _snapshot_interrupts(agent, config)
    if not interrupts:
        return False
    approval_id = create_approval(
        conversation_id,
        run_id,
        {"interrupts": interrupts, "thread_id": config["configurable"]["thread_id"]},
    )
    update_run(run_id, status="waiting_approval")
    add_event(conversation_id, run_id, "approval_required",
              f"Agent 请求人工审批，审批编号：{approval_id}")
    return True


# 从 Agent 状态快照中取最后一条非空 AI 回复，而不是依赖 stream 的临时片段。
def _latest_assistant_text(agent, config) -> str:
    snapshot = agent.get_state(config)
    messages = (snapshot.values or {}).get("messages", [])
    for message in reversed(messages):
        if type(message).__name__ == "AIMessage" and _content_to_text(message.content).strip():
            return _content_to_text(message.content).strip()
    return "本轮执行已结束，但没有取得文本回复。请查看执行事件和成果文件。"


# 对写入会话摘要的常见密钥做脱敏；这是降低风险的兜底，不等同于完整 DLP。
def _redact_sensitive_text(value: str) -> str:
    """对写入会话摘要的文本做常见凭据脱敏。

    这是降低误保存风险的兜底，不是完整 DLP。原始消息仍保存在业务聊天记录中；
    跨会话共享记忆还必须经过 HITL 审批，生产系统应接入企业级敏感信息检测。
    """
    text = str(value or "")
    patterns = [
        (r"(?i)(api[_-]?key|client[_-]?secret|password|passwd|token|secret)\s*[:=]\s*([^\s,;]+)", r"\1=[REDACTED]"),
        (r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]"),
        (r"\bsk-[A-Za-z0-9_-]{12,}\b", "[REDACTED_API_KEY]"),
        (r"\bgh[pousr]_[A-Za-z0-9]{20,}\b", "[REDACTED_TOKEN]"),
        (r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_AWS_KEY]"),
    ]
    for pattern, replacement in patterns:
        text = re.sub(pattern, replacement, text)
    return text


# 维护人类可读的会话工作摘要；它与 messages 表、Checkpointer 保存的是不同层次的数据。
def _write_session_memory(conversation_id: str, run_id: str, prompt: str, result: str) -> None:
    """写入人类可读的项目摘要；完整对话和 Agent state 分别由其他存储负责。"""
    workspace = WORKSPACE_DIR / conversation_id
    workspace.mkdir(parents=True, exist_ok=True)
    summary_file = workspace / "SESSION_SUMMARY.md"
    old = summary_file.read_text(encoding="utf-8") if summary_file.exists() else "# 会话工作摘要\n"
    # 摘要是跨轮次上下文，必须先做常见凭据脱敏，再截断长度，避免把 Key/Token 复制到工作区。
    safe_prompt = _redact_sensitive_text(prompt)[:1200]
    safe_result = _redact_sensitive_text(result)[:1800]
    entry = (f"\n## Run {run_id}\n\n### 用户本轮需求\n{safe_prompt}\n\n"
             f"### Agent 本轮答复摘要\n{safe_result}\n")
    sections = (old + entry).split("## Run ")
    # 只保留最近 8 轮摘要，防止记忆文件无限增长；完整历史仍在数据库和 Checkpointer。
    if len(sections) > 9:
        content = "# 会话工作摘要\n\n## Run " + "## Run ".join(sections[-8:])
    else:
        content = old + entry
    summary_file.write_text(content, encoding="utf-8")


# 独立验收本轮成果，检查登记记录、文件存在性、Office 文件可重新打开和用户要求的文件类型。
# 这是业务验收闭环的核心：不相信模型口头声称成功，只检查真实文件。
def _validate_business_result(conversation_id: str, run_id: str, prompt: str) -> tuple[bool, str]:
    """独立验收本轮真实成果：检查登记、文件存在、Office 格式可重新打开、类型满足要求。"""
    artifacts = get_run_artifacts(run_id)
    expected = expected_artifact_types(prompt)
    valid_types: set[str] = set()
    errors: list[str] = []
    for item in artifacts:
        output_root = (OUTPUT_DIR / conversation_id).resolve()
        path = (output_root / Path(item["stored_name"]).name).resolve()
        if output_root not in path.parents or not path.is_file():
            errors.append(f"登记成果缺失：{item['filename']}")
            continue
        try:
            detail = validate_office_file(path)
            valid_types.add(detail["kind"])
            add_event(conversation_id, run_id, "validation",
                      f"文件验收通过：{path.name}；{detail}")
        except Exception as exc:
            errors.append(f"文件格式验收失败：{path.name}；{type(exc).__name__}: {exc}")
    missing = expected - valid_types
    if missing:
        errors.append("缺少用户要求的成果类型：" + ", ".join(sorted(missing)))
    if errors:
        add_event(conversation_id, run_id, "validation_error", "；".join(errors))
        return False, "；".join(errors)
    add_event(conversation_id, run_id, "validation",
              f"业务验收通过：本轮登记 {len(artifacts)} 个成果；要求交付类型={sorted(expected)}")
    return True, f"验收通过：{len(artifacts)} 个本轮成果，要求类型={sorted(expected)}"


# Demo 只演示上传/生成/登记链路，不调用 LLM，不可用来证明 Deep Agents 规划或委派有效。
def _demo_turn(conversation_id: str, run_id: str, prompt: str) -> str:
    """Demo 模式仅演示业务链路，明确不调用模型、不执行规划/委派/语义发现。"""
    from app.services.repository import register_artifact
    add_event(conversation_id, run_id, "demo", "Demo 模式：不调用 LLM，不能验证 Deep Agents 语义能力")
    files = list_files(conversation_id)
    body = f"本轮任务：{prompt}\n\n会话已上传文件：\n" + "\n".join(f"- {f['filename']}" for f in files)
    folder = OUTPUT_DIR / conversation_id
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"demo_{run_id[:8]}.docx"
    target = folder / filename
    make_docx(target, "AI Office Agent Demo 报告", body)
    register_artifact(conversation_id, run_id, filename, "docx", target.stat().st_size)
    return "Demo 模式已生成演示报告。该模式不调用大模型，不能证明规划、委派或语义连续对话有效。"


# 真实 Agent 的统一执行入口；同一 thread_id 用于连续对话和审批恢复，执行后必须经过业务验收。
# 执行/恢复共用同一个函数，关键在于始终传入同一 thread_id。
# 模型 token 通过数据库事件流水推送给 SSE；前端只显示临时增量，不提前写入正式聊天记录。
def _stream_agent(conversation_id: str, run_id: str, prompt: str, resume_command=None) -> bool:
    """创建 Agent 并执行/恢复线程；模型文本增量实时写入 SSE 事件；返回 True 表示等待审批。"""
    from langchain_core.messages import HumanMessage
    from app.agent.agent_factory import create_office_agent
    from app.agent.checkpointer import get_invoke_lock

    conversation = get_conversation(conversation_id)
    if not conversation:
        raise RuntimeError("业务会话不存在")
    complexity = classify_task_complexity(prompt)
    # 文件类型只影响可用的读取工具和材料线索，不直接决定 Subagent 委派。
    # 是否规划、委派哪个专家、是否并行，交由主 Agent 根据任务目标和专业需求动态判断。
    uploaded_files = [item for item in list_files(conversation_id)
                      if item["file_role"] == "user_upload" and item.get("run_id") == run_id]
    file_summary = ", ".join(f"{item['filename']}({item.get('file_kind', 'unknown')})" for item in uploaded_files) or "无本轮新上传文件"
    add_event(conversation_id, run_id, "planning_policy",
              f"任务复杂度提示：{complexity}；输入材料：{file_summary}；Subagent 根据任务需求动态选择，不按扩展名强制委派")
    agent = create_office_agent(conversation_id, run_id, complexity)
    config = {"configurable": {"thread_id": conversation["thread_id"]}}
    input_data = resume_command if resume_command is not None else {"messages": [HumanMessage(content=prompt)]}
    if resume_command is None:
        add_event(conversation_id, run_id, "assistant_stream_start", "模型开始生成回复")
    # SQLite Checkpointer 连接在本进程内共享，因此串行化 stream 调用保护连接。
    # messages 负责 token 增量，updates 负责工具/节点执行轨迹；二者合并后由同一 SSE 通道推送。
    with get_invoke_lock():
        stream_count = 0
        delta_count = 0
        add_event(conversation_id, run_id, "agent_streaming", "Agent 已进入流式执行阶段")
        for chunk in agent.stream(
            input_data, config=config, stream_mode=["messages", "updates"], subgraphs=True
        ):
            stream_count += 1
            delta = _message_delta_text(chunk)
            if delta:
                delta_count += 1
                add_event(conversation_id, run_id, "assistant_delta", delta)
            _log_update(conversation_id, run_id, chunk)
        add_event(conversation_id, run_id, "agent_stream_closed",
                  f"Agent 流式执行结束：收到 {stream_count} 个流事件，输出 {delta_count} 个文本增量")
        # 不再要求“上传 PDF 必须委派”。是否委派由任务需要决定；执行轨迹如实记录 task 调用。
        # 业务验收检查用户要求的交付结果，不把“调用过 Subagent”本身当作成功条件。
        # 发现 interrupt 就停止当前轮后续处理，先等待用户审批。
        if _create_pending_approval(agent, conversation_id, run_id, config):
            return True
        result = _latest_assistant_text(agent, config)
    # 先验收再把“完成”答复写入聊天记录，避免失败任务留下误导性的成功消息。
    # 只有文件验收通过才写入“完成”消息，避免 UI 显示虚假的成功。
    passed, detail = _validate_business_result(conversation_id, run_id, prompt)
    if not passed:
        raise RuntimeError(detail)
    save_message(conversation_id, "assistant", result)
    _write_session_memory(conversation_id, run_id, prompt, result)
    update_run(run_id, status="completed", result_text=result)
    add_event(conversation_id, run_id, "completed", "Agent 执行和业务成果验收均已完成")
    return False


# 一轮新任务的业务入口，负责 run 状态、消息保存、模式分流、异常收敛。
def run_turn(conversation_id: str, run_id: str, prompt: str) -> None:
    """新一轮入口。保存用户消息一次，然后交给 Demo 或真实 Deep Agents。"""
    try:
        update_run(run_id, status="running")
        add_event(conversation_id, run_id, "started", "开始处理本轮对话")
        conversation = get_conversation(conversation_id)
        if conversation and conversation["title"] == "新建办公会话":
            touch_conversation(conversation_id, title=prompt[:60])
        save_message(conversation_id, "user", prompt)
        mode = settings.agent_mode.lower()
        if mode == "demo":
            result = _demo_turn(conversation_id, run_id, prompt)
            passed, detail = _validate_business_result(conversation_id, run_id, prompt)
            if not passed:
                raise RuntimeError(detail)
            save_message(conversation_id, "assistant", result)
            update_run(run_id, status="completed", result_text=result)
            add_event(conversation_id, run_id, "completed", "Demo 文件链路完成（非 Agent 能力验收）")
        elif mode == "deepagents":
            waiting = _stream_agent(conversation_id, run_id, prompt)
            if not waiting:
                add_event(conversation_id, run_id, "agent_finished", "Deep Agents 本轮执行结束")
        else:
            raise ValueError("AGENT_MODE 只能是 demo 或 deepagents")
    except Exception as exc:
        error_detail = f"{type(exc).__name__}: {exc}"
        update_run(run_id, status="failed", error_text=error_detail)
        add_event(conversation_id, run_id, "error", f"执行失败：{error_detail}")
        # 给聊天区一个明确的失败反馈，避免用户只看到空白；错误消息不会伪装成成功结果。
        save_message(conversation_id, "assistant", f"本轮任务执行失败：{error_detail}\n请查看右侧执行过程中的错误事件，修复后可以重新提交。")


# 人工审批后通过 Command(resume=...) 恢复原 Checkpoint，不创建新对话线程。
# 审批恢复不是重新问模型，而是将用户决定送回原来暂停的 Graph 节点。
def resume_approved_run(approval_id: str, decision: str, reason: str = "") -> None:
    """审批后恢复原 Checkpoint，而不是重新发起一轮新对话。

    LangGraph Command(resume=...) 将人工决定送回原 interrupt 节点；审批通过后工具才执行。
    """
    from langgraph.types import Command
    from app.services.repository import get_approval, resolve_approval

    approval = get_approval(approval_id)
    if not approval or approval["status"] != "pending":
        return
    conversation_id, run_id = approval["conversation_id"], approval["run_id"]
    run = get_run(run_id)
    if not run or run["status"] != "waiting_approval":
        return
    if not resolve_approval(approval_id, decision, reason):
        return
    add_event(conversation_id, run_id, "approval_decision",
              f"人工审批结果：{decision}；原因：{reason or '未填写'}")
    update_run(run_id, status="running")
    # interrupt value 中可能包含多个 action_requests；每个请求都必须收到一个决定。
    count = 0
    for item in approval["payload"].get("interrupts", []):
        count += len(item.get("action_requests", [])) or 1
    count = max(count, 1)
    decisions = [
        ({"type": "approve"} if decision == "approve" else
         {"type": "reject", "message": reason or "用户拒绝该文件生成操作"})
        for _ in range(count)
    ]
    # Command(resume=...) 是 LangGraph 恢复 interrupt 的关键协议。
    command = Command(resume={"decisions": decisions})
    try:
        waiting = _stream_agent(conversation_id, run_id, run["user_prompt"], resume_command=command)
        if waiting:
            add_event(conversation_id, run_id, "approval_required", "Agent 继续执行后再次请求人工审批")
    except Exception as exc:
        error_detail = f"{type(exc).__name__}: {exc}"
        update_run(run_id, status="failed", error_text=error_detail)
        add_event(conversation_id, run_id, "error", f"审批恢复执行失败：{error_detail}")
        save_message(conversation_id, "assistant", f"本轮任务在审批恢复后执行失败：{error_detail}\n请查看执行过程中的错误事件。")
