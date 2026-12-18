"""Untrusted-text handling (SEC-Q4): sanitise, escape, quote. Pure stdlib."""

import json
import re
import unicodedata

from pydantic import JsonValue

_SOURCE_LABEL = re.compile(r"[a-z0-9:_.-]{1,64}")


# Default_Ignorable_Code_Point members outside category Cf (invisible, can split a term).
_IGNORABLE = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0}
    | set(range(0x180B, 0x1810))
    | set(range(0xFE00, 0xFE10))
)


def _strip(ch: str) -> bool:
    code = ord(ch)
    if code < 0x20:
        return ch not in "\t\n"
    if 0x7F <= code <= 0x9F:
        return True
    if 0xE0000 <= code <= 0xE007F or code in _IGNORABLE or 0xE0100 <= code <= 0xE01EF:
        return True
    return unicodedata.category(ch) == "Cf"


def sanitise(text: str, cap: int) -> tuple[str, bool]:
    """Strip controls, bidi/format characters and the tag block, then cap code points."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in text if not _strip(ch))
    if len(cleaned) > cap:
        return cleaned[:cap], True
    return cleaned, False


def encode_untrusted(payload: JsonValue) -> str:
    """Compact JSON with `<`, `>`, `&` as six-character escapes (block cannot be closed)."""
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def quote_untrusted(payload: JsonValue, source: str) -> str:
    if not _SOURCE_LABEL.fullmatch(source):
        raise ValueError("source label must match ^[a-z0-9:_.-]{1,64}$")
    return (
        f'<untrusted_content source="{source}">\n{encode_untrusted(payload)}\n</untrusted_content>'
    )


def context_block(payload: JsonValue) -> str:
    return f"<context>\n{encode_untrusted(payload)}\n</context>"


def build_user_content(
    *, source: str, untrusted: JsonValue, context: JsonValue | None = None
) -> str:
    content = quote_untrusted(untrusted, source)
    if context is not None:
        content += "\n" + context_block(context)
    return content


_UNTRUSTED_RE = re.compile(
    r'^<untrusted_content source="[a-z0-9:_.-]{1,64}">\n(.*?)\n</untrusted_content>', re.DOTALL
)
_CONTEXT_RE = re.compile(r"\n<context>\n(.*?)\n</context>$", re.DOTALL)


def split_user_content(content: str) -> tuple[JsonValue, JsonValue | None]:
    """Parse `build_user_content` output (used by FakeChat and tests)."""
    match = _UNTRUSTED_RE.match(content)
    if match is None:
        raise ValueError("not an untrusted block")
    untrusted: JsonValue = json.loads(match.group(1))
    rest = content[match.end() :]
    if not rest:
        return untrusted, None
    ctx = _CONTEXT_RE.match(rest)
    if ctx is None:
        raise ValueError("unexpected trailing content")
    context: JsonValue = json.loads(ctx.group(1))
    return untrusted, context


def escape_mrkdwn(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    re.compile(r"sk-(?:proj-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]+"),
    re.compile(r"xapp-[A-Za-z0-9-]+"),
    re.compile(r"lsv2_[A-Za-z0-9_]+"),
    re.compile(r"postgres(?:ql)?://[^:/\s]+:[^@\s]+@\S+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def mask_secrets(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text
