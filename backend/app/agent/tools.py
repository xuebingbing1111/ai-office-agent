"""办公业务工具注册中心（注册、语义发现、授权调用三段式）。

核心设计：
1. 工具实现层：每个工具只负责一个可验证的业务动作，例如读 CSV、生成 DOCX。
2. 注册目录层：保存工具名称、用途、输入说明和权限分组，不把工具发现写成关键词 if/else。
3. 语义发现层：由当前 LLM 根据用户任务和工具说明挑选候选能力；模型只负责“选”，不负责绕过权限。
4. 执行层：每个工具在执行前检查本轮发现结果，未发现的工具直接拒绝执行。

主 Agent 和专业 Subagent 均先调用语义发现入口，再调用本角色白名单中的直接业务工具。
这是一种应用层 Tool Registry / Semantic Routing，不应误称为 Deep Agents 内置 MCP 动态发现。
"""
from pathlib import Path
import json
import re
from typing import Any

from langchain_core.tools import tool
from app.config import UPLOAD_DIR, OUTPUT_DIR, WORKSPACE_DIR, settings
from app.services.repository import add_event, list_files, register_artifact
from app.services.file_service import extract_text, read_dataframe, analyze_business_dataframe
from app.services.office_service import make_docx, make_xlsx, make_pptx
from app.agent.tool_registry import parse_tool_selection, assert_tool_access


# 净化输出文件名并固定扩展名，避免用户输入路径影响目标目录。
def _safe_output_name(filename: str, suffix: str) -> str:
    """仅保留文件名部分，并强制目标扩展名，阻止路径穿越。"""
    name = Path(filename).name.strip() or "办公成果"
    if not name.lower().endswith(suffix):
        name += suffix
    return name


