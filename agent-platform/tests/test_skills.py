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


def test_progressive_disclosure_loads_only_skill_md_and_catalogs_extras():
    eager = skills_module.load_skill_context("ai-product-due-diligence", progressive=False)
    progressive = skills_module.load_skill_context("ai-product-due-diligence", progressive=True)
    assert len(progressive) < len(eager) * 0.6
    assert "SKILL.md" in progressive
    assert "read_skill_resource" in progressive
    assert "references/experiment-design.md" in progressive

    # project-research 默认声明为 progressive，只注入 SKILL.md 与示例目录。
    research_ctx = skills_module.load_skill_context("project-research")
    assert "渐进式加载" in research_ctx
    assert "examples/idea-brief.md" in research_ctx


async def test_read_skill_resource_tool_reads_declared_file_and_rejects_escape():
    from src.tools.skill_resource import SkillResourceTool

    tool = SkillResourceTool()
    res = await tool.execute(
        skill_id="ai-product-due-diligence",
        resource_path="references/experiment-design.md",
    )
    assert res["success"] is True
    assert "最小验证实验" in res["content"]
    assert "SKILL.md" in res["available_resources"]

    with pytest.raises(ValueError, match="未声明资源"):
        await tool.execute(skill_id="ai-product-due-diligence", resource_path="../secret.md")


def test_match_skill_for_message_auto_routes_only_on_clear_trigger():
    dd = skills_module.match_skill_for_message("帮我做一下这个 AI 产品的立项尽调和商业可行性评估")
    assert dd is not None and dd.id == "ai-product-due-diligence"

    pr = skills_module.match_skill_for_message("请帮我做一轮项目调研并给出最小验证计划")
    assert pr is not None and pr.id == "project-research"

    assert skills_module.match_skill_for_message("你好") is None
    assert skills_module.match_skill_for_message("今天北京天气怎么样？") is None


async def test_general_mode_auto_routes_skill_progressively_and_allows_resource_read(monkeypatch):
    from src.tools.skill_resource import SkillResourceTool

    resource_tool = SkillResourceTool()
    monkeypatch.setattr(
        registry,
        "_tools",
        {
            "weather": DummyTool("weather"),
            "web_search": DummyTool("web_search"),
            "read_skill_resource": resource_tool,
        },
    )
    llm = DummyLLM(
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "call-skill-ref",
                    "name": "read_skill_resource",
                    "args": {
                        "skill_id": "ai-product-due-diligence",
                        "resource_path": "references/risk-review.md",
                    },
                }
            ],
        )
    )
    plan_res = await plan_node(
        AgentState(messages=[HumanMessage(content="帮我做一下这个产品的立项尽调和商业可行性评估")]),
        llm,
        profile="general",
    )
    assert plan_res["auto_routed_skill"] == "ai-product-due-diligence"
    assert plan_res["skill_disclosure"] == "progressive"
    assert "自动命中 Skill" in plan_res["agent_step"]
    assert {schema["function"]["name"] for schema in llm.schemas} == {
        "web_search",
        "read_skill_resource",
    }

    exec_res = await execute_node(
        AgentState(
            messages=[],
            auto_routed_skill="ai-product-due-diligence",
            tool_calls=plan_res["tool_calls"],
        ),
        profile="general",
    )
    assert exec_res["tool_results"][0]["success"] is True
    assert exec_res["tool_results"][0]["result"]["resource_path"] == "references/risk-review.md"

    blocked = await execute_node(
        AgentState(
            messages=[],
            auto_routed_skill="ai-product-due-diligence",
            tool_calls=[{"id": "call-blocked", "tool": "weather", "parameters": {}}],
        ),
        profile="general",
    )
    assert blocked["tool_results"][0]["success"] is False
    assert "不允许" in blocked["tool_results"][0]["error"]


async def test_knowledge_profile_never_auto_routes_skills_or_exposes_skill_resource(monkeypatch):
    from src.tools.skill_resource import SkillResourceTool

    monkeypatch.setattr(
        registry,
        "_tools",
        {
            "knowledge_search": DummyTool("knowledge_search"),
            "read_skill_resource": SkillResourceTool(),
        },
    )
    llm = DummyLLM(AIMessage(content="现有资料不足。"))
    res = await plan_node(
        AgentState(messages=[HumanMessage(content="帮我做一下这个产品的立项尽调")]),
        llm,
        profile="knowledge",
    )
    assert "auto_routed_skill" not in res
    assert [schema["function"]["name"] for schema in llm.schemas] == ["knowledge_search"]
