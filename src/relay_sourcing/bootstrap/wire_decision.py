"""wire_decision (P00 stub; owner P03): demo decision policies from `ctx.policy`."""

from relay_sourcing.bootstrap.common import WireContext, decision_policies
from relay_sourcing.domain.models import DecisionPolicies

P00_STUB = True


async def provide(ctx: WireContext) -> DecisionPolicies:
    return decision_policies(ctx.policy)
