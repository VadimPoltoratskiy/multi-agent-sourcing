# ADR-003: MCP for tools
Status: accepted (DESIGN §4 ADR-3)

**Decision.** Tools are three MCP servers with their own permissions and rate limits: `feeds-mcp` (read-only, untrusted content), `valuation-mcp` (private sold history, no side effects, reusable by buyers' own assistants), `ops-mcp` (side effects). `ops-mcp` is never exposed to a model.
**Consequences.** Official `mcp` Python SDK v2 (`docs/research/R-02-mcp.md`); `langchain-mcp-adapters` is not used (pins `mcp<2`, unmaintained). Transport: ADR-010.
