"""流式事件解析回归测试：覆盖真实 LangChain 消息对象的不可哈希特征。"""
from app.agent.runner import _message_delta_text, _unwrap_stream_event


class AIMessageChunk:
    """模拟 LangChain AIMessageChunk：故意不可哈希，复现线上报错。"""
    __hash__ = None

    def __init__(self, content: str):
        self.content = content


def test_direct_unhashable_ai_message_chunk_is_supported():
    chunk = AIMessageChunk("正在分析会议纪要")
    assert _message_delta_text(chunk) == "正在分析会议纪要"


def test_standard_root_messages_event_extracts_text():
    chunk = ((), "messages", (AIMessageChunk("主 Agent 正在回复"), {"langgraph_node": "model"}))
    assert _message_delta_text(chunk) == "主 Agent 正在回复"


def test_standard_subgraph_messages_event_does_not_leak_internal_text():
    chunk = (("pdf-document-specialist", "model:abc"), "messages",
             (AIMessageChunk("子 Agent 内部输出"), {"langgraph_node": "model"}))
    assert _message_delta_text(chunk) == ""


def test_updates_event_is_not_treated_as_user_text():
    chunk = ((), "updates", {"model": {"messages": [AIMessageChunk("不是用户文本")]}})
    assert _message_delta_text(chunk) == ""


def test_legacy_subgraph_payload_is_not_mixed_into_main_chat():
    chunk = ("subgraph:pdf-document-specialist", (AIMessageChunk("PDF 结论"), {"langgraph_node": "model"}))
    assert _message_delta_text(chunk) == ""


def test_metadata_only_tuple_is_ignored_without_hashing_message_object():
    chunk = (AIMessageChunk("安全文本"), {"langgraph_node": "model"})
    assert _message_delta_text(chunk) == "安全文本"


def test_unknown_tuple_with_unhashable_first_item_is_ignored_safely():
    chunk = (AIMessageChunk("不会崩溃"), object())
    assert _message_delta_text(chunk) == ""


def test_unwrap_never_classifies_message_chunk_as_stream_mode():
    message = AIMessageChunk("x")
    namespace, mode, payload = _unwrap_stream_event((message, {"meta": True}))
    assert namespace == ()
    assert mode is None
    assert payload[0] is message


def test_log_update_records_node_tool_and_subagent_events(monkeypatch):
    from app.agent import runner
    recorded = []
    monkeypatch.setattr(runner, "add_event", lambda cid, rid, kind, message, payload="{}": recorded.append((kind, message)))

    class ToolCallMessage:
        tool_calls = [{"name": "task", "args": {"subagent_type": "data-analyst"}}]

    update = ((), "updates", {"model": {"messages": [ToolCallMessage()]}})
    runner._log_update("conversation", "run", update)
    assert any(kind == "node" and "model" in message for kind, message in recorded)
    assert any(kind == "subagent_dispatch" and "data-analyst" in message for kind, message in recorded)


def test_log_update_ignores_messages_stream(monkeypatch):
    from app.agent import runner
    recorded = []
    monkeypatch.setattr(runner, "add_event", lambda *args, **kwargs: recorded.append(args))
    event = ((), "messages", (AIMessageChunk("可见文本"), {"langgraph_node": "model"}))
    runner._log_update("conversation", "run", event)
    assert recorded == []
