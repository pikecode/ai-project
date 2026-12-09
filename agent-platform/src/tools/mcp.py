"""最小只读 MCP stdio 客户端：仅接入声明 readOnlyHint=true 的外部工具。"""

import asyncio
import json
import re
from typing import Any

from src.config import parse_mcp_servers
from src.tools.base import BaseTool, registry

_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_active_clients: list["StdioMCPClient"] = []


def is_readonly_mcp_tool(tool_spec: dict, allowed_tools: set[str] | None = None) -> bool:
    """只接受显式标注只读且名称合法的 MCP 工具。"""
    if not isinstance(tool_spec, dict):
        return False
    name = tool_spec.get("name")
    if not isinstance(name, str) or not _TOOL_NAME_RE.fullmatch(name):
        return False
    if allowed_tools is not None and name not in allowed_tools:
        return False
    annotations = tool_spec.get("annotations")
    return isinstance(annotations, dict) and annotations.get("readOnlyHint") is True


def normalize_input_schema(schema: Any) -> dict:
    """确保注册到 ToolRegistry 的参数模式为合法 JSON Schema 对象。"""
    if isinstance(schema, dict) and schema.get("type") == "object":
        return {
            "type": "object",
            "properties": (
                schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
            ),
            **(
                {"required": schema["required"]} if isinstance(schema.get("required"), list) else {}
            ),
        }
    return {"type": "object", "properties": {}}


class StdioMCPClient:
    """基于标准 JSON-RPC 2.0 NDJSON 的最小 MCP stdio 客户端。"""

    def __init__(self, server_name: str, command: str, args: list[str], timeout: float = 20.0):
        self.server_name = server_name
        self.command = command
        self.args = list(args)
        self.timeout = timeout
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._next_id = 0

    async def connect(self) -> None:
        self._process = await asyncio.create_subprocess_exec(
            self.command,
            *self.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "agent-platform", "version": "0.1.0"},
            },
        )
        await self._notify("notifications/initialized", {})

    async def _write_message(self, payload: dict) -> None:
        if self._process is None or self._process.stdin is None:
            raise RuntimeError("MCP 客户端尚未连接")
        encoded = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._process.stdin.write(encoded)
        await self._process.stdin.drain()

    async def _notify(self, method: str, params: dict) -> None:
        async with self._lock:
            await self._write_message({"jsonrpc": "2.0", "method": method, "params": params})

    async def _request(self, method: str, params: dict) -> dict:
        async with self._lock:
            if self._process is None or self._process.stdout is None:
                raise RuntimeError("MCP 客户端尚未连接")
            self._next_id += 1
            request_id = self._next_id
            await self._write_message(
                {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
            )
            async with asyncio.timeout(self.timeout):
                while True:
                    line = await self._process.stdout.readline()
                    if not line:
                        raise RuntimeError(f"MCP 服务 {self.server_name} 连接已关闭")
                    raw = line.decode("utf-8", errors="replace").strip()
                    if not raw:
                        continue
                    message = json.loads(raw)
                    if message.get("id") != request_id:
                        continue
                    if "error" in message:
                        detail = message["error"]
                        text = (
                            detail.get("message", str(detail))
                            if isinstance(detail, dict)
                            else str(detail)
                        )
                        raise RuntimeError(f"MCP 错误：{text}")
                    result = message.get("result")
                    if not isinstance(result, dict):
                        raise RuntimeError("MCP 服务返回了无效结果")
                    return result

    async def list_tools(self) -> list[dict]:
        result = await self._request("tools/list", {})
        tools = result.get("tools", [])
        return tools if isinstance(tools, list) else []

    async def call_tool(self, tool_name: str, arguments: dict) -> dict:
        return await self._request("tools/call", {"name": tool_name, "arguments": arguments})

    async def close(self) -> None:
        process = self._process
        self._process = None
        if process is None:
            return
        if process.stdin is not None and not process.stdin.is_closing():
            process.stdin.close()
        if process.returncode is None:
            process.terminate()
            try:
                async with asyncio.timeout(3):
                    await process.wait()
            except TimeoutError:
                process.kill()
                await process.wait()


class MCPReadOnlyTool(BaseTool):
    """把只读 MCP 工具包装为标准 BaseTool，复用统一参数校验与权限体系。"""

    def __init__(self, client: StdioMCPClient, tool_spec: dict):
        self._client = client
        self._remote_name = tool_spec["name"]
        self.name = f"mcp_{client.server_name}_{self._remote_name}"
        raw_desc = str(tool_spec.get("description") or f"Read-only MCP tool {self._remote_name}")
        self.description = f"[MCP 只读:{client.server_name}] {raw_desc}"
        self.parameters = normalize_input_schema(tool_spec.get("inputSchema"))

    async def execute(self, **kwargs) -> dict[str, Any]:
        try:
            result = await self._client.call_tool(self._remote_name, kwargs)
            if result.get("isError"):
                content = _extract_text(result.get("content", []))
                return {"success": False, "error": content or "MCP 工具执行失败"}
            raw_content = result.get("content", [])
            return {
                "success": True,
                "server": self._client.server_name,
                "tool": self._remote_name,
                "content": _extract_text(raw_content),
                "raw_content": raw_content,
            }
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return {"success": False, "error": str(exc)[:500] or "MCP 工具调用失败"}


def _extract_text(content: Any) -> str:
    if not isinstance(content, list):
        return str(content)
    parts = []
    for item in content:
        if (
            isinstance(item, dict)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        ):
            parts.append(item["text"])
        else:
            parts.append(json.dumps(item, ensure_ascii=False, default=str))
    return "\n".join(parts)


async def init_mcp_tools(raw_config: str) -> list[str]:
    """根据 MCP_SERVERS 启动只读 MCP 服务并注册白名单工具。"""
    servers = parse_mcp_servers(raw_config)
    registered: list[str] = []
    started: list[StdioMCPClient] = []
    try:
        for server_name, spec in servers.items():
            client = StdioMCPClient(
                server_name=server_name,
                command=spec["command"],
                args=spec["args"],
                timeout=spec["timeout"],
            )
            await client.connect()
            started.append(client)
            for tool_spec in await client.list_tools():
                if not is_readonly_mcp_tool(tool_spec, spec["allowed_tools"]):
                    continue
                wrapped = MCPReadOnlyTool(client, tool_spec)
                registry.register(wrapped)
                registered.append(wrapped.name)
    except Exception:
        for client in started:
            await client.close()
        raise
    _active_clients.extend(started)
    return registered


async def close_mcp_tools() -> None:
    """关闭所有活动 MCP 子进程。"""
    clients = list(_active_clients)
    _active_clients.clear()
    for client in clients:
        await client.close()
