"""Builders shared by the approval tests (underscore module: not collected)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from mcp import Client

from relay_sourcing.adapters import fakes
from relay_sourcing.adapters.mcp_ops import McpOpsClient
from relay_sourcing.adapters.postgres.checkpointer import make_serde
from relay_sourcing.adapters.slack_cards import CardView, PosterError
from relay_sourcing.bootstrap.common import fake_graph_deps, fake_graph_policies
from relay_sourcing.config import PolicySettings, load_categories
from relay_sourcing.domain import models as m
from relay_sourcing.domain.approval import BuyerRegistry, parse_buyers
from relay_sourcing.domain.ids import make_run_id, sha256_hex
from relay_sourcing.domain.margin import margin_from
from relay_sourcing.graph.build import build_graph, pending_interrupts, run_config, run_graph
from relay_sourcing.mcp_servers.ops import OpsServerDeps, build_server

SOURCE = "feed:demo-deals"
NOW = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
RUN = make_run_id(SOURCE, NOW)
ANNA = m.SlackIdentity(team_id="T0000ANNA", user_id="U0000ANNA")
BEN = m.SlackIdentity(team_id="T0000ANNA", user_id="U0000BEN1")


def oid(n: int) -> str:
    return sha256_hex(f"approval-offer-{n}")


def make_opportunity(
    n: int = 1,
    *,
    run_id: str = RUN,
    category: m.Category = "laptops_computers",
    title: str = "Lenovo ThinkPad T14 Gen 4, 16GB/512GB",
    description: str = "Ex-lease, grade A, charger included.",
    price: str = "270.00",
    quantity: int = 12,
    shipping: str | None = "3.75",
    condition: m.Condition = "refurbished",
    expires_at: datetime | None = None,
    comparable_title: str = "ThinkPad T14 G4 16/512 refurb A",
    quote: str | None = "grade A",
    critic_status: str = "ok",
    source: str = SOURCE,
    url: str | None = None,
) -> m.Opportunity:
    offer = m.Offer(
        offer_id=oid(n),
        source=source,
        url=url or f"https://deals.relay-fixtures.test/item/{n}",
        title=title,
        description=description,
        price=Decimal(price),
        quantity=quantity,
        condition=condition,
        shipping=None if shipping is None else Decimal(shipping),
        expires_at=expires_at,
    )
    blended = Decimal("456.20")
    valuation = m.Valuation(
        offer_id=offer.offer_id,
        specialist=Decimal("455.00"),
        rag=Decimal("470.00"),
        classical=Decimal("440.00"),
        blended=blended,
        spread=Decimal("30.00"),
        confidence=Decimal("0.9342"),
        comparables=tuple(
            m.Comparable(
                sold_id=f"sh-{i}",
                title=comparable_title,
                category=category,
                condition=condition,
                sold_price=Decimal("462.00") + i,
                sold_at=datetime(2026, 11, 20 + i, 10, 2, tzinfo=UTC),
                similarity=Decimal("0.94"),
            )
            for i in range(1, 7)
        ),
        rag_cited_ids=("sh-1",),
        stacker_version="stk-4be1c09a7d22",
    )
    margin = margin_from(
        blended,
        offer.price,
        offer.shipping,
        category,
        condition,
        quantity,
        fakes.demo_fee_table(),
    )
    risk = m.RiskReport(
        passed=True,
        checks=tuple(
            m.RiskCheck(rule=rule, passed=True, reason="ok")  # type: ignore[arg-type]
            for rule in m.RISK_RULE_ORDER
        ),
    )
    flags: tuple[m.FlagEvidence, ...] = ()
    if critic_status == "ok" and quote is not None:
        flags = (m.FlagEvidence(flag="refurb_grade_unclear", quote=quote, field="description"),)
    critic = m.CriticVerdict(
        status=critic_status,  # type: ignore[arg-type]
        flags=flags,
        model="frontier",
        attempts=1,
    )
    return m.Opportunity(
        offer=offer,
        category=category,
        valuation=valuation,
        margin=margin,
        risk=risk,
        critic=critic,
        rank_score=Decimal("692.53"),
        rank_position=n,
        run_id=run_id,  # type: ignore[arg-type]
    )


def later(**kwargs: Any) -> datetime:
    return NOW + timedelta(**kwargs)


# ---------------------------------------------------------------------------
# In-memory ops store, recording poster, seeding helpers (P04-T3 conftest pieces)
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[3]


def shipped_buyers() -> BuyerRegistry:
    data = yaml.safe_load((ROOT / "config" / "buyers.yaml").read_text(encoding="utf-8"))
    return parse_buyers(data, load_categories(ROOT / "config" / "categories.yaml"))


class InMemoryOpsStore:
    """The ops-mcp store over P00's `InMemoryBacking`; `InMemoryDecisionStore` sees its rows."""

    def __init__(self, backing: fakes.InMemoryBacking) -> None:
        self._b = backing

    async def load_opportunity(self, offer_id: str) -> m.Opportunity | None:
        self._b.check("ops_store", "load_opportunity")
        stored = self._b.opportunities.get(offer_id)
        return None if stored is None else stored[0]

    async def get_card(self, offer_id: str) -> m.ApprovalCard | None:
        self._b.check("ops_store", "get_card")
        return self._b.cards.get(offer_id)

    async def insert_card(self, card: m.ApprovalCard) -> m.ApprovalCard:
        self._b.check("ops_store", "insert_card")
        return self._b.cards.setdefault(card.offer_id, card)

    async def set_card_status(self, offer_id: str, status: m.CardStatus) -> bool:
        card = self._b.cards.get(offer_id)
        if card is None or card.status == status:
            return False
        self._b.cards[offer_id] = card.model_copy(update={"status": status})
        return True

    async def get_decision(self, offer_id: str) -> m.Decision | None:
        return self._b.decisions.get(offer_id)

    async def get_draft_po(self, offer_id: str) -> m.DraftPO | None:
        return self._b.draft_pos.get(offer_id)

    async def create_draft_po(
        self, offer_id: str, plan: Any
    ) -> tuple[m.DraftPO, bool] | m.OpsErrorCode:
        self._b.check("ops_store", "create_draft_po")
        existing = self._b.draft_pos.get(offer_id)
        if existing is not None:
            return existing, False
        decision = self._b.decisions.get(offer_id)
        if decision is None:
            return "not_approved"
        stored = self._b.opportunities.get(offer_id)
        if stored is None:
            return "unknown_offer"
        planned = plan(decision, stored[0])
        if isinstance(planned, str):
            return cast("m.OpsErrorCode", planned)
        self._b.draft_pos[offer_id] = planned
        card = self._b.cards.get(offer_id)
        if card is not None and card.status in ("pending", "decided"):
            self._b.cards[offer_id] = card.model_copy(update={"status": "po_created"})
        return planned, True

    async def claim_confirmation(self, offer_id: str, at: datetime) -> bool:
        if offer_id in self._b.confirmations:
            return False
        self._b.confirmations[offer_id] = m.Confirmation(
            offer_id=offer_id, posted=True, reused=False
        )
        return True

    async def release_confirmation(self, offer_id: str) -> None:
        self._b.confirmations.pop(offer_id, None)

    async def append_log(self, entry: m.ApprovalLogEntry) -> None:
        self._b.check("ops_store", "append_log")
        self._b.approval_log.append(entry)


