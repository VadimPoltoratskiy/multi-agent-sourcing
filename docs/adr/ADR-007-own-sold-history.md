# ADR-007: Comparables from Relay's own sold history
Status: accepted (DESIGN §4 ADR-7)

**Decision.** Comparables come from Relay's own sold history (net of condition), never public list prices. For the pet project the history is synthetic and seeded (P02).
**Consequences.** Sold history is trusted-private: it is sent only to the valuation node, never to the scout.
