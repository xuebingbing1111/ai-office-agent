"""办公文件解析与经营数据分析服务。

这个模块是普通 Python 业务层，不调用大模型：
- 文件解析把不同格式统一转换成文本或 DataFrame；
- 经营指标由 pandas 确定性计算，LLM 负责解释结果和形成报告；
- 业务数字由确定性代码计算，Agent 不凭语言模型“心算”财务数字。
"""
from pathlib import Path
from typing import Any
import pandas as pd
from docx import Document
from pypdf import PdfReader


# 按扩展名选择 PDF、DOCX、XLSX、CSV、TXT/Markdown 解析器，将不同文件统一转换成文本。
# 文件读取按扩展名分派解析器；统一输出文本后，Agent 才能理解文件内容。
def extract_text(path: Path) -> str:
    """根据扩展名提取可读文本；表格解析保留表头，避免无意义的二进制输入。"""
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md"}:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    if suffix == ".pdf":
        # 按页保留页码标记，方便 PDF 专家给出可复核的原文位置；无文本页明确标注扫描/OCR 限制。
        pages = []
        for page_number, page in enumerate(PdfReader(str(path)).pages, start=1):
            page_text = page.extract_text() or "[本页未提取到文本，可能是扫描页，需要 OCR]"
            pages.append(f"[PDF 第 {page_number} 页]\n{page_text}")
        return "\n\n".join(pages)
    if suffix == ".docx":
        doc = Document(path)
        paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                paragraphs.append(" | ".join(cell.text for cell in row.cells))
        return "\n".join(paragraphs)
    if suffix == ".csv":
        return pd.read_csv(path, encoding="utf-8-sig").to_string(index=False)
    if suffix == ".xlsx":
        book = pd.ExcelFile(path)
        return "\n".join(
            f"工作表：{name}\n" + pd.read_excel(path, sheet_name=name).head(200).to_string(index=False)
            for name in book.sheet_names
        )
    raise ValueError(f"暂不支持读取：{suffix}")


# 只允许 CSV/XLSX 进入 Pandas DataFrame 分析链路，避免把其他文件误当表格。
def read_dataframe(path: Path) -> pd.DataFrame:
    """只读取 CSV/XLSX，避免把任意文件误当作表格。"""
    if path.suffix.lower() == ".csv":
        return pd.read_csv(path, encoding="utf-8-sig")
    if path.suffix.lower() == ".xlsx":
        return pd.read_excel(path)
    raise ValueError("数据分析工具只支持 CSV/XLSX")


# 按候选中英文列名查找真实字段，先精确匹配再包含匹配；它是字符串匹配，不是语义模型。
# 列名适配层解决不同企业 Excel 字段命名不统一的问题。
def _find_column(columns: list[str], candidates: tuple[str, ...]) -> str | None:
    """从常见中英文列名中找到指标字段。"""
    lowered = {str(column).strip().lower(): str(column) for column in columns}
    for candidate in candidates:
        if candidate.lower() in lowered:
            return lowered[candidate.lower()]
    for column in columns:
        if any(candidate.lower() in str(column).lower() for candidate in candidates):
            return str(column)
    return None


