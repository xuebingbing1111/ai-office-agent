"""LangGraph SQLite Checkpointer 单例。

业务会话在 conversations 表中固定映射：thread_id = "office:{conversation_id}"。
Agent 每轮可以重新创建，但必须使用同一个 Checkpointer 和稳定 thread_id，
LangGraph 才能恢复同一会话的消息、执行状态和 interrupt 中断点。

业务 messages 表用于前端展示；Checkpointer 保存 Agent Runtime 状态；
SESSION_SUMMARY.md 保存可读工作摘要。三者职责不同。
"""
import os
import sqlite3
from threading import Lock

# 限制 checkpoint 反序列化可加载的类型，降低 checkpoint 文件被篡改时的风险。
os.environ.setdefault("LANGGRAPH_STRICT_MSGPACK", "true")
from langgraph.checkpoint.sqlite import SqliteSaver
from app.config import CHECKPOINT_PATH

# 配置文件在 import 前已经创建 storage 目录；WAL 允许读取者与写入者更好地并发协作。
# 这是 Agent 状态数据库连接，不是业务表数据库；两者职责分离。
_conn = sqlite3.connect(str(CHECKPOINT_PATH), check_same_thread=False, timeout=30)
_conn.execute("PRAGMA journal_mode=WAL")
_conn.execute("PRAGMA busy_timeout=30000")
# SqliteSaver 将 LangGraph checkpoint 状态持久化到独立 SQLite 文件。
_checkpointer = SqliteSaver(_conn)
_checkpointer.setup()

# 当前版本单进程共享一个 SQLite 连接，因此在调用 graph.stream 时串行化。
# 这不是多进程分布式锁；多 worker 生产部署需改为支持并发的 Checkpointer/数据库架构。
# 单进程锁保护共享连接；多 worker 部署不能把它当分布式锁。
_invoke_lock = Lock()


# 返回进程级 Checkpointer 单例，所有同一会话轮次必须复用稳定 thread_id。
def get_checkpointer():
    """返回进程级 Checkpointer 单例。"""
    return _checkpointer


# 返回保护共享 SQLite Checkpointer 连接的进程内锁；它不是跨进程分布式锁。
def get_invoke_lock():
    """返回保护共享 SQLite Checkpointer 连接的进程内锁。"""
    return _invoke_lock
