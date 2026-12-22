"""Starts the MCP servers and hands out their tools."""

import os
import sys
from contextlib import AsyncExitStack

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from . import config

SERVERS = ("procurement", "vendors", "ledger", "memory")

# The only tools each agent can see. The writing tools, record_decision and save_note, are in
# no list.
AGENT_TOOLS = {
    "matcher": {"get_purchase_order", "find_orders_for_vendor", "recall_notes"},
    "risk": {"get_vendor", "search_vendors", "past_invoices", "recall_notes"},
}


class ToolError(RuntimeError):
    pass


class Toolbox:
    """Keeps one session open per server, instead of a new process for every call."""

    async def __aenter__(self):
        client = MultiServerMCPClient(
            {
                name: {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": ["-m", f"ledgercrew.mcp_servers.{name}"],
                    "env": {**os.environ, "DATABASE_URL": config.database_url()},
                }
                for name in SERVERS
            }
        )
        self._stack = AsyncExitStack()
        self._sessions, self._tools = {}, {}
        try:
            for name in SERVERS:
                session = await self._stack.enter_async_context(client.session(name))
                for tool in await load_mcp_tools(session):
                    self._tools[tool.name] = tool
                    self._sessions[tool.name] = session
        except BaseException:
            await self._stack.aclose()
            raise
        return self

    async def __aexit__(self, *exc):
        return await self._stack.__aexit__(*exc)

    def for_agent(self, agent: str) -> list:
        return [self._tools[name] for name in sorted(AGENT_TOOLS[agent])]

    async def call(self, tool: str, **args) -> dict:
        """Call a tool from our own code, without a model."""
        result = await self._sessions[tool].call_tool(tool, args)
        if result.isError:
            raise ToolError(f"{tool}: {result.content[0].text if result.content else 'failed'}")
        return result.structuredContent
