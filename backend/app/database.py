"""业务数据库连接与建表迁移。

业务数据库记录产品层信息（会话、聊天消息、任务、事件、文件、审批）；
LangGraph Checkpointer 使用独立 SQLite 文件保存 Agent 内部状态。
两类数据库不能互相替代：前端消息表不等于 Agent state，审批表也不等于 checkpoint。
"""
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


# 统一管理 SQLite 连接、外键、忙等待、提交/回滚和关闭，避免每个 Repository 函数重复写连接代码。
@contextmanager
# Repository 通过这个上下文管理器取得连接；异常时回滚，结束时关闭。
def get_conn():
    """每次业务操作创建短连接，自动提交；异常时 SQLite 连接关闭并回滚未提交事务。"""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# 创建业务表和索引，并对旧数据库执行向前兼容迁移；它不负责初始化 LangGraph Checkpointer。
def init_db():
    """初始化新表，并对从 2.0/2.1 升级的数据库执行向前兼容迁移。"""
    with get_conn() as conn:
        # 业务数据表：会话、消息、任务、事件、文件、审批分别承担产品层职责。
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS conversations(
            id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
            thread_id TEXT);
        CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(
            id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, user_prompt TEXT NOT NULL,
            status TEXT NOT NULL, result_text TEXT DEFAULT '', error_text TEXT DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
            run_id TEXT NOT NULL, event_type TEXT NOT NULL, message TEXT NOT NULL,
            payload TEXT DEFAULT '{}', created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS files(
            id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL,
            run_id TEXT, filename TEXT NOT NULL, stored_name TEXT NOT NULL,
            file_kind TEXT NOT NULL, file_role TEXT NOT NULL, size_bytes INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS approvals(
            id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, run_id TEXT NOT NULL,
            payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            decision TEXT, reason TEXT DEFAULT '', created_at TEXT NOT NULL, resolved_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, id);
        CREATE INDEX IF NOT EXISTS idx_events_conversation ON events(conversation_id, id);
        CREATE INDEX IF NOT EXISTS idx_events_conversation_run ON events(conversation_id, run_id, id);
        CREATE INDEX IF NOT EXISTS idx_runs_conversation ON runs(conversation_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_files_run ON files(conversation_id, run_id, file_role);
        CREATE INDEX IF NOT EXISTS idx_approvals_run ON approvals(conversation_id, run_id, status);
        """)
        # 旧数据库迁移：为文件登记增加大小字段，原有记录默认 0。
        # 迁移采用“检查列是否存在再 ALTER”的方式，兼容旧版 SQLite 文件。
        file_columns = {row[1] for row in conn.execute("PRAGMA table_info(files)").fetchall()}
        if "size_bytes" not in file_columns:
            conn.execute("ALTER TABLE files ADD COLUMN size_bytes INTEGER NOT NULL DEFAULT 0")

        columns = {row[1] for row in conn.execute("PRAGMA table_info(conversations)").fetchall()}
        if "thread_id" not in columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN thread_id TEXT")
        rows = conn.execute("SELECT id FROM conversations WHERE thread_id IS NULL OR thread_id='' ").fetchall()
        for row in rows:
            conn.execute("UPDATE conversations SET thread_id=? WHERE id=?", (f"office:{row['id']}", row["id"]))