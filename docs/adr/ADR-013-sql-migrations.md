# ADR-013: Plain SQL migrations with a tiny runner
Status: proposed

**Decision.** `migrations/NNN_<slug>.sql`, applied in order by a P00 runner under a Postgres advisory lock, recorded with a checksum in `schema_migrations`. Each phase owns its numbered file (BLUEPRINT). No alembic.
**Consequences.** Fewer dependencies; migrations are reviewable SQL. A changed applied file fails the checksum check.
