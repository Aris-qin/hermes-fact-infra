---
name: fact-workflow
description: Manage project or light-work facts through the five fact-infra tools with explicit plan and completion confirmation.
---

# Fact workflow

Create work with `fact_create`, then recover context with `fact_read current`.

Plan structure changes through `fact_plan propose`; show its exact diff and only call
`apply` after the user confirms that proposal in the same session. Record real progress,
issues, decisions, experiments, results, notes, and file references with `fact_record`.
Position is display order; only explicit dependencies block starts.

To finish, call `fact_finish prepare`, show its open items and summary, ask whether to finish
or add evidence, then bind `confirm` to that proposal. Never auto-start later work, auto-delete
files, fabricate corpus acceptance, or call catalog data realtime unless freshness is `fresh`.