class RecordingPoster:
    """Records every post and update; scriptable failures."""

    def __init__(self) -> None:
        self.posts: list[CardView] = []
        self.updates: list[tuple[str, str, CardView]] = []
        self.fail_post: PosterError | None = None
        self.fail_update: PosterError | None = None

    async def post(self, view: CardView) -> tuple[str, str]:
        if self.fail_post is not None:
            raise self.fail_post
        self.posts.append(view)
        return "C-TEST", f"{1766000000 + len(self.posts)}.000100"

    async def update(self, channel: str, ts: str, view: CardView) -> None:
        if self.fail_update is not None:
            raise self.fail_update
        self.updates.append((channel, ts, view))


async def seed_opportunity(backing: fakes.InMemoryBacking, opp: m.Opportunity) -> m.Opportunity:
    """Record the offer and the opportunity (what the rank node does) and return it."""
    store = fakes.InMemoryOfferStore(backing)
    await store.record_offers(opp.run_id, [opp.offer], NOW)
    await store.record_opportunity(opp, NOW)
    return opp


async def record_decision(
    backing: fakes.InMemoryBacking,
    offer_id: str,
    action: m.DecisionAction = "approve",
    *,
    buyer: str = "b-anna",
    via: m.Via = "slack",
    quantity: int | None = None,
    reason: str | None = None,
    at: datetime = NOW,
) -> m.Decision:
    decision = m.Decision(
        offer_id=offer_id,
        buyer_id=buyer,
        action=action,
        quantity=quantity,
        reason=reason if reason is not None else _default_reason(action),
        decided_at=at,
        via=via,
    )
    await fakes.InMemoryDecisionStore(backing).record_decision(decision)
    return decision


def _default_reason(action: m.DecisionAction) -> str | None:
    return {"reject": "not now", "expired": "effective expiry passed"}.get(action)


