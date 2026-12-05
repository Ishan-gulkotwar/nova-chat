"""Unit tests for the tools: calculator safety, clock, SSRF protection, page extraction, search."""

import json

import httpx
import pytest

from app.tools.base import ToolContext, ToolError
from app.tools.calculator import Calculator, evaluate
from app.tools.clock import CurrentTime
from app.tools.search import WebSearch
from app.tools.web import SafeFetcher, WebPageReader, html_to_text, is_public_ip

# ---- Calculator -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("6*7", 42),
        ("(1250 * 0.07) / 12", 7.291666666666667),
        ("2^10", 1024),  # ^ is treated as power, the way people write it
        ("sqrt(16) + abs(-3)", 7.0),
        ("round(pi, 2)", 3.14),
        ("-5 // 2", -3),
    ],
)
def test_calculator_evaluates(expression: str, expected: float) -> None:
    assert evaluate(expression) == pytest.approx(expected)


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo pwned')",  # no function calls outside the whitelist
        "().__class__.__bases__",  # no attribute access
        "open('/etc/passwd')",
        "[1, 2, 3]",
        "x + 1",  # unknown names
        "10 ** 10 ** 10",  # would hang the server
        "factorial(100000)",
        "1 / 0",
    ],
)
def test_calculator_rejects_unsafe_or_huge_input(expression: str) -> None:
    with pytest.raises(ToolError):
        evaluate(expression)


async def test_calculator_tool_validates_arguments() -> None:
    with pytest.raises(ToolError, match="Invalid arguments"):
        await Calculator().run({"expr": "1+1"}, ToolContext())
    result = await Calculator().run({"expression": "6*7"}, ToolContext())
    assert (result.content, result.summary) == ("42", "6*7 = 42")


# ---- Clock ------------------------------------------------------------------------


async def test_current_time_in_a_time_zone() -> None:
    result = await CurrentTime().run({"timezone": "Asia/Kolkata"}, ToolContext())
    assert "IST" in result.content and "+05:30" in result.content


async def test_unknown_time_zone() -> None:
    with pytest.raises(ToolError, match="Unknown time zone"):
        await CurrentTime().run({"timezone": "Mars/Olympus"}, ToolContext())


# ---- SSRF protection --------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.216.34", True),
        ("2606:4700::1111", True),
        ("127.0.0.1", False),
        ("10.0.0.5", False),
        ("192.168.1.10", False),
        ("172.16.0.1", False),
        ("169.254.169.254", False),  # cloud metadata endpoint
        ("0.0.0.0", False),
        ("::1", False),
        ("fe80::1", False),
        ("::ffff:127.0.0.1", False),  # IPv4-mapped loopback
        ("100.64.0.1", False),  # carrier-grade NAT
    ],
)
def test_is_public_ip(address: str, public: bool) -> None:
    assert is_public_ip(address) is public


def fetcher(handler, dns: dict[str, str]) -> SafeFetcher:  # type: ignore[no-untyped-def]
    async def resolver(host: str, port: int) -> list[str]:
        return [dns[host]]

    return SafeFetcher(max_bytes=10_000, resolver=resolver, transport=httpx.MockTransport(handler))


HTML = (
    "<html><head><title>Nova Docs</title><script>var x=1</script></head>"
    "<body><nav>Menu</nav><main><h1>Install</h1><p>Run pip install nova.</p></main>"
    "<footer>(c) 2026</footer></body></html>"
)


async def test_reads_a_public_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=HTML, headers={"content-type": "text/html; charset=utf-8"})

    reader = WebPageReader(fetcher(handler, {"docs.example.com": "93.184.216.34"}))
    context = ToolContext(next_source_index=3)
    result = await reader.run({"url": "https://docs.example.com/install"}, context)

    assert result.content.startswith("[3] Nova Docs (https://docs.example.com/install)")
    assert "Run pip install nova." in result.content
    assert "Menu" not in result.content and "var x" not in result.content  # boilerplate stripped
    assert result.sources[0]["index"] == 3 and context.next_source_index == 4


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://localhost/api/users", "private or internal"),
        ("http://169.254.169.254/latest/meta-data/", "private or internal"),
        ("file:///etc/passwd", "Only http"),
        ("ftp://example.com/file", "Only http"),
        ("http://example.com:22/", "standard web ports"),
        ("http://user:pass@example.com/", "credentials"),
    ],
)
async def test_blocks_unsafe_urls_before_any_request(url: str, message: str) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text="secret")

    dns = {"localhost": "127.0.0.1", "169.254.169.254": "169.254.169.254", "example.com": "93.184.216.34"}
    with pytest.raises(ToolError, match=message):
        await fetcher(handler, dns).fetch(url)
    assert requests == []  # nothing was sent


async def test_redirect_to_an_internal_address_is_blocked() -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://internal.corp/admin"})

    dns = {"public.example.com": "93.184.216.34", "internal.corp": "10.0.0.7"}
    with pytest.raises(ToolError, match="private or internal"):
        await fetcher(handler, dns).fetch("https://public.example.com/go")
    assert requests == ["https://public.example.com/go"]  # the internal hop was never requested


async def test_size_and_content_type_limits() -> None:
    def big(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="x" * 20_000, headers={"content-type": "text/plain"})

    def image(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})

    dns = {"example.com": "93.184.216.34"}
    with pytest.raises(ToolError, match="too large"):
        await fetcher(big, dns).fetch("https://example.com/")
    with pytest.raises(ToolError, match="image/png"):
        await fetcher(image, dns).fetch("https://example.com/")


def test_html_to_text_prefers_main_content() -> None:
    title, text = html_to_text(HTML)
    assert title == "Nova Docs"
    assert text == "Install\nRun pip install nova."


# ---- Web search (Tavily) -----------------------------------------------------------


async def test_web_search_numbers_results_as_sources() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer tvly-test"
        assert json.loads(request.content)["query"] == "nova chat release"
        return httpx.Response(
            200,
            json={
                "results": [
                    {"title": "Release notes", "url": "https://a.example/notes", "content": "v1 shipped"},
                    {"title": "Blog", "url": "https://b.example/post", "content": "We launched"},
                ]
            },
        )

    search = WebSearch("tvly-test", transport=httpx.MockTransport(handler))
    context = ToolContext(next_source_index=2)  # e.g. one document source already used [1]
    result = await search.run({"query": "nova chat release"}, context)

    assert [s["index"] for s in result.sources] == [2, 3]
    assert "[2] Release notes (https://a.example/notes)\nv1 shipped" in result.content
    assert result.summary == 'Searched "nova chat release" · 2 results'


async def test_web_search_bad_key() -> None:
    search = WebSearch("bad", transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    with pytest.raises(ToolError, match="rejected the API key"):
        await search.run({"query": "anything"}, ToolContext())


def test_search_schema_has_no_numeric_limits_and_out_of_range_is_clamped() -> None:
    """Providers like Groq reject tool calls that break the schema, so keep it forgiving."""
    schema = WebSearch("k").spec.parameters["properties"]["max_results"]
    assert "maximum" not in schema and "minimum" not in schema
    assert WebSearch.Args(query="nova", max_results=10).max_results == 8
    assert WebSearch.Args(query="nova", max_results=0).max_results == 1
