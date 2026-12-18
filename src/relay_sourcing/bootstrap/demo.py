"""`relay demo [--approve-all] [--postgres]` (A12): the offline end-to-end run with fakes.

`--approve-all` records one `via=demo` decision per opportunity through the wiring's decision
path (never directly) and refuses real providers. `--postgres` uses the Postgres checkpointer and
offer store, plus a local-only decider pool for the decision path (CROSS-PLAN P24, Q28).
"""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence

from relay_sourcing.bootstrap.common import (
    SYSTEM_DEMO,
    SettingsRefused,
    configure_logging,
    is_local_database_url,
    open_runtime,
)
from relay_sourcing.config import (
    PolicySettings,
    WorkerSettings,
    load_child_secrets,
    load_settings,
)
from relay_sourcing.domain.ids import make_run_id
from relay_sourcing.domain.models import DecisionConfigError, DecisionRequest
from relay_sourcing.graph.build import pending_interrupts, run_graph

DEMO_SOURCE = "feed:demo-deals"


def _parse(argv: Sequence[str]) -> argparse.Namespace | None:
    parser = argparse.ArgumentParser(prog="relay demo", add_help=True)
    parser.add_argument("--approve-all", action="store_true")
    parser.add_argument("--postgres", action="store_true")
    try:
        return parser.parse_args(list(argv))
    except SystemExit:
        return None


def _check_postgres(settings: WorkerSettings) -> str | None:
    """Return the name of the variable that blocks `--postgres`, before any pool opens."""
    if settings.database_url is None:
        return "RELAY_DATABASE_URL"
    decider = load_child_secrets("demo_decider").decider_database_url
    if decider is None or not is_local_database_url(decider.get_secret_value()):
        return "RELAY_DECIDER_DATABASE_URL"
    return None


async def _demo(args: argparse.Namespace, settings: WorkerSettings, policy: PolicySettings) -> int:
    async with open_runtime(
        settings=settings, mode="demo", postgres=args.postgres, policy=policy
    ) as runtime:
        run_id = make_run_id(DEMO_SOURCE, runtime.now())
        config = runtime.run_config(run_id)
        output = await run_graph(runtime.graph, {"run_id": run_id, "source": DEMO_SOURCE}, config)
        opportunities = list(output.value.get("opportunities", []))
        approved = 0
        if args.approve_all:
            path = runtime.wirings["approval"].decision_path(runtime)
            for opportunity in opportunities:
                outcome = await path(
                    DecisionRequest(
                        offer_id=opportunity.offer.offer_id,
                        action="approve",
                        via="demo",
                        buyer_id=SYSTEM_DEMO,
                    )
                )
                if outcome.outcome == "recorded":
                    approved += 1
        snapshot = await runtime.graph.aget_state(config)  # type: ignore[arg-type]
        pending = pending_interrupts(snapshot)
        backing = runtime.backing
        draft_pos = len(backing.draft_pos) if backing is not None else 0
        status = "awaiting_approval" if pending else "completed"
        line = (
            f"demo run={run_id} opportunities={len(opportunities)} approved={approved} "
            f"draft_pos={draft_pos} status={status}"
        )
        if pending:
            line += " pending=" + ",".join(sorted(offer_id[:8] for offer_id in pending))
        print(line)
        if args.approve_all and draft_pos != approved:
            return 1
        return 0


def main(argv: Sequence[str]) -> int:
    args = _parse(argv)
    if args is None:
        return 2
    policy = load_settings(PolicySettings)
    settings = load_settings(WorkerSettings)
    configure_logging(policy.log_level)
    if args.approve_all and (
        policy.model_provider != "fake" or policy.specialist_provider != "fake"
    ):
        print("relay demo: --approve-all requires fake providers", file=sys.stderr)
        return 2
    if args.postgres:
        blocked = _check_postgres(settings)
        if blocked is not None:
            print(f"relay demo: --postgres requires a usable {blocked}", file=sys.stderr)
            return 2
    try:
        return asyncio.run(_demo(args, settings, policy))
    except BaseExceptionGroup as group:
        # Wiring errors can surface wrapped in an exception group (wire modules run in tasks).
        config_errors, rest = group.split(DecisionConfigError)
        if config_errors is None or rest is not None:
            raise
        first: BaseException = config_errors
        while isinstance(first, BaseExceptionGroup):
            first = first.exceptions[0]
        assert isinstance(first, DecisionConfigError)  # noqa: S101 - split() guarantees it
        print(json.dumps(first.to_dict()), file=sys.stderr)
        return 1
    except DecisionConfigError as exc:
        print(json.dumps(exc.to_dict()), file=sys.stderr)
        return 1
    except SettingsRefused as exc:
        print(f"relay demo: setting {exc} is required", file=sys.stderr)
        return 1
