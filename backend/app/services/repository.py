"""业务数据仓储层（Repository）。

本文件只负责 SQLite 数据读写，不负责 Agent 推理、文件解析或 HTTP 响应。
把 SQL 集中在这里，便于解释分层架构，也便于未来把 SQLite 替换成 PostgreSQL。
"""
from datetime import datetime, timezone
from uuid import uuid4
from app.database import get_conn


# 统一生成 UTC ISO 时间，保证不同服务器时区下时间排序一致。
def now() -> str:
    """统一使用带时区的 UTC ISO 时间，避免不同服务器时区造成排序混乱。"""
    return datetime.now(timezone.utc).isoformat()


# 创建业务会话，并在创建时固定 conversation_id 与 thread_id 的映射关系。
def create_conversation(title: str = "新建办公会话") -> dict:
    """创建业务会话，并在创建时确定稳定的 LangGraph thread_id。

    conversation_id 标识产品中的会话；thread_id 标识 Agent 状态线程。
    一旦创建，两者映射关系就不应在后续轮次改变。
    """
    conversation_id = str(uuid4())
    timestamp = now()
    thread_id = f"office:{conversation_id}"
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO conversations(id,title,created_at,updated_at,thread_id) VALUES(?,?,?,?,?)",
            (conversation_id, title, timestamp, timestamp, thread_id),
        )
    return get_conversation(conversation_id)


# 按会话主键读取一条记录，不存在时返回 None。
def get_conversation(conversation_id: str):
    """按主键读取会话；不存在时返回 None。"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE id=?", (conversation_id,)
        ).fetchone()
    return dict(row) if row else None


# 读取最近会话供前端侧边栏展示。
def list_conversations() -> list[dict]:
    """读取最近 100 个会话，供前端侧边栏展示。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 100"
        ).fetchall()
    return [dict(row) for row in rows]


# 更新会话活跃时间；可选 title 只在首次对话时更新。
def touch_conversation(conversation_id: str, title: str | None = None) -> None:
    """更新会话最近活跃时间；只有首次对话时才传入 title。"""
    with get_conn() as conn:
        if title:
            conn.execute(
                "UPDATE conversations SET title=?,updated_at=? WHERE id=?",
                (title[:80], now(), conversation_id),
            )
        else:
            conn.execute(
                "UPDATE conversations SET updated_at=? WHERE id=?",
                (now(), conversation_id),
            )


# 保存前端聊天记录；注意它不是 Agent 内部状态，不能替代 Checkpointer。
# 消息表服务于 UI 展示；不要把它误认为 LangGraph 的状态持久化。
def save_message(conversation_id: str, role: str, content: str) -> None:
    """保存给聊天界面展示的业务消息。

    注意：这张表不是 LangGraph Checkpointer。Agent 内部状态由 Checkpointer 保存，
    此表只用于前端历史消息展示、业务审计和后续搜索。
    """
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO messages(conversation_id,role,content,created_at) VALUES(?,?,?,?)",
            (conversation_id, role, content, now()),
        )
    touch_conversation(conversation_id)


