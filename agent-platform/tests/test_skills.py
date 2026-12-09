"""声明式 Skill 与 Agent 模式注册表测试。"""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agent import skills as skills_module
from src.agent.nodes import execute_node, plan_node
from src.agent.state import AgentState
from src.tools.base import BaseTool, registry


class DummyTool(BaseTool):
    def __init__(self, name):
        self.name = name
        self.description = name
        self.parameters = {"type": "object", "properties": {}}

    async def execute(self):
        return {"success": True, "tool": self.name}


class DummyLLM:
    def __init__(self, response):
        self.response = response
        self.schemas = []

    def bind_tools(self, schemas):
        self.schemas = schemas
        return self

    async def ainvoke(self, messages):
        return self.response


def test_discover_skills_reads_declarative_and_default_skill_dirs(tmp_path):
    custom = tmp_path / "custom-audit"
    (custom / "references").mkdir(parents=True)
    (custom / "SKILL.md").write_text(
        "---\nname: custom-audit\ndescription: 校验合同要点\n---\n\n# 合同审核\n正文",
        encoding="utf-8",
    )
    (custom / "references" / "rules.md").write_text("规则清单", encoding="utf-8")

    discovered = skills_module.discover_skills(tmp_path)
    assert list(discovered) == ["custom-audit"]
    spec = discovered["custom-audit"]
    assert spec.label == "合同审核"
    assert spec.description == "校验合同要点"
    assert spec.files == ("SKILL.md", "references/rules.md")
    assert spec.allowed_tools == ("web_search",)

    context = skills_module.load_skill_context("custom-audit", skills_dir=tmp_path)
    assert "合同审核" in context and "规则清单" in context


def test_skill_manifest_rejects_path_traversal(tmp_path):
    bad = tmp_path / "escape-skill"
    bad.mkdir()
    (bad / "SKILL.md").write_text("# 越界测试", encoding="utf-8")
    (bad / "skill.json").write_text(
        json.dumps({"files": ["../secret.txt"]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="越界"):
        skills_module.discover_skills(tmp_path)


async def test_skill_allowed_tools_from_manifest_enforced_in_plan_and_execute(
    monkeypatch, tmp_path
):
    skill_dir = tmp_path / "weather-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("# 天气简报\n查询天气。", encoding="utf-8")
    (skill_dir / "skill.json").write_text(
        json.dumps({"allowed_tools": ["weather"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(skills_module, "SKILLS_DIR", tmp_path)
    monkeypatch.setattr(
        registry,
        "_tools",
        {"weather": DummyTool("weather"), "web_search": DummyTool("web_search")},
    )
    llm = DummyLLM(AIMessage(content="晴天"))
    result = await plan_node(
        AgentState(messages=[HumanMessage(content="今天天气")], skill_id="weather-skill"),
        llm,
    )
    assert result["final_answer"] == "晴天"
    assert [schema["function"]["name"] for schema in llm.schemas] == ["weather"]

    exec_result = await execute_node(
        AgentState(
            messages=[],
            skill_id="weather-skill",
            tool_calls=[{"id": "1", "tool": "web_search", "parameters": {}}],
        )
    )
    assert not exec_result["tool_results"][0]["success"]
    assert "不允许" in exec_result["tool_results"][0]["error"]


async def test_modes_endpoint_and_unknown_mode_validation(client):
    modes = await client.get("/modes")
    assert modes.status_code == 200
    payload = modes.json()
    skill_ids = {item["id"] for item in payload["skills"]}
    agent_ids = {item["id"] for item in payload["agents"]}
    assert {"ai-product-due-diligence", "project-research"}.issubset(skill_ids)
    assert "quote-review" in agent_ids

    assert (
        await client.post("/chat", json={"message": "测试", "skill_id": "non-existent"})
    ).status_code == 422
    assert (
        await client.post("/chat", json={"message": "测试", "agent_id": "non-existent"})
    ).status_code == 422
    assert (await client.get("/conversations?skill_id=non-existent")).status_code == 422
