from __future__ import annotations

import sys
from pathlib import Path
from textwrap import dedent

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

LISTING_URL = "https://www.avito.ru/saratov/tovary/phone_12345"


async def test_stdio_listing_resolves_elapsed_date_and_preserves_monitor_tools(tmp_path):
    launch = dedent(
        """
        from datetime import UTC, datetime
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock

        from avito_personal_mcp import listing_detail, server

        response = {
            "has_title_marker": True,
            "displayed_id": "№ 12345",
            "title": "Phone",
            "date": "5 минут назад",
        }
        page = SimpleNamespace(
            url="https://www.avito.ru/saratov/tovary/phone_12345",
            wait_for_timeout=AsyncMock(),
            wait_for_function=AsyncMock(),
            evaluate=AsyncMock(return_value=response),
            locator=Mock(return_value=SimpleNamespace(count=AsyncMock(return_value=0))),
        )
        server.connect_to_chrome = AsyncMock(return_value=SimpleNamespace(close=AsyncMock()))
        server.find_avito_page = lambda *_: page
        listing_detail.now_in_saratov = lambda: datetime(2026, 10, 5, 20, 2, 20, tzinfo=UTC)
        server.main()
        """
    )
    database = tmp_path / "monitor.sqlite3"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", launch],
        cwd=tmp_path,
        env={
            "AVITO_MCP_CDP_URL": "http://127.0.0.1:1",
            "AVITO_MCP_MONITOR_DB": str(database),
            "AVITO_MCP_ORIGIN": "https://www.avito.ru",
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            "PYTHONUTF8": "1",
        },
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            tools = {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}
            assert tools["avito_get_listing"]["required"] == ["reference"]
            assert set(tools["avito_get_listing"]["properties"]) == {"reference"}
            assert set(tools["avito_monitor_events"]["properties"]) == {
                "after_id",
                "limit",
                "watch_id",
            }
            result = await client.call_tool("avito_get_listing", {"reference": LISTING_URL})
            assert not result.is_error
            payload = result.structured_content
            assert payload["status"] == "ok"
            listing = payload["listing"]
            assert listing["id"] == 12345
            assert listing["url"] == LISTING_URL
            assert listing["title"] == "Phone"
            assert (listing["date"], listing["date_iso"], listing["date_precision"]) == (
                "5 минут назад",
                "2026-10-05T23:57:20+04:00",
                "minute",
            )
            assert listing["date_observed_at"] == "2026-10-06T00:02:20+04:00"
            assert listing["date_parse_status"] == "resolved"
            assert listing["date_source"] == "item-view/item-date"

            invalid = await client.call_tool("avito_get_listing", {"reference": "bad-reference"})
            assert not invalid.is_error
            assert invalid.structured_content == {
                "status": "listing_unavailable",
                "message": "Could not extract listing id from the supplied reference",
            }

            feed = await client.call_tool("avito_monitor_events", {"after_id": 42})
            assert not feed.is_error
            assert feed.structured_content == {"status": "ok", "events": [], "next_cursor": 42}

    assert database.is_file()
