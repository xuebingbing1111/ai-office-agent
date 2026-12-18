"""经营数据指标计算测试：验证数字由 pandas 工具确定性计算。"""
import unittest
import pandas as pd
from app.services.file_service import analyze_business_dataframe


# BusinessAnalysisTests 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class BusinessAnalysisTests(unittest.TestCase):
    # test_kpis_and_dimensions 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_kpis_and_dimensions(self):
        df = pd.DataFrame([
            {"月份": "2026-01", "区域": "华东", "产品": "音箱", "销售额": 1000, "订单数": 10, "客户数": 8, "毛利润": 300},
            {"月份": "2026-01", "区域": "华南", "产品": "摄像头", "销售额": 500, "订单数": 5, "客户数": 4, "毛利润": 100},
        ])
        result = analyze_business_dataframe(df, "test.csv")
        self.assertEqual(result["business_kpis"]["total_sales"], 1500.0)
        self.assertEqual(result["business_kpis"]["total_orders"], 15.0)
        self.assertEqual(result["business_kpis"]["gross_margin"], 26.67)
        self.assertIn("region", result["dimension_summary"])
        self.assertIn("product", result["dimension_summary"])

    # test_missing_business_columns_are_not_invented 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def test_missing_business_columns_are_not_invented(self):
        result = analyze_business_dataframe(pd.DataFrame([{"温度": 21}, {"温度": 22}]), "sensor.csv")
        self.assertIsNone(result["business_kpis"]["total_sales"])
        self.assertIsNone(result["recognized_columns"]["sales"])


if __name__ == "__main__":
    unittest.main()
