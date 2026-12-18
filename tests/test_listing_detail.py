import sys
from datetime import datetime
from unittest.mock import AsyncMock, Mock

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from avito_personal_mcp import listing_detail
from avito_personal_mcp.listing_date import SARATOV
from avito_personal_mcp.listing_detail import (
    ListingDetailError,
    extract_listing_id,
    normalize_detail,
    resolve_listing_url,
)


def test_extract_listing_id_from_integer():
    assert extract_listing_id(7873932069) == 7873932069


def test_extract_listing_id_from_numeric_string():
    assert extract_listing_id("7873932069") == 7873932069


def test_extract_listing_id_from_url():
    url = "https://www.avito.ru/city/category/example_7873932069"
    assert extract_listing_id(url) == 7873932069


def test_extract_listing_id_rejects_invalid_reference():
    with pytest.raises(ListingDetailError, match="Could not extract"):
        extract_listing_id("https://www.avito.ru/profile")


def test_normalize_detail():
    raw = {
        "title": "  Example listing  ",
        "price": "1 200 ₽",
        "description": "  Example   description ",
        "params": ["Condition: used", "  Brand: Example  "],
        "seller_name": " Seller ",
        "expired": True,
        "can_activate": True,
    }

    reference = datetime(2026, 10, 6, 22, 30, tzinfo=SARATOV)
    assert normalize_detail(raw, 1234567890, "https://www.avito.ru/x_1234567890", reference) == {
        "id": 1234567890,
        "url": "https://www.avito.ru/x_1234567890",
        "title": "Example listing",
        "price": "1 200 ₽",
        "description": "Example description",
        "params": ["Condition: used", "Brand: Example"],
        "seller_name": "Seller",
        "state": "inactive",
        "date": None,
        "date_iso": None,
        "date_precision": None,
        "date_observed_at": "2026-10-06T22:30:00+04:00",
        "date_timezone": "Europe/Saratov",
        "date_year_inferred": False,
        "date_parse_status": "missing",
        "date_source": None,
    }


def test_normalize_description_preserves_paragraphs_and_full_text():
    result = normalize_detail(
        {"description": "  First   paragraph.\n\n\nSecond\tparagraph.  \n"},
        1234567890,
        "https://www.avito.ru/item_1234567890",
    )
    assert result["description"] == "First paragraph.\n\nSecond paragraph."


async def test_public_detail_does_not_require_authenticated_header(monkeypatch):
    url = "https://www.avito.ru/saratov/telefony/phone_1234567890"
    page = AsyncMock()
    page.url = url
    page.locator = Mock(return_value=AsyncMock(count=AsyncMock(return_value=0)))
    page.evaluate.return_value = {
        "has_title_marker": True,
        "title": "Phone",
        "description": "Full public description",
        "params": [],
    }
    auth = AsyncMock(return_value=False)
    monkeypatch.setattr(listing_detail, "has_authenticated_marker", auth)
    result = await listing_detail.discover_listing_detail(page, "https://www.avito.ru", url)
    assert result["description"] == "Full public description"
    assert result["id"] == 1234567890
    auth.assert_not_awaited()


async def test_bare_id_detail_still_requires_authenticated_session(monkeypatch):
    url = "https://www.avito.ru/saratov/telefony/phone_1234567890"
    page = AsyncMock()
    page.url = url
    monkeypatch.setattr(
        listing_detail,
        "discover_own_listings",
        AsyncMock(return_value=[{"id": 1234567890, "url": url}]),
    )
    monkeypatch.setattr(listing_detail, "has_authenticated_marker", AsyncMock(return_value=False))
    with pytest.raises(ListingDetailError, match="authentication is unavailable"):
        await listing_detail.discover_listing_detail(page, "https://www.avito.ru", 1234567890)
    page.evaluate.assert_not_awaited()


@pytest.mark.parametrize(
    "redirect",
    [
        "https://example.test/phone_1234567890",
        "https://www.avito.ru/profile/login",
        "https://www.avito.ru/saratov/telefony/phone_1234567891",
    ],
)
async def test_public_detail_rejects_off_origin_or_wrong_listing_redirect(redirect):
    url = "https://www.avito.ru/saratov/telefony/phone_1234567890"
    page = AsyncMock()
    page.url = redirect
    page.goto.return_value = None
    with pytest.raises(ListingDetailError, match="Navigation"):
        await listing_detail.discover_listing_detail(page, "https://www.avito.ru", url)
    page.evaluate.assert_not_awaited()


async def test_resolve_listing_url_uses_exact_public_url_without_own_listing_lookup(
    monkeypatch: pytest.MonkeyPatch,
):
    async def unexpected_lookup(*_args, **_kwargs):
        raise AssertionError("An explicit listing URL must not inspect own listings")

    monkeypatch.setattr(
        "avito_personal_mcp.listing_detail.discover_own_listings", unexpected_lookup
    )

    assert await resolve_listing_url(
        None,  # type: ignore[arg-type]
        "https://www.avito.ru",
        "https://www.avito.ru/city/category/exact_listing_1234567890?context=search",
    ) == (1234567890, "https://www.avito.ru/city/category/exact_listing_1234567890")


async def test_resolve_listing_url_resolves_bare_id_only_from_own_listings(
    monkeypatch: pytest.MonkeyPatch,
):
    async def own_listings(*_args, **_kwargs):
        return [{"id": 1234567890, "url": "https://www.avito.ru/own_1234567890"}]

    monkeypatch.setattr("avito_personal_mcp.listing_detail.discover_own_listings", own_listings)

    assert await resolve_listing_url(None, "https://www.avito.ru", 1234567890) == (
        1234567890,
        "https://www.avito.ru/own_1234567890",
    )


