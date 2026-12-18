"""wire_approval: the approval node deps, the decision store, the thread lock and the decision path.

Fake mode (no pools): P00's `SpyOpsClient` wrapped by a console echo (so `relay demo` still prints
the cards, S04-AC-28) and the in-memory decision store. Postgres mode: `McpOpsClient` over a
spawned ops-mcp child (`ctx.spawn("ops", {})`: the spawner builds its env, credentials included),
and the Postgres decision store plus `pg_thread_lock` on the process's own role pool (`app`, or the
local `decider` pool of `relay demo --postgres`). The buyers file is read only in decider mode.
"""

import asyncio
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any, Literal, TextIO

import yaml

from relay_sourcing.adapters import slack_cards
from relay_sourcing.adapters.fakes import InMemoryBacking, InMemoryDecisionStore, SpyOpsClient
from relay_sourcing.adapters.mcp_ops import McpOpsClient
from relay_sourcing.adapters.postgres.approval import PostgresDecisionStore, pg_thread_lock
from relay_sourcing.bootstrap import resume
from relay_sourcing.bootstrap.common import (
    ApprovalWiring,
    Runtime,
    WireContext,
    new_thread_lock,
)
from relay_sourcing.config import PolicySettings
from relay_sourcing.domain.approval import BuyerRegistry, parse_buyers
from relay_sourcing.domain.models import Category, Clock
from relay_sourcing.graph.deps import ApprovalDeps
from relay_sourcing.ports import DecisionPath, DecisionStore

__all__ = ["DecisionPathFactory", "bounded_pg_lock", "load_buyers", "provide"]


def bounded_pg_lock(pool: Any) -> Callable[[str], AbstractAsyncContextManager[None]]:
    """Thread lock on dedicated connections, with concurrent holders capped below the pool size.

    A holder resumes the graph, which needs working-pool connections; capping holders at
    `max_size - 1` keeps one connection free so concurrent resumes never starve the pool.
    """
    limit = asyncio.Semaphore(max(1, int(getattr(pool, "max_size", 5)) - 1))

    @asynccontextmanager
    async def lock(thread_id: str) -> AsyncIterator[None]:
        async with limit, pg_thread_lock(pool, thread_id):
            yield

    return lock


def load_buyers(policy: PolicySettings, categories: tuple[Category, ...]) -> BuyerRegistry:
    """Parse `BUYERS_FILE`; a bad file raises `BuyersFileError` (the caller refuses to start)."""
    text = Path(policy.buyers_file).read_text(encoding="utf-8")
    return parse_buyers(yaml.safe_load(text), categories)


class _ConsoleEchoOps(SpyOpsClient):
    """`SpyOpsClient` that also prints cards and final states (fake mode, console Slack mode)."""

    def __init__(
        self,
        backing: InMemoryBacking,
        *,
        now: Clock,
        ttl_hours: int,
        echo: bool,
        stream: TextIO,
    ) -> None:
        super().__init__(backing, now=now, ttl_hours=ttl_hours)
        self._backing = backing
        self._echo = echo
        self._stream = stream

    def _print(self, title: str, view: slack_cards.CardView) -> None:
        if not self._echo:
            return
        lines = [title, *slack_cards.to_console_lines(view)]
        self._stream.write("\n".join(lines) + "\n")
        self._stream.flush()

    def _final(
        self,
        offer_id: str,
        state: Literal["approved", "rejected", "expired", "po_refused"],
        code: str | None = None,
    ) -> None:
        card = self._backing.cards.get(offer_id)
        opportunity = self.opportunities.get(offer_id) or self._backing.card_opportunities.get(
            offer_id
        )
        if card is None or opportunity is None:
            return
        decision = self._backing.decisions.get(offer_id)
        view = slack_cards.final_view(
            opportunity,
            card.effective_expires_at,
            state=state,
            buyer_id=decision.buyer_id if decision else None,
            reason=decision.reason if decision else None,
            po=self._backing.draft_pos.get(offer_id),
            code=code,
        )
        self._print(f"CARD UPDATED ({state})", view)

    async def post_approval_card(self, opportunity: Any) -> Any:
        ref = await super().post_approval_card(opportunity)
        if not ref.reused:
            self._print(
                "APPROVAL CARD",
                slack_cards.build_card_view(opportunity, ref.effective_expires_at),
            )
        return ref

    async def update_card(self, offer_id: str, status: Any, code: str | None = None) -> Any:
        result = await super().update_card(offer_id, status, code)
        if result.updated:
            self._final(offer_id, status, code)
        return result

    async def post_confirmation(self, offer_id: str) -> Any:
        confirmation = await super().post_confirmation(offer_id)
        if confirmation.posted:
            self._final(offer_id, "approved")
        return confirmation


class DecisionPathFactory:
    """`ApprovalWiring.decision_path`: callable like the P00 factory, plus the resume runtime."""

    def __init__(self, buyers: BuyerRegistry) -> None:
        self.buyers = buyers

    def resume_runtime(self, runtime: Runtime) -> resume.ResumeRuntime:
        wiring = runtime.wirings["approval"]
        return resume.ResumeRuntime.from_runtime(runtime, wiring, self.buyers)

    def __call__(self, runtime: Runtime) -> DecisionPath:
        return resume.make_decision_path(self.resume_runtime(runtime))


async def provide(ctx: WireContext) -> ApprovalWiring:
    buyers = load_buyers(ctx.policy, ctx.categories) if ctx.mode == "decider" else BuyerRegistry()
    decisions: DecisionStore
    ops: Any
    if ctx.pools is None:
        backing = ctx.backing or InMemoryBacking()
        decisions = InMemoryDecisionStore(backing)
        lock = new_thread_lock()
        ops = _ConsoleEchoOps(
            backing,
            now=ctx.now,
            ttl_hours=ctx.policy.approval_ttl_h,
            echo=ctx.policy.slack_mode == "console",
            stream=sys.stdout,
        )
    else:
        pool = ctx.pools["decider"] if "decider" in ctx.pools else ctx.pools["app"]
        decisions = PostgresDecisionStore(pool)

        lock = bounded_pg_lock(pool)

        ops = McpOpsClient(await ctx.spawn("ops", {}))
    return ApprovalWiring(
        approval=ApprovalDeps(ops=ops, decisions=decisions),
        decisions=decisions,
        thread_lock=lock,
        decision_path=DecisionPathFactory(buyers),
    )
