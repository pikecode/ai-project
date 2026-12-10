# 第03课：编写一个最小原生工具

核对日期：2026-12-10。前置课程：[第01课](01-tool-registry.md)、[第02课](02-full-tool-call.md)。建议学习时长：35 分钟。

## 本课目标与场景

当通用问答无法满足确定性计算或本地受控查询（例如“按金额核算折扣”“只读查询数据库”）时，我们需要给助手新增一个原生工具。很多人初次写工具时，容易把异常直接抛给上层、忘记写严格的 JSON Schema，或让工具产生不可控的副作用。

学完后应能回答：
1. 一个合格的 `BaseTool` 必须定义哪 4 个核心要素（`name`、`description`、`parameters`、`execute`）？
2. 为什么工具返回值统一约定为带 `success` 键的 `dict`，且在 `execute` 内把预期业务错误转为 `{"success": False, "error": ...}`？
3. 新增工具时，如何同时覆盖成功路径、参数非法路径和权限拒绝路径的测试？

## 对照真实代码

打开 [base.py](../../src/tools/base.py) 搜索 `class BaseTool`，再对照两个风格鲜明的真实工具：
- 极简示例：[weather.py](../../src/tools/weather.py) 中的 `WeatherTool` 与 `init_weather_tool`。
- 受控只读示例：[sql.py](../../src/tools/sql.py) 中的 `SQLQueryTool`（参数上下界校验 + 只读事务 + 超时控制）。

`BaseTool` 约定非常克制：

```python
class BaseTool(ABC):
    name: str
    description: str
    parameters: dict

    @abstractmethod
    async def execute(self, **kwargs) -> Any:
        ...
```

调用方 [nodes.py](../../src/agent/nodes.py) 中的 `execute_node` 对所有工具施加三项硬约束：
1. 执行前自动将 `parameters` 加上 `"additionalProperties": False` 做 `jsonschema.validate`；
2. 要求 `execute` 必须返回 `dict`（否则报 `TypeError("Tool returned an invalid result")`）；
3. 若返回结果序列化后的 UTF-8 字节数超过上下文预算阈值，会拒收大结果并提示模型缩小查询。

因此，写新工具时**不需要在工具内部重复手写额外字段过滤或超时框架**，只需把 Schema 写准确、在 `execute` 中做业务规则检查并返回紧凑的 `dict`。

## 设计比较

- **方案一：在 `execute` 里把参数定义为宽泛的 `{"type": "string"}`，靠自然语言提示约束模型**。实现省事，但本地小模型容易传错类型、越界数值或编造额外字段，导致运行时才出错。
- **方案二：用明确的 JSON Schema 约束类型/范围/必填项 + `execute` 内做业务边界保护（项目采用）**。遵循单一职责与防错优先（SOLID / KISS），非法调用在进入业务逻辑前就被 `execute_node` 拦截；不引入复杂第三方工具框架（YAGNI），且与 MCP 适配器共享同一套 `BaseTool` 契约（DRY）。

## 先预测，再实践

在 `agent-platform/` 下运行以下练习。我们定义一个**零外部依赖**的局部工具 `DiscountTool`（按原价和折扣率计算折后价），并经由真实 `execute_node` 走完整校验链，不触碰正式数据库和网络。

运行前先预测 4 次调用的 `(success, 关键结果或错误)`：

```bash
.venv/bin/python - <<'PY'
import asyncio
from src.agent.nodes import execute_node
from src.agent.state import AgentState
from src.tools.base import BaseTool, registry

class DiscountTool(BaseTool):
    name = "calc_discount"
    description = "计算折后金额（仅做纯数学计算，无副作用）"
    parameters = {
        "type": "object",
        "properties": {
            "amount": {"type": "number", "minimum": 0},
            "rate": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
        },
        "required": ["amount", "rate"],
    }

    async def execute(self, amount: float, rate: float) -> dict:
        return {"success": True, "final_amount": round(amount * rate, 2)}

async def main():
    old = dict(registry._tools)
    try:
        registry._tools = {"calc_discount": DiscountTool()}
        cases = [
            ("正常计算", "general", {"amount": 1000, "rate": 0.85}),
            ("折扣越界", "general", {"amount": 1000, "rate": 1.5}),
            ("多余字段", "general", {"amount": 1000, "rate": 0.9, "currency": "CNY"}),
            ("只读知识库拦截", "knowledge", {"amount": 1000, "rate": 0.85}),
        ]
        for label, profile, params in cases:
            res = await execute_node(
                AgentState(messages=[], tool_calls=[{"id": label, "tool": "calc_discount", "parameters": params}]),
                profile=profile,
            )
            item = res["tool_results"][0]
            print(label, "->", item["success"], item["result"].get("final_amount"), item.get("error"))
    finally:
        registry._tools = old

asyncio.run(main())
PY
```

<details>
<summary>实践后查看参考结果与解释</summary>

- `正常计算 -> True 850.0 None`：参数完全符合 Schema，在 `general` 下顺利返回 `850.0`。
- `折扣越界 -> False None 1.5 is greater than the maximum of 1...`：`rate` 超出 `maximum: 1`，在进入 `execute` 之前被 `jsonschema` 拦截。
- `多余字段 -> False None Additional properties are not allowed...`：`execute_node` 强制 `additionalProperties: False`，未声明的 `currency` 被拦截。
- `只读知识库拦截 -> False None 当前助手不允许调用此工具`：`profile="knowledge"` 只放行 `knowledge_search`，新注册的原生工具不会意外绕过权限边界。

</details>

## 独立练习

1. 给 `DiscountTool` 增加一个可选整数参数 `precision`（允许 `0` 到 `2`，默认 `2`），并在 `execute` 中按该精度保留小数。先写预测，再测试 `precision=0` 和 `precision=5`。
2. 刻意让 `execute` 返回一个字符串 `"850.0"` 而非 `dict`，观察 `execute_node` 会返回什么错误，解释为什么框架要求返回值必须是 `dict`。
3. 对照 [test_tools.py](../../tests/test_tools.py)，说明如果要把一个新工具正式接入平台，除了工具文件本身，还需要把初始化函数挂到 [main.py](../../src/api/main.py) 的哪个位置？

## 验收与复习

完成标准：能不看正文独立写出一个无外部依赖的 `BaseTool` 子类，包含严格 JSON Schema 与 `dict` 返回结构，并能自行设计“成功 + Schema 拦截 + 权限拦截”三类测试用例。完成后更新 [学习记录](PROGRESS.md)。
