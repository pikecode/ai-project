"""可控跨会话长期记忆存储、API CRUD 与提示词注入测试。"""

from langchain_core.messages import AIMessage, HumanMessage

from src.agent import skills as skills_module
from src.agent.memory import add_memory, build_memory_prompt
from src.agent.nodes import plan_node
from src.agent.state import AgentState
from src.agent.workflow import create_workflow_agent_graph


class CaptureLLM:
    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        self.prompts.append(messages[0].content)
        return self.reply


async def test_memories_api_crud_and_toggle(client):
    assert (await client.get("/memories")).json()["memories"] == []

    created = await client.post(
        "/memories",
        json={"category": "business", "content": "我的报价习惯按阶段付款，默认不含税。"},
    )
    assert created.status_code == 200
    mem = created.json()["memory"]
    assert mem["category_label"] == "业务口径"
    assert mem["enabled"] is True

    # 停用后不应再出现在提示词注入块中。
    toggled = await client.patch(f"/memories/{mem['id']}", json={"enabled": False})
    assert toggled.status_code == 200
    assert toggled.json()["memory"]["enabled"] is False
    block, count = build_memory_prompt()
    assert block == "" and count == 0

    # 重新启用并修改正文。
    edited = await client.patch(
        f"/memories/{mem['id']}",
        json={"enabled": True, "content": "报价习惯按 3 阶段付款。"},
    )
    assert edited.status_code == 200
    block, count = build_memory_prompt()
    assert count == 1 and "按 3 阶段付款" in block

    # 删除与 404 检查。
    assert (await client.delete(f"/memories/{mem['id']}")).status_code == 200
    assert (await client.delete(f"/memories/{mem['id']}")).status_code == 404


def test_build_memory_prompt_enforces_max_bytes_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "uploads"))
    for idx in range(15):
        add_memory(content=f"偏好条款第{idx}条：" + "详细业务口径说明" * 8, category="preference")
    block, count = build_memory_prompt(max_bytes=900)
    assert count >= 1
    assert count < 15
    assert len(block.encode("utf-8")) <= 900


async def test_memory_injected_into_plan_node_and_workflow_final_stage(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "uploads"))
    add_memory(content="我主要面向中国大陆独立开发者做咨询。", category="profile")

    llm = CaptureLLM(AIMessage(content="收到。"))
    res = await plan_node(
        AgentState(messages=[HumanMessage(content="你好")]),
        llm,
        profile="general",
    )
    assert res["memories_used"] == 1
    assert "中国大陆独立开发者" in llm.prompts[0]
    assert "绝不能覆盖知识库原文" in llm.prompts[0]

    # Workflow 最终审阅阶段同样自动注入已启用记忆。
    full_reply = "### 总体判断\n清晰\n### 风险\n无\n### 修改建议\n补充\n### 谈判核对清单\n核对"
    wf_llm = CaptureLLM(AIMessage(content=full_reply))
    spec = skills_module.get_agent("contract-review")
    wf = create_workflow_agent_graph(spec, llm_factory=lambda *args, **kwargs: wf_llm)
    wf_res = await wf.ainvoke(
        AgentState(messages=[HumanMessage(content="审阅协议")], agent_id="contract-review")
    )
    assert wf_res["memories_used"] == 1
    assert "中国大陆独立开发者" in wf_llm.prompts[-1]