# 按会话和 run 构造闭包工具集合；工具闭包绑定 conversation_id，避免模型通过参数切换会话。
def build_office_tools(conversation_id: str, run_id: str, model):
    """为一个 conversation 构造隔离的工具集合。

    返回的每个工具闭包都绑定 conversation_id，因此 Agent 不能通过参数修改目标会话。
    """
    upload_dir = (UPLOAD_DIR / conversation_id).resolve()
    output_dir = (OUTPUT_DIR / conversation_id).resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    # 每次 Agent run 创建独立集合。主 Agent 必须先语义发现，才能调用对应业务工具。
    # 本轮语义发现集合只记录工具名；真正能执行哪些工具还由角色工具集限制。
    discovered_this_turn: set[str] = set()
    # HITL 中断后 Web 进程可能重新创建 Agent；把本 run 已发现的工具名落盘，
    # 这样 Command(resume=...) 恢复时，工具的白名单检查不会因为闭包重建而丢失。
    discovery_state_file = WORKSPACE_DIR / conversation_id / f".tool-discovery-{run_id}.json"
    if discovery_state_file.exists():
        try:
            persisted = json.loads(discovery_state_file.read_text(encoding="utf-8"))
            if isinstance(persisted, list):
                discovered_this_turn.update(str(name) for name in persisted)
        except (OSError, ValueError):
            # 状态文件损坏时默认拒绝工具执行，要求重新语义发现，而不是放宽权限。
            discovered_this_turn.clear()

    # 白名单在工具对象全部创建后填充；闭包执行时读取这个集合。
    allowed_tool_names: set[str] = set()

    # 执行前同时检查角色白名单和本轮发现状态；模型选中工具不等于获得执行权限。
    def require_discovery(tool_name: str) -> str | None:
        try:
            assert_tool_access(tool_name, discovered_this_turn, allowed_tool_names)
            return None
        except PermissionError as exc:
            return f"调用被拦截：{exc}。请先调用 discover_office_capabilities。"

    # 只能从当前会话数据库登记的上传记录中定位文件，并再次检查路径是否仍在会话目录内。
    # 通过 Repository 的登记记录定位文件，而不是接受模型传来的任意绝对路径。
    def resolve_upload(filename: str):
        wanted = Path(filename).name
        for record in reversed(list_files(conversation_id)):
            if record["file_role"] == "user_upload" and (record["filename"] == wanted or record["stored_name"] == wanted):
                path = (upload_dir / record["stored_name"]).resolve()
                if upload_dir in path.parents and path.is_file():
                    return path
        return None

    # 若同名成果已存在，则自动追加 _2、_3 等编号，避免覆盖历史文件。
    # 防止重复生成覆盖旧文件；版本号后缀由程序确定，不交给模型猜测。
    def unique_target(name: str) -> Path:
        target = (output_dir / Path(name).name).resolve()
        if output_dir not in target.parents:
            raise ValueError("非法输出路径")
        if not target.exists():
            return target
        stem, suffix = target.stem, target.suffix
        index = 2
        while (output_dir / f"{stem}_{index}{suffix}").exists():
            index += 1
        return output_dir / f"{stem}_{index}{suffix}"

    # 只列出当前会话上传文件；文件元数据来自 Repository，而不是扫描任意磁盘目录。
    @tool
    def list_uploaded_files() -> str:
        """列出当前会话上传的文件名、类型、上传轮次。"""
        blocked = require_discovery("list_uploaded_files")
        if blocked:
            return blocked
        rows = [{"filename": x["filename"], "type": x["file_kind"],
                 "uploaded_run": x.get("run_id"), "role": x["file_role"]}
                for x in list_files(conversation_id) if x["file_role"] == "user_upload"]
        add_event(conversation_id, run_id, "tool_result", "已列出当前会话上传文件")
        return json.dumps(rows, ensure_ascii=False)

    # 先检查工具授权，再按登记记录读取文件；读取失败会转成工具结果并写事件。
    @tool
    def read_uploaded_file(filename: str) -> str:
        """读取当前会话登记过的 PDF、DOCX、XLSX、CSV、TXT 或 Markdown。"""
        blocked = require_discovery("read_uploaded_file")
        if blocked:
            return blocked
        path = resolve_upload(filename)
        if not path:
            return f"没有找到会话上传文件：{filename}。请先调用 list_uploaded_files。"
        try:
            content = extract_text(path)[:30000]
            add_event(conversation_id, run_id, "tool_result", f"读取文件成功：{path.name}")
            return content
        except Exception as exc:
            add_event(conversation_id, run_id, "tool_error", f"读取文件失败：{type(exc).__name__}")
            return f"文件读取失败：{type(exc).__name__}: {exc}"

    # 用 Pandas 执行确定性统计；LLM 负责解释统计结果，不能凭语言模型心算金额。
    @tool
    # 这里体现“LLM 解释、Pandas 计算”：业务数字由确定性代码产生。
    def analyze_spreadsheet(filename: str, group_by: str = "", metric_column: str = "销售额") -> str:
        """分析 CSV/XLSX：缺失值、数值统计、按维度分组汇总和利润率。

        group_by 可传“区域”“产品”“渠道”等真实列名；metric_column 默认销售额。
        如果列名不存在，工具会返回可用字段，不会伪造聚合结果。
        """
        blocked = require_discovery("analyze_spreadsheet")
        if blocked:
            return blocked
        path = resolve_upload(filename)
        if not path:
            return f"没有找到当前会话文件：{filename}"
        try:
            df = read_dataframe(path)
            # KPI、维度和趋势由确定性 pandas 代码计算；模型负责解释，不负责“心算”金额。
            result: dict[str, Any] = analyze_business_dataframe(df, path.name)
            # 用户或主 Agent 可以指定一个维度/指标进行补充汇总。
            if group_by:
                if group_by not in df.columns or metric_column not in df.columns:
                    result["grouping_error"] = f"字段不存在；可用字段：{list(df.columns)}"
                else:
                    grouped = (df.groupby(group_by, dropna=False)[metric_column]
                               .agg(["sum", "mean", "count"]).round(2).reset_index())
                    result["requested_grouping"] = {
                        "group_by": group_by, "metric_column": metric_column,
                        "rows": grouped.fillna("").to_dict(orient="records"),
                    }
            add_event(conversation_id, run_id, "tool_result", f"数据分析完成：{path.name}，{len(df)} 行")
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as exc:
            add_event(conversation_id, run_id, "tool_error", f"表格分析失败：{type(exc).__name__}")
            return f"表格分析失败：{type(exc).__name__}: {exc}"

    # 生成 DOCX 后登记成果并写入事件；后续 Runner 会重新打开文件验收。
    @tool
    # 工具成功返回前必须完成文件落盘、成果登记和事件记录。
    def create_word_document(filename: str, title: str, content: str) -> str:
        """生成 Word 报告；每次创建新版本，不覆盖旧成果。"""
        blocked = require_discovery("create_word_document")
        if blocked:
            return blocked
        name = _safe_output_name(filename, ".docx")
        target = unique_target(name)
        make_docx(target, title, content)
        register_artifact(conversation_id, run_id, target.name, "docx", target.stat().st_size)
        add_event(conversation_id, run_id, "artifact", f"生成 Word：{target.name}")
        return f"Word 已生成：{target.name}；大小 {target.stat().st_size} 字节"

    # 先解析并验证二维 JSON，再调用 Office 服务生成工作簿。
    @tool
    # rows_json 是模型提供的结构化内容，但必须先 JSON 解析和类型校验。
    def create_excel_workbook(filename: str, rows_json: str) -> str:
        """生成 Excel；rows_json 是二维 JSON 数组，第一行作为表头。"""
        blocked = require_discovery("create_excel_workbook")
        if blocked:
            return blocked
        try:
            rows = json.loads(rows_json)
            if not isinstance(rows, list) or not rows or not all(isinstance(r, list) for r in rows):
                return "rows_json 必须是非空二维数组"
            target = unique_target(_safe_output_name(filename, ".xlsx"))
            make_xlsx(target, rows)
            register_artifact(conversation_id, run_id, target.name, "xlsx", target.stat().st_size)
            add_event(conversation_id, run_id, "artifact", f"生成 Excel：{target.name}")
            return f"Excel 已生成：{target.name}；大小 {target.stat().st_size} 字节"
        except Exception as exc:
            return f"Excel 生成失败：{type(exc).__name__}: {exc}"

    # 先验证幻灯片 JSON 结构和页数，再生成可编辑 PPTX。
    @tool
    # 限制页数并校验结构，避免模型一次生成超大或格式错误的 PPT。
    def create_powerpoint(filename: str, slides_json: str) -> str:
        """生成可编辑 PPTX；slides_json 为 [{\"title\":...,\"bullets\":[...]}]。"""
        blocked = require_discovery("create_powerpoint")
        if blocked:
            return blocked
        try:
            slides = json.loads(slides_json)
            if not isinstance(slides, list) or not slides or len(slides) > 20:
                return "slides_json 必须是 1-20 页的非空数组"
            target = unique_target(_safe_output_name(filename, ".pptx"))
            make_pptx(target, slides)
            register_artifact(conversation_id, run_id, target.name, "pptx", target.stat().st_size)
            add_event(conversation_id, run_id, "artifact", f"生成 PPT：{target.name}")
            return f"PPT 已生成：{target.name}；页数 {len(slides)}；大小 {target.stat().st_size} 字节"
        except Exception as exc:
            return f"PPT 生成失败：{type(exc).__name__}: {exc}"

    documents = [list_uploaded_files, read_uploaded_file, create_word_document]
    data = [list_uploaded_files, read_uploaded_file, analyze_spreadsheet, create_excel_workbook]
    presentations = [list_uploaded_files, read_uploaded_file, create_powerpoint]
    research = [list_uploaded_files, read_uploaded_file]
    # PDF 专家只获得文件清单与读取能力，不允许它直接生成 Word/Excel/PPT。
    pdf_documents = [list_uploaded_files, read_uploaded_file]
    if settings.tavily_api_key:
        # 仅在配置 Tavily Key 时注册联网搜索；搜索摘要不是完整原文，报告应保留来源 URL。
        @tool
        def web_search(query: str) -> str:
            """搜索公开网页，返回标题、URL 和摘要；摘要不是完整原文。"""
            blocked = require_discovery("web_search")
            if blocked:
                return blocked
            from tavily import TavilyClient
            result = TavilyClient(api_key=settings.tavily_api_key).search(query=query, max_results=5)
            rows = [{"title": x.get("title"), "url": x.get("url"), "content": x.get("content", "")[:1200]}
                    for x in result.get("results", [])]
            add_event(conversation_id, run_id, "tool_result", f"联网搜索：{query}")
            return json.dumps(rows, ensure_ascii=False)
        research.append(web_search)

    # 注册目录保存工具元数据和实际对象。工具名是稳定 ID，不能由模型构造任意 Python 函数。
    role_groups = {"data": data, "documents": documents,
                   "presentations": presentations, "research": research,
                   "pdf_documents": pdf_documents}
    all_business_tools = {item.name: item for group in role_groups.values() for item in group}
    # 在所有工具定义完成后再填充白名单；前面定义的闭包会读取这个集合。
    # 白名单只收录程序实际注册的工具对象，模型无法凭空创建函数。
    allowed_tool_names.update(all_business_tools)
    # 公共工具（例如 list_uploaded_files）会出现在多个角色组中，目录中只保留一个条目，
    # groups 数组记录它被哪些专业角色复用，避免模型看到重复的同名工具。
    # 目录是供 LLM 阅读的工具元数据，不是可执行权限本身。
    catalog_by_name: dict[str, dict[str, Any]] = {}
    for group, items in role_groups.items():
        for item in items:
            entry = catalog_by_name.get(item.name)
            if entry is None:
                entry = {
                    "name": item.name,
                    "description": item.description,
                    "groups": [],
                    "input_schema": item.args_schema.model_json_schema()
                    if hasattr(item.args_schema, "model_json_schema") else {},
                }
                catalog_by_name[item.name] = entry
            if group not in entry["groups"]:
                entry["groups"].append(group)
    catalog = list(catalog_by_name.values())

    # 为不同角色创建不同权限范围的语义发现工具；模型只能从当前角色目录中挑选。
    def make_discovery_tool(allowed_names: set[str], role_name: str):
        """为主 Agent/专业子 Agent 创建权限范围不同的语义发现入口。"""
        allowed_catalog = [item for item in catalog if item["name"] in allowed_names]

        # 把当前任务和工具目录交给 LLM 做语义选择，随后用确定性白名单过滤并持久化本轮发现结果。
        @tool("discover_office_capabilities")
        def discover_office_capabilities(task_description: str) -> str:
            """根据任务描述语义检索当前角色可用的工具；只返回白名单内的工具。"""
            if not allowed_catalog:
                return "当前角色没有配置业务工具；请将任务交还主 Agent 委派给其他专业角色。"
            prompt = (
                "你是办公工具路由器。根据任务描述，从给定工具目录中选择最相关的工具。"
                "只输出 JSON 对象：{\"tools\":[工具名称...],\"reason\":\"简短理由\"}。"
                "不得输出目录之外的工具名称，最多选择 5 个。\n"
                f"角色：{role_name}\n任务：{task_description}\n"
                f"工具目录：{json.dumps(allowed_catalog, ensure_ascii=False)}"
            )
            try:
                # LLM 只负责语义挑选；下一步仍要用 parse_tool_selection 做确定性过滤。
                response = model.invoke(prompt)
                raw = response.content if hasattr(response, "content") else str(response)
                if isinstance(raw, list):
                    raw = "\n".join(str(x.get("text", "")) for x in raw if isinstance(x, dict))
                # 安全边界：把模型输出收敛到当前角色白名单内的合法工具名。
                valid = parse_tool_selection(str(raw), allowed_names)
                # 本 run 的发现结果采用累积方式：主 Agent 与不同 Subagent 可能分阶段发现不同能力。
                # 工具对象本身仍按角色分配；累积发现不会让某个 Subagent 获得它工具列表之外的工具。
                # 本轮发现状态累积保存，支持主 Agent 和不同 Subagent 分阶段发现能力。
                discovered_this_turn.update(valid)
                # 同一个 run 在 HITL 中断后可能重新创建工具闭包，因此持久化本轮发现结果。
                discovery_state_file.parent.mkdir(parents=True, exist_ok=True)
                # HITL 恢复可能重建闭包，因此把发现结果写入 run 专属状态文件。
                discovery_state_file.write_text(
                    json.dumps(sorted(discovered_this_turn), ensure_ascii=False), encoding="utf-8"
                )
                add_event(conversation_id, run_id, "tool_discovery",
                          f"{role_name} 语义检索命中：{', '.join(valid) if valid else '无匹配工具'}")
                return json.dumps({
                    "tools": [item for item in allowed_catalog if item["name"] in valid],
                    "reason": "候选由模型按工具描述选择；执行时仍由工具白名单和会话路径校验保护。",
                }, ensure_ascii=False)
            except Exception as exc:
                add_event(conversation_id, run_id, "tool_discovery_error",
                          f"{role_name} 工具语义检索失败：{type(exc).__name__}: {exc}")
                return f"工具语义检索失败：{type(exc).__name__}: {exc}。请缩小任务描述后重试。"
        return discover_office_capabilities

    # 每个专业 Agent 的工具清单是独立的；即使知道其他工具名称，也无法在其工具集内调用。
    group_names = {key: {item.name for item in value} for key, value in role_groups.items()}
    all_names = set(all_business_tools)
    # 主 Agent 得到全局发现入口和全部业务工具；Subagent 返回时只拿到各自角色工具。
    all_tools = [make_discovery_tool(all_names, "主 Agent"), *all_business_tools.values()]
    return {
        "all": all_tools,
        "data": [make_discovery_tool(group_names["data"], "data-analyst"), *data],
        "documents": [make_discovery_tool(group_names["documents"], "document-specialist"), *documents],
        "presentations": [make_discovery_tool(group_names["presentations"], "presentation-specialist"), *presentations],
        "research": [make_discovery_tool(group_names["research"], "research-specialist"), *research],
        "pdf_documents": [make_discovery_tool(group_names["pdf_documents"], "pdf-document-specialist"), *pdf_documents],
        "catalog": catalog,
    }