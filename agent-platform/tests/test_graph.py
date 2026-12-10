import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from src.agent import graph as graph_module
from src.agent.context import ContextLimitError
from src.agent.nodes import create_llm, execute_node, plan_node
from src.agent.quote_review import create_quote_review_graph
from src.agent.state import AgentState
from src.tools.base import BaseTool, registry


class FakeLLM:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.messages = []
        self.schemas = None

    def bind_tools(self, schemas):
        self.schemas = schemas
        return self

    async def ainvoke(self, messages):
        self.messages.append(messages)
        return next(self.replies)


class SampleTool(BaseTool):
    name = "sample"
    description = "sample"
    parameters = {
        "type": "object",
        "properties": {"value": {"type": "integer"}},
        "required": ["value"],
    }

    async def execute(self, value):
        return {"success": True, "rows": [{"value": value}]}


class WebSearchTestTool(BaseTool):
    name = "web_search"
    description = "search"
    parameters = {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
    }

    async def execute(self, query):
        return {"success": True}


async def test_real_graph_calls_native_tool_then_answers(monkeypatch):
    monkeypatch.setattr(registry, "_tools", {"sample": SampleTool()})
    llm = FakeLLM(
        [
            AIMessage(
                content="", tool_calls=[{"id": "call-1", "name": "sample", "args": {"value": 42}}]
            ),
            AIMessage(content="结果是42"),
        ]
    )
    monkeypatch.setattr(graph_module, "create_llm", lambda *args: llm)
    result = await graph_module.create_agent_graph().ainvoke(
        AgentState(messages=[HumanMessage(content="测试")])
    )
    assert result["final_answer"] == "结果是42"
    assert result["current_step"] == 2
    assert isinstance(llm.messages[-1][-1], ToolMessage)
    assert llm.messages[-1][-1].tool_call_id == "call-1"
    assert '"value": 42' in llm.messages[-1][-1].content
    assert llm.schemas[0]["function"]["name"] == "sample"


async def test_final_answer_does_not_execute_tool_node(monkeypatch):
    llm = FakeLLM([AIMessage(content="你好")])
    monkeypatch.setattr(graph_module, "create_llm", lambda *args: llm)
    result = await graph_module.create_agent_graph().ainvoke(
        AgentState(messages=[HumanMessage(content="你好")])
    )
    assert result["final_answer"] == "你好"
    assert result["tool_results"] == []
    assert len(result["messages"]) == 2


async def test_skill_loads_instructions_and_limits_tools_to_web_search(monkeypatch):
    monkeypatch.setattr(
        registry, "_tools", {"weather": SampleTool(), "web_search": WebSearchTestTool()}
    )
    llm = FakeLLM([AIMessage(content="已按 Skill 完成")])
    result = await plan_node(
        AgentState(
            messages=[HumanMessage(content="评估项目")], skill_id="ai-product-due-diligence"
        ),
        llm,
    )
    assert result["final_answer"] == "已按 Skill 完成"
    assert [tool["function"]["name"] for tool in llm.schemas] == ["web_search"]
    system_prompt = llm.messages[0][0].content
    assert "AI 产品立项尽调" in system_prompt
    assert "最小验证实验" in system_prompt


async def test_skill_mode_under_knowledge_profile_avoids_conflicting_prompt(monkeypatch):
    monkeypatch.setattr(
        registry, "_tools", {"weather": SampleTool(), "web_search": WebSearchTestTool()}
    )
    llm = FakeLLM([AIMessage(content="已完成外部调研结论")])
    result = await plan_node(
        AgentState(
            messages=[HumanMessage(content="评估产品")], skill_id="ai-product-due-diligence"
        ),
        llm,
        profile="knowledge",
    )
    assert result["final_answer"] == "已完成外部调研结论"
    assert [tool["function"]["name"] for tool in llm.schemas] == ["web_search"]
    system_prompt = llm.messages[0][0].content
    assert "AI 产品立项尽调" in system_prompt
    assert "内部流程与资料问答助手" not in system_prompt


async def test_skill_mode_counts_skill_prompt_against_context_budget(monkeypatch):
    monkeypatch.setattr(registry, "_tools", {"web_search": WebSearchTestTool()})
    monkeypatch.setenv("CONTEXT_TOKENS", "4096")
    llm = FakeLLM([AIMessage(content="不会执行")])
    with pytest.raises(ContextLimitError):
        await plan_node(
            AgentState(
                messages=[HumanMessage(content="评估项目")],
                skill_id="ai-product-due-diligence",
            ),
            llm,
        )


