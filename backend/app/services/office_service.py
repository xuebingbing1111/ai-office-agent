"""Office 文件生成与独立校验服务。

这个模块是普通 Python 业务代码，不属于 Deep Agents，也不依赖 LLM。
Agent 负责决定“要生成什么内容”；本模块负责把内容转换为真正可打开的 DOCX/XLSX/PPTX。
把生成和校验拆开，是为了防止模型只在回复中声称“文件已生成”。
"""
from pathlib import Path
import re
from typing import Any

from docx import Document
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from pptx.util import Pt


# 把标题和正文转换为 Word 段落/列表；本函数只负责文件生成，不负责决定业务结论。
def make_docx(path: Path, title: str, content: str) -> Path:
    """创建一个可编辑 Word 文档。

    当前版本将 Markdown 风格的标题行转换为 Word 标题样式，普通行转换为段落。
    这里不试图实现完整 Markdown 渲染；复杂表格、页眉页脚和公司模板可作为后续扩展。
    """
    document = Document()
    document.add_heading(title.strip() or "未命名报告", level=0)

    for line in content.splitlines():
        text = line.strip()
        if not text:
            continue
        if text.startswith("### "):
            document.add_heading(text[4:], level=2)
        elif text.startswith("## "):
            document.add_heading(text[3:], level=1)
        elif text.startswith("# "):
            # 主标题已由 title 参数提供，正文中的一级标题使用 Heading 1。
            document.add_heading(text[2:], level=1)
        elif text.startswith("- ") or text.startswith("* "):
            document.add_paragraph(text[2:], style="List Bullet")
        elif re.match(r"^\d+[.)]\s+", text):
            # 识别 1. / 1) 两种常见编号格式。
            marker = re.match(r"^\d+[.)]\s+", text)
            document.add_paragraph(text[marker.end():], style="List Number")
        else:
            document.add_paragraph(text)

    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    return path


# 将二维数据写入 Excel，设置冻结首行、筛选和列宽，提升交付文件可读性。
def make_xlsx(path: Path, rows: list[list[Any]]) -> Path:
    """把二维数组写入 Excel，第一行作为表头。

    工具层负责检查 rows_json 是二维数组；这里再次检查行结构，避免其他业务入口绕过。
    """
    if not isinstance(rows, list) or not rows:
        raise ValueError("Excel 至少需要一行表头")
    if not all(isinstance(row, list) for row in rows):
        raise ValueError("Excel 数据必须是二维数组")

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "分析结果"

    for row in rows:
        worksheet.append(row)

    # 冻结首行并启用筛选，方便在 Excel 中查看数据。
    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = worksheet.dimensions

    # 根据内容估算列宽，限制最大宽度，避免超长文本撑开整张表。
    for column in worksheet.columns:
        letter = column[0].column_letter
        max_length = max((len(str(cell.value or "")) for cell in column), default=10)
        worksheet.column_dimensions[letter].width = min(max(max_length + 2, 12), 40)

    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path


# 把结构化标题和要点写入可编辑幻灯片，并限制页数与每页要点数。
def make_pptx(path: Path, slides: list[dict[str, Any]]) -> Path:
    """根据结构化页面内容创建可编辑 PPTX。

    slides 示例：[{"title": "经营概览", "bullets": ["销售额...", "毛利率..."]}]
    为避免演示文稿过长，单次最多生成 20 页，每页最多 8 个要点。
    """
    if not isinstance(slides, list) or not slides:
        raise ValueError("PPT 至少需要一页内容")

    presentation = Presentation()
    for slide_data in slides[:20]:
        if not isinstance(slide_data, dict):
            raise ValueError("每页 PPT 内容必须是 JSON 对象")

        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = str(slide_data.get("title", "未命名页面"))

        # 使用标题+正文布局，正文区使用项目符号组织内容。
        body = slide.placeholders[1].text_frame
        body.clear()
        bullets = slide_data.get("bullets", [])
        if not isinstance(bullets, list):
            raise ValueError("每页 bullets 必须是数组")

        for index, bullet in enumerate(bullets[:8]):
            paragraph = body.paragraphs[0] if index == 0 else body.add_paragraph()
            paragraph.text = str(bullet)
            paragraph.level = 0
            paragraph.font.size = Pt(20)

    path.parent.mkdir(parents=True, exist_ok=True)
    presentation.save(path)
    return path


# 用 Office 解析库重新打开成果，验证格式和基本内容；格式有效不代表业务结论正确。
def validate_office_file(path: Path) -> dict[str, Any]:
    """使用对应 Office 解析库重新打开文件，验证容器结构和基本内容。

    注意：这只能证明文件格式有效、结构非空，不代表报告里的业务结论已经事实核验。
    """
    if not path.is_file():
        raise FileNotFoundError(f"成果文件不存在：{path}")

    suffix = path.suffix.lower()
    if suffix == ".docx":
        document = Document(path)
        paragraphs = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
        table_rows = sum(len(table.rows) for table in document.tables)
        if len(paragraphs) + table_rows < 2:
            raise ValueError("DOCX 只有标题或空内容，不满足报告交付要求")
        return {"valid": True, "kind": "docx", "paragraphs": len(paragraphs), "table_rows": table_rows}

    if suffix == ".xlsx":
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            sheets = workbook.sheetnames
            row_counts = {sheet.title: sheet.max_row for sheet in workbook.worksheets}
            if not sheets or not any(count >= 1 for count in row_counts.values()):
                raise ValueError("XLSX 没有有效工作表或数据行")
            return {"valid": True, "kind": "xlsx", "sheets": sheets, "rows": row_counts}
        finally:
            workbook.close()

    if suffix == ".pptx":
        presentation = Presentation(path)
        slide_count = len(presentation.slides)
        text_shape_count = sum(
            1
            for slide in presentation.slides
            for shape in slide.shapes
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip()
        )
        if slide_count < 1 or text_shape_count < 1:
            raise ValueError("PPTX 没有有效幻灯片文本")
        return {
            "valid": True,
            "kind": "pptx",
            "slides": slide_count,
            "text_shapes": text_shape_count,
        }

    raise ValueError(f"不支持验收的 Office 文件类型：{suffix}")
