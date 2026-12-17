# ADR-006: Human approval for every action
Status: accepted (DESIGN §4 ADR-6)

**Decision.** Every side effect waits for a recorded buyer approval; the approval record is checked again by `create_draft_po` (defence in depth). Nothing is ever sent to a supplier; the buyer places the order.
**Consequences.** The safety argument stays simple (INV-AC10). *Revisit* only with months of calibrated data, and then only below a small spend cap.