def make_deps(
    backing: fakes.InMemoryBacking,
    *,
    poster: RecordingPoster | None = None,
    buyers: BuyerRegistry | None = None,
    now: datetime = NOW,
    ttl_h: int = 24,
    demo_allowed: bool = False,
) -> OpsServerDeps:
    return OpsServerDeps(
        store=InMemoryOpsStore(backing),
        poster=poster or RecordingPoster(),
        buyers=buyers if buyers is not None else shipped_buyers(),
        now=lambda: now,
        ttl_h=ttl_h,
        demo_decisions_allowed=demo_allowed,
    )


@asynccontextmanager
async def ops_session(deps: OpsServerDeps) -> AsyncIterator[McpOpsClient]:
    """An in-memory MCP session over `build_server(deps)` wrapped as the `OpsClient` adapter."""
    async with Client(build_server(deps)) as client:
        yield McpOpsClient(client)


# ---------------------------------------------------------------------------
# Graph harness (P04-T4): the real trigger, guard, router and approval body over scripted bodies
# ---------------------------------------------------------------------------


class RecordingOpsClient:
    """Records call order over any `OpsClient`; `raise_once` scripts a failure before the call."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[tuple[str, str]] = []
        self._scripted: dict[tuple[str, str | None], list[Exception]] = {}

    def raise_once(self, method: str, offer_id: str | None, exc: Exception) -> None:
        self._scripted.setdefault((method, offer_id), []).append(exc)

    def raise_always(self, method: str, exc: Exception) -> None:
        self._scripted[(method, "*")] = [exc]

    def _enter(self, method: str, offer_id: str) -> None:
        self.calls.append((method, offer_id))
        always = self._scripted.get((method, "*"))
        if always:
            raise always[0]
        for key in ((method, offer_id), (method, None)):
            queue = self._scripted.get(key)
            if queue:
                raise queue.pop(0)

    def of(self, method: str) -> list[str]:
        return [offer for name, offer in self.calls if name == method]

    async def post_approval_card(self, opportunity: m.Opportunity) -> m.CardRef:
        self._enter("post_approval_card", opportunity.offer.offer_id)
        return cast(m.CardRef, await self._inner.post_approval_card(opportunity))

    async def update_card(
        self, offer_id: str, status: Any, code: str | None = None
    ) -> m.CardUpdate:
        self._enter("update_card", offer_id)
        return cast(m.CardUpdate, await self._inner.update_card(offer_id, status, code))

    async def create_draft_po(self, offer_id: str) -> m.DraftPO:
        self._enter("create_draft_po", offer_id)
        return cast(m.DraftPO, await self._inner.create_draft_po(offer_id))

    async def post_confirmation(self, offer_id: str) -> m.Confirmation:
        self._enter("post_confirmation", offer_id)
        return cast(m.Confirmation, await self._inner.post_confirmation(offer_id))


@dataclass
class Harness:
    graph: Any
    backing: fakes.InMemoryBacking
    ops: Any
    decisions: fakes.InMemoryDecisionStore
    ops_state: fakes.InMemoryOpsState
    deps: Any
    policies: Any
    saver: Any
    opportunities: list[m.Opportunity]
    run_id: str
    recursion_limit: int = 60

    def config(self, thread: str | None = None) -> dict[str, Any]:
        return run_config(thread or self.run_id, recursion_limit=self.recursion_limit)

    async def start(self) -> Any:
        """Run until every approval branch pauses; the run row follows P05's lifecycle."""
        await self.ops_state.mark_run(self.run_id, "running", at=NOW, source=SOURCE)
        output = await run_graph(
            self.graph, {"run_id": self.run_id, "source": SOURCE}, self.config()
        )
        await self.ops_state.mark_run(self.run_id, "awaiting_approval", at=NOW)
        return output

    async def pending(self) -> dict[str, str]:
        return pending_interrupts(await self.graph.aget_state(self.config()))

    async def resume(self, offer_id: str, *, value: Any = None) -> Any:
        pending = await self.pending()
        return await run_graph(
            self.graph,
            Command(resume={pending[offer_id]: offer_id if value is None else value}),
            self.config(),
        )


