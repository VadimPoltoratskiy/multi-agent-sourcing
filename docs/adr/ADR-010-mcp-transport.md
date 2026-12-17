# ADR-010: MCP servers as stdio subprocesses with per-process environments
Status: proposed

**Decision.** Locally, `bootstrap` spawns each MCP server over stdio with an explicit, minimal environment: `feeds-mcp` gets only the source registry and fetch limits (no DB URL, no keys, no Slack tokens); `valuation-mcp` gets the DB URL and model settings; `ops-mcp` gets the DB URL and Slack bot token. Hermetic tests use the SDK's in-memory client against `build_server(deps)` factories. The ops port is wired only into the approval and act nodes (SEC-Q2).
**Consequences.** Process boundaries enforce the trust split even if a library is compromised. Streamable HTTP with per-server bearer tokens is the deploy option (`docs/deploy-modal.md`).
