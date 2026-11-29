"""Shared helpers: logging setup and the tool-call logging middleware."""

import logging
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from mcp import types as mt

logger = logging.getLogger("remote_mcp.tools")


class _TimezoneFormatter(logging.Formatter):
    """ISO 8601 timestamps with an explicit offset, e.g. 2026-11-29T10:15:30.123+00:00."""

    def __init__(self, tz: ZoneInfo):
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
        self._tz = tz

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, self._tz).isoformat(
            timespec="milliseconds"
        )


def setup_logging(level: str, timezone: str) -> None:
    """Send every log line, ours and the libraries', through one formatter."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_TimezoneFormatter(ZoneInfo(timezone)))

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

    # FastMCP installs its own handler and stops propagation: route it through ours.
    fastmcp_logger = logging.getLogger("fastmcp")
    fastmcp_logger.handlers.clear()
    fastmcp_logger.propagate = True
    fastmcp_logger.setLevel(level)

    # httpx logs each request with its full query string, which can hold filter
    # values. SupabaseClient logs its own line without them.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


class ToolCallLogger(Middleware):
    """Log every tool call: name, which arguments were given, duration, outcome.

    Argument values are not logged: filters can hold customer identifiers.
    """

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        name = context.message.name
        args = context.message.arguments or {}
        table = args.get("table", "-")
        logger.info("tool call: %s table=%s args=%s", name, table, sorted(args))
        start = time.perf_counter()
        try:
            result = await call_next(context)
        except Exception as exc:
            elapsed = (time.perf_counter() - start) * 1000
            # First line only: validation errors span several lines and echo input values.
            reason = str(exc).splitlines()[0] if str(exc) else ""
            logger.warning(
                "tool failed: %s table=%s after %.0f ms: %s: %s",
                name, table, elapsed, type(exc).__name__, reason,
            )
            raise
        elapsed = (time.perf_counter() - start) * 1000
        logger.info("tool done: %s table=%s in %.0f ms", name, table, elapsed)
        return result
