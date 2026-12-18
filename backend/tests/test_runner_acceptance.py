"""本轮业务验收规则测试。"""
import unittest
from app.agent.runner import expected_artifact_types


# RunnerAcceptanceTests 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class RunnerAcceptanceTests(unittest.TestCase):
    # test_report_requires_docx 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_report_requires_docx(self):
        self.assertEqual(expected_artifact_types("分析销售数据并生成一份 Word 经营分析报告"), {"docx"})

    # test_report_and_ppt_require_two_files 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_report_and_ppt_require_two_files(self):
        self.assertEqual(expected_artifact_types("生成 Word 报告并制作 PPT 汇报"), {"docx", "pptx"})
        self.assertEqual(expected_artifact_types("生成一份经营分析报告并制作 PPT"), {"docx", "pptx"})

    # test_existing_report_to_ppt_does_not_require_new_docx 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_existing_report_to_ppt_does_not_require_new_docx(self):
        self.assertEqual(expected_artifact_types("基于上次的报告制作 PPT"), {"pptx"})

    # test_rewriting_existing_report_requires_docx 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_rewriting_existing_report_requires_docx(self):
        self.assertEqual(expected_artifact_types("把上次报告第三部分改成更简洁的版本"), {"docx"})

    # test_question_does_not_require_file 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_question_does_not_require_file(self):
        self.assertEqual(expected_artifact_types("请解释销售额和毛利率的区别"), set())

    # test_add_action_plan_to_existing_ppt_requires_new_pptx 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_add_action_plan_to_existing_ppt_requires_new_pptx(self):
        self.assertEqual(expected_artifact_types("在刚才的 PPT 末尾增加下一季度行动计划"), {"pptx"})

    # test_update_excel_requires_xlsx 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_update_excel_requires_xlsx(self):
        self.assertEqual(expected_artifact_types("修改 Excel 表格并导出"), {"xlsx"})


if __name__ == "__main__":
    unittest.main()
