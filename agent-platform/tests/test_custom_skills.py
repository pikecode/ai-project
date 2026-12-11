"""页面化自定义 Skill 管理、自动路由与安全边界回归测试。"""

from src.agent import skills as skills_module


async def test_custom_skill_api_crud_auto_routing_and_context(client):
    # 创建自定义 Skill
    created = await client.post(
        "/skills/custom",
        json={
            "id": "weekly-report",
            "label": "周报提炼 Skill",
            "description": "整理零散工作为结构化周报",
            "instructions": "# 周报提炼\n1. 核心成果\n2. 风险与下周计划",
            "allowed_tools": ["knowledge_search", "web_search"],
            "triggers": ["周报", "本周总结"],
            "example": "帮我把今天的事情整理成周报",
        },
    )
    assert created.status_code == 200
    body = created.json()
    assert body["skill"]["id"] == "weekly-report"
    assert body["skill"]["source"] == "custom"
    assert any(
        s["id"] == "weekly-report" and s["source"] == "custom" for s in body["modes"]["skills"]
    )

    # 读取详情（含 SKILL.md 正文）
    detail = await client.get("/skills/weekly-report")
    assert detail.status_code == 200
    assert "核心成果" in detail.json()["skill"]["instructions"]

    # 自动路由与上下文加载均生效
    matched = skills_module.match_skill_for_message("请帮我整理一下本周总结发给团队")
    assert matched is not None
    assert matched.id == "weekly-report"
    assert matched.source == "custom"

    ctx = skills_module.load_skill_context("weekly-report")
    assert "核心成果" in ctx

    # 更新已有自定义 Skill
    updated = await client.post(
        "/skills/custom",
        json={
            "id": "weekly-report",
            "label": "高管周报 Skill",
            "description": "面向管理层的精炼周报",
            "instructions": "# 高管周报\n结论先行，最多 3 条。",
            "allowed_tools": ["knowledge_search"],
            "triggers": ["高管周报"],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["skill"]["label"] == "高管周报 Skill"
    assert "结论先行" in skills_module.load_skill_context("weekly-report")

    # 删除自定义 Skill
    deleted = await client.delete("/skills/custom/weekly-report")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert all(s["id"] != "weekly-report" for s in deleted.json()["modes"]["skills"])
    assert (await client.get("/skills/weekly-report")).status_code == 404


async def test_custom_skill_rejects_builtin_override_delete_and_unsafe_tools(client):
    # 拒绝覆盖内置 Skill
    override_skill = await client.post(
        "/skills/custom",
        json={
            "id": "ai-product-due-diligence",
            "label": "尝试覆盖",
            "description": "不应被允许",
            "instructions": "# bad",
        },
    )
    assert override_skill.status_code == 422

    # 拒绝与内置 Agent 重名
    override_agent = await client.post(
        "/skills/custom",
        json={
            "id": "quote-review",
            "label": "与 Agent 冲突",
            "description": "不应被允许",
            "instructions": "# bad",
        },
    )
    assert override_agent.status_code == 422

    # 拒绝高危未白名单工具
    unsafe_tool = await client.post(
        "/skills/custom",
        json={
            "id": "unsafe-skill",
            "label": "危险工具测试",
            "description": "不应允许 send_email",
            "instructions": "# bad",
            "allowed_tools": ["send_email"],
        },
    )
    assert unsafe_tool.status_code == 422

    # 拒绝删除内置 Skill
    del_builtin = await client.delete("/skills/custom/ai-product-due-diligence")
    assert del_builtin.status_code == 400

    # 删除不存在的自定义 Skill 返回 404
    del_missing = await client.delete("/skills/custom/nonexistent-skill")
    assert del_missing.status_code == 404
