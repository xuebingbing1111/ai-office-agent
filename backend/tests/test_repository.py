"""业务仓储测试：会话线程映射、run 并发保护和审批单次处理。"""
import tempfile
import unittest
from pathlib import Path

from app import database
from app.services import repository


# RepositoryTests 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class RepositoryTests(unittest.TestCase):
    # setUp 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_db_path = database.DB_PATH
        database.DB_PATH = Path(self.temp.name) / "test.sqlite3"
        database.init_db()

    # tearDown 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def tearDown(self):
        database.DB_PATH = self.old_db_path
        self.temp.cleanup()

    # test_conversation_has_stable_thread_id 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_conversation_has_stable_thread_id(self):
        conversation = repository.create_conversation()
        self.assertEqual(conversation["thread_id"], f"office:{conversation['id']}")
        self.assertEqual(repository.get_conversation(conversation["id"])["thread_id"], conversation["thread_id"])

    # test_only_one_active_run_per_conversation 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_only_one_active_run_per_conversation(self):
        conversation = repository.create_conversation()
        first = repository.create_run_if_idle(conversation["id"], "第一轮任务")
        self.assertTrue(first)
        with self.assertRaises(RuntimeError):
            repository.create_run_if_idle(conversation["id"], "并发的第二轮任务")

    # test_approval_can_only_be_resolved_once 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_approval_can_only_be_resolved_once(self):
        conversation = repository.create_conversation()
        run_id = repository.create_run_if_idle(conversation["id"], "生成报告")
        approval_id = repository.create_approval(conversation["id"], run_id, {"interrupts": []})
        self.assertEqual(repository.get_approval(approval_id)["status"], "pending")
        self.assertTrue(repository.resolve_approval(approval_id, "approve"))
        self.assertFalse(repository.resolve_approval(approval_id, "reject"))
        self.assertEqual(repository.get_approval(approval_id)["decision"], "approve")

    def test_events_can_be_filtered_by_run_id(self):
        conversation = repository.create_conversation()
        run_a = repository.create_run_if_idle(conversation["id"], "任务 A")
        repository.update_run(run_a, status="completed")
        run_b = repository.create_run_if_idle(conversation["id"], "任务 B")
        repository.add_event(conversation["id"], run_a, "node", "A 节点")
        repository.add_event(conversation["id"], run_b, "node", "B 节点")
        events = repository.get_events(conversation["id"], run_id=run_b)
        self.assertEqual([item["message"] for item in events], ["B 节点"])

    def test_latest_run_returns_most_recent_task(self):
        conversation = repository.create_conversation()
        run_a = repository.create_run_if_idle(conversation["id"], "任务 A")
        repository.update_run(run_a, status="completed")
        run_b = repository.create_run_if_idle(conversation["id"], "任务 B")
        self.assertEqual(repository.get_latest_run(conversation["id"])["id"], run_b)

    # test_artifact_is_bound_to_run_id_and_size 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_artifact_is_bound_to_run_id_and_size(self):
        conversation = repository.create_conversation()
        run_id = repository.create_run_if_idle(conversation["id"], "生成报告")
        repository.register_artifact(conversation["id"], run_id, "report.docx", "docx", 1234)
        artifacts = repository.get_run_artifacts(run_id)
        self.assertEqual(len(artifacts), 1)
        self.assertEqual(artifacts[0]["size_bytes"], 1234)
        self.assertEqual(artifacts[0]["file_role"], "agent_output")


if __name__ == "__main__":
    unittest.main()
