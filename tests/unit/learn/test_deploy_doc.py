"""P06-T10: the Modal deployment notes (S06-AC-37)."""

import re
from pathlib import Path

from relay_sourcing.domain.text import SECRET_PATTERNS

DOC = Path(__file__).resolve().parents[3] / "docs" / "deploy-modal.md"
HEADINGS = [
    "## 1. Process map",
    "## 2. Schedules",
    "## 3. Scale to zero and cold starts",
    "## 4. Pricing specialist (adapter-factory gateway)",
    "## 5. MCP servers: one container each",
    "## 6. valuation-mcp external exposure caveat",
    "## 7. Slack HTTP mode",
    "## 8. Tracing to LangSmith",
    "## 9. Postgres with pgvector outside Modal",
    "## 10. Kill switch and rollback",
    "## 11. Verification status",
]


def sections() -> dict[int, str]:
    text = DOC.read_text(encoding="utf-8")
    parts = re.split(r"^## (\d+)\. ", text, flags=re.MULTILINE)
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts), 2)}


def test_s06_ac37_deploy_doc_headings_and_phrases() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert [line for line in text.splitlines() if line.startswith("## ")] == HEADINGS
    body = sections()
    required = {
        2: ("Period", "Cron"),
        4: ("no vLLM",),
        5: ("requires_proxy_auth", "feeds:read", "valuation:read", "ops:write"),
        7: ("signing secret",),
        8: ("OTel",),
        9: ("pgvector",),
        10: ("orphaned",),
        11: ("not verified by a deployment",),
    }
    for number, phrases in required.items():
        for phrase in phrases:
            assert phrase in body[number], (number, phrase)
    for number in range(1, 11):
        assert "https://modal.com/docs/" in body[number] or re.search(
            r"(docs/|specs/|plans/|ADR-\d+)", body[number]
        ), number
    for number in (1, 2, 3, 5, 7, 9):  # the Modal-dependent sections cite Modal
        assert "https://modal.com/docs/" in body[number], number
    assert not [p for p in SECRET_PATTERNS if p.search(text)]


def test_s06_ac37_deploy_doc_r4_rules() -> None:
    body = sections()
    assert "no RELAY_DECIDER_DATABASE_URL" in body[1] and "no RELAY_OPS_DATABASE_URL" in body[1]
    assert "RELAY_EXPIRE_SWEEP_S=0" in body[2] and "separately scheduled function" in body[2]
    assert "never run against the deployed database" in body[5] and "PLAN-00 Q11" in body[5]
    assert "LANGSMITH_TRACING_V2" in body[8] and "LANGCHAIN_TRACING_V2" in body[8]
    assert "never set" in body[8]
    # Section 1 lists no decider or ops URL among the worker functions' secrets.
    worker_rule = next(p for p in body[1].split("\n\n") if "worker functions" in p)
    for name in ("RELAY_DECIDER_DATABASE_URL", "RELAY_OPS_DATABASE_URL"):
        assert re.search(rf"no {name}", worker_rule)
    # No section describes the scheduler spawning `relay expire` in deployment.
    text = DOC.read_text(encoding="utf-8")
    assert not re.search(r"scheduler[^.\n]*\b(spawns|launches|starts)\b[^.\n]*relay expire", text)
    assert "never spawns the expiry sweep" in body[2]
