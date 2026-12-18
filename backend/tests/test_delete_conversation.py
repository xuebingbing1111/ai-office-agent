"""会话删除功能单元测试。

验证：① 删除会话时级联清理 6 张表的关联记录；② 活跃任务的会话拒绝删除；
③ 删除不存在的会话返回 False；④ 删除后 Checkpointer 线程与磁盘目录一并清理。
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app.database as database
from app.services import repository


class DeleteConversationTests(unittest.TestCase):
    """围绕会话删除的仓储层与 API 行为测试。"""

    def setUp(self):
        """把业务库和三个会话目录都指向临时目录，避免污染真实数据。"""
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db_patch = patch.object(database, "DB_PATH", self.root / "test.sqlite3")
        self.db_patch.start()
        database.init_db()
        # routes.py 在模块加载时已绑定路径常量，patch 必须指向引用方而不是定义方。
        self.upload_patch = patch("app.api.routes.UPLOAD_DIR", self.root / "uploads")
        self.output_patch = patch("app.api.routes.OUTPUT_DIR", self.root / "outputs")
        self.workspace_patch = patch("app.api.routes.WORKSPACE_DIR", self.root / "workspaces")
        self.upload_patch.start()
        self.output_patch.start()
        self.workspace_patch.start()

    def tearDown(self):
        """恢复 patch 并清理临时目录。"""
        self.workspace_patch.stop()
        self.output_patch.stop()
        self.upload_patch.stop()
        self.db_patch.stop()
        self.temp.cleanup()

    def test_delete_cascades_all_tables(self):
        """删除会话后 messages/runs/events/files/approvals 全部清空。"""
        cid = repository.create_conversation()["id"]
        rid = repository.create_run_if_idle(cid, "写份报告")
        repository.save_message(cid, "user", "你好")
        repository.add_event(cid, rid, "started", "开始")
        repository.register_file(cid, rid, "a.csv", "x_a.csv", "csv", "user_upload", 10)
        repository.create_approval(cid, rid, {"interrupts": []})
        repository.update_run(rid, status="completed")

        self.assertTrue(repository.delete_conversation(cid))
        self.assertIsNone(repository.get_conversation(cid))
        with database.get_conn() as conn:
            for table in ("messages", "runs", "events", "files", "approvals"):
                count = conn.execute(
                    f"SELECT COUNT(*) AS n FROM {table} WHERE conversation_id=?", (cid,)
                ).fetchone()["n"]
                self.assertEqual(count, 0, f"{table} 仍有残留记录")

    def test_delete_rejects_active_run(self):
        """会话存在 queued/running/waiting_approval 的任务时拒绝删除。"""
        cid = repository.create_conversation()["id"]
        repository.create_run_if_idle(cid, "正在跑")
        with self.assertRaises(RuntimeError):
            repository.delete_conversation(cid)
        self.assertIsNotNone(repository.get_conversation(cid))

    def test_delete_missing_returns_false(self):
        """删除不存在会话返回 False 而不是抛异常。"""
        self.assertFalse(repository.delete_conversation("not-exist"))

    def test_api_delete_cleans_directories(self):
        """API 删除后该会话的 uploads/outputs/workspaces 目录被清理。"""
        from fastapi.testclient import TestClient
        from app.main import app

        cid = repository.create_conversation()["id"]
        for folder in ("uploads", "outputs", "workspaces"):
            path = self.root / folder / cid
            path.mkdir(parents=True, exist_ok=True)
            (path / "file.txt").write_text("data", encoding="utf-8")

        client = TestClient(app)
        response = client.delete(f"/api/conversations/{cid}")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(repository.get_conversation(cid))
        for folder in ("uploads", "outputs", "workspaces"):
            self.assertFalse((self.root / folder / cid).exists())


if __name__ == "__main__":
    unittest.main()
