"""valuation MCP server (P00 stub; owner P02). `main` exits 4 until the owner lands."""

from typing import Any

P00_STUB = True


def build_server(deps: Any) -> Any:
    """Return the in-process `MCPServer` over `deps` (the owner defines the deps type)."""
    raise NotImplementedError("valuation MCP server")


def main() -> int:
    return 4


if __name__ == "__main__":
    raise SystemExit(main())
