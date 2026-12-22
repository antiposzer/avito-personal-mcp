"""Verify the displayed price ordering through the search tool."""

import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from avito_personal_mcp.search import SearchDiscoveryError, _validate_observed_result_options


@pytest.mark.parametrize(
    ("prices", "sort"),
    [
        (["20 000 ₽", "20 000 ₽", "0 ₽"], "price_desc"),
        (["100 ₽"], "price_desc"),
        ([], "price_desc"),
        (["0 ₽", "20 000 ₽", "20 000 ₽"], "price_asc"),
        (["100 ₽", "Цену уточняйте", "50 ₽"], "default"),
        ([None, "100 ₽"], "date_desc"),
    ],
)
def test_observed_price_sort_accepts_valid_cards_without_mutating_them(prices, sort):
    results = [{"price": price, "id": index} for index, price in enumerate(prices)]
    before = [dict(result) for result in results]
    assert _validate_observed_result_options(
        results, {"min_price": None, "max_price": None, "sort": sort}
    ) is None
    assert results == before


@pytest.mark.parametrize(
    ("prices", "min_price", "max_price", "sort", "message"),
    [
        (
            ["100 ₽", "200 ₽"], None, None, "price_desc",
            "Avito results are not ordered by descending displayed price",
        ),
        (
            ["300 ₽", "100 ₽", "200 ₽"], None, None, "price_desc",
            "Avito results are not ordered by descending displayed price",
        ),
        (
            ["300 ₽", None], None, None, "price_desc",
            "Avito returned a result without a readable price for the requested filter",
        ),
        (
            ["по договоренности"], None, None, "price_desc",
            "Avito returned a result without a readable price for the requested filter",
        ),
        (
            ["300 ₽", "100 ₽"], None, None, "price_asc",
            "Avito results are not ordered by ascending displayed price",
        ),
        (
            ["300 ₽", "100 ₽"], 200, 300, "price_desc",
            "Avito returned a result below the requested minimum price",
        ),
        (
            ["400 ₽", "200 ₽"], 100, 300, "price_desc",
            "Avito returned a result above the requested maximum price",
        ),
    ],
)
def test_observed_price_sort_rejects_contradictory_cards(
    prices, min_price, max_price, sort, message
):
    results = [{"price": price} for price in prices]
    before = [dict(result) for result in results]
    with pytest.raises(SearchDiscoveryError) as error:
        _validate_observed_result_options(
            results, {"min_price": min_price, "max_price": max_price, "sort": sort}
        )
    assert str(error.value) == message
    assert results == before


@pytest.mark.asyncio
async def test_mcp_search_checks_descending_price_and_preserves_existing_interface(tmp_path):
    closed_path = tmp_path / "closed.txt"
    script = """
import os
from pathlib import Path
from unittest.mock import AsyncMock
from avito_personal_mcp import search, server

class FakePage:
    async def evaluate(self, expression, limit):
        prices = {
            "descending": ["300 ₽", "100 ₽", "100 ₽"],
            "ascending": ["100 ₽", "200 ₽", "300 ₽"],
            "missing": ["300 ₽", None, "100 ₽"],
        }[self.query]
        return {
            "hasSerp": True,
            "items": [
                {"id": str(index), "href": f"/phone_{index}", "price": price}
                for index, price in enumerate(prices[:limit], 1234567890)
            ],
        }

class FakeSession:
    async def close(self):
        with Path(os.environ["TEST_CLOSED_PATH"]).open("a", encoding="utf-8") as file:
            file.write("closed\\n")

async def connect(settings):
    assert settings.cdp_url == "http://127.0.0.1:1"
    return FakeSession()

async def submit(page, origin, query):
    assert origin == "https://www.avito.ru"
    page.query = query

server.connect_to_chrome = connect
server.find_avito_page = lambda *_: FakePage()
server.list_open_pages = AsyncMock(return_value=[{"url": "https://www.avito.ru"}])
search._submit_search_form = submit
search._apply_sort = AsyncMock()
server.main()
"""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", script],
        env={
            "AVITO_MCP_CDP_URL": "http://127.0.0.1:1",
            "AVITO_MCP_ORIGIN": "https://www.avito.ru",
            "AVITO_MCP_MONITOR_DB": str(tmp_path / "monitor.sqlite3"),
            "TEST_CLOSED_PATH": str(closed_path),
        },
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            assert {
                "avito_search",
                "avito_selfcheck",
                "avito_me",
                "avito_get_listing",
                "avito_my_listings",
                "avito_favorites",
                "avito_chats",
                "avito_chat_messages",
                "avito_send_message",
                "avito_monitor_panel",
                "avito_monitor_save",
                "avito_monitor_list",
                "avito_monitor_enable",
                "avito_monitor_events",
            } <= tools.keys()
            schema = tools["avito_search"].input_schema
            assert schema["required"] == ["query"]
            assert set(schema["properties"]) == {
                "query", "limit", "min_price", "max_price", "sort", "city", "local_priority",
            }

            async def call(query, sort=None):
                reply = await session.call_tool(
                    "avito_search", {"query": query, "sort": sort, "limit": 3}
                )
                assert not reply.is_error
                return reply.structured_content

            good = await call("descending", "price_desc")
            assert good["status"] == "ok"
            assert good["count"] == 3
            assert good["applied"] == {
                "min_price": None, "max_price": None, "sort": "price_desc",
                "city": None, "local_priority": None,
            }
            assert [(r["id"], r["price"]) for r in good["results"]] == [
                (1234567890, "300 ₽"), (1234567891, "100 ₽"), (1234567892, "100 ₽"),
            ]
            assert await call("ascending", "price_desc") == {
                "status": "search_unavailable",
                "message": "Avito results are not ordered by descending displayed price",
            }
            assert await call("missing", "price_desc") == {
                "status": "search_unavailable",
                "message": (
                    "Avito returned a result without a readable price for the requested filter"
                ),
            }

            ascending = await call("ascending", "price_asc")
            assert ascending["status"] == "ok"
            assert [r["price"] for r in ascending["results"]] == ["100 ₽", "200 ₽", "300 ₽"]
            unsorted = await call("missing")
            assert unsorted["status"] == "ok"
            assert [r["price"] for r in unsorted["results"]] == ["300 ₽", None, "100 ₽"]
            check = await session.call_tool("avito_selfcheck", {})
            assert not check.is_error
            assert check.structured_content["status"] == "ok"
            assert check.structured_content["avito_pages"] == 1

    assert closed_path.read_text(encoding="utf-8").splitlines() == ["closed"] * 5