# SQL 倒序取最近 N 条，再在 Python 中反转成正序供聊天窗口显示。
def list_messages(conversation_id: str, limit: int = 100) -> list[dict]:
    """读取最近消息并按时间正序返回，方便前端从上到下渲染。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
            (conversation_id, limit),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]



# 创建单轮任务记录；run_id 用于把事件、审批和本轮成果关联起来。
def create_run(conversation_id: str, prompt: str) -> str:
    """创建一轮任务记录。每次用户发送消息都会创建新的 run_id。"""
    run_id = str(uuid4())
    timestamp = now()
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO runs(id,conversation_id,user_prompt,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (run_id, conversation_id, prompt, "queued", timestamp, timestamp),
        )
    return run_id


# 只允许更新状态、结果和错误字段，避免调用方把任意字段拼进 SQL。
def update_run(run_id: str, **fields) -> None:
    """更新任务状态，只允许修改白名单字段，避免任意字段进入 SQL。"""
    allowed_fields = {
        key: value for key, value in fields.items()
        if key in {"status", "result_text", "error_text"}
    }
    allowed_fields["updated_at"] = now()
    assignments = ",".join(f"{key}=?" for key in allowed_fields)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE runs SET {assignments} WHERE id=?",
            (*allowed_fields.values(), run_id),
        )


# 按 run_id 读取任务状态。
def get_run(run_id: str):
    """读取单轮任务的状态和结果。"""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return dict(row) if row else None


# 追加执行事件流水；事件是排查 Agent 行为和前端实时展示的依据。
# 事件是追加式流水，不覆盖旧事件，方便重放和定位故障。
def add_event(conversation_id: str, run_id: str, event_type: str,
              message: str, payload: str = "{}") -> None:
    """追加执行事件。

    事件采用 append-only 方式，便于复盘任务执行顺序。payload 保留为 JSON 字符串，
    当前前端主要展示 message；未来可扩展结构化工具参数、耗时和错误码。
    """
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO events(conversation_id,run_id,event_type,message,payload,created_at) VALUES(?,?,?,?,?,?)",
            (conversation_id, run_id, event_type, message[:4000], payload, now()),
        )


# 按事件 ID 增量读取，为 SSE 断线续传提供游标。
def get_events(conversation_id: str, after_id: int = 0, run_id: str | None = None) -> list[dict]:
    """按会话和可选 run_id 读取增量事件；run_id 过滤可避免不同轮次事件混杂。"""
    with get_conn() as conn:
        if run_id:
            rows = conn.execute(
                "SELECT * FROM events WHERE conversation_id=? AND run_id=? AND id>? ORDER BY id",
                (conversation_id, run_id, after_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM events WHERE conversation_id=? AND id>? ORDER BY id",
                (conversation_id, after_id),
            ).fetchall()
    return [dict(row) for row in rows]


def get_latest_run(conversation_id: str):
    """读取会话最近一轮任务，供前端重新打开会话时恢复本轮执行面板。"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM runs WHERE conversation_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (conversation_id,),
        ).fetchone()
    return dict(row) if row else None


# 登记文件元数据；Agent 只处理登记过的上传文件，避免任意磁盘路径访问。
def register_file(conversation_id: str, run_id: str, filename: str,
                  stored_name: str, kind: str, role: str, size_bytes: int = 0) -> None:
    """登记上传文件元数据。Agent 只能读取登记过的文件，而不是任意磁盘路径。"""
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO files(conversation_id,run_id,filename,stored_name,file_kind,file_role,size_bytes,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (conversation_id, run_id, filename, stored_name, kind, role, max(0, int(size_bytes)), now()),
        )


# 只查询当前 conversation 的文件记录，保证会话边界。
def list_files(conversation_id: str) -> list[dict]:
    """读取某个会话的文件登记记录，绝不跨会话查询。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM files WHERE conversation_id=? ORDER BY id",
            (conversation_id,),
        ).fetchall()
    return [dict(row) for row in rows]


# 只取本轮 Agent 输出，防止把历史成果误判为当前任务交付。
def get_run_artifacts(run_id: str) -> list[dict]:
    """只返回本轮由 Agent 生成的成果，避免把历史文件误判成本轮交付。"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM files WHERE run_id=? AND file_role='agent_output' ORDER BY id",
            (run_id,),
        ).fetchall()
    return [dict(row) for row in rows]


# 持久化 HITL 审批请求，payload 保存框架 interrupt 信息以便恢复。
def create_approval(conversation_id: str, run_id: str, payload: dict) -> str:
    """为一个被 HITL 中断的工具调用创建待审批记录。"""
    import json
    approval_id = str(uuid4())
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO approvals(id,conversation_id,run_id,payload,status,created_at) VALUES(?,?,?,?,?,?)",
            (approval_id, conversation_id, run_id, json.dumps(payload, ensure_ascii=False, default=str), "pending", now()),
        )
    return approval_id


# 读取审批记录并将 JSON payload 还原成 Python 字典。
def get_approval(approval_id: str):
    import json
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
    if not row:
        return None
    result = dict(row)
    result["payload"] = json.loads(result["payload"])
    return result


