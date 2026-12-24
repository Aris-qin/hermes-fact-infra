# v3 action contracts and examples

## Board-read candidate

`overview` pages the catalog only. `work` returns one Work and its Goal counts.
`goal` requires a Goal ID or explicit `null` for unassigned tasks. Supply `lane`
to read one lane, and pass the returned cursor when continuing it. If `reset`
is true, replace that lane with the new page. `task` and `record` require their
respective IDs. `evidence` accepts a section and optionally an explicit Goal,
Task or record ID. The available sections are `history`, `records`, `files`,
`links` (record only) and `migration_review` (Work only).

Fact Desktop uses the `/api/plugins/fact-infra/board` namespace. The directory
provides a context value for the current profile. Both reads and moves check
the current profile's Project membership and its registered Work binding on
the server. Moving checks the requested group, Task version, transition and
applicable dependencies. Task completion rechecks dependencies inside the
write transaction, including completion from an existing proposal.

## 2026-11-08 completion corrections

- The public surface remains exactly five tools: `fact_create`, `fact_read`, `fact_plan`, `fact_record`, and `fact_finish`.
- `fact_read` rejects fields irrelevant to the selected action. The caller can directly request `overview`, `work`, `goal`, `task`, `record`, or `evidence`.
- Plans revalidate the complete dependency graph at apply time, including concurrent proposals, forward references, removed/missing nodes, same-kind edges, and cycles. Forward `parent_ref` additions materialize in dependency order.
- Imported work is activated only by a confirmed plan whose sole change is `{ "op": "adopt" }`; other planning and mutation remain blocked while `imported_unreviewed`.
- A migrated work with unresolved references or parentless tasks requires `{ "op": "adopt", "acknowledge_migration_review": true }`. Acknowledgment is recorded but does not mark review items resolved. A legacy archived work adopts to `archived`, never to active.
- Completion confirmation binds to work lifecycle and relevant dependency edges. Archive or a new prerequisite makes an older completion proposal stale.
- A resolved issue must retain a non-empty final `resolution`, including after payload replacement.

All writes require a unique string `request_id`; an identical retry returns its stored response,
while reuse for another payload returns `CONFLICT`. `work` explicitly locates the database.
Unknown fields, loose booleans, invalid enums, irrelevant kind fields, oversized text, and batches
over 100 are rejected at runtime.

| Tool | Actions | Required action fields | Permission |
|---|---|---|---|
| `fact_create` | `create` | `slug`, `purpose`, `kind`, `request_id` | Create one project/light work |
| `fact_read` | `overview/work/goal/task/record/evidence` | `work` except overview. Supply the target ID for Goal, Task or record; use `section` for evidence. | Scoped read with bounded pagination |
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

## Offline legacy central handoff (not a model tool)

This maintenance workflow preserves the public surface at exactly five tools. It never copies to,
replaces, or switches a final work path. Prepare snapshots the old central SQLite database with the
SQLite backup API (including committed WAL), retains `project_registry`, journals, and every raw
registry column, migrates candidates, records source paths separately, and requires an explicit
final DB path for every registry slug.

```bash
python scripts/fact_maintenance.py handoff-prepare \
  --old-index /offline/old-index.db \
  --output /offline/handoff \
  --destinations /offline/final-paths.json
python scripts/fact_maintenance.py handoff-verify --handoff /offline/handoff
# Operator finalizes each candidate at the exact final path using a no-clobber procedure.
python scripts/fact_maintenance.py handoff-verify --handoff /offline/handoff --final
python scripts/fact_maintenance.py handoff-register \
  --handoff /offline/handoff --index /offline/new-index.db --request-id rollout-001
python scripts/fact_maintenance.py reindex --index /offline/new-index.db
```

`final-paths.json` is an object from every old registry slug to an absolute final `fact.db` path.
Prepare writes an immutable checksum-protected plan, a complete central backup, independently
verified candidates, raw registry metadata, and migration-review reports. Exact prepare and register
retries return the stored result; conflicting retries fail. Registration validates the actual final
file identity, checksum, integrity, registry snapshot, aliases, and work namespace before one central
transaction. A batch failure rolls the transaction back. Catalog JSON is derived and rebuildable;
failure to rebuild it does not roll back or disguise committed registration. This is SQLite
transactional registration, not a claim of atomic multi-database replacement or power-loss immunity.

### Independent RED corrections (2026-11-10)

- Prepare retries derive the response from the checksum-validated plan, compare the saved response
  exactly, and independently verify candidates. Changed legacy sources or old central content reject
  prepare retries and new registrations. Snapshot fingerprints read logical SQLite content including
  committed WAL; checkpoint placement and read-only clients' `-shm` updates are not content changes.
- Final destinations must be distinct and must not overlap sources, the old index, SQLite sidecars,
  or handoff artifacts. Registry slugs cannot escape the staging tree. The registration target also
  cannot overlap protected input/output database artifacts.
- Independent verification reads the actual selected DB, including its WAL, validates the current v3
  schema, and derives original metadata, relationships, raw review rows/counts, and registry enrichment
  from retained source/central backups. `central-associations.json` binds candidate directories to the
  retained central backup independently of generated manifests. Original metadata uses exact key/value
  equality, including NULL versus missing; only the two documented handoff metadata keys are added.
  A source already using either reserved enrichment key is rejected rather than overwritten.
- Registration verifies both candidate and final DB independently before committing. Schema creation,
  receipt recheck, all ID/slug/alias/path conflict checks, batch updates, and receipt insertion execute
  after `BEGIN IMMEDIATE` in one transaction. Concurrent identical request IDs return the same receipt.
  A committed receipt is replayed even if live source/final data later advances; it is not a new write.
  A new request cannot re-register an already registered work identity. Rollback restores existing
  registry content and schema; opening a previously absent target can leave an empty SQLite file.
- Create and catalog refresh share registration's ID/slug/alias namespace. Creation checks conflicts
  under a central write lock before publishing a local DB, and rechecks an exact concurrent create
  receipt after acquiring that lock. Aliases survive refreshes and appear in rebuilt catalog JSON.
- Existing tasks can be assigned/reparented with a confirmed ordinary plan change:
  `{"op":"update","item_id":"task-id","parent_id":"goal-id"}`. Both IDs must identify live items
  with task/goal kinds respectively. The proposal guards the task and old/new parents' versions and
  child membership versions (and root membership for a previously parentless task). Apply increments
  old/new membership versions and commits the move, audit history, and receipt atomically. No link is
  inferred and acknowledgment alone does not claim that migration review issues are resolved.

Checksums and retained backup associations detect generated candidate/manifest corruption, not a
hostile actor rewriting every trusted original backup and association. SQLite registration does not
lock all external source/final files against unrelated writers; operators must quiesce publication
and source editing during a real handoff. This implementation neither publishes final files nor
overwrites advanced final data. User confirmation remains caller-supplied audit context, not a signature.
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
