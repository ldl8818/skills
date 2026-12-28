#!/usr/bin/env python3
"""Stable executable entrypoint for the unified lookup MCP provider.

The MCP has no copy of lookup: it serves the scripts next to this file. A client may keep this
process open for days, so before each request the entrypoint checks whether those scripts changed
and, if so, loads them afresh and tells the client that the tool list changed. An update that
cannot be loaded (for example a half-saved file) keeps the last good version in service.
"""
import asyncio
import importlib
from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parent


class LiveTools:
    """The current FastMCP tool set, rebuilt when a lookup script changes."""

    def __init__(self, scripts=SCRIPTS):
        self.scripts = scripts
        self.stamp = self.fingerprint()
        self.server = self.load()

    def fingerprint(self):
        return tuple(sorted((p.name, s.st_mtime_ns, s.st_size) for p in self.scripts.glob("*.py")
                            for s in (p.stat(),)))

    def load(self):
        old = {name: module for name, module in list(sys.modules.items())
               if name != "__main__" and Path(getattr(module, "__file__", None) or "/").parent == self.scripts}
        for name in old:
            del sys.modules[name]
        importlib.invalidate_caches()
        try:
            return importlib.import_module("lookup_mcp").build_server()
        except BaseException:
            for name in [n for n, m in list(sys.modules.items())
                         if n != "__main__" and Path(getattr(m, "__file__", None) or "/").parent == self.scripts]:
                del sys.modules[name]
            sys.modules.update(old)
            raise

    def refresh(self):
        """Return True when a new version went into service."""
        try:
            stamp = self.fingerprint()
            if stamp == self.stamp:
                return False
            self.stamp = stamp  # a broken version is retried only after the next change
            self.server = self.load()
            return True
        except Exception as error:
            print(f"lookup-mcp: kept previous version, reload failed: {type(error).__name__}", file=sys.stderr)
            return False


async def main():
    from mcp.server.lowlevel import NotificationOptions, Server
    from mcp.server.stdio import stdio_server

    sys.path.insert(0, str(SCRIPTS))
    sys.dont_write_bytecode = True
    live = LiveTools()
    server = Server("lookup", instructions=live.server.instructions)

    async def current():
        if live.refresh():
            await server.request_context.session.send_tool_list_changed()
        return live.server

    @server.list_tools()
    async def list_tools():
        return await (await current()).list_tools()

    @server.call_tool(validate_input=False)  # FastMCP validates against the current signature
    async def call_tool(name, arguments):
        return await (await current()).call_tool(name, arguments)

    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options(
            NotificationOptions(tools_changed=True)))


if __name__ == "__main__":
    asyncio.run(main())
