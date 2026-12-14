"""Exercise the Avito search tool over stdio with a synthetic browser snapshot."""

import sys
from pathlib import Path
from textwrap import dedent

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def test_stdio_search_returns_only_cards_with_a_listing_id_in_the_path(tmp_path):
    launch = dedent(
        """
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        from avito_personal_mcp import search, server

        dom = {
            "hasSerp": True,
            "items": [
                {"href": "/search?redirect=/item_99999", "title": "Tracking link"},
                {"href": "/search#item_77777", "title": "Fragment link"},
                {"href": "/item_12345?context=tracking#badge", "title": "Phone"},
            ],
        }
        page = SimpleNamespace(evaluate=AsyncMock(return_value=dom))
        chromium = SimpleNamespace(close=AsyncMock())
        server.connect_to_chrome = AsyncMock(return_value=chromium)
        server.find_avito_page = lambda *_: page
        search._submit_search_form = AsyncMock()
        server.main()
        """
    )
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", launch],
        cwd=tmp_path,
        env={
            "AVITO_MCP_CDP_URL": "http://127.0.0.1:1",
            "AVITO_MCP_MONITOR_DB": str(tmp_path / "monitor.sqlite3"),
            "AVITO_MCP_ORIGIN": "https://www.avito.ru",
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            "PYTHONUTF8": "1",
        },
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            tools = {tool.name: tool.input_schema for tool in (await client.list_tools()).tools}
            assert tools["avito_search"]["required"] == ["query"]
            assert set(tools["avito_search"]["properties"]) == {
                "query", "limit", "min_price", "max_price", "sort", "city", "local_priority",
            }
            assert tools["avito_get_listing"]["required"] == ["reference"]

            response = await client.call_tool("avito_search", {"query": "Phone", "limit": 3})
            assert not response.is_error
            assert response.structured_content == {
                "status": "ok",
                "query": "Phone",
                "count": 1,
                "applied": {
                    "min_price": None,
                    "max_price": None,
                    "sort": None,
                    "city": None,
                    "local_priority": None,
                },
                "results": [{
                    "id": 12345,
                    "url": "https://www.avito.ru/item_12345",
                    "title": "Phone",
                    "price": None,
                    "condition": None,
                    "location": None,
                    "rating": None,
                    "badges": [],
                    "date": None,
                    "seller": None,
                }],
            }

            invalid_query = await client.call_tool("avito_search", {"query": " "})
            assert not invalid_query.is_error
            assert invalid_query.structured_content == {
                "status": "search_unavailable",
                "message": "Search query must not be empty",
            }

            invalid_listing = await client.call_tool("avito_get_listing", {"reference": "bad"})
            assert not invalid_listing.is_error
            assert invalid_listing.structured_content == {
                "status": "listing_unavailable",
                "message": "Could not extract listing id from the supplied reference",
            }
