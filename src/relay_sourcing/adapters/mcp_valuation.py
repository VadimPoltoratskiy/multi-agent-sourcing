"""valuation-mcp tool contracts and the client adapter (SPEC-02, S02-AC-18, S02-AC-20, S02-AC-28,
S02-AC-32; DESIGN 3.3, ADR-010). ARCH-04.

`McpValuation(session)` is the `Comparables` port over one MCP client session; `.specialist` and
`.classical` are the two `price` ports (their method names collide, so they are separate views).
Tool results are validated with the domain result models; nothing from a tool error text is used.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Annotated, Any, Literal, Protocol

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
)

from relay_sourcing.domain.models import (
    Allowance,
    ClassicalEstimate,
    ComparablesResult,
    EstimatorUnavailable,
    NormalisedOffer,
    RefusedKind,
    SpecialistEstimate,
    SpecialistRejected,
    Usage,
)

ToolName = Literal["price_specialist", "comparables", "price_classical"]
TOOL_NAMES: tuple[str, ...] = ("price_specialist", "comparables", "price_classical")
ErrorCode = Literal[
    "invalid_input", "rejected", "unavailable", "model_unavailable", "budget_refused"
]
_Component = Literal["specialist", "comparables", "classical"]
SOLD_ID_PATTERN = r"^sh-[0-9]{7}$"


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ComparablesArgs(_Args):
    offer: NormalisedOffer
    k: int = Field(ge=1)
    allowance: Allowance
    sold_before: AwareDatetime | None = None
    exclude_ids: list[Annotated[str, StringConstraints(pattern=SOLD_ID_PATTERN)]] = Field(
        default_factory=list, max_length=1
    )


class PriceArgs(_Args):
    offer: NormalisedOffer
    allowance: Allowance


class ToolError(BaseModel):
    """The error shape of every tool (no stack trace, SQL, path, setting value or secret)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: ErrorCode
    field: str | None = None
    message: str = Field(max_length=200)
    reason_code: str | None = Field(default=None, max_length=64)


def error_payload(error: ToolError) -> dict[str, Any]:
    return {"error": error.model_dump(mode="json")}


class ToolSession(Protocol):
    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any: ...


def _refusal_kind(reason: str | None) -> RefusedKind:
    return "cost" if reason == "cost" else "tokens"


class McpValuation:
    """`Comparables` over a valuation-mcp client session."""

    def __init__(self, session: ToolSession) -> None:
        self._session = session
        self.specialist = _McpSpecialist(self)
        self.classical = _McpClassical(self)

    async def call(self, tool: ToolName, arguments: dict[str, Any], component: _Component) -> Any:
        """Return `structured_content`, or the `ToolError` of a refusal; raise the port errors."""
        failed = False
        result: Any = None
        try:
            result = await self._session.call_tool(tool, arguments)
        except Exception:
            failed = True
        if failed:
            raise EstimatorUnavailable(component, "transport")
        structured = getattr(result, "structured_content", None)
        if getattr(result, "is_error", False):
            error = _parse_error(structured)
            if error is None:
                raise EstimatorUnavailable(component, "tool_error")
            if error.code == "budget_refused":
                return error
            if error.code == "rejected":
                raise SpecialistRejected(error.reason_code or "rejected")
            if error.code == "invalid_input":
                raise EstimatorUnavailable(component, "invalid_input")
            if error.code == "model_unavailable":
                raise EstimatorUnavailable(component, "model_unavailable")
            raise EstimatorUnavailable(component, error.reason_code or "unavailable")
        if not isinstance(structured, dict):
            raise EstimatorUnavailable(component, "bad_result")
        return structured

    async def search(
        self,
        offer: NormalisedOffer,
        k: int,
        allowance: Allowance,
        sold_before: datetime | None = None,
        exclude_ids: Sequence[str] = (),
    ) -> ComparablesResult:
        args = ComparablesArgs(
            offer=offer,
            k=k,
            allowance=allowance,
            sold_before=sold_before,
            exclude_ids=list(exclude_ids),
        )
        payload = await self.call("comparables", _dump(args), "comparables")
        if isinstance(payload, ToolError):
            return ComparablesResult(
                comparables=None,
                usage=Usage.refusal(
                    _refusal_kind(payload.reason_code), "valuation-mcp/comparables"
                ),
            )
        try:
            return ComparablesResult.model_validate(payload)
        except ValidationError:
            raise EstimatorUnavailable("comparables", "bad_result") from None


class _McpSpecialist:
    def __init__(self, owner: McpValuation) -> None:
        self._owner = owner

    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> SpecialistEstimate:
        payload = await self._owner.call(
            "price_specialist", _dump(PriceArgs(offer=offer, allowance=allowance)), "specialist"
        )
        if isinstance(payload, ToolError):
            return SpecialistEstimate(
                price=None,
                usage=Usage.refusal(_refusal_kind(payload.reason_code), "valuation-mcp/specialist"),
            )
        try:
            return SpecialistEstimate.model_validate(payload)
        except ValidationError:
            raise EstimatorUnavailable("specialist", "bad_result") from None


class _McpClassical:
    def __init__(self, owner: McpValuation) -> None:
        self._owner = owner

    async def price(self, offer: NormalisedOffer, allowance: Allowance) -> ClassicalEstimate:
        payload = await self._owner.call(
            "price_classical", _dump(PriceArgs(offer=offer, allowance=allowance)), "classical"
        )
        if isinstance(payload, ToolError):
            return ClassicalEstimate(
                price=None,
                classical_model_version=None,
                usage=Usage.refusal(_refusal_kind(payload.reason_code), "valuation-mcp/classical"),
            )
        try:
            return ClassicalEstimate.model_validate(payload)
        except ValidationError:
            raise EstimatorUnavailable("classical", "bad_result") from None


def _dump(args: BaseModel) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(args.model_dump_json(exclude_none=True))
    return result


def _parse_error(structured: Any) -> ToolError | None:
    if not isinstance(structured, Mapping):
        return None
    inner = structured.get("error")
    if not isinstance(inner, Mapping):
        return None
    try:
        return ToolError.model_validate(dict(inner))
    except ValidationError:
        return None
