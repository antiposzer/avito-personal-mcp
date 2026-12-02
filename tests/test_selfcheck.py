from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from avito_personal_mcp import __version__, server


@pytest.mark.parametrize(
    ("origin", "urls", "expected_status", "expected_count"),
    [
        (
            "https://www.avito.ru",
            [
                "https://www.avito.ru/city?q=private",
                "https://WWW.AVITO.RU/profile",
                "http://www.avito.ru/",
                "https://www.avito.ru:8443/",
                "https://maps.avito.ru/",
            ],
            "ok",
            2,
        ),
        (
            "https://www.avito.ru",
            [
                "https://example.test/www.avito.ru",
                "https://www.avito.ru.example.test/",
                "about:blank",
                "https://[",
            ],
            "chrome_connected_no_avito_tab",
            0,
        ),
        (
            "http://localhost:8765",
            ["http://localhost:8765/catalog", "http://localhost:8765/profile", "https://www.avito.ru/"],
            "ok",
            2,
        ),
        ("https://www.avito.ru", [], "chrome_connected_no_avito_tab", 0),
    ],
)
async def test_selfcheck_counts_pages_on_the_configured_origin(
    monkeypatch: pytest.MonkeyPatch,
    origin: str,
    urls: list[str],
    expected_status: str,
    expected_count: int,
) -> None:
    cdp_url = "http://127.0.0.1:8766"
    monkeypatch.setenv("AVITO_MCP_CDP_URL", cdp_url)
    monkeypatch.setenv("AVITO_MCP_ORIGIN", origin)
    list_pages = AsyncMock(return_value=[{"url": url, "title": "Private title"} for url in urls])
    monkeypatch.setattr(server, "list_open_pages", list_pages)

    assert await server.avito_selfcheck() == {
        "status": expected_status,
        "version": __version__,
        "cdp_url": cdp_url,
        "open_pages": len(urls),
        "avito_pages": expected_count,
    }
    list_pages.assert_awaited_once_with(server.Settings(cdp_url=cdp_url, avito_origin=origin))


async def test_selfcheck_reports_a_cdp_failure_without_the_exception_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cdp_url = "http://127.0.0.1:8766"
    monkeypatch.setenv("AVITO_MCP_CDP_URL", cdp_url)
    list_pages = AsyncMock(side_effect=ConnectionError("private connection details"))
    monkeypatch.setattr(server, "list_open_pages", list_pages)

    assert await server.avito_selfcheck() == {
        "status": "chrome_unreachable",
        "version": __version__,
        "cdp_url": cdp_url,
        "message": "Could not connect to Chrome CDP: ConnectionError",
    }
    list_pages.assert_awaited_once()


async def test_selfcheck_agrees_with_profile_tool_over_stdio(tmp_path: Path) -> None:
    # Stub only the Chrome boundary in the child process. The real tools, tab
    # enumeration, origin checks, and MCP transport run unchanged.
    startup = """
from types import SimpleNamespace
from unittest.mock import AsyncMock

from avito_personal_mcp import browser, server

page = SimpleNamespace(
    url="https://example.test/www.avito.ru",
    title=AsyncMock(return_value="Private tab"),
)
session = SimpleNamespace(
    browser=SimpleNamespace(contexts=[SimpleNamespace(pages=[page])]),
    close=AsyncMock(),
)
browser.connect_to_chrome = server.connect_to_chrome = AsyncMock(return_value=session)
server.main()
"""
    cdp_url = "http://127.0.0.1:8766"
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-c", startup],
        env={
            "AVITO_MCP_CDP_URL": cdp_url,
            "AVITO_MCP_ORIGIN": "https://www.avito.ru",
            "AVITO_MCP_MONITOR_DB": str(tmp_path / "monitor.db"),
        },
    )
    async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        for name in ("avito_selfcheck", "avito_me"):
            assert tools[name].input_schema["properties"] == {}
            assert tools[name].input_schema.get("required", []) == []

        selfcheck = await session.call_tool("avito_selfcheck", {})
        assert not selfcheck.is_error
        assert selfcheck.structured_content == {
            "status": "chrome_connected_no_avito_tab",
            "version": __version__,
            "cdp_url": cdp_url,
            "open_pages": 1,
            "avito_pages": 0,
        }

        profile = await session.call_tool("avito_me", {})
        assert not profile.is_error
        assert profile.structured_content == {
            "status": "no_avito_tab",
            "message": "No open Avito tab was found in the attached Chrome session.",
        }
