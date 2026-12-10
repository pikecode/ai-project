"""按模式多模型路由与脱敏配置测试。"""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agent import graph as graph_module
from src.agent import quote_review as quote_review_module
from src.agent.state import AgentState
from src.config import Config, resolve_llm_target


class FakeModel:
    def __init__(self, tag):
        self.tag = tag

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        return AIMessage(content=f"from:{self.tag}")


def test_resolve_llm_target_priority_and_api_key_env(monkeypatch):
    routes = {
        "profile:general": {"model": "general-model"},
        "skill:project-research": {
            "model": "research-model",
            "base_url": "https://api.example.com/v1",
            "api_key_env": "TEST_ROUTE_API_KEY",
            "output_tokens": 2048,
        },
        "agent:quote-review": {"model": "quote-model"},
    }
    monkeypatch.setenv("MODE_LLM_ROUTES", json.dumps(routes))
    monkeypatch.setenv("TEST_ROUTE_API_KEY", "secret-token-value")

    cfg = Config.from_env()
    skill_target = resolve_llm_target(cfg, skill_id="project-research", profile="general")
    assert skill_target.model == "research-model"
    assert skill_target.base_url == "https://api.example.com/v1"
    assert skill_target.api_key == "secret-token-value"
    assert skill_target.output_tokens == 2048
    assert skill_target.routed is True

    agent_target = resolve_llm_target(cfg, agent_id="quote-review", profile="general")
    assert agent_target.model == "quote-model"
    assert agent_target.routed is True

    profile_target = resolve_llm_target(cfg, profile="general")
    assert profile_target.model == "general-model"
    assert profile_target.routed is True


def test_invalid_mode_llm_routes_are_rejected(monkeypatch):
    monkeypatch.setenv("MODE_LLM_ROUTES", "not-json")
    with pytest.raises(ValueError, match="JSON"):
        resolve_llm_target()

    monkeypatch.setenv(
        "MODE_LLM_ROUTES", json.dumps({"agent:quote-review": {"base_url": "file:///etc/passwd"}})
    )
    with pytest.raises(ValueError, match="http/https"):
        resolve_llm_target(agent_id="quote-review")

    monkeypatch.setenv(
        "MODE_LLM_ROUTES",
        json.dumps({"agent:quote-review": {"model": "m", "api_key_env": "MISSING_KEY_VAR"}}),
    )
    with pytest.raises(ValueError, match="MISSING_KEY_VAR"):
        resolve_llm_target(agent_id="quote-review")


async def test_graphs_route_to_mode_specific_models(monkeypatch):
    monkeypatch.setenv(
        "MODE_LLM_ROUTES",
        json.dumps(
            {
                "skill:project-research": {"model": "strong-research"},
                "agent:quote-review": {"model": "strong-quote"},
            }
        ),
    )
    created = []

    def fake_create_llm(base_url, model, api_key=None, output_tokens=None, **kwargs):
        created.append(model)
        return FakeModel(model)

    monkeypatch.setattr(graph_module, "create_llm", fake_create_llm)
    monkeypatch.setattr(quote_review_module, "create_llm", fake_create_llm)

    workflow = graph_module.create_agent_graph("http://localhost:11434/v1", "local-4b")
    default_res = await workflow.ainvoke(AgentState(messages=[HumanMessage(content="你好")]))
    skill_res = await workflow.ainvoke(
        AgentState(messages=[HumanMessage(content="调研")], skill_id="project-research")
    )
    assert default_res["final_answer"] == "from:local-4b"
    assert skill_res["final_answer"] == "from:strong-research"

    quote_graph = quote_review_module.create_quote_review_graph(
        "http://localhost:11434/v1", "local-4b"
    )
    quote_res = await quote_graph.ainvoke(
        AgentState(messages=[HumanMessage(content="报价")], agent_id="quote-review")
    )
    assert quote_res["final_answer"] == "from:strong-quote"
    assert {"local-4b", "strong-research", "strong-quote"}.issubset(set(created))


async def test_modes_and_runtime_expose_models_without_leaking_secrets(client, monkeypatch):
    monkeypatch.setenv("ROUTE_SECRET_ENV", "sk-never-leak-me")
    monkeypatch.setenv(
        "MODE_LLM_ROUTES",
        json.dumps(
            {
                "agent:quote-review": {
                    "model": "qwen3:14b",
                    "base_url": "https://api.example.com/v1",
                    "api_key_env": "ROUTE_SECRET_ENV",
                },
                "skill:project-research": {
                    "model": "gpt-4.1-mini",
                    "api_key": "sk-raw-secret-never-leak",
                },
            }
        ),
    )
    runtime_resp = await client.get("/runtime")
    modes_resp = await client.get("/modes")
    assert runtime_resp.status_code == 200 and modes_resp.status_code == 200
    combined = runtime_resp.text + modes_resp.text
    assert "sk-never-leak-me" not in combined
    assert "sk-raw-secret-never-leak" not in combined
    assert "ROUTE_SECRET_ENV" not in combined
    assert runtime_resp.json()["mode_models"]["agent:quote-review"] == "qwen3:14b"

    skills = {item["id"]: item for item in modes_resp.json()["skills"]}
    agents = {item["id"]: item for item in modes_resp.json()["agents"]}
    assert skills["project-research"]["model"] == "gpt-4.1-mini"
    assert skills["project-research"]["routed_model"] is True
    assert agents["quote-review"]["model"] == "qwen3:14b"
    assert agents["quote-review"]["routed_model"] is True
