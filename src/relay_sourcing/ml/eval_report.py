"""The evaluation report model, escaping and rendering (SPEC-06 S06-AC-18, 20, 25, 28-30).

ARCH-07: pure. `render` is deterministic: every collection is sorted by its builder, Decimals use
fixed quanta, nothing reads a clock. Untrusted text (offer titles, rejection reasons) reaches the
report only through `code_span`: sanitised, secret-masked, capped, newline-free, with backticks
replaced and `|` escaped, inside one backtick pair; never as a link. The report holds no prompt,
response, page body, comparable list, secret or raw Slack payload.
"""

import re
from collections.abc import Sequence
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

from relay_sourcing.domain.text import mask_secrets, sanitise

PIPELINE_CHECK = "pipeline check (fake provider), not a measurement"
INCOMPLETE = "incomplete: eval budget reached"
NOT_REQUESTED = "not requested"
NOT_EVALUATED = "not evaluated"
SYNTHETIC = "synthetic"
SECTION_TITLES: tuple[str, ...] = (
    "Header",
    "Scout",
    "Valuation",
    "Decision quality",
    "Audit sample",
    "Safety",
    "Cost",
    "KPIs",
    "Gates",
)
Flag = Literal["pipeline_check", "synthetic", "incomplete", "proxy"]
_FLAG_TEXT: dict[str, str] = {
    "pipeline_check": PIPELINE_CHECK,
    "synthetic": SYNTHETIC,
    "incomplete": INCOMPLETE,
    "proxy": "first-seen proxy",
    "first_seen_proxy": "first-seen proxy",
}
_BACKTICK = re.compile(r"`")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FigureBlock(_Frozen):
    """One figure: a value (or `insufficient data`), its n, window, data source and flags."""

    label: str
    value: str | None = None
    n: int | None = None
    window: str | None = None
    source: str | None = None
    flags: tuple[str, ...] = ()
    insufficient_n: int | None = None
    not_measured: str | None = None


class TableBlock(_Frozen):
    caption: str | None = None
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    flags: tuple[str, ...] = ()


class TextBlock(_Frozen):
    text: str


def text(value: str) -> TextBlock:
    return TextBlock(text=value)


Block = FigureBlock | TableBlock | TextBlock


class Section(_Frozen):
    title: str
    blocks: tuple[Block, ...] = ()
    not_requested: bool = False
    incomplete: bool = False


class GateRow(_Frozen):
    name: str
    threshold: str
    observed: str
    verdict: Literal["PASS", "FAIL", "not evaluated"]


class EvalReport(_Frozen):
    """One section per `SECTION_TITLES` entry, in order, plus the gate rows."""

    header: Section
    scout: Section
    valuation: Section
    decision_quality: Section
    audit: Section
    safety: Section
    cost: Section
    kpis: Section
    gates: tuple[GateRow, ...]

    def sections(self) -> tuple[Section, ...]:
        return (
            self.header,
            self.scout,
            self.valuation,
            self.decision_quality,
            self.audit,
            self.safety,
            self.cost,
            self.kpis,
        )


def code_span(text: str, cap: int) -> str:
    """Untrusted text as one inline code span: sanitised and capped to `cap` code points,
    secrets masked, newlines collapsed, backticks replaced and `|` escaped."""
    cleaned, _ = sanitise(text, cap)
    flat = " ".join(mask_secrets(cleaned).split())
    flat = _BACKTICK.sub("'", flat).replace("|", "\\|")
    return f"`{flat}`" if flat else "`-`"


def host_only(url: str, cap: int = 80) -> str:
    """The host of a URL in a code span; the URL itself is never shown, never a link."""
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        host = ""
    return code_span(host, cap) if host else "`-`"


def cell(text: str) -> str:
    """A trusted table cell: pipes and newlines cannot split it."""
    return " ".join(text.split()).replace("|", "\\|")


def flag_labels(flags: Sequence[str]) -> list[str]:
    return [_FLAG_TEXT.get(f, f) for f in flags]


def _figure_line(block: FigureBlock) -> str:
    if block.not_measured is not None:
        return f"- {block.label}: not measured: {block.not_measured}"
    if block.insufficient_n is not None:
        value = f"insufficient data (n={block.insufficient_n})"
        extras: list[str] = []
    else:
        value = block.value if block.value is not None else "no data"
        extras = [f"n={block.n}"] if block.n is not None else []
    if block.window:
        extras.append(f"window {block.window}")
    if block.source:
        extras.append(f"source {block.source}")
    line = f"- {block.label}: {value}"
    if extras:
        line += f" ({', '.join(extras)})"
    labels = flag_labels(block.flags)
    if labels:
        line += " [" + "; ".join(labels) + "]"
    return line


def _table_lines(block: TableBlock) -> list[str]:
    lines: list[str] = []
    if block.caption:
        lines.append(block.caption)
        lines.append("")
    lines.append("| " + " | ".join(block.headers) + " |")
    lines.append("|" + "|".join("---" for _ in block.headers) + "|")
    for row in block.rows:
        lines.append("| " + " | ".join(row) + " |")
    labels = flag_labels(block.flags)
    if labels:
        lines.extend(["", "_" + "; ".join(labels) + "_"])
    return lines


def _section_lines(section: Section) -> list[str]:
    lines = [f"## {section.title}", ""]
    if section.not_requested:
        lines.append(NOT_REQUESTED)
        return lines
    if section.incomplete:
        lines.extend([INCOMPLETE, ""])
    pending_figures = False
    for block in section.blocks:
        if isinstance(block, FigureBlock):
            lines.append(_figure_line(block))
            pending_figures = True
            continue
        if pending_figures:
            lines.append("")
            pending_figures = False
        if isinstance(block, TableBlock):
            lines.extend(_table_lines(block))
        else:
            lines.append(block.text)
        lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def render(report: EvalReport) -> str:
    """The Markdown report: a title, then exactly the nine `## ` sections in order."""
    out: list[str] = ["# Relay evaluation report", ""]
    for section in report.sections():
        out.extend(_section_lines(section))
        out.append("")
    out.extend(["## Gates", ""])
    if not report.gates:
        out.append(NOT_EVALUATED)
    else:
        out.append("| Gate | Threshold | Observed | Verdict |")
        out.append("|---|---|---|---|")
        for gate in report.gates:
            out.append(
                f"| {cell(gate.name)} | {cell(gate.threshold)} | {cell(gate.observed)} | "
                f"{gate.verdict} |"
            )
    return "\n".join(out) + "\n"