# 只列出当前会话 pending 状态的审批。
def list_pending_approvals(conversation_id: str) -> list[dict]:
    import json
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM approvals WHERE conversation_id=? AND status='pending' ORDER BY created_at",
            (conversation_id,),
        ).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        item["payload"] = json.loads(item["payload"])
        results.append(item)
    return results


# 使用 WHERE status=pending 的条件更新实现单次处理，避免重复审批。
# 条件 UPDATE 确保 pending 审批只能被第一个请求处理成功。
def resolve_approval(approval_id: str, decision: str, reason: str = "") -> bool:
    """使用条件更新保证同一个审批 ID 只能被处理一次。"""
    if decision not in {"approve", "reject"}:
        raise ValueError("decision 只能是 approve 或 reject")
    with get_conn() as conn:
        cursor = conn.execute(
            "UPDATE approvals SET status='resolved',decision=?,reason=?,resolved_at=? "
            "WHERE id=? AND status='pending'",
            (decision, reason[:1000], now(), approval_id),
        )
    return cursor.rowcount == 1


# 在 BEGIN IMMEDIATE 写事务中检查活跃任务并创建新 run，减少同会话并发竞争。
# 用 BEGIN IMMEDIATE 先获取写锁，再检查任务状态，避免两个请求同时创建活动 run。
def create_run_if_idle(conversation_id: str, prompt: str) -> str:
    """在一个 SQLite 写事务中检查会话并创建 run，避免单进程并发请求竞争。

    当前版本使用 BEGIN IMMEDIATE 获取 SQLite 写锁；多实例部署仍应迁移到 PostgreSQL
    行锁或 Redis 分布式锁，并将任务投递到独立队列。
    """
    run_id = str(uuid4())
    timestamp = now()
    with get_conn() as conn:
        # 显式获取写锁，确保并发请求不会同时读到“空闲”。
        # SQLite 写锁在事务早期取得，后续检查和插入作为一个原子业务步骤。
        conn.execute("BEGIN IMMEDIATE")
        active = conn.execute(
            "SELECT id FROM runs WHERE conversation_id=? AND status IN ('queued','running','waiting_approval') LIMIT 1",
            (conversation_id,),
        ).fetchone()
        if active:
            raise RuntimeError("当前会话仍有任务执行或等待审批，请完成后再发送")
        conn.execute(
            "INSERT INTO runs(id,conversation_id,user_prompt,status,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (run_id, conversation_id, prompt, "queued", timestamp, timestamp),
        )
    return run_id


# 把 Agent 生成成果登记为 agent_output，与用户上传 user_upload 明确区分。
def register_artifact(conversation_id: str, run_id: str, filename: str,
                      kind: str, size_bytes: int) -> None:
    """登记本轮 Agent 生成的 Office 成果。

    复用 files 元数据表，但 file_role='agent_output' 与 user_upload 明确区分。
    这样 Runner 可以只验收本轮文件，而不是扫描目录 mtime 猜测文件属于哪一轮。
    """
    register_file(conversation_id, run_id, filename, filename, kind, "agent_output", size_bytes)


def delete_conversation(conversation_id: str) -> bool:
    """删除会话及其全部关联记录；会话有活跃任务时拒绝删除，返回是否删除成功。

    所有 DELETE 放在同一个事务里，避免删到一半异常留下孤儿记录。
    """
    with get_conn() as conn:
        exists = conn.execute(
            "SELECT id FROM conversations WHERE id=?", (conversation_id,)
        ).fetchone()
        if not exists:
            return False
        # 活跃任务可能正在写事件或等待审批，此时删除会让后台线程操作已消失的会话。
        active = conn.execute(
            "SELECT id FROM runs WHERE conversation_id=? AND status IN ('queued','running','waiting_approval') LIMIT 1",
            (conversation_id,),
        ).fetchone()
        if active:
            raise RuntimeError("当前会话仍有任务执行或等待审批，请完成后再删除")
        # 先删子表再删主表；表名是代码内常量，会话 ID 走参数绑定防注入。
        for table in ("messages", "runs", "events", "files", "approvals"):
            conn.execute(f"DELETE FROM {table} WHERE conversation_id=?", (conversation_id,))
        conn.execute("DELETE FROM conversations WHERE id=?", (conversation_id,))
    return True
