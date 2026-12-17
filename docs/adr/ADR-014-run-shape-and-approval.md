# ADR-014: One run per source; one interrupt per opportunity
Status: proposed (confirmed by the P00 capability test)

**Decision.** A scheduled trigger starts one graph run per source (`thread_id = run:<source>:<started_at>`), AC-1. Inside the run, nodes process lists of offers; after ranking, the graph fans out with `Send` one approval branch per opportunity, each calling `interrupt()`. A buyer's decision resumes only its interrupt with `Command(resume={interrupt_id: decision})`. Expiry is a sweeper (`relay expire`) that resumes overdue interrupts with an `expired` decision (AC-12). The run ends when every branch is decided.
**Fallback.** If the P00 capability test shows that resuming one of several pending interrupts is not reliable on the Postgres saver, approvals move to one child thread per opportunity (`thread_id = approval:<offer_id>`) and this ADR is superseded.
