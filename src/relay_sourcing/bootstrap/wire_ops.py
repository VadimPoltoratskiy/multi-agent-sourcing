"""wire_ops (P00 stub; owner P05): in-memory ops state, alerts and telemetry."""

import asyncio

from relay_sourcing.adapters.fakes import (
    InMemoryBacking,
    InMemoryOpsState,
    RecordingAlerts,
    RecordingTelemetry,
)
from relay_sourcing.bootstrap.common import (
    OpsWiring,
    WireContext,
    guard_policy,
    trigger_policy,
)
from relay_sourcing.graph.deps import GuardDeps
from relay_sourcing.ports import DecisionStore

P00_STUB = True


async def provide(ctx: WireContext, *, decisions: DecisionStore) -> OpsWiring:
    backing = ctx.backing or InMemoryBacking()
    ops_state = InMemoryOpsState(backing)
    alerts = RecordingAlerts()
    telemetry = RecordingTelemetry()
    return OpsWiring(
        guard=GuardDeps(
            ops_state=ops_state,
            alerts=alerts,
            telemetry=telemetry,
            decisions=decisions,
            now=ctx.now,
            sleep=asyncio.sleep,
            jitter=None,
        ),
        guard_policy=guard_policy(ctx.policy),
        trigger_policy=trigger_policy(ctx.policy, ctx.sources),
        ops_state=ops_state,
        alerts=alerts,
        telemetry=telemetry,
    )
