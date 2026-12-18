"""会话工作摘要的常见凭据脱敏测试。"""
import unittest
from app.agent.runner import _redact_sensitive_text


# MemorySafetyTests 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class MemorySafetyTests(unittest.TestCase):
    # test_api_key_and_password_are_redacted 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_api_key_and_password_are_redacted(self):
        text = "DEEPSEEK_API_KEY=sk-abcdefghijklmnopqrstuvwxyz PASSWORD=hunter2"
        result = _redact_sensitive_text(text)
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz", result)
        self.assertNotIn("hunter2", result)
        self.assertIn("[REDACTED]", result)
        generic = _redact_sensitive_text("DEEPSEEK_API_KEY=plain-text-secret-value")
        self.assertNotIn("plain-text-secret-value", generic)

    # test_bearer_and_github_tokens_are_redacted 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_bearer_and_github_tokens_are_redacted(self):
        text = "Authorization: Bearer abc.def.ghi ghp_abcdefghijklmnopqrstuvwxyz123456"
        result = _redact_sensitive_text(text)
        self.assertNotIn("abc.def.ghi", result)
        self.assertNotIn("ghp_abcdefghijklmnopqrstuvwxyz123456", result)

    # test_normal_business_text_is_preserved 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_normal_business_text_is_preserved(self):
        text = "区域销售额增长 12%，建议继续关注毛利率。"
        self.assertEqual(_redact_sensitive_text(text), text)


if __name__ == "__main__":
    unittest.main()
