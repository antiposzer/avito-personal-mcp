import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from avito_personal_mcp import server
from avito_personal_mcp.cli import build_parser, command_to_tool
from avito_personal_mcp.monitor import MonitorManager, WatchStore, validate_config


@pytest.mark.asyncio
async def test_monitor_tools_save_pause_and_preserve_empty_feed_cursor(tmp_path, monkeypatch):
    manager = MonitorManager(WatchStore(tmp_path / "server.db"))
    monkeypatch.setattr(server, "_monitor", manager)
    saved = await server.avito_monitor_save("Any product", city="Саратов", min_rating=4.8)
    assert saved["status"] == "ok"
    wid = saved["watch"]["id"]
    assert len((await server.avito_monitor_list())["watches"]) == 1
    assert (await server.avito_monitor_enable(wid, False))["status"] == "ok"
    assert not manager.store.list()[0]["enabled"]
    assert (await server.avito_monitor_events(42))["next_cursor"] == 42
    assert (await server.avito_monitor_save("Product", min_rating=8))["status"] == "invalid_request"


async def test_monitor_save_resets_diagnostics_over_stdio(tmp_path):
    store = WatchStore(tmp_path / "mcp-monitor.db")
    wid = store.save(validate_config("Original query"))["id"]
    assert store.claim(1000)["id"] == wid
    store.finish(wid, None, {"observed": 2}, 1001)
    store.enable(wid, False)
    previous = store.list()[0]
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "avito_personal_mcp.server"],
        env={"AVITO_MCP_MONITOR_DB": str(store.path)},
    )
    async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        tools = {tool.name: tool for tool in (await session.list_tools()).tools}
        assert {"avito_monitor_save", "avito_monitor_list", "avito_monitor_events"} <= tools.keys()
        save_schema = tools["avito_monitor_save"].input_schema
        assert save_schema["required"] == ["query"]
        assert set(save_schema["properties"]) == {
            "query", "city", "condition", "seller_type", "min_rating", "max_age_minutes", "watch_id"
        }
        before = await session.call_tool("avito_monitor_list", {})
        assert not before.is_error
        assert before.structured_content == {"status": "ok", "watches": [previous]}

        result = await session.call_tool(
            "avito_monitor_save", {"query": "Updated query", "watch_id": wid}
        )
        assert not result.is_error
        expected = dict(
            previous,
            config=validate_config("Updated query"),
            initialized=0,
            next_due=0,
            counts={},
            last_attempt=None,
            last_success=None,
            recent_runs=[],
            last_result_counts=None,
        )
        assert result.structured_content == {"status": "ok", "watch": expected}

        saved = await session.call_tool("avito_monitor_list", {})
        assert not saved.is_error
        assert saved.structured_content == {"status": "ok", "watches": [expected]}
        events = await session.call_tool("avito_monitor_events", {"watch_id": wid, "after_id": 42})
        assert not events.is_error
        assert events.structured_content == {"status": "ok", "events": [], "next_cursor": 42}

    assert WatchStore(store.path).list() == [expected]


def test_monitor_cli_commands_map_only_their_own_arguments():
    parser = build_parser()
    assert command_to_tool(parser.parse_args(["monitor-list"])) == ("avito_monitor_list", {})
    assert command_to_tool(parser.parse_args(["monitor-events", "--after-id", "42"])) == (
        "avito_monitor_events",
        {"after_id": 42, "limit": 100},
    )
