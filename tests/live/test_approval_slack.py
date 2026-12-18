"""P04-T10 (live, user request only): one card in a real Slack channel, one Approve, one PO.

Run only on explicit request: `uv run pytest -q -m live tests/live/test_approval_slack.py`.
Needs, in the local (uncommitted) environment file: a bot token, an app token and the channel id
(`RELAY_SLACK_MODE=socket`, `RELAY_SLACK_CHANNEL`), the worker database URL, and a local
`config/buyers.local.yaml` (gitignored) holding your real Slack `(team_id, user_id)`; start
`RELAY_BUYERS_FILE=config/buyers.local.yaml relay serve-slack` in another terminal first. The test
posts one card for a demo opportunity and waits (bounded) for you to click Approve. It never
prints a token.
"""

import asyncio
import os
import time
from pathlib import Path

import psycopg
import pytest

from relay_sourcing.bootstrap import common
from relay_sourcing.config import PolicySettings, SlackSettings, WorkerSettings
from relay_sourcing.domain.ids import make_run_id
from relay_sourcing.graph.build import run_graph

pytestmark = pytest.mark.live
LOCAL_BUYERS = Path(__file__).resolve().parents[2] / "config" / "buyers.local.yaml"
WAIT_S = int(os.environ.get("RELAY_LIVE_WAIT_S", "180"))


async def test_s04_ac38_live_slack_card_approve_one_po(live_policy: PolicySettings) -> None:
    slack = SlackSettings(_env_file=".env")
    worker = WorkerSettings(_env_file=".env")
    if live_policy.slack_mode != "socket" or not live_policy.slack_channel:
        pytest.skip("RELAY_SLACK_MODE=socket and RELAY_SLACK_CHANNEL are required")
    if slack.slack_bot_token is None or slack.slack_app_token is None:
        pytest.skip("the Slack bot and app tokens are required")
    if worker.database_url is None or worker.slack_bot_token is None:
        pytest.skip("RELAY_DATABASE_URL and the bot token are required for the worker side")
    if not LOCAL_BUYERS.exists():
        pytest.skip("config/buyers.local.yaml (your real Slack ids) is required")
    policy = live_policy.model_copy(
        update={"model_provider": "fake", "specialist_provider": "fake"}
    )
    async with common.open_runtime(
        settings=worker, mode="demo", postgres=True, policy=policy
    ) as runtime:
        run_id = make_run_id("feed:demo-deals", runtime.now())
        config = runtime.run_config(run_id)
        await runtime.ops_state.mark_run(
            run_id, "running", at=runtime.now(), source="feed:demo-deals"
        )
        output = await run_graph(
            runtime.graph, {"run_id": run_id, "source": "feed:demo-deals"}, config
        )
        opportunities = list(output.value.get("opportunities", []))
        assert opportunities, "the demo feed produced no opportunity"
        await runtime.ops_state.mark_run(run_id, "awaiting_approval", at=runtime.now())
        offer_id = opportunities[0].offer.offer_id
        print(f"\nA card for offer {offer_id[:12]} was posted: click Approve on it in Slack.")
        deadline = time.monotonic() + WAIT_S
        status = "pending"
        async with await psycopg.AsyncConnection.connect(
            worker.database_url.get_secret_value(), autocommit=True
        ) as conn:
            while time.monotonic() < deadline:
                cur = await conn.execute(
                    "SELECT status FROM approval_cards WHERE offer_id = %s", (offer_id,)
                )
                row = await cur.fetchone()
                status = row[0] if row else "pending"
                if status == "confirmed":
                    break
                await asyncio.sleep(2)
            assert status == "confirmed", f"no Approve click within {WAIT_S}s (status {status})"
            cur = await conn.execute(
                "SELECT count(*) FROM draft_po WHERE offer_id = %s", (offer_id,)
            )
            row = await cur.fetchone()
            assert row is not None and row[0] == 1
            cur = await conn.execute(
                "SELECT count(*) FROM approval_log WHERE offer_id = %s "
                "AND event = 'confirmation_posted'",
                (offer_id,),
            )
            row = await cur.fetchone()
            assert row is not None and row[0] == 1
