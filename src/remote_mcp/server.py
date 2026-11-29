import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx
from fastmcp import Context, FastMCP
from pydantic import Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from remote_mcp.config import Settings
from remote_mcp.util import ToolCallLogger, setup_logging
from remote_mcp.supabase import Filter, SupabaseClient

logger = logging.getLogger(__name__)


def create_server(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> FastMCP:
    @asynccontextmanager
    async def lifespan(_: FastMCP) -> AsyncIterator[dict[str, Any]]:
        async with httpx.AsyncClient(
            base_url=settings.rest_url,
            # sb_secret_ keys go in apikey only; they are not JWTs, so no Bearer.
            headers={
                "apikey": settings.supabase_secret_key.get_secret_value(),
                "Accept-Profile": "erp",  # the tables are not in "public"
            },
            timeout=15,
            transport=transport,  # tests inject a mock here
        ) as http:
            logger.info("server starting: Supabase project %s", settings.supabase_project_ref)
            # No "stopping" line here: on SIGTERM (Cloud Run) the process exits before
            # this code resumes. uvicorn logs "Shutting down" / "Finished server process".
            yield {"db": SupabaseClient(http, settings.allowed_tables)}

    mcp = FastMCP(
        "remote-mcp",
        lifespan=lifespan,
        mask_error_details=True,
        middleware=[ToolCallLogger()],
    )
    read_only = {"readOnlyHint": True}

    @mcp.tool(annotations=read_only)
    def list_tables(ctx: Context) -> list[str]:
        """List the tables this server can read."""
        return ctx.lifespan_context["db"].tables

    @mcp.tool(annotations=read_only)
    async def describe_table(table: str, ctx: Context) -> dict[str, Any]:
        """Return each column's name, type and whether it is required."""
        return await ctx.lifespan_context["db"].describe(table)

    @mcp.tool(annotations=read_only)
    async def query_table(
        table: str,
        ctx: Context,
        columns: list[str] | None = None,
        filters: list[Filter] | None = None,
        order_by: str | None = None,
        descending: bool = False,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> list[dict[str, Any]]:
        """Read rows from one table. Filters are combined with AND."""
        return await ctx.lifespan_context["db"].select(
            table, columns, filters or [], order_by, descending, limit, offset
        )

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    return mcp


def main() -> None:
    settings = Settings()
    setup_logging(settings.log_level, settings.log_timezone)
    logger.info(
        "config: host=%s port=%d tables=%d log_level=%s timezone=%s",
        settings.host, settings.port, len(settings.allowed_tables),
        settings.log_level, settings.log_timezone,
    )
    create_server(settings).run(
        transport="http",
        host=settings.host,
        port=settings.port,
        stateless_http=True,  # any instance can serve any request
        json_response=True,
        show_banner=False,
        # Let uvicorn's access lines go through our formatter, with the timezone.
        uvicorn_config={"log_config": None},
    )


if __name__ == "__main__":
    main()