async def build_harness(
    ops: Any,
    backing: fakes.InMemoryBacking,
    *,
    count: int = 3,
    opportunities: list[m.Opportunity] | None = None,
    bodies: dict[str, Any] | None = None,
    run_id: str = RUN,
    now: datetime = NOW,
    seed_opportunities: bool = True,
    **opportunity_kwargs: Any,
) -> Harness:
    """The graph with scripted dedup/margin_risk/rank (and trivial upstream) bodies."""
    opps = opportunities or [
        make_opportunity(n, run_id=run_id, **opportunity_kwargs) for n in range(1, count + 1)
    ]
    if seed_opportunities:
        for opp in opps:
            await seed_opportunity(backing, opp)
    policy = PolicySettings(_env_file=None)
    decisions = fakes.InMemoryDecisionStore(backing)
    ops_state = fakes.InMemoryOpsState(backing)
    deps = fake_graph_deps(
        backing=backing,
        now=lambda: now,
        policy=policy,
        ops=ops,
        decisions=decisions,
        ops_state=ops_state,
    )
    policies = fake_graph_policies(policy)
    ids = [o.offer.offer_id for o in opps]

    async def noop(state: Any, ctx: Any) -> dict[str, Any]:
        return {}

    async def dedup(state: Any, ctx: Any) -> dict[str, Any]:
        return {"new_offer_ids": ids}

    async def margin_risk(state: Any, ctx: Any) -> dict[str, Any]:
        return {"candidates": ids}

    async def rank(state: Any, ctx: Any) -> dict[str, Any]:
        return {"opportunities": opps}

    scripted: dict[str, Any] = {
        "scout": noop,
        "dedup": dedup,
        "normalise": noop,
        "value": noop,
        "margin_risk": margin_risk,
        "critic": noop,
        "rank": rank,
    }
    scripted.update(bodies or {})
    saver = InMemorySaver(serde=make_serde())
    graph = build_graph(deps, policies, checkpointer=saver, bodies=scripted)
    return Harness(
        graph=graph,
        backing=backing,
        ops=ops,
        decisions=decisions,
        ops_state=ops_state,
        deps=deps,
        policies=policies,
        saver=saver,
        opportunities=opps,
        run_id=run_id,
    )


# ---------------------------------------------------------------------------
# Resume runtime (P04-T5)
# ---------------------------------------------------------------------------


class MutableClock:
    """A clock tests can move: `clock.at = ...` or `clock.advance(hours=25)`."""

    def __init__(self, at: datetime = NOW) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **kwargs: Any) -> None:
        self.at += timedelta(**kwargs)


class LockSpy:
    """A per-thread asyncio lock that records the thread ids it was entered for."""

    def __init__(self) -> None:
        self._locks: dict[str, Any] = {}
        self.events: list[tuple[str, str]] = []

    def __call__(self, thread_id: str) -> Any:
        import asyncio

        lock = self._locks.setdefault(thread_id, asyncio.Lock())
        spy = self

        @asynccontextmanager
        async def held() -> AsyncIterator[None]:
            async with lock:
                spy.events.append(("enter", thread_id))
                try:
                    yield
                finally:
                    spy.events.append(("exit", thread_id))

        return held()


class GraphSpy:
    """Delegates to the compiled graph and records every `ainvoke` (input, thread)."""

    def __init__(self, graph: Any, lock: LockSpy) -> None:
        self._graph = graph
        self._lock = lock
        self.invocations: list[tuple[Any, str, int]] = []

    async def ainvoke(self, input_: Any, config: Any, **kwargs: Any) -> Any:
        thread = config["configurable"]["thread_id"]
        self.invocations.append((input_, thread, len(self._lock.events)))
        return await self._graph.ainvoke(input_, config, **kwargs)

    async def aget_state(self, config: Any) -> Any:
        return await self._graph.aget_state(config)


def make_rt(
    harness: Harness,
    *,
    buyers: BuyerRegistry | None = None,
    clock: MutableClock | None = None,
    fake_providers: bool = True,
    slack_mode: str = "console",
    max_attempts: int = 3,
    lock: Any = None,
    graph: Any = None,
) -> Any:
    from relay_sourcing.bootstrap.resume import ResumeRuntime

    return ResumeRuntime(
        graph=graph or harness.graph,
        run_config=lambda thread: run_config(thread, recursion_limit=harness.recursion_limit),
        decisions=harness.decisions,
        ops_state=harness.ops_state,
        buyers=buyers if buyers is not None else shipped_buyers(),
        thread_lock=lock or LockSpy(),
        now=clock or MutableClock(),
        providers_are_fake=fake_providers,
        slack_mode=slack_mode,
        resume_max_attempts=max_attempts,
    )


def request(
    offer_id: str,
    action: m.DecisionAction = "approve",
    *,
    via: m.Via = "console",
    buyer: str | None = "b-anna",
    **kwargs: Any,
) -> m.DecisionRequest:
    return m.DecisionRequest(offer_id=offer_id, action=action, via=via, buyer_id=buyer, **kwargs)
