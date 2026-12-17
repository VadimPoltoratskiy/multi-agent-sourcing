# ADR-011: Slack in Socket Mode locally, HTTP with signature verification when deployed
Status: proposed

**Decision.** `relay serve-slack` runs a Bolt `AsyncApp` in Socket Mode (no public URL) locally; deployment uses HTTP with signing-secret verification (Bolt's built-in check, never disabled). Button values carry only `offer_id`; buyers come from the verified `(team_id, user_id)`. With `RELAY_SLACK_MODE=console` (default), a console adapter posts cards to stdout and `relay decide` records decisions through the same decision path.
**Consequences.** Real Slack needs a bot token (`chat:write`) and an app token (`connections:write`). See `docs/research/R-04-slack.md`.
