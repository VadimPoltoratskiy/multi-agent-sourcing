"""McpOpsClient (P00 stub; owner P04): `OpsClient` over an MCP client session."""

from typing import Any, Literal

from relay_sourcing.domain.models import CardRef, CardUpdate, Confirmation, DraftPO, Opportunity

P00_STUB = True


class McpOpsClient:
    def __init__(self, client: Any) -> None:
        self._client = client

    async def post_approval_card(self, opportunity: Opportunity) -> CardRef:
        raise NotImplementedError("P04")

    async def update_card(
        self,
        offer_id: str,
        status: Literal["rejected", "expired", "po_refused"],
        code: str | None = None,
    ) -> CardUpdate:
        raise NotImplementedError("P04")

    async def create_draft_po(self, offer_id: str) -> DraftPO:
        raise NotImplementedError("P04")

    async def post_confirmation(self, offer_id: str) -> Confirmation:
        raise NotImplementedError("P04")
