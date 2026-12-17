# ADR-012: The scout node fetches deterministically; its model has no tools
Status: proposed

**Context.** DESIGN gives the scout read-only feeds tools. Letting the model call them in a loop adds a tool-calling agent, more budget risk and a larger injection surface, and the only maintained LangChain MCP bridge is beta.
**Decision.** The scout node's code calls `feeds-mcp` (`list_items`, then `fetch_page` / `read_pricelist` per item, within caps) and passes the capped content as quoted data to a small model whose only job is structured extraction into `list[Offer]`. No tools are bound to any model in the system.
**Consequences.** Stronger P1 and P3: a page cannot make the scout fetch anything. The scout still holds only feeds access and a model (SEC-Q1).
