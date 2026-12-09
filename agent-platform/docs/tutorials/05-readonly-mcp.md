# 第05课：最小只读 MCP 外部工具接入

核对日期：2026-12-09。前置课程：[第01课](01-tool-registry.md)、[第02课](02-full-tool-call.md)。建议学习时长：35 分钟。

## 本课目标与场景

当项目需要连接外部数据源或团队内部只读查询服务时，为每个外部服务手写一套 HTTP 适配代码既重复又难维护。MCP（Model Context Protocol）把“发现工具”和“调用工具”标准化为统一协议。

本课重点回答：**MCP 应该接在架构的哪一层？如何防止外部 MCP 服务把危险的写入/删除工具混进本地助手？**

## 对照真实代码

打开 [mcp.py](../../src/tools/mcp.py)，搜索 `is_readonly_mcp_tool`、`StdioMCPClient`、`MCPReadOnlyTool` 与 `init_mcp_tools`；再对照 [config.py](../../src/config.py) 的 `parse_mcp_servers` 与 [main.py](../../src/api/main.py) 的 `lifespan`。

分层位置非常清晰：

```text
外部 MCP stdio 子进程 (JSON-RPC 2.0: initialize → tools/list → tools/call)
          │
          ▼  只读过滤（必须 annotations.readOnlyHint == True 且通过白名单）
   MCPReadOnlyTool(BaseTool)   ← 注册名：mcp_<server>_<tool>
          │
          ▼  register()
     ToolRegistry（与内置工具完全平级）
          │
          ▼
     execute_node（统一复用 JSON Schema 校验、profile/Skill 白名单、超时与字节预算）
```

关键安全设计：
1. **默认关闭**：`MCP_SERVERS` 为空时不启动任何外部进程。
2. **无 shell 执行**：`StdioMCPClient.connect` 使用 `asyncio.create_subprocess_exec`，避免命令注入。
3. **强制只读门槛**：`is_readonly_mcp_tool` 拒绝任何未显式声明 `annotations.readOnlyHint == True` 的工具——即使 `allowed_tools` 白名单里误写了可写工具也会被拦截。
4. **命名隔离**：统一加 `mcp_<server>_<tool>` 前缀，防止外部服务覆盖内置工具（如 `knowledge_search`）。
5. **复用现有防线**：包装成 `BaseTool` 注册后，`AGENT_PROFILE=knowledge`、Skill 白名单、`jsonschema` 严格校验与输出字节限制全部自动生效，零重复代码。

## 设计比较

- **方案一：在 `nodes.py` 里单独写一套 MCP 调用分支**。会复制参数校验、超时、权限过滤和错误处理逻辑（违背 DRY），也容易漏掉安全检查。
- **方案二：通过适配器 `MCPReadOnlyTool(BaseTool)` 桥接到 `ToolRegistry`（项目采用）**。遵循适配器模式与依赖倒置（SOLID），执行图无需知道工具来自本地 Python 还是外部 MCP 子进程；当前仅实现最小只读 stdio 协议，不引入重型 SDK 或可写授权体系（KISS / YAGNI）。

## 先预测，再实践

在 `agent-platform/` 下运行以下练习。它只调用纯函数 `is_readonly_mcp_tool` 和 `parse_mcp_servers`，不拉起任何子进程、不联网、不修改数据。

运行前先预测 4 个工具各自返回 `True` 还是 `False`：

```bash
.venv/bin/python - <<'PY'
from src.tools.mcp import is_readonly_mcp_tool

candidates = [
    {"name": "get_order", "annotations": {"readOnlyHint": True}},
    {"name": "delete_order", "annotations": {"readOnlyHint": False}},
    {"name": "mystery_tool"},
    {"name": "bad name!", "annotations": {"readOnlyHint": True}},
]
for spec in candidates:
    print(spec["name"], "-> no_whitelist:", is_readonly_mcp_tool(spec), "with_whitelist:", is_readonly_mcp_tool(spec, {"get_order", "delete_order"}))
PY
```

<details>
<summary>实践后查看参考结果与解释</summary>

- `get_order`：`True` / `True`（名称合法、显式标注只读、且在白名单内）。
- `delete_order`：`False` / `False`（即使出现在白名单中，`readOnlyHint` 为 `False` 仍被拒绝）。
- `mystery_tool`：`False` / `False`（未声明 `readOnlyHint: True`，按默认拒绝原则拦截）。
- `bad name!`：`False` / `False`（名称含空格和感叹号，未通过正则校验）。

</details>

## 独立练习

1. 运行端到端 MCP 单元测试：`.venv/bin/pytest tests/test_mcp.py -v`，观察真实 stdio 子进程如何完成 `initialize`、`tools/list`、`tools/call` 和退出清理。
2. 阅读 [test_mcp.py](../../tests/test_mcp.py) 中的 `STUB_SERVER`，说明如果外部 MCP 工具返回 `{"isError": True, "content": [...]}`，`MCPReadOnlyTool.execute` 会返回什么结构，是否会让整个对话进程崩溃？

## 验收与复习

完成标准：能清晰说明 MCP 接入在哪一层、为什么只读过滤与 `ToolRegistry` 复用能同时降低风险与代码复杂度，并能指出 MCP 子进程在应用关闭时由哪里负责清理（[main.py](../../src/api/main.py) `lifespan` 中的 `close_mcp_tools`）。完成后更新 [学习记录](PROGRESS.md)。
