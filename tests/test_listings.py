import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from avito_personal_mcp.listings import ListingsDiscoveryError, normalize_listing


def test_normalizes_listing():
    listing = normalize_listing(
        {
            "id": "1234567890",
            "href": "/city/category/example_1234567890",
            "title": "  Example listing  ",
            "price": "  1 500 ₽  ",
            "state": " inactive ",
        },
        "https://www.avito.ru",
    )

    assert listing == {
        "id": 1234567890,
        "title": "Example listing",
        "url": "https://www.avito.ru/city/category/example_1234567890",
        "price": "1 500 ₽",
        "state": "inactive",
    }


def test_allows_missing_optional_fields():
    listing = normalize_listing(
        {
            "id": "1234567890",
            "href": None,
            "title": None,
            "price": None,
            "state": None,
        },
        "https://www.avito.ru",
    )

    assert listing == {
        "id": 1234567890,
        "title": None,
        "url": None,
        "price": None,
        "state": None,
    }


def test_rejects_invalid_listing_id():
    with pytest.raises(ListingsDiscoveryError, match="valid numeric id"):
        normalize_listing(
            {
                "id": "not-an-id",
                "href": "/example",
            },
            "https://www.avito.ru",
        )


@pytest.mark.parametrize(
    ("href", "origin", "expected_url"),
    [
        (
            "/city/item_1234?from=profile#photos",
            "https://www.avito.ru",
            "https://www.avito.ru/city/item_1234",
        ),
        (
            "//WWW.AVITO.RU/city/item_1234",
            "https://www.avito.ru",
            "https://www.avito.ru/city/item_1234",
        ),
        (
            "http://127.0.0.1:8765/item_1234",
            "http://127.0.0.1:8765",
            "http://127.0.0.1:8765/item_1234",
        ),
        ("//outside.example/item_1234", "https://www.avito.ru", None),
        ("http://www.avito.ru/item_1234", "https://www.avito.ru", None),
        ("http://127.0.0.1:8766/item_1234", "http://127.0.0.1:8765", None),
        ("javascript:void(0)", "https://www.avito.ru", None),
        ("https://[invalid/item_1234", "https://www.avito.ru", None),
        (" \t ", "https://www.avito.ru", None),
        (42, "https://www.avito.ru", None),
    ],
)
def test_normalize_listing_keeps_metadata_when_validating_link(href, origin, expected_url):
    assert normalize_listing(
        {"id": "1234", "href": href, "title": " Desk ", "price": "1200 ₽", "state": " inactive "},
        origin,
    ) == {
        "id": 1234,
        "url": expected_url,
        "title": "Desk",
        "price": "1200 ₽",
        "state": "inactive",
    }


async def test_own_listing_links_over_stdio(tmp_path):
    startup = """
from types import SimpleNamespace
from unittest.mock import AsyncMock

from avito_personal_mcp import server

profile_url = "https://www.avito.ru/profile"
listing_url = "https://www.avito.ru/city/desk_1234"
cards = {
    "pathname": "/profile",
    "hasProfileStructure": True,
    "items": [
        {"id": "1234", "href": "/city/desk_1234?from=profile", "title": "Desk"},
        {"id": "2345", "href": "//outside.example/city/chair_2345", "title": "Chair"},
        {"id": "3456", "href": "https://[invalid", "title": "Lamp"},
    ],
}
page = SimpleNamespace(
    url=profile_url,
    wait_for_timeout=AsyncMock(),
    wait_for_function=AsyncMock(),
)

async def evaluate(*_args):
    if page.url == profile_url:
        return cards
    assert page.url == listing_url
    return {"has_title_marker": True, "displayed_id": "1234", "title": "Desk"}

async def goto(url, **_kwargs):
    assert url == listing_url
    page.url = url

page.evaluate = evaluate
page.goto = goto
page.locator = lambda selector: SimpleNamespace(
    count=AsyncMock(return_value=int('header/menu-profile' in selector)),
)
chrome = SimpleNamespace(
    browser=SimpleNamespace(contexts=[SimpleNamespace(pages=[page])]),
    close=AsyncMock(),
)
server.connect_to_chrome = AsyncMock(return_value=chrome)
server.main()
"""
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-c", startup],
        env={
            "AVITO_MCP_CDP_URL": "http://127.0.0.1:8766",
            "AVITO_MCP_ORIGIN": "https://www.avito.ru",
            "AVITO_MCP_MONITOR_DB": str(tmp_path / "monitor.db"),
        },
    )
    async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {tool.name: tool.input_schema for tool in (await session.list_tools()).tools}
        assert tools["avito_my_listings"]["properties"] == {}
        assert tools["avito_my_listings"].get("required", []) == []
        detail_schema = tools["avito_get_listing"]
        assert detail_schema["required"] == ["reference"]
        assert {
            variant["type"] for variant in detail_schema["properties"]["reference"]["anyOf"]
        } == {"integer", "string"}

        listing_url = "https://www.avito.ru/city/desk_1234"
        listed = await session.call_tool("avito_my_listings", {})
        assert not listed.is_error
        assert listed.structured_content == {
            "status": "ok",
            "count": 3,
            "listings": [
                {"id": 1234, "url": listing_url, "title": "Desk", "price": None, "state": None},
                {"id": 2345, "url": None, "title": "Chair", "price": None, "state": None},
                {"id": 3456, "url": None, "title": "Lamp", "price": None, "state": None},
            ],
        }

        missing = await session.call_tool("avito_get_listing", {"reference": 2345})
        assert not missing.is_error
        assert missing.structured_content == {
            "status": "listing_unavailable",
            "message": "Listing id was not found among the authenticated user's listings. "
            "Pass an exact Avito URL for another public listing; "
            "URLs are never guessed from IDs.",
        }

        detail = await session.call_tool("avito_get_listing", {"reference": 1234})
        assert not detail.is_error
        assert detail.structured_content["status"] == "ok"
        listing = detail.structured_content["listing"]
        assert (listing["id"], listing["url"], listing["title"]) == (1234, listing_url, "Desk")
