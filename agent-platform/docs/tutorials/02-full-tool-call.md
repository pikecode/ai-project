# 第02课：一次完整工具调用链

核对日期：2026-12-09。前置课程：[第01课](01-tool-registry.md)。建议学习时长：30 分钟。

## 本课目标与场景

用户提问“报销 800 元由谁审批”时，大模型本身并不持有公司制度，也不会直接操作磁盘或数据库。它只能输出“想调用哪个工具、传什么参数”；真正做权限检查、参数校验、超时控制和调用执行的是程序代码。

学完后应能回答：
1. 在一次工具调用循环中，`plan_node`、`execute_node`、`observe_node` 各自负责什么？
2. 为什么“模型可见的工具列表”和“执行时的权限检查”需要由同一份策略决定？
3. 工具参数错误、越权调用或结果过大时，程序如何处理，而不是直接崩溃或悄悄截断？

## 对照真实代码

打开 [graph.py](../../src/agent/graph.py) 搜索 `create_agent_graph` 与 `should_continue`，再打开 [nodes.py](../../src/agent/nodes.py) 搜索 `profile_policy`、`plan_node` 和 `execute_node`。

执行图的流转关系可以简化为：

```text
plan_node（给模型发消息 + 允许的工具描述）
   │
   ├─ 无 tool_calls → 写入 final_answer → 结束（END）
   └─ 有 tool_calls → execute_node（校验权限 + JSON Schema + 60 秒超时执行）
                         │
                         ▼
                      observe_node（检查 current_step < max_steps）
                         │
                         ├─ 未达上限 → 回到 plan_node（带 ToolMessage 再次推理）
                         └─ 已达上限 → 结束（END）
```

关注 [nodes.py](../../src/agent/nodes.py) 中 `execute_node` 的五道防线（简化展示）：

1. **权限白名单**：检查 `allowed` 集合（来自 `profile_policy` 或当前 Skill 清单），不在白名单内直接拒绝。
2. **存在性查找**：从 `registry`（或按库隔离的 `get_knowledge_tool`）查找工具对象，找不到报错。
3. **JSON Schema 严格校验**：构造 `{**tool.parameters, "additionalProperties": False}` 并用 `jsonschema.validate` 校验参数，拒绝多余字段和错误类型。
4. **超时隔离**：用 `asyncio.timeout(60)` 包裹执行，防止慢接口拖死整个会话。
5. **结果体积保护**：若 JSON 序列化后的字节数超过预算上限，不静默截断，而是返回明确的错误提示，引导模型缩小 `limit` 或 `top_k`。

## 设计比较

- **方案一：只在 `plan_node` 过滤传给模型的工具列表**。实现少几行代码，但如果模型幻觉出未提供的工具名，执行层就会被绕过。
- **方案二：同一份策略同时约束“可见列表”和“执行校验”（项目采用）**。在 `plan_node` 减少模型误选，在 `execute_node` 兜底拦截越权（纵深防御，SOLID 单一职责与 DRY 复用 `profile_policy`）。

## 先预测，再实践

在 `agent-platform/` 下运行以下练习。它只调用局部测试工具和 `execute_node`，不启动模型、不访问网络、不触碰正式数据库。

运行前请先写下三次调用各自 `success` 是 `True` 还是 `False`，以及原因：

```bash
.venv/bin/python - <<'PY'
import asyncio
from src.agent.nodes import execute_node
from src.agent.state import AgentState
from src.tools.base import BaseTool, registry

class EchoTool(BaseTool):
    name = "echo_demo"
    description = "演示工具"
    parameters = {
        "type": "object",
        "properties": {"count": {"type": "integer"}},
        "required": ["count"],
    }

    async def execute(self, count: int):
        return {"success": True, "doubled": count * 2}

async def main():
    old = dict(registry._tools)
    try:
        registry._tools = {"echo_demo": EchoTool()}
        c1 = await execute_node(
            AgentState(messages=[], tool_calls=[{"id": "1", "tool": "echo_demo", "parameters": {"count": 3}}]),
            profile="general",
        )
        c2 = await execute_node(
            AgentState(messages=[], tool_calls=[{"id": "2", "tool": "echo_demo", "parameters": {"count": 3, "extra": 1}}]),
            profile="general",
        )
        c3 = await execute_node(
            AgentState(messages=[], tool_calls=[{"id": "3", "tool": "echo_demo", "parameters": {"count": 3}}]),
            profile="knowledge",
        )
        for label, res in [("c1", c1), ("c2", c2), ("c3", c3)]:
            print(label, res["tool_results"][0]["success"], res["tool_results"][0].get("error"))
    finally:
        registry._tools = old

asyncio.run(main())
PY
```

<details>
<summary>实践后查看参考结果与解释</summary>

- `c1 True None`：在 `general` 模式下，工具存在且参数匹配 Schema，正常返回 `{"success": True, "doubled": 6}`。
- `c2 False ...Additional properties are not allowed...`：`execute_node` 追加了 `"additionalProperties": False`，多余字段 `extra` 在执行前即被拦截。
- `c3 False 当前助手不允许调用此工具`：`profile="knowledge"` 时 `profile_policy` 仅允许 `knowledge_search`，即使 `echo_demo` 已注册也会在执行前被拒绝。

</details>

## 独立练习

1. 把 `c1` 的 `count` 改成字符串 `"3"`，预测并验证是否会被拦截。
2. 阅读 [test_graph.py](../../tests/test_graph.py) 中的 `test_openai_compatible_client_with_real_graph`，用自己的话画出从 `plan` → `execute` → `observe` → `plan` 返回最终回答的 4 步消息顺序。

## 验收与复习

完成标准：能准确区分模型输出的工具请求与程序实际执行，能指出权限白名单、JSON Schema 校验与超时控制分别位于 `nodes.py` 的哪段逻辑，并在 [学习记录](PROGRESS.md) 记录预测与实测结果。
