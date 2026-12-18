"""`McpOpsClient`: the `OpsClient` port over one ops-mcp client session (ADR-010, SEC-Q2).

Used only by the approval and act nodes. It never exposes a tool list to any model. Tool results
are validated into the A4.7 models; nothing from a tool error text is used or logged. Calls are
serialised by an `asyncio.Lock` (sibling `Send` branches share one client). Error mapping (A6):
refusal codes become `OpsRefused`, `store_unavailable` becomes `StoreUnavailable("ops")`,
`slack_unavailable` and any transport or protocol failure become `TransientError`.
"""

import asyncio
from collections.abc import Mapping
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from relay_sourcing.domain.models import (
    CardRef,
    CardUpdate,
    Confirmation,
    DraftPO,
    Opportunity,
    OpsErrorCode,
    OpsRefused,
    StoreUnavailable,
    TransientError,
)

_R = TypeVar("_R", bound=BaseModel)
_REFUSALS: frozenset[str] = frozenset(
    {
        "unknown_offer",
        "no_card",
        "not_approved",
        "quantity_exceeds_offer",
        "exceeds_max_po",
        "no_draft_po",
        "invalid_argument",
    }
)


class ToolSession(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any: ...


def _error_code(structured: Any) -> str | None:
    if not isinstance(structured, Mapping):
        return None
    inner = structured.get("error")
    code = inner.get("code") if isinstance(inner, Mapping) else None
    return code if isinstance(code, str) else None


class McpOpsClient:
    def __init__(self, client: ToolSession) -> None:
        self._client = client
        self._lock = asyncio.Lock()

    async def _call(self, tool: str, arguments: dict[str, Any], model: type[_R]) -> _R:
        failed = False
        result: Any = None
        async with self._lock:
            try:
                result = await self._client.call_tool(tool, arguments)
            except Exception:
                failed = True
        if failed:
            raise TransientError("ops_mcp_unavailable")
        structured = getattr(result, "structured_content", None)
        if getattr(result, "is_error", False):
            code = _error_code(structured)
            if code in _REFUSALS:
                raise OpsRefused(_as_code(code))
            if code == "store_unavailable":
                raise StoreUnavailable("ops")
            if code == "slack_unavailable":
                raise TransientError("slack_unavailable")
            raise TransientError("ops_mcp_unavailable")
        try:
            return model.model_validate(structured)
        except ValidationError:
            raise TransientError("ops_mcp_unavailable") from None

    async def post_approval_card(self, opportunity: Opportunity) -> CardRef:
        return await self._call(
            "post_approval_card",
            {
                "opportunity": opportunity.model_dump(mode="json"),
                "run_id": opportunity.run_id,
                "thread_id": opportunity.run_id,
            },
            CardRef,
        )

    async def update_card(
        self,
        offer_id: str,
        status: Literal["rejected", "expired", "po_refused"],
        code: str | None = None,
    ) -> CardUpdate:
        arguments: dict[str, Any] = {"offer_id": offer_id, "status": status}
        if code is not None:
            arguments["code"] = code
        return await self._call("update_card", arguments, CardUpdate)

    async def create_draft_po(self, offer_id: str) -> DraftPO:
        return await self._call("create_draft_po", {"offer_id": offer_id}, DraftPO)

    async def post_confirmation(self, offer_id: str) -> Confirmation:
        return await self._call("post_confirmation", {"offer_id": offer_id}, Confirmation)


def _as_code(code: str) -> OpsErrorCode:
    return code  # type: ignore[return-value]  # membership in _REFUSALS was checked
