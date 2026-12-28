"""Starts the MCP servers and hands out their tools."""

import asyncio
import contextlib
import logging
import os
import sys
from contextlib import AsyncExitStack

from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools

from . import config

log = logging.getLogger("ledgercrew")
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

    def __init__(self, database_url=None):
        self.database_url = database_url or config.database_url()

    async def __aenter__(self):
        # Workers must use the scoped URL, never the parent account database.
        env = dict(os.environ, DATABASE_URL=self.database_url)
        env.pop("NEON_DATABASE_URL", None)
        client = MultiServerMCPClient(
            {
                name: {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": ["-m", f"ledgercrew.mcp_servers.{name}"],
                    "env": env,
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


class SharedToolbox:
    """Keeps the MCP servers running between cases. Starting them is slow on a small machine."""

    def __init__(self):
        self._ready = asyncio.get_running_loop().create_future()
        self._broken = asyncio.Event()
        self._closing = False
        # One task opens and closes the servers, because their connections require that.
        self._owner = asyncio.create_task(self._run())

    async def _run(self) -> None:
        while not self._closing:
            try:
                async with Toolbox() as toolbox:
                    self._ready.set_result(toolbox)
                    await self._broken.wait()
            except Exception:
                # Stopping during the start can turn the cancel into another error.
                if self._closing:
                    return
                log.exception("the MCP servers stopped")
                await asyncio.sleep(1)
            self._renew()

    def _renew(self) -> None:
        if self._ready.done():
            self._ready = asyncio.get_running_loop().create_future()
        self._broken = asyncio.Event()

    async def get(self) -> Toolbox:
        return await asyncio.wait_for(asyncio.shield(self._ready), 120)

    def restart(self) -> None:
        """After a failed case the servers may be the reason, so the next case gets new ones."""
        if self._ready.done():
            self._ready = asyncio.get_running_loop().create_future()
            self._broken.set()

    async def close(self) -> None:
        self._closing = True
        self._owner.cancel()
        with contextlib.suppress(BaseException):
            await self._owner
