"""多引擎联网搜索、防 SSRF 网页正文抓取与按对话联网开关测试。"""

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agent.nodes import execute_node, plan_node
from src.agent.state import AgentState
from src.config import active_web_search_provider
from src.tools.base import BaseTool, registry
from src.tools.web_fetch import WebFetchTool, extract_readable_html
from src.tools.web_search import WebSearchTool, _parse_bing_rss


class DummyTool(BaseTool):
    def __init__(self, name):
        self.name = name
        self.description = name
        self.parameters = {"type": "object", "properties": {}}

    async def execute(self):
        return {"success": True, "tool": self.name}


class DummyLLM:
    def __init__(self, reply):
        self.reply = reply
        self.schemas = []
        self.prompts = []

    def bind_tools(self, schemas):
        self.schemas = schemas
        return self

    async def ainvoke(self, messages):
        self.prompts.append(messages[0].content)
        return self.reply


def test_parse_bing_rss_extracts_clean_items():
    xml = """<?xml version="1.0" encoding="utf-8" ?>
    <rss version="2.0"><channel>
      <item>
        <title>LangGraph &amp; Agents</title>
        <link>https://example.com/langgraph</link>
        <description>&lt;b&gt;Workflow&lt;/b&gt; engine for agents.</description>
        <pubDate>Thu, 10 Dec 2026 08:00:00 GMT</pubDate>
      </item>
    </channel></rss>"""
    items = _parse_bing_rss(xml, 5)
    assert len(items) == 1
    assert items[0]["title"] == "LangGraph & Agents"
    assert items[0]["url"] == "https://example.com/langgraph"
    assert items[0]["snippet"] == "Workflow engine for agents."


def test_active_web_search_provider_auto_detection(monkeypatch):
    for var in (
        "WEB_SEARCH_PROVIDER",
        "TAVILY_API_KEY",
        "BOCHA_API_KEY",
        "SERPER_API_KEY",
        "SEARXNG_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    assert active_web_search_provider() == "bing_rss"

    monkeypatch.setenv("BOCHA_API_KEY", "bocha-secret")
    assert active_web_search_provider() == "bocha"

    monkeypatch.setenv("TAVILY_API_KEY", "tavily-secret")
    assert active_web_search_provider() == "tavily"


async def test_web_search_bing_rss_falls_back_to_wikipedia(monkeypatch):
    for var in (
        "WEB_SEARCH_PROVIDER",
        "TAVILY_API_KEY",
        "BOCHA_API_KEY",
        "SERPER_API_KEY",
        "SEARXNG_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        if "bing.com" in str(request.url):
            return httpx.Response(200, text="<rss><channel></channel></rss>")
        return httpx.Response(
            200,
            json={
                "query": {
                    "search": [
                        {
                            "title": "大语言模型",
                            "snippet": "<span class='searchmatch'>大语言模型</span>简介",
                        }
                    ]
                }
            },
        )

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: orig_client(transport=httpx.MockTransport(handler)),
    )
    res = await WebSearchTool().execute("大语言模型", max_results=3)
    assert res["success"] is True
    assert res["provider"] == "wikipedia"
    assert res["results"][0]["title"] == "大语言模型"
    assert "<span" not in res["results"][0]["snippet"]


async def test_web_search_bocha_provider_parses_results(monkeypatch):
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "bocha")
    monkeypatch.setenv("BOCHA_API_KEY", "bocha-test-key")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer bocha-test-key"
        return httpx.Response(
            200,
            json={
                "data": {
                    "webPages": {
                        "value": [
                            {
                                "name": "博查结果",
                                "url": "https://example.cn/doc",
                                "summary": "中文摘要内容",
                                "datePublished": "2026-12-01",
                            }
                        ]
                    }
                }
            },
        )

    orig_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: orig_client(transport=httpx.MockTransport(handler)),
    )
    res = await WebSearchTool().execute("AI 报价", max_results=3)
    assert res["success"] is True
    assert res["provider"] == "bocha"
    assert res["results"][0]["url"] == "https://example.cn/doc"


def test_extract_readable_html_strips_scripts_nav_and_keeps_text():
    html = (
        "<html><head><title>测试页面</title><style>body{color:red}</style></head>"
        "<body><nav>导航菜单</nav><script>alert(1)</script>"
        "<main><h1>核心标题</h1><p>正文第一段。</p></main><footer>版权声明</footer></body></html>"
    )
    title, text = extract_readable_html(html)
    assert title == "测试页面"
    assert "核心标题" in text and "正文第一段。" in text
    assert "alert(1)" not in text and "导航菜单" not in text and "版权声明" not in text


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "http://127.0.0.1:8000/runtime",
        "http://169.254.169.254/latest/meta-data/",
        "https://user:pass@example.com/secret",
        "https://example.com:8443/custom",
    ],
)
async def test_web_fetch_blocks_ssrf_and_unsafe_urls(bad_url):
    res = await WebFetchTool().execute(bad_url)
    assert res["success"] is False
    assert "读取网页失败" in res["error"]


async def test_enable_web_search_expands_knowledge_profile_only_when_toggled(monkeypatch):
    monkeypatch.setattr(
        registry,
        "_tools",
        {
            "knowledge_search": DummyTool("knowledge_search"),
            "web_search": DummyTool("web_search"),
            "web_fetch": DummyTool("web_fetch"),
            "write_file": DummyTool("write_file"),
        },
    )
    # 默认关闭联网：knowledge profile 严格仅允许 knowledge_search。
    llm_off = DummyLLM(AIMessage(content="本地资料答复"))
    await plan_node(
        AgentState(messages=[HumanMessage(content="查最新新闻")], enable_web_search=False),
        llm_off,
        profile="knowledge",
    )
    assert [s["function"]["name"] for s in llm_off.schemas] == ["knowledge_search"]

    # 开启联网开关：开放 web_search + web_fetch，依然禁止 write_file。
    llm_on = DummyLLM(AIMessage(content="联网结果：https://example.com"))
    res = await plan_node(
        AgentState(messages=[HumanMessage(content="查最新新闻")], enable_web_search=True),
        llm_on,
        profile="knowledge",
    )
    assert res["final_answer"] == "联网结果：https://example.com"
    assert {s["function"]["name"] for s in llm_on.schemas} == {
        "knowledge_search",
        "web_search",
        "web_fetch",
    }
    assert "已主动开启联网搜索" in llm_on.prompts[0]

    # execute_node 同步校验权限：允许 web_search，拒绝 write_file。
    exec_ok = await execute_node(
        AgentState(
            messages=[],
            enable_web_search=True,
            tool_calls=[{"id": "1", "tool": "web_search", "parameters": {}}],
        ),
        profile="knowledge",
    )
    assert exec_ok["tool_results"][0]["success"] is True

    exec_blocked = await execute_node(
        AgentState(
            messages=[],
            enable_web_search=True,
            tool_calls=[{"id": "2", "tool": "write_file", "parameters": {}}],
        ),
        profile="knowledge",
    )
    assert exec_blocked["tool_results"][0]["success"] is False
    assert "不允许" in exec_blocked["tool_results"][0]["error"]