# 识别 KPI 和业务维度并用 Pandas 计算；字段不存在时返回 None/缺失信息，不伪造指标。
def analyze_business_dataframe(df: pd.DataFrame, filename: str) -> dict[str, Any]:
    """生成可复核的经营分析结果：质量、指标、维度汇总、趋势和样例。

    不假设所有数据都有相同字段。只有识别到对应列时才计算相应 KPI，
    并在 output 中明确报告识别出的列，避免模型把缺失字段当作 0。
    """
    if df.empty:
        raise ValueError("表格没有数据行，无法开展分析")
    columns = [str(column) for column in df.columns]
    numeric_columns = df.select_dtypes(include="number").columns.tolist()
    missing = {str(column): int(count) for column, count in df.isna().sum().items()}

    # 先识别业务字段，再计算指标；没有匹配字段就不应虚构该 KPI。
    sales_col = _find_column(columns, ("sales_amount", "sales", "revenue", "销售额", "营业额", "成交金额"))
    orders_col = _find_column(columns, ("orders", "order_count", "订单数", "订单量"))
    customers_col = _find_column(columns, ("customers", "customer_count", "客户数", "客户量"))
    profit_col = _find_column(columns, ("gross_profit", "profit", "毛利润", "利润"))
    date_col = _find_column(columns, ("month", "月份", "date", "日期", "年月"))
    region_col = _find_column(columns, ("region", "地区", "区域", "大区"))
    product_col = _find_column(columns, ("product", "产品", "商品", "品类"))
    channel_col = _find_column(columns, ("channel", "渠道", "来源"))

    # numeric_total 是本模块的一个独立处理步骤；结合调用方理解它的输入、输出和副作用。
    def numeric_total(column: str | None):
        if not column:
            return None
        values = pd.to_numeric(df[column], errors="coerce")
        return round(float(values.sum()), 2)

    # KPI 统一放入字典，后续 Agent 可按固定 JSON 结构解释。
    kpis: dict[str, Any] = {
        "total_sales": numeric_total(sales_col),
        "total_orders": numeric_total(orders_col),
        "total_customers": numeric_total(customers_col),
        "total_gross_profit": numeric_total(profit_col),
    }
    if kpis["total_sales"] not in (None, 0) and kpis["total_gross_profit"] is not None:
        kpis["gross_margin"] = round(kpis["total_gross_profit"] / kpis["total_sales"] * 100, 2)
    else:
        kpis["gross_margin"] = None
    if kpis["total_orders"] not in (None, 0) and kpis["total_sales"] is not None:
        kpis["average_order_value"] = round(kpis["total_sales"] / kpis["total_orders"], 2)
    else:
        kpis["average_order_value"] = None

    # 维度汇总用于回答“哪个区域/产品/渠道表现更好”。
    dimension_summary: dict[str, list[dict[str, Any]]] = {}
    for label, column in (("region", region_col), ("product", product_col), ("channel", channel_col)):
        if not column:
            continue
        aggregations: dict[str, tuple[str, str]] = {}
        if sales_col:
            aggregations["sales"] = (sales_col, "sum")
        if orders_col:
            aggregations["orders"] = (orders_col, "sum")
        if profit_col:
            aggregations["gross_profit"] = (profit_col, "sum")
        if aggregations:
            grouped = df.groupby(column, dropna=False).agg(**aggregations).reset_index()
            dimension_summary[label] = grouped.sort_values(
                "sales" if "sales" in grouped.columns else grouped.columns[-1], ascending=False
            ).head(20).fillna("").to_dict(orient="records")

    trend: list[dict[str, Any]] = []
    if date_col and sales_col:
        trend_df = df.groupby(date_col, dropna=False)[sales_col].sum().reset_index()
        trend = trend_df.head(36).fillna("").to_dict(orient="records")

    numeric_summary = df[numeric_columns].describe().round(2).to_dict() if numeric_columns else {}
    return {
        "filename": filename,
        "row_count": int(len(df)),
        "column_count": int(len(columns)),
        "columns": columns,
        "missing_values": missing,
        "recognized_columns": {
            "sales": sales_col, "orders": orders_col, "customers": customers_col,
            "gross_profit": profit_col, "date": date_col, "region": region_col,
            "product": product_col, "channel": channel_col,
        },
        "business_kpis": kpis,
        "dimension_summary": dimension_summary,
        "time_trend": trend,
        "numeric_summary": numeric_summary,
        "sample_rows": df.head(12).fillna("").to_dict(orient="records"),
        "analysis_limitations": [
            "指标只基于识别到的原始字段计算；未识别字段不会被推断或补造。",
            "当前趋势按源数据中的日期/月份字段分组，不自动推断缺失月份。",
        ],
    }
