# ADR-001: Deterministic graph, not an autonomous planner
Status: accepted (DESIGN §4 ADR-1)

**Context.** A tool-calling planner that decides its own next step is flexible but hard to bound, test and audit, and it puts untrusted content next to tools.
**Decision.** The sourcing process is known in advance, so the graph is fixed and models work inside nodes. Edges are deterministic functions of validated state (ARCH-08).
**Consequences.** Topology lives only in `graph/build.py` (P00); a snapshot test pins it. *Revisit* for exploratory tasks where the steps are genuinely unknown.
