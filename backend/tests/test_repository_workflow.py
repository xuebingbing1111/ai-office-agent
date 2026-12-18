"""业务会话、任务和审批的 SQLite 持久化测试。"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app.database as database
from app.services import repository


# RepositoryWorkflowTests 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class RepositoryWorkflowTests(unittest.TestCase):
    # setUp 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.sqlite3"
        self.db_patch = patch.object(database, "DB_PATH", self.db_path)
        self.db_patch.start()
        database.init_db()

    # tearDown 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    # test_conversation_has_stable_thread_id 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_conversation_has_stable_thread_id(self):
        conversation = repository.create_conversation()
        self.assertEqual(conversation["thread_id"], f"office:{conversation['id']}")
        self.assertEqual(repository.get_conversation(conversation["id"])["thread_id"], conversation["thread_id"])

    # test_same_conversation_cannot_start_second_active_run 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_same_conversation_cannot_start_second_active_run(self):
        conversation = repository.create_conversation()
        run_id = repository.create_run_if_idle(conversation["id"], "first task")
        self.assertTrue(run_id)
        with self.assertRaises(RuntimeError):
            repository.create_run_if_idle(conversation["id"], "second task")


    # test_legacy_21_database_is_migrated 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_legacy_21_database_is_migrated(self):
        import sqlite3
        legacy_path = Path(self.temp_dir.name) / "legacy_21.sqlite3"
        database.DB_PATH = legacy_path
        # sqlite3 的 with 只提交/回滚事务，不会关闭连接；显式关闭避免临时目录清理时报 WinError 32。
        legacy_conn = sqlite3.connect(legacy_path)
        try:
            legacy_conn.execute("CREATE TABLE conversations(id TEXT PRIMARY KEY,title TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'active')")
            legacy_conn.execute("INSERT INTO conversations(id,title,created_at,updated_at,status) VALUES('legacy-cid','旧会话','2026-01-01','2026-01-01','active')")
            legacy_conn.execute("CREATE TABLE files(id INTEGER PRIMARY KEY AUTOINCREMENT,conversation_id TEXT NOT NULL,run_id TEXT,filename TEXT NOT NULL,stored_name TEXT NOT NULL,file_kind TEXT NOT NULL,file_role TEXT NOT NULL,created_at TEXT NOT NULL)")
            legacy_conn.commit()
        finally:
            legacy_conn.close()
        database.init_db()
        conversation = repository.get_conversation("legacy-cid")
        self.assertEqual(conversation["thread_id"], "office:legacy-cid")
        with database.get_conn() as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(files)").fetchall()}
        self.assertIn("size_bytes", columns)
        database.DB_PATH = self.db_path

    # test_approval_is_single_use 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_approval_is_single_use(self):
        conversation = repository.create_conversation()
        run_id = repository.create_run_if_idle(conversation["id"], "make a report")
        approval_id = repository.create_approval(conversation["id"], run_id, {"interrupts": []})
        self.assertEqual(repository.get_approval(approval_id)["status"], "pending")
        self.assertTrue(repository.resolve_approval(approval_id, "approve", "reviewed"))
        self.assertFalse(repository.resolve_approval(approval_id, "approve", "duplicate"))


if __name__ == "__main__":
    unittest.main()
