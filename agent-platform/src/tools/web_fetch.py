"""防 SSRF 的只读网页正文抓取工具（配合 web_search 阅读公开网页详情）。"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from .base import BaseTool, registry

MAX_FETCH_BYTES = 1_000_000
MAX_REDIRECTS = 4
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "nav", "footer"})
BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "h1", "h2", "h3", "h4", "li", "tr", "br", "blockquote"}
)


class _ReadableTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in SKIP_TAGS:
            self._skip_depth += 1
        elif lower == "title":
            self._in_title = True
        elif lower in BLOCK_TAGS and self._skip_depth == 0:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif lower == "title":
            self._in_title = False
        elif lower in BLOCK_TAGS and self._skip_depth == 0:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title_parts.append(data)
        else:
            self.text_parts.append(data)

    def extract(self) -> tuple[str, str]:
        title = " ".join("".join(self.title_parts).split())
        lines = [" ".join(line.split()) for line in "".join(self.text_parts).splitlines()]
        clean = "\n".join(line for line in lines if line)
        return title, clean


async def _validate_public_url(url: str) -> str:
    parsed = urlsplit((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("仅支持公开的 http/https 网页链接")
    if parsed.username or parsed.password:
        raise ValueError("不允许携带认证信息的 URL")
    if parsed.port not in (None, 80, 443):
        raise ValueError("仅允许访问标准 80/443 端口的公开网页")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    addresses = await asyncio.to_thread(
        socket.getaddrinfo, parsed.hostname, port, type=socket.SOCK_STREAM
    )
    if not addresses:
        raise ValueError("无法解析目标域名")
    for item in addresses:
        ip = ipaddress.ip_address(item[4][0])
        if not ip.is_global:
            raise ValueError("禁止访问内网、本机或保留地址")
    return url.strip()


def extract_readable_html(raw_html: str) -> tuple[str, str]:
    parser = _ReadableTextExtractor()
    parser.feed(raw_html or "")
    parser.close()
    return parser.extract()


def _truncate_utf8(text: str, max_chars: int, max_bytes: int = 3200) -> tuple[str, bool]:
    clipped = text[:max_chars]
    truncated = len(text) > max_chars
    encoded = clipped.encode("utf-8")
    if len(encoded) > max_bytes:
        clipped = encoded[:max_bytes].decode("utf-8", errors="ignore")
        truncated = True
    return clipped, truncated


class WebFetchTool(BaseTool):
    """只读抓取公开网页正文并转为干净纯文本，内置严格 SSRF 防护。"""

    name = "web_fetch"
    description = (
        "打开并提取公开 http/https 网页的主要正文内容（只读、禁止访问内网）。"
        "适用于阅读 web_search 返回的网页链接详情。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "要读取的公开网页 URL"},
            "max_chars": {
                "type": "integer",
                "description": "最多返回正文字符数（300 到 3000，默认 1200）",
                "default": 1200,
            },
        },
        "required": ["url"],
    }

    async def execute(self, url: str, max_chars: int = 1200) -> dict[str, Any]:
        limit = max(300, min(int(max_chars or 1200), 3000))
        try:
            current_url = await _validate_public_url(url)
            async with httpx.AsyncClient(
                timeout=15.0,
                follow_redirects=False,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                response = None
                for _ in range(MAX_REDIRECTS + 1):
                    async with client.stream("GET", current_url) as resp:
                        if resp.status_code in {301, 302, 303, 307, 308}:
                            location = resp.headers.get("location")
                            if not location:
                                raise ValueError("重定向响应缺少目标地址")
                            next_url = urljoin(current_url, location)
                            current_url = await _validate_public_url(next_url)
                            continue
                        resp.raise_for_status()
                        content_type = (resp.headers.get("content-type") or "").lower()
                        if content_type and not any(
                            kind in content_type
                            for kind in ("text/", "application/json", "application/xml", "+xml")
                        ):
                            raise ValueError(f"不支持读取非文本类型网页：{content_type[:60]}")
                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in resp.aiter_bytes():
                            total += len(chunk)
                            if total > MAX_FETCH_BYTES:
                                chunks.append(chunk[: MAX_FETCH_BYTES - (total - len(chunk))])
                                break
                            chunks.append(chunk)
                        body = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
                        response = (current_url, content_type, body)
                        break
                if response is None:
                    raise ValueError("网页重定向次数过多")

            final_url, content_type, raw_body = response
            if "html" in content_type or "<html" in raw_body[:500].lower():
                title, text = extract_readable_html(raw_body)
            else:
                title, text = "", raw_body.strip()
            content, truncated = _truncate_utf8(text, limit)
            return {
                "success": True,
                "url": final_url,
                "title": title[:160],
                "content": content,
                "truncated": truncated,
            }
        except Exception as exc:
            return {"success": False, "error": f"读取网页失败：{str(exc)[:200]}"}


def init_web_fetch_tool() -> WebFetchTool:
    tool = WebFetchTool()
    registry.register(tool)
    return tool
