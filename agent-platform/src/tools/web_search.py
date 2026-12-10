"""多引擎联网搜索工具（支持 Tavily/博查/Serper/SearXNG，无 Key 默认 Bing RSS + Wikipedia）。"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urlsplit

import httpx

from src.config import Config, active_web_search_provider

from .base import BaseTool

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
HTML_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(text: str | None, limit: int = 280) -> str:
    cleaned = HTML_TAG_RE.sub("", text or "")
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit]


def _resolve_provider_and_key() -> tuple[str, str, str]:
    cfg = Config.from_env()
    provider = active_web_search_provider(cfg)
    key = cfg.web_search_api_key.strip()
    if not key:
        env_map = {
            "tavily": "TAVILY_API_KEY",
            "bocha": "BOCHA_API_KEY",
            "serper": "SERPER_API_KEY",
        }
        if provider in env_map:
            key = os.getenv(env_map[provider], "").strip()
    return provider, key, cfg.searxng_base_url.strip()


def _parse_bing_rss(xml_text: str, max_results: int) -> list[dict[str, str]]:
    root = ET.fromstring(xml_text)
    results: list[dict[str, str]] = []
    for item in root.findall("./channel/item"):
        title = _clean_text(item.findtext("title"), 140)
        url = (item.findtext("link") or "").strip()
        snippet = _clean_text(item.findtext("description"), 280)
        published_at = _clean_text(item.findtext("pubDate"), 60)
        if not title and not url:
            continue
        entry = {"title": title or url, "url": url, "snippet": snippet}
        if published_at:
            entry["published_at"] = published_at
        results.append(entry)
        if len(results) >= max_results:
            break
    return results


async def _search_tavily(
    client: httpx.AsyncClient, query: str, max_results: int, api_key: str
) -> list[dict[str, str]]:
    if not api_key:
        raise ValueError("缺少 Tavily API Key（请设置 TAVILY_API_KEY 或 WEB_SEARCH_API_KEY）")
    resp = await client.post(
        "https://api.tavily.com/search",
        json={"api_key": api_key, "query": query, "max_results": max_results},
    )
    resp.raise_for_status()
    data = resp.json()
    return [
        {
            "title": _clean_text(item.get("title"), 140),
            "url": str(item.get("url") or ""),
            "snippet": _clean_text(item.get("content"), 280),
        }
        for item in data.get("results", [])[:max_results]
        if isinstance(item, dict)
    ]


async def _search_bocha(
    client: httpx.AsyncClient, query: str, max_results: int, api_key: str
) -> list[dict[str, str]]:
    if not api_key:
        raise ValueError("缺少博查 API Key（请设置 BOCHA_API_KEY 或 WEB_SEARCH_API_KEY）")
    resp = await client.post(
        "https://api.bochaai.com/v1/web-search",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"query": query, "count": max_results, "summary": True},
    )
    resp.raise_for_status()
    payload = resp.json()
    web_pages = ((payload.get("data") or {}).get("webPages") or {}).get("value") or []
    return [
        {
            "title": _clean_text(item.get("name"), 140),
            "url": str(item.get("url") or ""),
            "snippet": _clean_text(item.get("summary") or item.get("snippet"), 280),
            **(
                {"published_at": _clean_text(item.get("datePublished"), 40)}
                if item.get("datePublished")
                else {}
            ),
        }
        for item in web_pages[:max_results]
        if isinstance(item, dict)
    ]


async def _search_serper(
    client: httpx.AsyncClient, query: str, max_results: int, api_key: str
) -> list[dict[str, str]]:
    if not api_key:
        raise ValueError("缺少 Serper API Key（请设置 SERPER_API_KEY 或 WEB_SEARCH_API_KEY）")
    resp = await client.post(
        "https://google.serper.dev/search",
        headers={"X-API-KEY": api_key},
        json={"q": query, "num": max_results},
    )
    resp.raise_for_status()
    data = resp.json()
    return [
        {
            "title": _clean_text(item.get("title"), 140),
            "url": str(item.get("link") or ""),
            "snippet": _clean_text(item.get("snippet"), 280),
        }
        for item in data.get("organic", [])[:max_results]
        if isinstance(item, dict)
    ]


async def _search_searxng(
    client: httpx.AsyncClient, query: str, max_results: int, base_url: str
) -> list[dict[str, str]]:
    parsed = urlsplit(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("SEARXNG_BASE_URL 必须是合法的 http/https 地址")
    url = base_url.rstrip("/") + "/search"
    resp = await client.get(url, params={"q": query, "format": "json"})
    resp.raise_for_status()
    data = resp.json()
    return [
        {
            "title": _clean_text(item.get("title"), 140),
            "url": str(item.get("url") or ""),
            "snippet": _clean_text(item.get("content"), 280),
        }
        for item in data.get("results", [])[:max_results]
        if isinstance(item, dict)
    ]


async def _search_bing_rss(
    client: httpx.AsyncClient, query: str, max_results: int
) -> list[dict[str, str]]:
    resp = await client.get(
        "https://www.bing.com/search",
        params={"q": query, "format": "rss"},
    )
    resp.raise_for_status()
    return _parse_bing_rss(resp.text, max_results)


async def _search_wikipedia(
    client: httpx.AsyncClient, query: str, max_results: int
) -> list[dict[str, str]]:
    has_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in query)
    lang = "zh" if has_cjk else "en"
    resp = await client.get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "list": "search",
            "srsearch": query,
            "format": "json",
            "srlimit": max_results,
        },
    )
    resp.raise_for_status()
    items = (resp.json().get("query") or {}).get("search") or []
    return [
        {
            "title": _clean_text(item.get("title"), 140),
            "url": f"https://{lang}.wikipedia.org/wiki/{str(item.get('title') or '').replace(' ', '_')}",
            "snippet": _clean_text(item.get("snippet"), 280),
        }
        for item in items[:max_results]
        if isinstance(item, dict)
    ]


class WebSearchTool(BaseTool):
    """联网搜索工具，返回真实网页标题、URL 与摘要。"""

    name = "web_search"
    description = (
        "联网搜索公开网页信息与最新资讯，返回标题、链接和摘要。"
        "输入检索关键词 query 和可选返回条数 max_results（默认 5）。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "搜索关键词"},
            "max_results": {
                "type": "integer",
                "description": "返回结果条数（1 到 10，默认 5）",
                "default": 5,
            },
        },
        "required": ["query"],
    }

    async def execute(self, query: str, max_results: int = 5) -> dict[str, Any]:
        cleaned_query = (query or "").strip()
        if not cleaned_query:
            return {"success": False, "error": "搜索关键词不能为空"}
        limit = max(1, min(int(max_results or 5), 10))
        provider, api_key, searxng_url = _resolve_provider_and_key()
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                used_provider = provider
                if provider == "tavily":
                    results = await _search_tavily(client, cleaned_query, limit, api_key)
                elif provider == "bocha":
                    results = await _search_bocha(client, cleaned_query, limit, api_key)
                elif provider == "serper":
                    results = await _search_serper(client, cleaned_query, limit, api_key)
                elif provider == "searxng":
                    results = await _search_searxng(client, cleaned_query, limit, searxng_url)
                elif provider == "wikipedia":
                    results = await _search_wikipedia(client, cleaned_query, limit)
                elif provider == "bing_rss":
                    try:
                        results = await _search_bing_rss(client, cleaned_query, limit)
                    except Exception:
                        results = []
                    if not results:
                        used_provider = "wikipedia"
                        results = await _search_wikipedia(client, cleaned_query, limit)
                else:
                    return {"success": False, "error": f"不支持的搜索引擎：{provider}"}

                return {
                    "success": True,
                    "provider": used_provider,
                    "query": cleaned_query,
                    "results": results[:limit],
                }
        except Exception as exc:
            return {"success": False, "error": f"联网搜索失败（{provider}）：{str(exc)[:200]}"}


def init_web_search_tool() -> WebSearchTool:
    """Register web search tool."""
    from .base import registry

    tool = WebSearchTool()
    registry.register(tool)
    return tool
