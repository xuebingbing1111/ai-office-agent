"""Office 文件生成与重新打开验收测试。运行：python -m unittest discover -s tests"""
import tempfile
import unittest
from pathlib import Path
from app.services.office_service import make_docx, make_xlsx, make_pptx, validate_office_file

# OfficeFileTests 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class OfficeFileTests(unittest.TestCase):
    # test_docx_round_trip 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_docx_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "report.docx"
            make_docx(p, "测试报告", "## 结论\n这是测试内容")
            result = validate_office_file(p)
            self.assertTrue(result["valid"])
            self.assertGreater(result["paragraphs"], 0)

    # test_xlsx_round_trip 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_xlsx_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "table.xlsx"
            make_xlsx(p, [["指标", "数值"], ["销售额", 123]])
            result = validate_office_file(p)
            self.assertTrue(result["valid"])
            self.assertEqual(result["sheets"][0], "分析结果")

    # test_pptx_round_trip 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_pptx_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "slides.pptx"
            make_pptx(p, [{"title": "第一页", "bullets": ["要点一", "要点二"]}])
            result = validate_office_file(p)
            self.assertTrue(result["valid"])
            self.assertEqual(result["slides"], 1)

if __name__ == "__main__":
    unittest.main()
