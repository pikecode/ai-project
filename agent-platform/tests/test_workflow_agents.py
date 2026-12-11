"""声明式多阶段 Workflow Agent 引擎与确定性 Verifier 测试。"""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agent import skills as skills_module
from src.agent.state import AgentState
from src.agent.verifiers import analyze_quote_arithmetic, run_post_verifiers
from src.agent.workflow import create_workflow_agent_graph
from src.api import main


class SequencedLLM:
    def __init__(self, replies, tag="default"):
        self.replies = iter(replies)
        self.tag = tag
        self.prompts = []

    async def ainvoke(self, messages):
        self.prompts.append(messages[0].content)
        return next(self.replies)


def test_discover_agents_loads_builtin_declarative_workflows():
    agents = skills_module.discover_agents()
    assert {"quote-review", "contract-review"}.issubset(agents.keys())
    quote = agents["quote-review"]
    assert [s.id for s in quote.stages] == ["extract", "review"]
    assert quote.verifiers.pre_final == ("quote_arithmetic",)
    assert "quote_arithmetic_reported" in quote.verifiers.post_final
    contract = agents["contract-review"]
    assert [s.id for s in contract.stages] == ["extract", "review"]
    assert contract.verifiers.max_revisions == 1


def test_agent_manifest_validation_rejects_traversal_and_invalid_verifier(tmp_path):
    bad = tmp_path / "escape-agent"
    bad.mkdir()
    (bad / "agent.json").write_text(
        json.dumps(
            {
                "label": "越界测试",
                "stages": [{"id": "s1", "prompt_file": "../secret.md", "final": True}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="越界"):
        skills_module.discover_agents(tmp_path)

    bad_v = tmp_path / "bad-verifier"
    (bad_v / "prompts").mkdir(parents=True)
    (bad_v / "prompts" / "a.md").write_text("提示", encoding="utf-8")
    (bad_v / "agent.json").write_text(
        json.dumps(
            {
                "label": "非法核验器",
                "stages": [{"id": "s1", "prompt_file": "prompts/a.md", "final": True}],
                "verifiers": {"post_final": ["unknown_check"]},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="不支持的 post_final 核验器"):
        skills_module.discover_agents(tmp_path)


def test_quote_arithmetic_verifier_covers_mismatch_match_and_missing():
    mismatch = analyze_quote_arithmetic(
        "项目报价：UI设计3000元，前端开发5000元，后台开发6000元。报价单总价写12000元。"
    )
    assert mismatch["status"] == "mismatch"
    assert mismatch["mismatch"] is True
    assert mismatch["computed_sum"] == "14000"
    assert mismatch["stated_total"] == "12000"
    assert mismatch["difference"] == "2000"

    matched = analyze_quote_arithmetic(
        "客户预算1.2万元。我的报价是设计4,000元、开发8000元，验收后付款。"
    )
    assert matched["status"] == "matched"
    assert matched["mismatch"] is False
    assert matched["computed_sum"] == "12000"

    single = analyze_quote_arithmetic("剪辑10条短视频，报价8000元，10天交付。")
    assert single["status"] == "insufficient_breakdown"
    assert single["mismatch"] is False

    empty = analyze_quote_arithmetic("暂时没有金额、工期和交付清单。")
    assert empty["status"] == "no_amounts"


def test_citation_integrity_verifier_rejects_hallucinated_kb_id():
    valid_id = "KB-1111111111111111"
    fake_id = "KB-2222222222222222"
    report = run_post_verifiers(
        ("citation_integrity",),
        answer=f"参考制度 [{valid_id}] 与未检索来源 [{fake_id}]。",
        tool_results=[
            {"tool": "knowledge_search", "result": {"results": [{"source_id": valid_id}]}}
        ],
    )
    assert report["passed"] is False
    assert fake_id in report["issues"][0]


async def test_workflow_auto_revises_when_post_verifier_detects_missing_arithmetic_and_sections():
    spec = skills_module.get_agent("quote-review")
    llm = SequencedLLM(
        [
            AIMessage(content="分项：UI 3000，前端 5000，后台 6000；总价 12000。"),
            # 初版故意遗漏算术差异与“核对清单”章节，触发自动修正。
            AIMessage(
                content="### 总体判断\n报价基本合理。\n### 风险\n缺少修改轮数。\n### 条款\n建议补充。"
            ),
            # 修正版补齐 14000 不一致与核对清单。
            AIMessage(
                content=(
                    "### 总体判断\n分项相加为 14000 元，与标称总价 12000 元不一致（差额 2000 元）。\n"
                    "### 缺失/风险项\n金额合计不一致。\n"
                    "### 条款建议\n明确修改 [N] 轮。\n"
                    "### 发送前核对清单\n人工核对总价。"
                )
            ),
        ]
    )
    workflow = create_workflow_agent_graph(spec, llm_factory=lambda *args, **kwargs: llm)
    result = await workflow.ainvoke(
        AgentState(
            messages=[
                HumanMessage(content="UI设计3000元，前端开发5000元，后台开发6000元，总计12000元。")
            ],
            agent_id="quote-review",
        )
    )
    # 确认系统算术核验事实已注入第二阶段提示词，且自动触发 1 轮修正并最终通过。
    assert "14000 元" in llm.prompts[1]
    assert "自动修正" in result["agent_step"] or result["verification"]["revisions"] == 1
    assert result["verification"]["passed"] is True
    assert result["verification"]["revisions"] == 1
    assert result["current_step"] == 3
    assert "14000" in result["final_answer"]


async def test_workflow_stops_gracefully_at_max_revisions_with_warning():
    spec = skills_module.get_agent("contract-review")
    llm = SequencedLLM(
        [
            AIMessage(content="甲方一次性后付 30000 元，可单方解约。"),
            AIMessage(content="初版缺少所有必填章节。"),
            AIMessage(content="修正版依然缺少必填章节。"),
        ]
    )
    workflow = create_workflow_agent_graph(spec, llm_factory=lambda *args, **kwargs: llm)
    result = await workflow.ainvoke(
        AgentState(messages=[HumanMessage(content="审阅这份合同")], agent_id="contract-review")
    )
    assert result["verification"]["passed"] is False
    assert result["verification"]["revisions"] == 1
    assert result["current_step"] == 3
    assert any("人工复核" in w for w in result["warnings"])


async def test_workflow_supports_per_stage_model_routing(monkeypatch):
    monkeypatch.setenv(
        "MODE_LLM_ROUTES",
        json.dumps(
            {
                "agent:contract-review:extract": {"model": "fast-extractor"},
                "agent:contract-review:review": {"model": "strong-reviewer"},
            }
        ),
    )
    seen_models = []
    full_contract_review = (
        "### 总体判断\n存在明显不对等条款。\n"
        "### 核心风险项\n单方解约风险高。\n"
        "### 条款修改建议\n增加 [X]% 预付款与按阶段结算。\n"
        "### 谈判核对清单\n核对验收标准与赔偿上限。"
    )

    def factory(base_url, model, **kwargs):
        seen_models.append(model)
        if model == "fast-extractor":
            return SequencedLLM([AIMessage(content="拆解完成")], tag=model)
        return SequencedLLM([AIMessage(content=full_contract_review)], tag=model)

    spec = skills_module.get_agent("contract-review")
    workflow = create_workflow_agent_graph(spec, llm_factory=factory)
    result = await workflow.ainvoke(
        AgentState(messages=[HumanMessage(content="审阅合同")], agent_id="contract-review")
    )
    assert seen_models == ["fast-extractor", "strong-reviewer"]
    assert result["verification"]["passed"] is True
    assert result["current_step"] == 2


async def test_api_modes_and_chat_dispatch_dynamic_declarative_agent(client, monkeypatch):
    modes = (await client.get("/modes")).json()
    agents_by_id = {item["id"]: item for item in modes["agents"]}
    assert "contract-review" in agents_by_id
    assert len(agents_by_id["contract-review"]["stages"]) == 2
    assert "required_sections" in agents_by_id["contract-review"]["verifiers"]

    full_contract_review = (
        "### 总体判断\n风险偏高。\n"
        "### 风险\n单方无责解约。\n"
        "### 修改建议\n补充阶段结算条款。\n"
        "### 谈判核对清单\n确认赔偿上限。"
    )
    llm = SequencedLLM([AIMessage(content="拆解要点"), AIMessage(content=full_contract_review)])
    compiled = create_workflow_agent_graph(
        skills_module.get_agent("contract-review"),
        llm_factory=lambda *args, **kwargs: llm,
    )
    monkeypatch.setitem(main.agent_graphs, "contract-review", compiled)

    resp = await client.post(
        "/chat", json={"message": "审阅这份协议", "agent_id": "contract-review"}
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["response"] == full_contract_review
    assert payload["trace"]["mode"] == "agent:contract-review"
    assert payload["trace"]["verification"]["passed"] is True
    assert payload["trace"]["verification"]["checks"][0]["name"] == "required_sections"


async def test_modes_reload_endpoint_refreshes_agents_and_exposes_stage_models(client, monkeypatch):
    monkeypatch.setenv(
        "MODE_LLM_ROUTES",
        json.dumps(
            {
                "agent:contract-review:extract": {"model": "fast-local"},
                "agent:contract-review:review": {
                    "model": "strong-cloud",
                    "api_key": "sk-never-leak-reload",
                },
            }
        ),
    )
    resp = await client.post("/modes/reload")
    assert resp.status_code == 200
    assert "sk-never-leak-reload" not in resp.text
    data = resp.json()
    assert data["reloaded"] is True
    assert data["skills_count"] >= 2
    assert data["agents_count"] >= 2
    contract = next(item for item in data["agents"] if item["id"] == "contract-review")
    assert contract["stage_models"] == {"extract": "fast-local", "review": "strong-cloud"}
    assert "files" in data["skills"][0]


def test_url_citation_integrity_verifier_catches_fabricated_and_missing_urls():
    tool_results = [
        {
            "tool": "web_search",
            "success": True,
            "result": {"results": [{"title": "LangGraph", "url": "https://example.com/langgraph"}]},
        }
    ]
    bad_fake = run_post_verifiers(
        ("url_citation_integrity",),
        answer="参考 https://fabricated.invalid/doc",
        tool_results=tool_results,
    )
    assert bad_fake["passed"] is False
    assert "fabricated.invalid" in bad_fake["issues"][0]

    bad_missing = run_post_verifiers(
        ("url_citation_integrity",),
        answer="这份报告没有贴出任何链接。",
        tool_results=tool_results,
    )
    assert bad_missing["passed"] is False

    good = run_post_verifiers(
        ("url_citation_integrity",),
        answer="详见官方说明：https://example.com/langgraph。",
        tool_results=tool_results,
    )
    assert good["passed"] is True


async def test_deep_research_checkpoint_tool_stage_and_url_self_correction(client, monkeypatch):
    from src.tools.base import BaseTool, registry

    class SpyWebSearch(BaseTool):
        name = "web_search"
        description = "search"
        parameters = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        }

        def __init__(self):
            self.queries = []

        async def execute(self, query):
            self.queries.append(query)
            return {
                "success": True,
                "provider": "mock",
                "results": [
                    {
                        "title": "LangGraph Docs",
                        "url": "https://example.com/langgraph",
                        "snippet": "Stateful agent workflows",
                    }
                ],
            }

    class ToolAwareLLM:
        def __init__(self, replies):
            self.replies = iter(replies)
            self.prompts = []
            self.schemas = None

        def bind_tools(self, schemas):
            self.schemas = schemas
            return self

        async def ainvoke(self, messages):
            self.prompts.append(messages[0].content)
            return next(self.replies)

    spy_search = SpyWebSearch()
    monkeypatch.setattr(registry, "_tools", {"web_search": spy_search})

    llm = ToolAwareLLM(
        [
            # Stage 1: plan
            AIMessage(content="1. 对比定位与部署门槛\n2. 检索关键词：LangGraph Agent 框架"),
            # Stage 2: gather (round 1 tool call -> round 2 evidence summary)
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call-dr-1",
                        "name": "web_search",
                        "args": {"query": "LangGraph 开源框架"},
                    }
                ],
            ),
            AIMessage(
                content="证据：LangGraph 支持有状态多阶段图，来源 https://example.com/langgraph"
            ),
            # Stage 3: synthesize (初版故意编造链接，触发 url_citation_integrity 自动修正)
            AIMessage(
                content=(
                    "### 核心结论\n结论。\n### 关键发现\n见 https://fake.example.org/madeup\n"
                    "### 风险与局限\n局限。\n### 建议与来源清单\n建议。"
                )
            ),
            # Revise: 修正为真实链接
            AIMessage(
                content=(
                    "### 核心结论\n推荐 LangGraph。\n"
                    "### 关键发现\n支持有状态工作流，来源 https://example.com/langgraph\n"
                    "### 风险与局限\n需要工程能力。\n"
                    "### 建议与来源清单\n- https://example.com/langgraph"
                )
            ),
        ]
    )

    spec = skills_module.get_agent("deep-research")
    compiled = create_workflow_agent_graph(spec, llm_factory=lambda *args, **kwargs: llm)
    monkeypatch.setitem(main.agent_graphs, "deep-research", compiled)

    first = await client.post(
        "/chat/stream",
        json={"message": "深度调研本地开源 Agent 框架", "agent_id": "deep-research"},
    )
    assert first.status_code == 200
    events1 = [
        json.loads(line[6:]) for line in first.text.splitlines() if line.startswith("data: ")
    ]
    cp = next(e for e in events1 if e["type"] == "approval_required")
    assert cp["tools"][0]["tool"] == "stage_confirmation"
    assert "LangGraph" in cp["tools"][0]["parameters"]["阶段产出预览"]
    assert spy_search.queries == []

    resumed = await client.post(
        "/chat/approve/stream",
        json={
            "approval_id": cp["approval_id"],
            "decision": "approved",
            "reason": "重点关注开源免费方案",
        },
    )
    assert resumed.status_code == 200
    events2 = [
        json.loads(line[6:]) for line in resumed.text.splitlines() if line.startswith("data: ")
    ]
    done = next(e for e in events2 if e["type"] == "done")
    assert spy_search.queries == ["LangGraph 开源框架"]
    assert any("重点关注开源免费方案" in p for p in llm.prompts)
    assert done["trace"]["verification"]["passed"] is True
    assert done["trace"]["verification"]["revisions"] == 1
    assert "https://example.com/langgraph" in done["response"]
    assert "fake.example.org" not in done["response"]


async def test_deep_research_checkpoint_reject_cancels_cleanly(client, monkeypatch):
    llm = SequencedLLM([AIMessage(content="1. 调研提纲草稿")])
    spec = skills_module.get_agent("deep-research")
    compiled = create_workflow_agent_graph(spec, llm_factory=lambda *args, **kwargs: llm)
    monkeypatch.setitem(main.agent_graphs, "deep-research", compiled)

    first = await client.post(
        "/chat", json={"message": "调研一个方向", "agent_id": "deep-research"}
    )
    assert first.status_code == 202
    cp = first.json()

    cancelled = await client.post(
        "/chat/approve",
        json={"approval_id": cp["approval_id"], "decision": "rejected", "reason": "先换个题目"},
    )
    assert cancelled.status_code == 200
    assert "取消" in cancelled.json()["response"]
    assert "先换个题目" in cancelled.json()["response"]


async def test_deep_research_recovers_from_ollama_xml_tool_parse_error(client, monkeypatch):
    from src.tools.base import BaseTool, registry

    class SpySearch(BaseTool):
        name = "web_search"
        description = "search"
        parameters = {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        }

        async def execute(self, query):
            return {
                "success": True,
                "results": [{"title": "Doc", "url": "https://example.com/ok", "snippet": "ok"}],
            }

    class FlakyToolLLM:
        def __init__(self):
            self.step = 0

        def bind_tools(self, schemas):
            return self

        async def ainvoke(self, messages):
            self.step += 1
            if self.step == 1:
                return AIMessage(content="1. 调研提纲")
            if self.step == 2:
                raise RuntimeError(
                    "Error code: 500 - {'error': {'message': 'XML syntax error on line 8: element <parameter> closed by </function>'}}"
                )
            if self.step == 3:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "retry-ok", "name": "web_search", "args": {"query": "LangGraph"}}
                    ],
                )
            if self.step == 4:
                return AIMessage(content="已获取证据：https://example.com/ok")
            return AIMessage(
                content=(
                    "### 核心结论\n结论。\n### 关键发现\n见 https://example.com/ok\n"
                    "### 风险与局限\n局限。\n### 建议与来源清单\n- https://example.com/ok"
                )
            )

    monkeypatch.setattr(registry, "_tools", {"web_search": SpySearch()})
    spec = skills_module.get_agent("deep-research")
    flaky = FlakyToolLLM()
    compiled = create_workflow_agent_graph(spec, llm_factory=lambda *args, **kwargs: flaky)
    monkeypatch.setitem(main.agent_graphs, "deep-research", compiled)

    first = await client.post("/chat", json={"message": "调研框架", "agent_id": "deep-research"})
    assert first.status_code == 202
    cp = first.json()

    resumed = await client.post(
        "/chat/approve",
        json={"approval_id": cp["approval_id"], "decision": "approved"},
    )
    assert resumed.status_code == 200
    body = resumed.json()
    assert "https://example.com/ok" in body["response"]
    assert body["trace"]["verification"]["passed"] is True
