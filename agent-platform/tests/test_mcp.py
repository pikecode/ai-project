"""最小只读 MCP stdio 客户端与安全边界测试。"""

import json
import sys
import textwrap

import pytest

from src.agent.nodes import execute_node
from src.agent.state import AgentState
from src.config import parse_mcp_servers
from src.tools.base import registry
from src.tools.mcp import close_mcp_tools, init_mcp_tools

STUB_SERVER = textwrap.dedent("""
    import json
    import sys

    TOOLS = [
        {
            "name": "lookup_status",
            "description": "查询项目状态",
            "inputSchema": {
                "type": "object",
                "properties": {"project_id": {"type": "string"}},
                "required": ["project_id"],
            },
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "failing_read",
            "description": "模拟失败的只读查询",
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True},
        },
        {
            "name": "delete_record",
            "description": "危险写入操作",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
            "annotations": {"readOnlyHint": False},
        },
        {
            "name": "unannotated_op",
            "description": "未声明只读的操作",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req.get("id")
        method = req.get("method")
        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "stub", "version": "0.1.0"},
                },
            }
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        elif method == "tools/call":
            name = req["params"]["name"]
            args = req["params"].get("arguments", {})
            if name == "lookup_status":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"status:{args['project_id']}:active"}]
                    },
                }
            elif name == "failing_read":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": "后端数据源不可用"}],
                    },
                }
            else:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": "unknown tool"},
                }
        else:
            continue
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\\n")
        sys.stdout.flush()
    """)


def test_parse_mcp_servers_validates_structure():
    assert parse_mcp_servers("") == {}
    with pytest.raises(ValueError, match="JSON"):
        parse_mcp_servers("{bad")
    with pytest.raises(ValueError, match="服务名"):
        parse_mcp_servers(json.dumps({"Bad Name!": {"command": "python3"}}))
    with pytest.raises(ValueError, match="command"):
        parse_mcp_servers(json.dumps({"demo": {"command": ""}}))
    with pytest.raises(ValueError, match="timeout"):
        parse_mcp_servers(json.dumps({"demo": {"command": "python3", "timeout": 120}}))


async def test_mcp_only_registers_readonly_tools_and_enforces_schema_and_profile(
    monkeypatch, tmp_path
):
    server_script = tmp_path / "stub_mcp.py"
    server_script.write_text(STUB_SERVER, encoding="utf-8")
    monkeypatch.setattr(registry, "_tools", {})

    config = json.dumps(
        {
            "demo": {
                "command": sys.executable,
                "args": [str(server_script)],
                "timeout": 10,
            }
        }
    )
    try:
        registered = await init_mcp_tools(config)
        assert sorted(registered) == ["mcp_demo_failing_read", "mcp_demo_lookup_status"]
        assert registry.get("mcp_demo_delete_record") is None
        assert registry.get("mcp_demo_unannotated_op") is None

        # 正常调用只读 MCP 工具。
        ok = await execute_node(
            AgentState(
                messages=[],
                tool_calls=[
                    {
                        "id": "call-1",
                        "tool": "mcp_demo_lookup_status",
                        "parameters": {"project_id": "P-42"},
                    }
                ],
            )
        )
        assert ok["tool_results"][0]["success"] is True
        assert ok["tool_results"][0]["result"]["content"] == "status:P-42:active"

        # 非法参数在进入 MCP 子进程前由 JSON Schema 拦截。
        bad_params = await execute_node(
            AgentState(
                messages=[],
                tool_calls=[
                    {
                        "id": "call-2",
                        "tool": "mcp_demo_lookup_status",
                        "parameters": {"project_id": "P-42", "extra": 1},
                    }
                ],
            )
        )
        assert bad_params["tool_results"][0]["success"] is False

        # MCP 返回 isError 时透传清晰失败信息。
        failed = await execute_node(
            AgentState(
                messages=[],
                tool_calls=[{"id": "call-3", "tool": "mcp_demo_failing_read", "parameters": {}}],
            )
        )
        assert failed["tool_results"][0]["success"] is False
        assert "不可用" in failed["tool_results"][0]["error"]

        # 内部知识库只读 profile 下依然禁止调用外部 MCP 工具。
        blocked = await execute_node(
            AgentState(
                messages=[],
                tool_calls=[
                    {
                        "id": "call-4",
                        "tool": "mcp_demo_lookup_status",
                        "parameters": {"project_id": "P-42"},
                    }
                ],
            ),
            profile="knowledge",
        )
        assert blocked["tool_results"][0]["success"] is False
        assert "不允许" in blocked["tool_results"][0]["error"]
    finally:
        await close_mcp_tools()


async def test_mcp_allowed_tools_whitelist_filters_registered_tools(monkeypatch, tmp_path):
    server_script = tmp_path / "stub_mcp.py"
    server_script.write_text(STUB_SERVER, encoding="utf-8")
    monkeypatch.setattr(registry, "_tools", {})

    config = json.dumps(
        {
            "demo": {
                "command": sys.executable,
                "args": [str(server_script)],
                "allowed_tools": ["lookup_status", "delete_record"],
            }
        }
    )
    try:
        registered = await init_mcp_tools(config)
        # 即使白名单里写了 delete_record，也因 readOnlyHint=False 被拒绝。
        assert registered == ["mcp_demo_lookup_status"]
    finally:
        await close_mcp_tools()