async def test_quote_review_agent_runs_two_distinct_stages(monkeypatch):
    full_review = (
        "### 总体判断\n范围基本清楚，但付款和修改约定存在缺口。\n"
        "### 缺失/风险项\n缺少修改次数与验收标准。\n"
        "### 针对性占位条款建议\n建议明确 [N] 轮修改及分阶段付款条款。\n"
        "### 发送前核对清单\n发送前人工核对总价与交付范围。"
    )
    llm = FakeLLM(
        [
            AIMessage(content="范围：5 页官网；付款：验收后；缺少修改次数。"),
            AIMessage(content=full_review),
        ]
    )
    monkeypatch.setattr("src.agent.quote_review.create_llm", lambda *args: llm)
    workflow = create_quote_review_graph()
    result = await workflow.ainvoke(
        AgentState(messages=[HumanMessage(content="审阅我的报价")], agent_id="quote-review")
    )
    assert result["review_notes"].startswith("范围：")
    assert result["final_answer"] == full_review
    assert result["current_step"] == 2
    assert result["verification"]["passed"] is True
    assert result["verification"]["revisions"] == 0


@pytest.mark.parametrize(
    "replies",
    [
        [AIMessage(content="拆解截断", response_metadata={"finish_reason": "length"})],
        [
            AIMessage(content="拆解完成"),
            AIMessage(content="审阅截断", response_metadata={"finish_reason": "length"}),
        ],
    ],
)
async def test_quote_review_rejects_truncated_model_output(monkeypatch, replies):
    llm = FakeLLM(replies)
    monkeypatch.setattr("src.agent.quote_review.create_llm", lambda *args: llm)
    workflow = create_quote_review_graph()
    with pytest.raises(ContextLimitError):
        await workflow.ainvoke(
            AgentState(messages=[HumanMessage(content="审阅我的报价")], agent_id="quote-review")
        )


async def test_quote_review_checks_budget_after_attaching_review_notes(monkeypatch):
    monkeypatch.setenv("CONTEXT_TOKENS", "4096")
    llm = FakeLLM([AIMessage(content="拆解" * 1500), AIMessage(content="不会到达")])
    monkeypatch.setattr("src.agent.quote_review.create_llm", lambda *args: llm)
    workflow = create_quote_review_graph()
    with pytest.raises(ContextLimitError):
        await workflow.ainvoke(
            AgentState(messages=[HumanMessage(content="审阅我的报价")], agent_id="quote-review")
        )


@pytest.mark.parametrize(
    "reply",
    [
        AIMessage(content=""),
        AIMessage(content="未完成的回答", response_metadata={"finish_reason": "length"}),
        AIMessage(
            content="",
            invalid_tool_calls=[
                {"name": "sample", "args": "{", "id": "invalid", "error": "bad json"}
            ],
        ),
    ],
)
async def test_invalid_model_response_is_reported(reply):
    with pytest.raises(ValueError):
        await plan_node(AgentState(messages=[]), FakeLLM([reply]))


@pytest.mark.parametrize("parameters", [{"value": "bad"}, {"value": 1, "extra": True}, {}])
async def test_tool_parameters_are_validated_before_execution(monkeypatch, parameters):
    monkeypatch.setattr(registry, "_tools", {"sample": SampleTool()})
    result = await execute_node(
        AgentState(
            messages=[], tool_calls=[{"tool": "sample", "id": "call-2", "parameters": parameters}]
        )
    )
    assert not result["tool_results"][0]["success"]
    assert result["messages"][0].tool_call_id == "call-2"


async def test_openai_compatible_client_with_real_graph(monkeypatch):
    import json

    import httpx
    from langchain_openai import ChatOpenAI

    payloads = []
    monkeypatch.setattr(registry, "_tools", {"sample": SampleTool()})

    def respond(request):
        payloads.append(json.loads(request.content))
        message = {"role": "assistant", "content": "原生调用成功"}
        if len(payloads) == 1:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "native-1",
                        "type": "function",
                        "function": {"name": "sample", "arguments": '{"value":42}'},
                    }
                ],
            }
        return httpx.Response(
            200,
            json={
                "id": "chat-test",
                "object": "chat.completion",
                "created": 0,
                "model": "test",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if len(payloads) == 1 else "stop",
                    }
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        llm = ChatOpenAI(
            model="test", api_key="test", base_url="http://mock/v1", http_async_client=client
        )
        monkeypatch.setattr(graph_module, "create_llm", lambda *args: llm)
        result = await graph_module.create_agent_graph().ainvoke(
            AgentState(messages=[HumanMessage(content="测试")])
        )
    assert result["final_answer"] == "原生调用成功"
    assert payloads[0]["tools"][0]["function"]["name"] == "sample"
    assert payloads[1]["messages"][-1]["role"] == "tool"
    assert payloads[1]["messages"][-1]["tool_call_id"] == "native-1"


def test_create_llm_respects_and_validates_llm_timeout(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT", "180")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "none")
    llm = create_llm()
    assert llm.request_timeout == 180
    assert llm.extra_body == {"reasoning_effort": "none"}

    monkeypatch.setenv("LLM_TIMEOUT", "5")
    with pytest.raises(ValueError, match="LLM_TIMEOUT"):
        create_llm()

    monkeypatch.setenv("LLM_TIMEOUT", "120")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "invalid")
    with pytest.raises(ValueError, match="LLM_REASONING_EFFORT"):
        create_llm()
