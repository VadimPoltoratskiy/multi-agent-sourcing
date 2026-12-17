---
name: valuation-ml
description: "Valuation ensemble ML for relay_sourcing: synthetic sold history, pgvector comparables, XGBoost classical pricer, the per-category non-negative stacker with versioning, spread as uncertainty, and evaluation (MAE with bootstrap CI, stacker vs single models, calibration). Use when writing or reviewing ml/*, the value node, valuation-mcp, adapters/{pgvector_comparables,xgb_pricer}, migrations for sold_history or stacker_versions, the learn/refit loop, or eval reports."
---

# Valuation ML

Sources: `DESIGN.md` §3.2 and §6, ADR-004/007/008, `docs/research/R-05-data-ml-tracing.md`.

## Synthetic sold history (P02)

- `ml/synth_sold_history.py` generates a seeded history (`random.Random(SEED)`, numpy
  `default_rng(SEED)`): categories (e.g. phones, laptops, audio, kitchen, vacuum, TV), brands,
  models, conditions, sale date, realised price net of condition, with noise and a few outliers.
- Same seed gives byte-identical output. Data goes to Postgres and `data/`, never into git.
- Time split: train < validation < holdout by `sold_at`; no leakage across the split.

## Comparables (pgvector)

- Table with `embedding vector(1536)`, HNSW `vector_cosine_ops`, B-tree on `(category, sold_at)`.
- Query: same category (or neighbour fallback), `sold_at` before the cutoff, order by
  `embedding <=> %s`, `LIMIT k` (k = 5). The embedding is a parameter (SEC-SQL).
- Pool: `AsyncConnectionPool(open=False, configure=register_vector_async)`.
- The frontier model sees the normalised offer and the 5 comparables and returns a price plus
  the comparable ids it relied on; ids not in the provided set are dropped (SEC-Q3).

## XGBoost classical pricer

- `XGBRegressor(tree_method="hist", enable_categorical=True, random_state=SEED, n_jobs=1 in tests)`
  on embedding + category, brand, condition, age; target `log1p(price)`; predict `expm1`.
- Categoricals use pandas-free `category` handling or explicit codes with an `__unknown__`
  bucket (an unseen category otherwise raises).
- Save as `.ubj` under `artifacts/` with a metadata row: model version, feature list,
  vocabularies, xgboost version, seed. Never pickle.

## Stacker

- Per category: `LinearRegression(positive=True, fit_intercept=False)` on the validation slice,
  features = the three estimates; weights normalised to sum 1; categories with fewer than
  `MIN_N` rows fall back to the global fit.
- Versioned in `stacker_versions` (version, fitted_at, per-category weights, n, metrics); every
  `Valuation` records `stacker_version`. Applying weights is pure domain code (`domain/valuation.py`).
- `spread = max - min` of the three estimates; confidence derives from `spread / blended`;
  over `MAX_SPREAD_RATIO` fails the risk check (AC-8).

## Evaluation (P02 baseline, P06 report)

- MAE per category on the holdout, 95% CI by `scipy.stats.bootstrap` (BCa, seeded).
- Stacker vs each single model: paired bootstrap of the MAE difference; gate "stacker >= best
  single model" means the CI upper bound of (stacker MAE - best MAE) is <= a small tolerance.
- Calibration: Spearman(spread, abs error) and an error-by-spread-decile table.
- Metric definitions live in `domain/metrics.py` and are frozen once approved (P8).
- Hermetic tests assert the shape of results on a small seeded set; full runs are `eval`.
