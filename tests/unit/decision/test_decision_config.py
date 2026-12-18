"""S03-AC-22 (config refusal, shipped files, policies from settings) and S03-AC-5 (config side)."""

import copy
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from relay_sourcing.adapters import fakes
from relay_sourcing.bootstrap import common, wire_decision
from relay_sourcing.config import PolicySettings, SlackSettings, load_sources
from relay_sourcing.domain import models as m
from relay_sourcing.domain.risk import load_risk_table

from ._builders import REPO_ROOT

Mutation = Callable[[dict[str, Any]], None]


def _load(name: str) -> dict[str, Any]:
    data = yaml.safe_load((REPO_ROOT / "config" / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return copy.deepcopy(data)


def _set(path: str, value: Any) -> Mutation:
    def apply(data: dict[str, Any]) -> None:
        *parents, last = path.split("/")
        node = data
        for key in parents:
            node = node[key]
        node[last] = value

    return apply


def _delete(path: str) -> Mutation:
    def apply(data: dict[str, Any]) -> None:
        *parents, last = path.split("/")
        node = data
        for key in parents:
            node = node[key]
        del node[last]

    return apply


INVALID: dict[str, tuple[str, Mutation, str]] = {
    "missing_parts_row": ("fees", _delete("conditions/parts"), "conditions.parts"),
    "rate_above_one": ("fees", _set("default/fee_rate", "1.2"), "default.fee_rate"),
    "rate_exactly_one": (
        "fees",
        _set("conditions/used/returns_rate", "1"),
        "conditions.used.returns_rate",
    ),
    "negative_fixed_fee": ("fees", _set("default/fixed_fee", "-0.30"), "default.fixed_fee"),
    "unknown_fee_category": (
        "fees",
        _set("categories/drones", {"fee_rate": "0.10"}),
        "categories.drones",
    ),
    "missing_default": ("fees", _delete("default"), "default"),
    "unquoted_float_rate": ("fees", _set("default/fee_rate", 0.13), "default.fee_rate"),
    "bool_rate": ("fees", _set("default/fee_rate", True), "default.fee_rate"),
    "negative_budget": (
        "risk",
        _set("category_budgets/default", "-1.00"),
        "category_budgets.default",
    ),
    "unknown_budget_category": (
        "risk",
        _set("category_budgets/categories/drones", "5.00"),
        "category_budgets.categories.drones",
    ),
    "reputation_above_one": (
        "risk",
        _set("seller_reputation/sources/feed:demo-deals", "1.5"),
        "seller_reputation.sources.feed:demo-deals",
    ),
    "unknown_restricted_category": (
        "risk",
        _set("restricted/categories", ["drones"]),
        "restricted.categories.0",
    ),
    "bad_source_key": (
        "risk",
        _set("seller_reputation/sources/Not A Source", "0.8"),
        "seller_reputation.sources.Not A Source",
    ),
    "bad_period": ("risk", _set("category_budgets/period", "weekly"), "category_budgets.period"),
    "blank_term": ("risk", _set("restricted/terms", ["vape", "  "]), "restricted.terms.1"),
}


def _write_files(tmp_path: Path, file: str, mutate: Mutation) -> PolicySettings:
    fees, risk = _load("fees.yaml"), _load("risk.yaml")
    mutate(fees if file == "fees" else risk)
    (tmp_path / "fees.yaml").write_text(yaml.safe_dump(fees), encoding="utf-8")
    (tmp_path / "risk.yaml").write_text(yaml.safe_dump(risk), encoding="utf-8")
    return PolicySettings(
        _env_file=None,
        fee_table_file=tmp_path / "fees.yaml",
        risk_file=tmp_path / "risk.yaml",
        sources_file=REPO_ROOT / "config" / "sources.yaml",
        categories_file=REPO_ROOT / "config" / "categories.yaml",
    )


@pytest.mark.parametrize("case", sorted(INVALID))
async def test_s03_ac22_invalid_config_refused(
    case: str, tmp_path: Path, wire_context: Callable[..., common.WireContext]
) -> None:
    file, mutate, field = INVALID[case]
    ctx = wire_context(_write_files(tmp_path, file, mutate))
    with pytest.raises(m.DecisionConfigError) as caught:
        await wire_decision.provide(ctx)
    payload = caught.value.to_dict()
    assert payload["error"] == "decision_config_invalid"
    assert payload["file"] == file and payload["field"] == field
    assert payload["detail"]
    # Nothing was called: no model call, nothing recorded.
    assert isinstance(ctx.chat, fakes.FakeChat) and ctx.chat.calls == []
    assert ctx.backing is not None
    assert not (ctx.backing.drops or ctx.backing.opportunities or ctx.backing.offers)


async def test_s03_ac22_missing_file(
    tmp_path: Path, wire_context: Callable[..., common.WireContext]
) -> None:
    policy = PolicySettings(
        _env_file=None,
        fee_table_file=tmp_path / "nope.yaml",
        risk_file=REPO_ROOT / "config" / "risk.yaml",
        sources_file=REPO_ROOT / "config" / "sources.yaml",
        categories_file=REPO_ROOT / "config" / "categories.yaml",
    )
    with pytest.raises(m.DecisionConfigError) as caught:
        await wire_decision.provide(wire_context(policy))
    assert caught.value.to_dict() == {
        "error": "decision_config_invalid",
        "file": "fees",
        "field": "",
        "detail": "file not found",
    }


async def test_s03_ac22_non_mapping_top_level(
    tmp_path: Path, wire_context: Callable[..., common.WireContext]
) -> None:
    policy = _write_files(tmp_path, "fees", lambda data: None)
    (tmp_path / "risk.yaml").write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(m.DecisionConfigError) as caught:
        await wire_decision.provide(wire_context(policy))
    assert caught.value.to_dict()["detail"] == "must be a mapping"
    assert caught.value.file == "risk" and caught.value.field == ""


async def test_s03_ac22_error_never_echoes_file_content(
    tmp_path: Path, wire_context: Callable[..., common.WireContext]
) -> None:
    secret = "SECRET-VALUE-9f2"
    policy = _write_files(tmp_path, "fees", _set("default/fee_rate", secret))
    with pytest.raises(m.DecisionConfigError) as caught:
        await wire_decision.provide(wire_context(policy))
    assert secret not in str(caught.value)
    assert secret not in repr(caught.value.to_dict())


async def test_s03_ac22_shipped_files_load(
    wire_context: Callable[..., common.WireContext],
) -> None:
    policies = await wire_decision.provide(wire_context())
    assert isinstance(policies, m.DecisionPolicies)


async def test_s03_ac22_shipped_files_match_demo_tables(
    wire_context: Callable[..., common.WireContext],
) -> None:
    policies = await wire_decision.provide(wire_context())
    assert policies.margin_risk.fees == fakes.demo_fee_table()
    assert policies.margin_risk.risk == fakes.demo_risk_table()
    assert policies.critic == fakes.demo_policies().critic
    assert policies.rank == fakes.demo_policies().rank


async def test_s03_ac22_policies_from_settings(
    decision_policy: PolicySettings,
    wire_context: Callable[..., common.WireContext],
    settings_factory: Callable[..., Any],
) -> None:
    tuned = decision_policy.model_copy(
        update={
            "min_margin": Decimal("0.20"),
            "min_confidence": Decimal("0.70"),
            "shortlist_n": 4,
            "category_cap": 3,
            "critic_flag_penalty": Decimal("0.5"),
            "critic_max_attempts": 3,
            "critic_max_tokens": 512,
        }
    )
    worker = await wire_decision.provide(wire_context(tuned))
    assert worker.margin_risk.min_margin == Decimal("0.20")
    assert worker.margin_risk.min_confidence == Decimal("0.70")
    assert (worker.rank.shortlist_n, worker.rank.category_cap) == (4, 3)
    assert worker.rank.critic_flag_penalty == Decimal("0.5")
    assert (worker.critic.max_attempts, worker.critic.max_tokens) == (3, 512)
    decider = await wire_decision.provide(
        wire_context(tuned, settings=settings_factory(SlackSettings), mode="decider")
    )
    assert decider == worker


def test_s03_ac22_error_shape_and_long_term() -> None:
    risk = _load("risk.yaml")
    risk["restricted"]["terms"] = ["x" * 195]
    table = load_risk_table(risk, m.CATEGORIES)
    check = m.RiskCheck(
        rule="restricted_goods",
        passed=False,
        observed=f"term:{table.restricted.terms[0]}",
        reason="restricted term matched",
    )
    assert check.observed is not None and len(check.observed) == 200
    risk["restricted"]["terms"] = ["vape", "x" * 196]
    with pytest.raises(m.DecisionConfigError) as caught:
        load_risk_table(risk, m.CATEGORIES)
    payload = caught.value.to_dict()
    assert set(payload) == {"error", "file", "field", "detail"}
    assert payload["field"] == "restricted.terms.1"


def test_s03_ac5_shipped_reputation_covers_configured_sources() -> None:
    sources = load_sources(REPO_ROOT / "config" / "sources.yaml")
    risk = load_risk_table(_load("risk.yaml"), m.CATEGORIES)
    assert set(sources) <= set(risk.seller_reputation.sources)
