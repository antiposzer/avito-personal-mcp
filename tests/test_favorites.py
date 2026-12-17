import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from avito_personal_mcp.favorites import FavoritesDiscoveryError, normalize_favorite


def test_normalize_favorite_with_location_and_date() -> None:
    result = normalize_favorite(
        {
            "marker": "item-2320509622",
            "lines": [
                "Дубовая шепа и руководство по использованию",
                "350 ₽",
                "Волгоградская обл., Нехаевский р-н,",
                "Нехаевское сельское поселение, станица Нехаевская",
                "07 июля, 21:42",
            ],
            "links": [
                {
                    "href": "/nehaevskaya/produkty_pitaniya/dubovaya_shepa_2320509622?context=x",
                    "text": None,
                },
                {
                    "href": "/nehaevskaya/produkty_pitaniya/dubovaya_shepa_2320509622?context=x",
                    "text": "Дубовая шепа и руководство по использованию",
                },
            ],
        },
        "https://www.avito.ru",
    )

    assert result == {
        "id": 2320509622,
        "title": "Дубовая шепа и руководство по использованию",
        "url": "https://www.avito.ru/nehaevskaya/produkty_pitaniya/dubovaya_shepa_2320509622?context=x",
        "price": "350 ₽",
        "location": (
            "Волгоградская обл., Нехаевский р-н, "
            "Нехаевское сельское поселение, станица Нехаевская"
        ),
        "date": "07 июля, 21:42",
    }


def test_normalize_favorite_inactive_card_without_location() -> None:
    result = normalize_favorite(
        {
            "marker": "item-7655256815",
            "lines": ["Клюква,варенье", "159 ₽", "Найти похожие"],
            "links": [
                {
                    "href": "/syktyvkar/produkty_pitaniya/klyukvavarene_7655256815?context=x",
                    "text": "Клюква,варенье",
                },
                {
                    "href": "/selection-items?ids=7655256815&type=similar",
                    "text": "Найти похожие",
                },
            ],
        },
        "https://www.avito.ru",
    )

    assert result["id"] == 7655256815
    assert result["title"] == "Клюква,варенье"
    assert result["price"] == "159 ₽"
    assert result["location"] is None
    assert result["date"] is None


@pytest.mark.parametrize(
    "bad_href",
    [
        "https://example.invalid/item_42",
        "//example.invalid/item_42",
        "http://www.avito.ru/item_42",
        "https://www.avito.ru:8443/item_42",
        "https://[broken/item_42",
        "ftp://www.avito.ru/item_42",
        "/item_420",
    ],
)
def test_normalize_favorite_ignores_invalid_link_before_valid_link(bad_href: str) -> None:
    result = normalize_favorite(
        {
            "marker": "item-42",
            "links": [
                {"href": bad_href, "text": "Other item"},
                {"href": "/item_42?context=test", "text": "Saved item"},
            ],
        },
        "https://www.avito.ru",
    )

    assert result == {
        "id": 42,
        "title": "Saved item",
        "url": "https://www.avito.ru/item_42?context=test",
        "price": None,
        "location": None,
        "date": None,
    }


def test_normalize_favorite_rejects_card_without_valid_listing_url() -> None:
    with pytest.raises(FavoritesDiscoveryError, match="Favorite card has no listing URL"):
        normalize_favorite(
            {"marker": "item-42", "links": [{"href": "//example.invalid/item_42", "text": "Item"}]},
            "https://www.avito.ru",
        )


def test_normalize_favorite_accepts_absolute_url_from_configured_origin() -> None:
    url = "https://market.example:8443/item_42?context=test#description"
    result = normalize_favorite(
        {
            "marker": "item-42",
            "lines": ["Saved item"],
            "links": [{"href": url, "text": None}],
        },
        "https://market.example:8443",
    )

    assert result == {
        "id": 42,
        "title": "Saved item",
        "url": url,
        "price": None,
        "location": None,
        "date": None,
    }


@pytest.mark.asyncio
async def test_favorites_over_mcp_stdio(tmp_path: Path) -> None:
    script = tmp_path / "serve_favorites.py"
    script.write_text(
        """
from types import SimpleNamespace
from unittest.mock import AsyncMock

from avito_personal_mcp import server

snapshot = {
    "pathname": "/favorites",
    "hasFavoritesPage": True,
    "cards": [
        {
            "marker": "item-42",
            "links": [
                {"href": "//example.invalid/item_42", "text": "Other item"},
                {"href": "/item_42?context=test", "text": "Saved item"},
            ],
        },
        {
            "marker": "item-43",
            "links": [{"href": "https://[broken/item_43", "text": "Broken item"}],
        },
    ],
}
page = SimpleNamespace(
    goto=AsyncMock(return_value=SimpleNamespace(status=200)),
    wait_for_timeout=AsyncMock(),
    locator=lambda *_: SimpleNamespace(count=AsyncMock(return_value=1)),
    evaluate=AsyncMock(return_value=snapshot),
)
server.connect_to_chrome = AsyncMock(return_value=SimpleNamespace(close=AsyncMock()))
server.find_avito_page = lambda *_: page
server.list_open_pages = AsyncMock(return_value=[{"url": "https://www.avito.ru/"}])
server.main()
""",
        encoding="utf-8",
    )
    db_path = tmp_path / "monitor.db"
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(script)],
        env={
            "AVITO_MCP_CDP_URL": "http://127.0.0.1:0",
            "AVITO_MCP_ORIGIN": "https://www.avito.ru",
            "AVITO_MCP_MONITOR_DB": str(db_path),
        },
    )

    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        assert tools["avito_favorites"].input_schema["properties"] == {}
        assert tools["avito_selfcheck"].input_schema["properties"] == {}
        result = await session.call_tool("avito_favorites", arguments={})
        selfcheck = await session.call_tool("avito_selfcheck", arguments={})

    assert not result.is_error
    assert result.structured_content == {
        "status": "ok",
        "count": 1,
        "favorites": [
            {
                "id": 42,
                "title": "Saved item",
                "url": "https://www.avito.ru/item_42?context=test",
                "price": None,
                "location": None,
                "date": None,
            }
        ],
    }
    assert not selfcheck.is_error
    assert selfcheck.structured_content is not None
    assert selfcheck.structured_content["status"] == "ok"
    assert selfcheck.structured_content["avito_pages"] == 1
    assert db_path.is_file()
