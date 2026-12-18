"""跨 conversation 的持久化 Agent 记忆 Store。

Deep Agents 的 FilesystemBackend 适合每个会话独立的工作区；StoreBackend 则适合跨 thread
持久化文件。本模块使用 langgraph-checkpoint-sqlite 提供的 SqliteStore 保存共享 AGENTS.md。

当前项目没有用户登录，因此 MEMORY_SCOPE_ID 默认 local_user，仅适合单用户本地场景。
生产部署必须从认证上下文取得 user_id / tenant_id，并为每个身份使用独立 namespace，
绝不能把所有企业用户的长期记忆放在同一个 namespace。
"""
import sqlite3
import re
from threading import Lock

from langgraph.store.sqlite import SqliteStore
from app.config import LONG_TERM_MEMORY_PATH, settings

# 长期记忆 Store 使用独立数据库文件，生命周期跨 conversation。
_store_connection = sqlite3.connect(
    str(LONG_TERM_MEMORY_PATH),
    check_same_thread=False,
    isolation_level=None,  # 与 SqliteStore.from_conn_string 保持一致，事务由 Store 自己管理。
    timeout=30,
)
_store_connection.execute("PRAGMA journal_mode=WAL")
_store_connection.execute("PRAGMA busy_timeout=30000")
_store = SqliteStore(_store_connection)
_store.setup()

# 供业务层和 Agent Backend 共用同一个 namespace；SqliteStore 内部也有自己的线程锁。
_store_lock = Lock()
if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", settings.memory_scope_id):
    raise ValueError("MEMORY_SCOPE_ID 只能包含字母、数字、下划线和连字符，长度 1-64")
# namespace 用于隔离记忆空间；当前 local_user 仅适合单用户本地环境。
MEMORY_NAMESPACE = ("office_agent", settings.memory_scope_id)


# 返回跨 conversation 的长期 Store 单例；生产环境必须按认证用户/租户隔离 namespace。
def get_long_term_store() -> SqliteStore:
    """返回进程级 SQLite Store 单例。"""
    return _store


# 首次初始化共享 AGENTS.md；发现已有记忆时直接返回，防止覆盖用户长期记忆。
def ensure_shared_memory_file() -> None:
    """首次启动时创建共享 AGENTS.md；已有记忆绝不覆盖。"""
    with _store_lock:
        # 先检查是否已有记忆，避免应用每次启动都覆盖用户写入的内容。
        existing = _store.get(MEMORY_NAMESPACE, "/AGENTS.md")
        if existing is not None:
            return
        initial_content = (
            "# 智办公 Agent 共享长期记忆\n\n"
            "此文件跨不同 conversation/thread 共享，只记录用户明确确认且长期有效的办公项目约定。\n\n"
            "## 记忆规则\n"
            "- 只保存稳定的项目背景、用户确认的数据口径、长期有效的输出偏好和决策。\n"
            "- 不保存 API Key、密码、访问令牌、个人敏感信息或一次性任务数据。\n"
            "- 不确定是否长期有效时，先询问用户，不要自行写入。\n"
            "- 写入新事实时注明来源或用户确认状态；过期信息应明确标记并更新。\n"
        )
        _store.put(MEMORY_NAMESPACE, "/AGENTS.md", {
            "content": initial_content,
            "encoding": "utf-8",
        })


ensure_shared_memory_file()
