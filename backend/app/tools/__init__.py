"""Allowlisted support tools. Use run_tool(); never call handlers directly from agent code."""

from typing import Any

from app.tools.registry import ToolContext, ToolResult, execute_tool
from app.tools.support_tools import TOOLS


def run_tool(name: str, raw_args: Any, ctx: ToolContext) -> ToolResult:
    return execute_tool(TOOLS, name, raw_args, ctx)


__all__ = ["TOOLS", "ToolContext", "ToolResult", "run_tool"]
