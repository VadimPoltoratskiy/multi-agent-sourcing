# ADR-004: Learned stacker instead of fixed weights
Status: accepted (DESIGN §4 ADR-4)

**Decision.** A per-category non-negative linear blend of the three estimates (`LinearRegression(positive=True, fit_intercept=False)`, weights normalised to sum 1), with a global fallback below a minimum sample count, refitted monthly and versioned in Postgres (`stacker_version`). See `docs/research/R-05-data-ml-tracing.md`.
**Consequences.** The blend follows each model's measured accuracy; every valuation records the stacker version it used.
