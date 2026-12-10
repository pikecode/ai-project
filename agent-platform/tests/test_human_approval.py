"""高风险工具人工审批（Human-in-the-Loop）中断与恢复测试。"""

import json

from langchain_core.messages import AIMessage, HumanMessage

from src.agent import graph as graph_module
from src.agent.approval import describe_pending_calls
from src.agent.state import AgentState
from src.api import main
from src.tools.base import BaseTool, registry


class FakeLLM:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.messages = []

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        self.messages.append(messages)
        return next(self.replies)


class SpyWriteFileTool(BaseTool):
    name = "write_file"
    description = "write file"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    }

    def __init__(self):
        self.calls = []

    async def execute(self, path, content):
        self.calls.append((path, content))
        return {"success": True, "path": path}


def test_describe_pending_calls_masks_sensitive_parameters():
    items = describe_pending_calls(
        [
            {
                "id": "c1",
                "tool": "http_request",
                "parameters": {
                    "url": "https://example.com/hook",
                    "headers": {"Authorization": "Bearer secret-token", "X-Test": "ok"},
                    "api_key": "sk-123456",
                },
            }
        ]
    )
    assert items[0]["label"] == "发起外部 HTTP 请求"
    assert items[0]["parameters"]["headers"]["Authorization"] == "***"
    assert items[0]["parameters"]["headers"]["X-Test"] == "ok"
    assert items[0]["parameters"]["api_key"] == "***"


async def test_high_risk_tool_pauses_graph_and_resumes_on_approve(monkeypatch):
    spy = SpyWriteFileTool()
    monkeypatch.setattr(registry, "_tools", {"write_file": spy})
    llm = FakeLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-write-1",
                        "name": "write_file",
                        "args": {"path": "report.md", "content": "hi"},
                    }
                ],
            ),
            AIMessage(content="已写入 report.md。"),
        ]
    )
    monkeypatch.setattr(graph_module, "create_llm", lambda *args: llm)
    workflow = graph_module.create_agent_graph()

    paused = await workflow.ainvoke(
        AgentState(
            messages=[HumanMessage(content="保存报告")],
            require_approval=True,
        )
    )
    assert spy.calls == []
    assert paused["final_answer"] is None
    assert paused["pending_approval_calls"][0]["tool"] == "write_file"

    resumed_state = AgentState(
        messages=paused["messages"],
        current_step=paused["current_step"],
        tool_calls=paused["pending_approval_calls"],
        require_approval=True,
        approval_decision="approved",
    )
    done = await workflow.ainvoke(resumed_state)
    assert spy.calls == [("report.md", "hi")]
    assert done["final_answer"] == "已写入 report.md。"


async def test_high_risk_tool_does_not_execute_when_rejected(monkeypatch):
    spy = SpyWriteFileTool()
    monkeypatch.setattr(registry, "_tools", {"write_file": spy})
    llm = FakeLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-write-2",
                        "name": "write_file",
                        "args": {"path": "secret.txt", "content": "x"},
                    }
                ],
            ),
            AIMessage(content="好的，已取消写入文件。"),
        ]
    )
    monkeypatch.setattr(graph_module, "create_llm", lambda *args: llm)
    workflow = graph_module.create_agent_graph()

    paused = await workflow.ainvoke(
        AgentState(
            messages=[HumanMessage(content="写入 secret.txt")],
            require_approval=True,
        )
    )
    assert spy.calls == []

    resumed_state = AgentState(
        messages=paused["messages"],
        current_step=paused["current_step"],
        tool_calls=paused["pending_approval_calls"],
        require_approval=True,
        approval_decision="rejected",
        approval_reason="文件路径不对",
    )
    done = await workflow.ainvoke(resumed_state)
    assert spy.calls == []
    assert done["final_answer"] == "好的，已取消写入文件。"
    assert "文件路径不对" in llm.messages[-1][-1].content


async def test_api_chat_approval_stream_approve_and_single_use(client, monkeypatch):
    spy = SpyWriteFileTool()
    monkeypatch.setattr(registry, "_tools", {"write_file": spy})
    llm = FakeLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-api-1",
                        "name": "write_file",
                        "args": {"path": "out.md", "content": "hello"},
                    }
                ],
            ),
            AIMessage(content="写入成功。"),
        ]
    )
    monkeypatch.setattr(graph_module, "create_llm", lambda *args: llm)
    monkeypatch.setattr(main, "graph", graph_module.create_agent_graph())

    stream_resp = await client.post("/chat/stream", json={"message": "写文件 out.md"})
    assert stream_resp.status_code == 200
    events = [
        json.loads(line[6:]) for line in stream_resp.text.splitlines() if line.startswith("data: ")
    ]
    approval_event = next(e for e in events if e["type"] == "approval_required")
    assert approval_event["tools"][0]["tool"] == "write_file"
    assert spy.calls == []

    approve_resp = await client.post(
        "/chat/approve/stream",
        json={"approval_id": approval_event["approval_id"], "decision": "approved"},
    )
    assert approve_resp.status_code == 200
    resumed_events = [
        json.loads(line[6:]) for line in approve_resp.text.splitlines() if line.startswith("data: ")
    ]
    done_event = next(e for e in resumed_events if e["type"] == "done")
    assert done_event["response"] == "写入成功。"
    assert done_event["trace"]["approvals"][0]["decision"] == "approved"
    assert done_event["trace"]["approvals"][0]["tools"] == ["write_file"]
    assert spy.calls == [("out.md", "hello")]

    # 同一个 approval_id 只能消费一次，重复提交返回 404。
    reuse = await client.post(
        "/chat/approve",
        json={"approval_id": approval_event["approval_id"], "decision": "approved"},
    )
    assert reuse.status_code == 404


async def test_api_chat_json_approval_and_reject_path(client, monkeypatch):
    spy = SpyWriteFileTool()
    monkeypatch.setattr(registry, "_tools", {"write_file": spy})
    llm = FakeLLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-api-2",
                        "name": "write_file",
                        "args": {"path": "skip.md", "content": "nope"},
                    }
                ],
            ),
            AIMessage(content="已按您的要求取消写入。"),
        ]
    )
    monkeypatch.setattr(graph_module, "create_llm", lambda *args: llm)
    monkeypatch.setattr(main, "graph", graph_module.create_agent_graph())

    first = await client.post("/chat", json={"message": "写 skip.md"})
    assert first.status_code == 202
    payload = first.json()
    assert payload["type"] == "approval_required"
    assert spy.calls == []

    second = await client.post(
        "/chat/approve",
        json={"approval_id": payload["approval_id"], "decision": "rejected"},
    )
    assert second.status_code == 200
    data = second.json()
    assert data["response"] == "已按您的要求取消写入。"
    assert data["trace"]["approvals"][0]["decision"] == "rejected"
    assert spy.calls == []
