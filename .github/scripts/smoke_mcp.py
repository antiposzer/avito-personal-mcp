"""Exercise the installed console script through a real MCP stdio client."""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import Client, StdioServerParameters


async def main() -> None:
    with TemporaryDirectory() as state:
        server = StdioServerParameters(
            command="avito-personal-mcp",
            cwd=state,
            env={"AVITO_MCP_MONITOR_DB": str(Path(state) / "monitor.sqlite3")},
        )
        async with asyncio.timeout(45), Client(server) as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            assert {"avito_monitor_list", "avito_monitor_events"} <= tools

            watches = await client.call_tool("avito_monitor_list", {})
            assert not watches.is_error
            assert watches.structured_content == {"status": "ok", "watches": []}

            events = await client.call_tool("avito_monitor_events", {"after_id": 7})
            assert not events.is_error
            assert events.structured_content == {"status": "ok", "events": [], "next_cursor": 7}


if __name__ == "__main__":
    asyncio.run(main())
