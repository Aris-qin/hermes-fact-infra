# Changelog

## 3.0.0

- Add a separate Hermes Desktop board for original Fact Tasks. Organize them into planned, active, done and cancelled lanes without building a second task store or creating native Kanban cards.
- Replace the broad Fact reader with directly targeted Work, Goal, Task, record and evidence reads. Goal lanes have bounded paging and independently stale cursors.
- Preserve task identity, dependency checks, operation receipts, conflict detection and history when moving between supported lanes.
- **Breaking:** `fact_read` uses `overview`, `work`, `goal`, `task`, `record`, `evidence`. The old native Kanban integration and old read contracts are not available.
- Business storage remains SQLite schema 3. The board adds indexes and lane revision metadata without rewriting business rows. Back up existing data before updating; see the README for compatibility and older-schema migration notes.

## 2.1.0 and earlier

See [previous releases](https://github.com/Aris-qin/hermes-fact-infra/releases).
