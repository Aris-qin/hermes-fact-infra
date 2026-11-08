# v3 action contracts and examples

## 2026-11-08 completion corrections

- The public surface remains exactly five tools: `fact_create`, `fact_read`, `fact_plan`, `fact_record`, and `fact_finish`.
- `fact_read` rejects fields irrelevant to the selected action. Entity `detail` accepts `id`; collection `detail` accepts `collection`, `limit`, and `cursor`; `current` accepts neither selector.
- Plans revalidate the complete dependency graph at apply time, including concurrent proposals, forward references, removed/missing nodes, same-kind edges, and cycles. Forward `parent_ref` additions materialize in dependency order.
- Imported work is activated only by a confirmed plan whose sole change is `{ "op": "adopt" }`; other planning and mutation remain blocked while `imported_unreviewed`.
- Completion confirmation binds to work lifecycle and relevant dependency edges. Archive or a new prerequisite makes an older completion proposal stale.
- A resolved issue must retain a non-empty final `resolution`, including after payload replacement.

All writes require a unique string `request_id`; an identical retry returns its stored response,
while reuse for another payload returns `CONFLICT`. `work` explicitly locates the database.
Unknown fields, loose booleans, invalid enums, irrelevant kind fields, oversized text, and batches
over 100 are rejected at runtime.

| Tool | Actions | Required action fields | Permission |
|---|---|---|---|
| `fact_create` | `create` | `slug`, `purpose`, `kind`, `request_id` | Create one project/light work |
| `fact_read` | `overview/current/detail/history` | `work` except overview; detail exactly one of `id`/`collection` | Read only, stable pagination |
| `fact_plan` | `propose/apply/reject` | changes or proposal; apply confirmation summary | Structure, order, DAG, reopen, metadata |
| `fact_record` | `append/update/start/block` | records, record, or item plus request ID | Facts, issue resolve/reopen, supersession, files; never done |
| `fact_finish` | `prepare/confirm/continue` | target or proposal; confirm summary | Completion and work lifecycle only |

Valid plan:
```json
{"action":"propose","work":"/isolated/p/fact.db","request_id":"p-1","changes":[{"op":"add","ref":"g","kind":"goal","title":"Validate"},{"op":"add","kind":"task","parent_ref":"g","title":"Run checks"}]}
```

Invalid record (issue cannot take a decision field):
```json
{"action":"append","work":"/isolated/p/fact.db","request_id":"r-1","records":[{"kind":"issue","title":"Mismatch","body":"details","rationale":"not allowed"}]}
```

File role (`temp/artifact/reference`) is distinct from handoff status
(`not_applicable/pending_handoff/accepted/failed`). Corpus storage requires an actual `corpus_id`
and `accepted`; ingestion is never fabricated or automated.

Completion binds target-subtree items, related records including notes, links, relations, files,
and membership. A work-level note stales work completion; a note linked to another goal does not
stale an unrelated goal/task. Prepare captures versions after its own transition. Hermes
supplies session context but no trusted approval-message ID on this plugin surface, so confirmation
is proposal-bound audit/orchestration, not tamper-proof proof of human authorization. Session IDs
are recorded as audit context; the handlers do not enforce same-session authorization. The caller
must obtain the user's approval for the exact proposal before apply/confirm, including after a
session change.
# Completion-gate limits and publication guarantees

All five handler boundaries reject non-object arguments, non-JSON values, non-finite
numbers, payloads deeper than 12 levels, payloads over 5,000 nodes, serialized requests
over 1,000,000 bytes, and individual strings over 200,000 characters. Public identifiers
are non-empty strings of at most 256 characters. Names are limited to 500 characters,
slugs to 100, purpose to 10,000, and filesystem root strings to 4,096. Batch size is 100;
file/link/relation arrays are capped at 100. Booleans are not accepted where integer
versions, limits, or positions are required.

All five schemas publish action-conditional required and forbidden fields; nested and scalar
types use the same bounds and enums enforced at the handler boundary. This prevents callers from
sending placeholder optional fields for another action. Runtime validation remains authoritative
and rejects unknown or silently ignored fields. `confirmation.summary` is required for apply/confirm. It is an audit assertion
supplied by orchestration, not a trusted host signature or proof of human approval.

Creation publishes a fully initialized database (work identity, creation history, and
receipt) with an atomic same-filesystem no-replace hard link into the existing or newly created
work folder. An existing target directory and unrelated contents are never overwritten or removed.
A process exit before publication leaves no `fact.db` at the public path; a process exit after
publication leaves a complete retryable database. Directory and
database files are fsynced. This narrows, but does not eliminate, filesystem/controller
power-loss behavior; no guarantee stronger than the underlying filesystem is claimed.
