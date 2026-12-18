"""本地办公工具注册中心的纯逻辑函数。

该模块不导入 LangChain，便于独立测试：
- parse_tool_selection：解析模型语义路由返回的 JSON，并将名称限制在当前角色白名单内；
- assert_tool_access：执行时再次检查“是否有权调用”以及“本轮是否已发现”。

语义选择由 tools.py 中的 LLM 调用完成；本模块只做确定性的解析和授权，不把模型输出直接当成权限。
"""
from __future__ import annotations

import json
import re
from typing import Iterable


# 从可能带 Markdown 前后缀的模型回复中提取第一个完整 JSON 对象，逐字符跟踪字符串和括号深度。
def _first_json_object(raw: str) -> dict:
    """从模型回复中提取第一个完整 JSON 对象，兼容 JSON 前后附带 Markdown 文字。"""
    text = str(raw or "").strip()
    # 优先尝试整段 JSON，避免正则贪婪匹配多个对象。
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except (ValueError, TypeError):
        pass

    start = text.find("{")
    if start < 0:
        raise ValueError("模型回复中没有 JSON 对象")
    # 用括号深度而不是简单正则，才能正确处理 JSON 字符串中的花括号。
    depth = 0
    # 解析时必须区分 JSON 语法括号和字符串内容里的普通字符。
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                value = json.loads(text[start:index + 1])
                if not isinstance(value, dict):
                    raise ValueError("工具路由结果必须是 JSON 对象")
                return value
    raise ValueError("模型回复中的 JSON 对象不完整")


# 解析模型选中的工具名，过滤非法类型、越权名称、重复名称并限制最多选择数量。
def parse_tool_selection(raw: str, allowed_names: Iterable[str], limit: int = 5) -> list[str]:
    """解析模型选中的工具名，过滤越权、重复和非法类型，并限制最大数量。"""
    payload = _first_json_object(raw)
    selected = payload.get("tools", [])
    if not isinstance(selected, list):
        raise ValueError("JSON 字段 tools 必须是数组")
    # 转为集合后可以快速判断工具名是否在白名单内。
    allowed = set(allowed_names)
    result: list[str] = []
    for name in selected:
        if isinstance(name, str) and name in allowed and name not in result:
            result.append(name)
        if len(result) >= limit:
            break
    return result


# 执行时二次授权；角色无权限和本轮未发现是两个不同的拒绝原因。
def assert_tool_access(tool_name: str, discovered_names: set[str], allowed_names: set[str]) -> None:
    """执行前双重检查：角色白名单 + 当前 run 已发现。

    先检查角色授权，再检查本轮发现状态；错误消息明确指出是哪一层拒绝。
    """
    # 第一层：角色授权检查，防止 Agent 调用自己职责之外的工具。
    if tool_name not in allowed_names:
        raise PermissionError(f"当前 Agent 角色没有 {tool_name!r} 工具权限")
    # 第二层：本轮发现检查，防止跳过语义发现流程直接执行工具。
    if tool_name not in discovered_names:
        raise PermissionError(f"工具 {tool_name!r} 尚未在本轮语义发现结果中授权")
