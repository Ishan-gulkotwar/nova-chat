"""Read a web page, safely.

Letting a model choose URLs that our *server* fetches is a classic Server-Side
Request Forgery (SSRF) risk: a prompt like "summarize http://localhost:8000/api/users"
or "http://169.254.169.254/latest/meta-data/" (cloud credentials) would make the
server attack its own network. Defenses, in order:

  1. Only http/https, only ports 80/443, no credentials in the URL.
  2. Resolve the hostname ourselves and refuse if ANY address is not a public
     internet address (private, loopback, link-local, multicast, reserved...).
  3. After connecting, check the IP we actually reached. This defeats DNS
     rebinding, where a hostname resolves to a public IP for the check and to a
     private one for the real connection.
  4. Follow redirects manually, re-checking every hop (a public URL can redirect
     to an internal one).
  5. Size and time limits, and only text-like content types.
"""

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel, Field

from app.tools.base import Tool, ToolContext, ToolError, ToolResult

ALLOWED_PORTS = {80, 443}
MAX_REDIRECTS = 5
TEXT_CONTENT_TYPES = ("text/html", "application/xhtml+xml", "text/plain", "text/markdown", "application/json")
NOISE_TAGS = ("script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "form", "iframe")

Resolver = Callable[[str, int], Awaitable[list[str]]]


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list({str(info[4][0]) for info in infos})


def is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])  # strip IPv6 zone ids like fe80::1%eth0
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 is really 127.0.0.1
    return ip.is_global and not ip.is_multicast


class SafeFetcher:
    def __init__(
        self,
        max_bytes: int = 2 * 1024 * 1024,
        timeout_seconds: float = 15.0,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._max_bytes = max_bytes
        self._timeout = timeout_seconds
        self._resolver = resolver
        self._transport = transport

    async def _check_url(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise ToolError("Only http:// and https:// URLs can be read.")
        if not parts.hostname:
            raise ToolError("That URL has no host name.")
        if parts.username or parts.password:
            raise ToolError("URLs with embedded credentials are not allowed.")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if port not in ALLOWED_PORTS:
            raise ToolError("Only the standard web ports (80 and 443) are allowed.")
        try:
            addresses = await self._resolver(parts.hostname, port)
        except (OSError, UnicodeError) as exc:
            raise ToolError(f"Could not resolve {parts.hostname}.") from exc
        if not addresses or not all(is_public_ip(a) for a in addresses):
            raise ToolError("That address is on a private or internal network, so it can't be read.")

    @staticmethod
    def _check_connected_peer(response: httpx.Response) -> None:
        stream = response.extensions.get("network_stream")
        server = stream.get_extra_info("server_addr") if stream else None
        if server and not is_public_ip(str(server[0])):
            raise ToolError("That address is on a private or internal network, so it can't be read.")

    async def fetch(self, url: str) -> tuple[str, str, str]:
        """Return (final_url, content_type, text). Raises ToolError for anything unsafe or unusable."""
        headers = {"User-Agent": "NovaChat/0.7 (+https://github.com/Ishan-gulkotwar/nova-chat)"}
        async with httpx.AsyncClient(
            timeout=self._timeout, transport=self._transport, headers=headers, follow_redirects=False
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                await self._check_url(url)
                try:
                    async with client.stream("GET", url) as response:
                        self._check_connected_peer(response)
                        if response.is_redirect:
                            location = response.headers.get("location")
                            if not location:
                                raise ToolError("The page redirected without a location.")
                            url = urljoin(url, location)
                            continue
                        if response.status_code >= 400:
                            raise ToolError(f"The page returned HTTP {response.status_code}.")
                        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                        if content_type and not content_type.startswith(TEXT_CONTENT_TYPES):
                            raise ToolError(f"Can't read this kind of content ({content_type}).")
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > self._max_bytes:
                                raise ToolError("The page is too large to read.")
                        text = body.decode(response.encoding or "utf-8", errors="replace")
                        return str(response.url), content_type, text
                except httpx.TimeoutException as exc:
                    raise ToolError("The page took too long to respond.") from exc
                except httpx.HTTPError as exc:
                    raise ToolError(f"Could not fetch the page: {type(exc).__name__}.") from exc
        raise ToolError("Too many redirects.")


def html_to_text(html: str) -> tuple[str, str]:
    """(title, readable text) from an HTML document."""
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    for tag in soup(NOISE_TAGS):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    lines = (line.strip() for line in root.get_text("\n").splitlines())
    return title, "\n".join(line for line in lines if line)


class WebPageReader(Tool):
    name = "read_web_page"
    description = (
        "Fetch a public web page and return its readable text. Use it when the user gives a URL "
        "or when you need the full content of a search result."
    )

    class Args(BaseModel):
        url: str = Field(max_length=2000, description="A full http:// or https:// URL")

    def __init__(self, fetcher: SafeFetcher) -> None:
        self._fetcher = fetcher

    async def execute(self, args: "WebPageReader.Args", context: ToolContext) -> ToolResult:
        final_url, content_type, raw = await self._fetcher.fetch(args.url.strip())
        title, text = html_to_text(raw) if "html" in content_type or not content_type else ("", raw)
        if not text.strip():
            raise ToolError("The page has no readable text (it may need JavaScript to render).")
        index = context.next_source_index
        context.next_source_index += 1
        domain = urlsplit(final_url).hostname or final_url
        source: dict[str, Any] = {
            "index": index,
            "kind": "web",
            "title": title or domain,
            "url": final_url,
            "snippet": text[:300],
        }
        return ToolResult(
            content=f"[{index}] {title or domain} ({final_url})\n\n{text}",
            summary=f"Read {domain}",
            sources=[source],
        )
