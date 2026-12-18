"""工具语义发现结果解析与执行白名单测试，不需要调用真实 LLM。"""
import unittest
from app.agent.tool_registry import parse_tool_selection, assert_tool_access


# ToolRegistryTests 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class ToolRegistryTests(unittest.TestCase):
    # test_only_registered_tools_are_returned 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_only_registered_tools_are_returned(self):
        raw = '{"tools":["analyze_spreadsheet","fake_shell","read_uploaded_file"]}'
        result = parse_tool_selection(raw, {"analyze_spreadsheet", "read_uploaded_file"})
        self.assertEqual(result, ["analyze_spreadsheet", "read_uploaded_file"])

    # test_deduplicates_and_limits_results 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_deduplicates_and_limits_results(self):
        raw = '{"tools":["a","a","b","c"]}'
        self.assertEqual(parse_tool_selection(raw, {"a", "b", "c"}, limit=2), ["a", "b"])

    # test_rejects_non_json 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_rejects_non_json(self):
        with self.assertRaises(ValueError):
            parse_tool_selection("I choose analyze_spreadsheet", {"analyze_spreadsheet"})

    # test_requires_discovery_and_role_allowlist 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_requires_discovery_and_role_allowlist(self):
        assert_tool_access("analyze_spreadsheet", {"analyze_spreadsheet"}, {"analyze_spreadsheet"})
        with self.assertRaises(PermissionError):
            assert_tool_access("create_powerpoint", {"create_powerpoint"}, {"analyze_spreadsheet"})
        with self.assertRaises(PermissionError):
            assert_tool_access("analyze_spreadsheet", set(), {"analyze_spreadsheet"})


if __name__ == "__main__":
    unittest.main()
