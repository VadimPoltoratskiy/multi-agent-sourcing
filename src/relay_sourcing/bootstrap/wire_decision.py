"""wire_decision: the decision policies from `ctx.policy` and the two trusted config files.

The only decision module that reads settings and files (ARCH-06). Same behaviour in every mode:
`ctx.policy` is the secret-free `PolicySettings`, so no per-process settings are read here.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Literal

import yaml

from relay_sourcing.bootstrap.common import WireContext
from relay_sourcing.domain.margin import load_fee_table
from relay_sourcing.domain.models import (
    CriticPolicy,
    DecisionConfigError,
    DecisionPolicies,
    MarginRiskPolicy,
    RankPolicy,
)
from relay_sourcing.domain.risk import load_risk_table


def _read(file: Literal["fees", "risk"], path: Path) -> Mapping[str, object]:
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        raise DecisionConfigError(file, "", "file not found") from None
    except (OSError, UnicodeDecodeError):
        raise DecisionConfigError(file, "", "file unreadable") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        raise DecisionConfigError(file, "", "invalid yaml") from None
    if not isinstance(data, Mapping):
        raise DecisionConfigError(file, "", "must be a mapping")
    return data


async def provide(ctx: WireContext) -> DecisionPolicies:
    p = ctx.policy
    fees = load_fee_table(_read("fees", Path(p.fee_table_file)), ctx.categories)
    risk = load_risk_table(_read("risk", Path(p.risk_file)), ctx.categories)
    return DecisionPolicies(
        margin_risk=MarginRiskPolicy(
            fees=fees, risk=risk, min_margin=p.min_margin, min_confidence=p.min_confidence
        ),
        critic=CriticPolicy(max_attempts=p.critic_max_attempts, max_tokens=p.critic_max_tokens),
        rank=RankPolicy(
            shortlist_n=p.shortlist_n,
            category_cap=p.category_cap,
            critic_flag_penalty=p.critic_flag_penalty,
        ),
    )
