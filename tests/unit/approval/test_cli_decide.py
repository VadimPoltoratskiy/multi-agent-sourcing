"""P04-T6: `relay decide` (console decisions through the single decision path)."""

import pytest

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import common, decide, resume
from relay_sourcing.domain import models as m
from relay_sourcing.domain.approval import BuyersFileError

from ._support import NOW, RUN, RecordingPoster, make_deps, ops_session
from .test_decision_path import log_events, start_env


def args(
    offer: str, action: str = "approve", buyer: str = "b-anna", **kw: str
) -> decide.DecideArgs:
    return decide.DecideArgs(offer, buyer, action, kw.get("quantity"), kw.get("reason"))


def test_s04_ac28_console_parse_and_usage() -> None:
    parsed = decide.parse_args(
        [
            "--offer",
            "a" * 64,
            "--buyer",
            "b-anna",
            "--action",
            "edit",
            "--quantity",
            "x",
            "--reason",
            "r",
        ]
    )
    assert parsed == decide.DecideArgs("a" * 64, "b-anna", "edit", "x", "r")
    for bad in (
        [],
        ["--offer", "x"],
        ["--offer", "x", "--buyer", "b", "--action", "expired"],
        ["--offer", "x", "--buyer", "b", "--action", "nope"],
        ["--offer", "x", "--buyer", "b", "--action", "approve", "--wat"],
    ):
        assert decide.parse_args(bad) is None
    assert decide.main(["--offer", "x"]) == 2


async def test_s04_ac28_console_card_and_decide_logged(
    backing: fakes.InMemoryBacking,
    poster: RecordingPoster,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        code = await decide.run_decide(args(a), env.path, "alice")
        assert code == 0
        assert capsys.readouterr().out == f"recorded offer={a[:12]} action=approve buyer=b-anna\n"
        entry = log_events(backing, "decision_recorded", a)[0]
        assert (entry.via, entry.os_user, entry.actor) == ("console", "alice", "b-anna")
        assert backing.decisions[a].via == "console" and len(backing.draft_pos) == 1
        # Repeated decide: exit 3, no resume, the stored decision is untouched (S04-AC-9).
        invocations = len(env.graph.invocations)
        assert await decide.run_decide(args(a, "reject", reason="x"), env.path, "alice") == 3
        assert (
            capsys.readouterr().out
            == f"already_decided offer={a[:12]} action=reject buyer=b-anna\n"
        )
        assert (
            len(env.graph.invocations) == invocations and backing.decisions[a].action == "approve"
        )
        assert await decide.run_decide(args(b, "edit", quantity="4"), env.path, "alice") == 0
        assert backing.draft_pos[b].quantity == 4
        capsys.readouterr()


async def test_s04_ac15_decide_unknown_buyer_exit5(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, capsys: pytest.CaptureFixture[str]
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        invocations = len(env.graph.invocations)
        for buyer in ("b-nobody", "system:expiry", "system:demo"):
            assert await decide.run_decide(args(a, buyer=buyer), env.path, "alice") == 5
        out = capsys.readouterr().out.splitlines()
        assert out[0] == f"refused:unknown_buyer offer={a[:12]} action=approve buyer=b-nobody"
        assert not backing.decisions and len(env.graph.invocations) == invocations
        # Out-of-category (ben holds no laptops) and bounds are refusals too.
        assert await decide.run_decide(args(a, buyer="b-ben"), env.path, "alice") == 5
        assert await decide.run_decide(args(a, "edit", quantity="abc"), env.path, "alice") == 5
        assert await decide.run_decide(args(a, "reject"), env.path, "alice") == 5
        lines = capsys.readouterr().out.splitlines()
        assert [ln.split()[0] for ln in lines] == [
            "refused:category", "refused:quantity", "refused:reason",
        ]  # fmt: skip
        assert not backing.decisions


async def test_s04_ac41_decide_on_stopped_run_exit0(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, capsys: pytest.CaptureFixture[str]
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=1)
        a = env.ids[0]
        await env.h.ops_state.mark_run(RUN, "stopped", at=NOW, stop_reason="killed_global")
        assert await decide.run_decide(args(a), env.path, "alice") == 0
        assert capsys.readouterr().out.startswith("recorded_run_stopped offer=")
        assert a in backing.decisions and not backing.draft_pos


async def test_decide_exit_codes_for_failures(
    backing: fakes.InMemoryBacking, poster: RecordingPoster, capsys: pytest.CaptureFixture[str]
) -> None:
    async with ops_session(make_deps(backing, poster=poster)) as client:
        env = await start_env(backing, client, poster, count=2)
        a, b = env.ids
        backing.fail("decisions", "record_decision", m.StoreUnavailable("decisions"))
        assert await decide.run_decide(args(a), env.path, "u") == 1
        backing.clear_failures()
        env.ops.raise_once("create_draft_po", b, m.TransientError("x"))
        assert await decide.run_decide(args(b), env.path, "u") == 6
        assert capsys.readouterr().out.splitlines()[-1].startswith("recorded_resume_pending")
    assert resume and common


def test_s04_ac29_decide_refused_outside_console_exit5(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(**kwargs: object) -> object:
        raise AssertionError("open_runtime must not be called")

    monkeypatch.setattr(decide, "open_runtime", forbidden)
    for mode in ("socket", "http"):
        monkeypatch.setenv("RELAY_SLACK_MODE", mode)
        code = decide.main(["--offer", "a" * 64, "--buyer", "b-anna", "--action", "approve"])
        assert code == 5
    err = capsys.readouterr().err
    assert "RELAY_SLACK_MODE=console" in err and "nothing recorded" in err


def test_decide_startup_failures_one_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--offer", "a" * 64, "--buyer", "b-anna", "--action", "approve"]
    assert decide.main(argv) == 1  # no decider database URL in the hermetic environment
    assert "RELAY_DECIDER_DATABASE_URL" in capsys.readouterr().err

    def bad_buyers(**kwargs: object) -> object:
        raise BuyersFileError("b-dup", "buyer_id", "duplicate")

    monkeypatch.setattr(decide, "open_runtime", bad_buyers)
    assert decide.main(argv) == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "b-dup" in err[0]