async def test_resolve_listing_url_rejects_unknown_bare_id_without_guessing_url(
    monkeypatch: pytest.MonkeyPatch,
):
    async def no_own_listings(*_args, **_kwargs):
        return []

    monkeypatch.setattr("avito_personal_mcp.listing_detail.discover_own_listings", no_own_listings)

    with pytest.raises(ListingDetailError, match="URLs are never guessed from IDs"):
        await resolve_listing_url(None, "https://www.avito.ru", "1234567890")

@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        (1, 1),
        (" 0001 ", 1),
        ("https://www.avito.ru/city_1234/category/phone_5678", 5678),
        ("https://www.avito.ru/city/phone_1234/?context=search#photos", 1234),
    ],
)
def test_extract_listing_id_accepts_positive_id_and_final_url_segment(reference, expected):
    assert extract_listing_id(reference) == expected


@pytest.mark.parametrize("reference", [0, -1, "0", "0000", "https://www.avito.ru/item_0000"])
def test_extract_listing_id_rejects_nonpositive_id(reference):
    with pytest.raises(ListingDetailError, match="Listing id must be positive"):
        extract_listing_id(reference)


@pytest.mark.parametrize(
    "reference",
    [
        "https://www.avito.ru/item_1234/details",
        "https://www.avito.ru/city?q=item_1234",
        "https://www.avito.ru/city#item_1234",
        "https://[broken/item_1234",
        "https:///item_1234",
        "item_1234",
        "ftp://www.avito.ru/item_1234",
        "²",
        pytest.param("9" * 5000, id="oversized-numeric-id"),
    ],
)
def test_extract_listing_id_rejects_ambiguous_or_malformed_reference(reference):
    with pytest.raises(ListingDetailError, match="Could not extract listing id"):
        extract_listing_id(reference)


@pytest.mark.parametrize("reference", [True, False, None, 1.5])
def test_extract_listing_id_rejects_unsupported_types(reference):
    with pytest.raises(ListingDetailError, match="Listing reference must be an id or Avito URL"):
        extract_listing_id(reference)


@pytest.mark.asyncio
async def test_listing_reference_validation_over_mcp_stdio(tmp_path):
    url = "https://www.avito.ru/city_1234/category/phone_5678"
    server_code = """
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from avito_personal_mcp import listing_detail, server
from avito_personal_mcp.listing_date import SARATOV

url = "https://www.avito.ru/city_1234/category/phone_5678"
page = AsyncMock()
page.url = url
page.goto.side_effect = AssertionError("Unexpected navigation")
page.locator = Mock(return_value=AsyncMock(count=AsyncMock(return_value=0)))
page.evaluate.return_value = {
    "has_title_marker": True, "title": "Phone", "displayed_id": "5678"
}
server.connect_to_chrome = AsyncMock(return_value=SimpleNamespace(close=AsyncMock()))
server.find_avito_page = Mock(return_value=page)
server.list_open_pages = AsyncMock(return_value=[{"url": url, "title": "Phone"}])
listing_detail.now_in_saratov = lambda: datetime(2026, 12, 18, 12, tzinfo=SARATOV)
server.main()
"""
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-c", server_code],
        env={
            "AVITO_MCP_CDP_URL": "http://127.0.0.1:1",
            "AVITO_MCP_ORIGIN": "https://www.avito.ru",
            "AVITO_MCP_MONITOR_DB": str(tmp_path / "monitor.db"),
            "AVITO_MCP_MONITOR_PORT": "0",
        },
    )
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            schema = tools["avito_get_listing"].input_schema
            assert schema["required"] == ["reference"]
            assert schema["properties"]["reference"]["anyOf"] == [
                {"type": "integer"},
                {"type": "string"},
            ]
            for bad_reference, expected_message in [
                ("0", "Listing id must be positive"),
                (
                    "https://[broken/item_1234",
                    "Could not extract listing id from the supplied reference",
                ),
                (
                    "https://www.avito.ru/item_1234/details",
                    "Could not extract listing id from the supplied reference",
                ),
            ]:
                response = await session.call_tool(
                    "avito_get_listing", arguments={"reference": bad_reference}
                )
                assert not response.is_error
                assert response.structured_content == {
                    "status": "listing_unavailable",
                    "message": expected_message,
                }

            response = await session.call_tool("avito_get_listing", arguments={"reference": url})
            assert not response.is_error
            assert response.structured_content == {
                "status": "ok",
                "listing": {
                    "id": 5678,
                    "url": url,
                    "title": "Phone",
                    "price": None,
                    "description": None,
                    "params": [],
                    "seller_name": None,
                    "state": "active_or_unknown",
                    "date": None,
                    "date_iso": None,
                    "date_precision": None,
                    "date_observed_at": "2026-12-18T12:00:00+04:00",
                    "date_timezone": "Europe/Saratov",
                    "date_year_inferred": False,
                    "date_parse_status": "missing",
                    "date_source": None,
                },
            }

            assert tools["avito_selfcheck"].input_schema["properties"] == {}
            response = await session.call_tool("avito_selfcheck", arguments={})
            assert not response.is_error
            assert response.structured_content == {
                "status": "ok",
                "version": "0.1.0rc3",
                "cdp_url": "http://127.0.0.1:1",
                "open_pages": 1,
                "avito_pages": 1,
            }
    assert (tmp_path / "monitor.db").is_file()
