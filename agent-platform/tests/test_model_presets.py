"""页面级模型预设管理、密钥脱敏、连通测试与按请求模型切换测试。"""

import httpx
from langchain_core.messages import AIMessage, HumanMessage

from src.agent import graph as graph_module
from src.agent import skills as skills_module
from src.agent.model_presets import resolve_preset_target
from src.agent.state import AgentState
from src.agent.workflow import create_workflow_agent_graph


class TagLLM:
    def __init__(self, tag):
        self.tag = tag

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        return AIMessage(content=f"reply-from:{self.tag}")


async def test_model_presets_crud_never_leaks_api_key_and_preserves_key_on_update(client):
    initial = await client.get("/models/presets")
    assert initial.status_code == 200
    assert initial.json()["presets"][0]["id"] == "default"
    assert initial.json()["presets"][0]["builtin"] is True

    # 创建外部模型预设，响应绝不泄露明文密钥。
    created = await client.post(
        "/models/presets",
        json={
            "id": "deepseek-v3",
            "label": "DeepSeek V3",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-super-secret-value-9988",
            "output_tokens": 4096,
        },
    )
    assert created.status_code == 200
    assert "sk-super-secret-value-9988" not in created.text
    preset = created.json()["preset"]
    assert preset["has_api_key"] is True
    assert preset["api_key_masked"] == "sk-***9988"

    # 更新显示名时不传 api_key，应自动保留原密钥。
    updated = await client.post(
        "/models/presets",
        json={
            "id": "deepseek-v3",
            "label": "DeepSeek V3 强推理",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "",
            "output_tokens": 4096,
        },
    )
    assert updated.status_code == 200
    assert "sk-super-secret-value-9988" not in updated.text
    resolved_target, _ = resolve_preset_target("deepseek-v3")
    assert resolved_target.api_key == "sk-super-secret-value-9988"

    # 默认预设不可删除，未知预设请求 /chat 返回 422。
    assert (await client.delete("/models/presets/default")).status_code == 400
    assert (
        await client.post("/chat", json={"message": "hi", "model_preset_id": "nonexistent"})
    ).status_code == 422

    # 删除自定义预设。
    deleted = await client.delete("/models/presets/deepseek-v3")
    assert deleted.status_code == 200
    assert [p["id"] for p in deleted.json()["presets"]] == ["default"]


async def test_model_preset_routes_general_graph_and_workflow_agent(client, monkeypatch):
    await client.post(
        "/models/presets",
        json={
            "id": "cloud-pro",
            "label": "Cloud Pro",
            "base_url": "https://api.example.com/v1",
            "model": "pro-model-x",
            "api_key": "sk-pro-secret-1234",
            "output_tokens": 4096,
        },
    )

    seen_models = []

    def fake_create_llm(base_url, model, api_key=None, output_tokens=None, **kwargs):
        seen_models.append((model, api_key))
        return TagLLM(model)

    monkeypatch.setattr(graph_module, "create_llm", fake_create_llm)
    general_graph = graph_module.create_agent_graph("http://localhost:11434/v1", "local-4b")
    res = await general_graph.ainvoke(
        AgentState(messages=[HumanMessage(content="你好")], model_preset_id="cloud-pro")
    )
    assert res["final_answer"] == "reply-from:pro-model-x"
    assert ("pro-model-x", "sk-pro-secret-1234") in seen_models

    # 多阶段 Workflow Agent 同样按请求动态切换到所选预设模型。
    contract_spec = skills_module.get_agent("contract-review")
    full_reply = "### 总体判断\n高风险\n### 风险\n解约\n### 修改建议\n补充\n### 谈判核对清单\n核对"

    class WorkflowTagLLM:
        def __init__(self, model):
            self.model = model

        async def ainvoke(self, messages):
            return AIMessage(content=f"{full_reply}\nmodel={self.model}")

    wf = create_workflow_agent_graph(
        contract_spec,
        llm_factory=lambda base_url, model, **kwargs: WorkflowTagLLM(model),
    )
    wf_res = await wf.ainvoke(
        AgentState(
            messages=[HumanMessage(content="审阅合同")],
            agent_id="contract-review",
            model_preset_id="cloud-pro",
        )
    )
    assert "model=pro-model-x" in wf_res["final_answer"]


async def test_model_preset_connectivity_test_endpoint(client, monkeypatch):
    await client.post(
        "/models/presets",
        json={
            "id": "ping-model",
            "label": "Ping Model",
            "base_url": "https://api.example.com/v1",
            "model": "demo-model",
            "api_key": "sk-ping-secret-0000",
        },
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer sk-ping-secret-0000"
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: orig_client(transport=httpx.MockTransport(handler)),
    )
    resp = await client.post("/models/presets/ping-model/test")
    assert resp.status_code == 200
    assert "sk-ping-secret-0000" not in resp.text
    assert resp.json()["ok"] is True
    assert "demo-model" in resp.json()["detail"]
