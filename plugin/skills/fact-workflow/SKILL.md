---
name: fact-workflow
description: Read and update project or light-work facts through the five fact-infra tools.
---

# Fact workflow

Create a Work with `fact_create`. When the Work is known, call `fact_read`
with the narrowest target that answers the question.

- `action=overview` lists the directory when the Work needs to be found.
- `action=work` with `work` gives the Work summary, Goal directory and task counts.
- `action=goal` with `work` and `goal_id` gives one Goal's first screen. Use
  `goal_id: null` for unassigned tasks. To continue a list, supply that same
  Goal, its `lane` and the returned `cursor`. Replace the lane when `reset` is true.
- `action=task` with `work` and `task_id` directly reads a Task's details.
- `action=record` with `work` and `record_id` reads a record. Use
  `action=evidence` with `section=history|records|files|links|migration_review`
  for explicit history, references or migration review. Supply the Goal, Task or
  record ID when the evidence is about that entity. `links` requires a record ID.

If the target cannot be identified, ask for the missing Work or entity ID.
A directory result reports what the index last observed. Read the Work for its
current revision.

Plan structure changes through `fact_plan propose`, show the exact changes and
call `apply` once the user confirms that proposal. Record actual progress, issues,
decisions, experiments, results, notes and references with `fact_record`.

For dialogue completion, call `fact_finish prepare`, show its summary and ask if
the user wants to finish or add evidence. Bind `confirm` to the same proposal.
On a dependency error, verify the reported prerequisite first. Record its
completion only when supported by evidence. Reopening a prerequisite leaves
downstream tasks in their current state. Their next completion checks dependencies
again.

Hermes Desktop's **Fact 项目看板** opens the same Work. Moves edit the original
Task, and the detail pane provides reopen and restore actions. Agent execution
requires a separate explicit user request. Preserve existing records and reject
unverified corpus acceptance.

For a moved Project, use `scripts/fact_maintenance.py relocate-preview` to review
its registered Work binding before applying any approved relocation.
