"""Console card poster (ADR-011): the card as plain lines on an injected stream; no network.

The caller picks the stream: `sys.stderr` inside the ops-mcp stdio child (stdout is the MCP
channel, S04-AC-28) and stdout in-process. There is deliberately no default.
"""

from typing import TextIO

from relay_sourcing.adapters.slack_cards import CardView, to_console_lines
from relay_sourcing.domain.approval import console_message_ts

_RULE = "=" * 72


class ConsolePoster:
    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def _write(self, title: str, view: CardView) -> None:
        lines = [_RULE, title, *to_console_lines(view), _RULE]
        self._stream.write("\n".join(lines) + "\n")
        self._stream.flush()

    async def post(self, view: CardView) -> tuple[str, str]:
        self._write("APPROVAL CARD", view)
        return "console", console_message_ts(view.offer_id)

    async def update(self, channel: str, ts: str, view: CardView) -> None:
        self._write(f"CARD UPDATED ({view.state})", view)
