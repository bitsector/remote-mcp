from typing import Any, Literal

import httpx
from fastmcp.exceptions import ToolError
from pydantic import BaseModel

Operator = Literal["eq", "neq", "gt", "gte", "lt", "lte", "like", "ilike"]
# PostgREST query parameters, not filterable columns.
RESERVED = {"select", "order", "limit", "offset", "and", "or", "not", "columns", "on_conflict"}


class Filter(BaseModel):
    column: str
    op: Operator = "eq"
    value: str | int | float | bool


class SupabaseClient:
    """Read-only access to an allowlisted set of tables."""

    def __init__(self, http: httpx.AsyncClient, allowed_tables: frozenset[str]):
        self._http = http
        self._allowed = allowed_tables

    @property
    def tables(self) -> list[str]:
        return sorted(self._allowed)

    async def _get(self, path: str, params: list[tuple[str, str]] | None = None) -> Any:
        try:
            response = await self._http.get(path, params=params)
        except httpx.HTTPError as exc:
            raise ToolError(f"Supabase unreachable ({type(exc).__name__})") from exc
        if response.is_error:
            # PostgREST explains errors in "message"; never echo request headers.
            try:
                detail = response.json().get("message", "")
            except (ValueError, AttributeError):
                detail = ""
            raise ToolError(f"Supabase returned {response.status_code}: {detail}")
        return response.json()

    def _check(self, table: str) -> None:
        # The secret key bypasses RLS, so this check is the access boundary.
        if table not in self._allowed:
            raise ToolError(f"Table not allowed. Available: {self.tables}")

    async def describe(self, table: str) -> dict[str, Any]:
        self._check(table)
        schema = await self._get("/")
        definition = schema.get("definitions", {}).get(table)
        if definition is None:
            raise ToolError(f"Table '{table}' is not exposed by the Data API")
        required = set(definition.get("required", []))
        return {
            name: {
                "type": prop.get("format") or prop.get("type"),
                "required": name in required,
            }
            for name, prop in definition.get("properties", {}).items()
        }

    async def select(
        self,
        table: str,
        columns: list[str] | None,
        filters: list[Filter],
        order_by: str | None,
        descending: bool,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        self._check(table)
        names = [*(columns or []), *(f.column for f in filters)]
        if order_by:
            names.append(order_by)
        # Plain identifiers only: blocks embedded joins such as "users(*)", which
        # would read tables outside the allowlist.
        if bad := [n for n in names if not (n.isidentifier() and n.isascii())]:
            raise ToolError(f"Invalid column names: {bad}")
        if bad := [f.column for f in filters if f.column in RESERVED]:
            raise ToolError(f"Cannot filter on reserved names: {bad}")

        params = [("select", ",".join(columns) if columns else "*")]
        for f in filters:
            value = str(f.value).lower() if isinstance(f.value, bool) else str(f.value)
            params.append((f.column, f"{f.op}.{value}"))
        if order_by:
            params.append(("order", f"{order_by}.{'desc' if descending else 'asc'}"))
        params += [("limit", str(limit)), ("offset", str(offset))]
        return await self._get(f"/{table}", params)
