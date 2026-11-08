# Legacy to schema v3 migration mapping

## Verification and adoption correction (2026-11-08)

Verification requires the SQLite-generated `legacy.db` backup, validates its SHA-256 against the manifest, independently derives every normalized field, parent, goal link, experiment-to-issue relation, event `refs` relation, unresolved reference, and mappable source row, and requires exact target equality and `legacy_map` coverage. The candidate manifest is evidence, not the source of expected results. Missing or changed backups fail even when integrity and foreign keys are valid.

Migration is offline and candidate-only. SQLite `backup()` captures a consistent image including
committed WAL content. The source is not modified and no registry switch occurs.

| Legacy source | v3 target | Preservation |
|---|---|---|
| `meta` | `legacy_meta` | Exact key/value/NULL |
| `goals` | `items(kind=goal)` + parent reconstruction + `legacy_map` | Entire row in `legacy_payload` |
| `tasks` | `items(kind=task)` + goal parent + `legacy_map` | ID, notes, completed_at, raw status/time/NULL |
| `decisions` | `records(kind=decision)` + key/map | source file, enums, timestamps, NULL |
| `issues` | `records(kind=issue)` + key/map | unresolved references and all raw fields |
| `experiments` | record + issue relation + goal link + map | usable and raw inputs/results/verdict/run_at |
| `events` | `records(kind=note)` + goal link + typed `refs` links/relations + map | text, refs, phase, goal ID, times; unresolved refs are reported |

Every row receives a v3 UUID while original table, numeric ID, and legacy key remain in
`legacy_map`. Normalized current values never replace the raw `legacy_payload`. Future schemas,
zero-byte inputs, integrity failures, and missing mappings fail verification without touching the
source. `manifest.json` records source/candidate SHA-256 values and mapped row count. Verification
compares every mapped raw row to the consistent backup and runs integrity/foreign-key checks.
Imported work is `imported_unreviewed` and guarded until approved adoption.
# Completion-gate verification additions

Candidate migration opens the source read-only and uses SQLite backup so committed WAL
content is included consistently. Every mapped source row is retained byte-for-logical-
value in `legacy_payload`; original IDs/keys are recorded in `legacy_map`, meta is copied
to `legacy_meta`, and known goal/task/record/experiment relationships are materialized.
Unknown targets remain visible in raw legacy payload and are listed in `manifest.json` as
`unresolved_refs` instead of receiving invented links.

After all handles are closed, migration writes `manifest.json` plus `manifest.sha256`.
The manifest contains the backup checksum, candidate checksum, mapped row count, schema,
and deterministic row-count/logical hashes for work, items, dependencies, records, links,
relations, files, identity maps, and legacy meta. Verification recomputes these hashes,
compares every mapped source row/field and independently normalized target field to the backup,
requires exact reconstructed parent/link/relation sets and unresolved-reference report, checks
target existence, `integrity_check`, and `foreign_key_check`. Payload, link/relation, mapping, meta, or
manifest corruption therefore fails verification.

Candidate directory creation is exclusive. A collision preserves the pre-existing directory.
After ownership is established, initialization, backup, mapping, or manifest/sidecar failure closes
open SQLite handles and removes only that owned candidate; the source remains untouched. Recognizable
legacy schemas with `user_version=0` are accepted, while future versions, unrelated schemas,
zero-byte files, and corrupt databases are rejected.

Migrated work is `imported_unreviewed`; execution/planning/completion requires explicit
adoption through the approved workflow. The supplied rollback drill switches only an
isolated fixture symlink to a candidate, verifies it, rolls back to a copied fixture, and
checks restoration. It is not a production switch or rollback claim.
