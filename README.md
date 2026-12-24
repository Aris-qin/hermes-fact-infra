# Fact Infra for Hermes Agent

Fact Infra records project and lightweight work in local SQLite: goals, tasks, decisions, experiments, issues and evidence. The independent **Fact 项目看板 (Fact Project Board)** in Hermes Desktop reads and updates the same tasks as the five Agent tools. It does not create Hermes Kanban cards, run agents or dispatch jobs.

## Try v3.0.0

This is a GitHub distribution, not an official Marketplace listing. Use a compatible Hermes Desktop and Gateway. The independent board was tested on Hermes 1.1.0 (commit `7cc97ea735`) on macOS with the named-profile plugin-host startup fix applied. Other OS/host combinations and the minimum compatible Hermes version have not been established. An unpatched installation with that startup bug may fail when switching to a named profile; do not weaken profile authorization to work around it.

Use the full commit ID from the GitHub release notes to check out this repository. Install the `plugin/` directory from that checkout (do not install from the moving default branch). A supported manual install is to copy the complete `plugin/` directory to the active profile's `plugins/fact-infra/`, then run `hermes -p PROFILE plugins enable fact-infra`. Back up any existing installation before replacing it. In **Hermes Market → Plugins**, enable the desktop component too, then open **Fact 项目看板** from the main sidebar. The board appears separately from built-in Kanban. To see a Work on the board, register it with Fact and associate its directory with a Hermes Project visible to the active profile.

Use a writable base directory for new Work, for example pass a path under your home directory as `fact_create.root_path`, or set `FACT_WORKSPACE_ROOT` for the Gateway. The `/workspace` fallback need not exist on macOS. The host startup fix used in local testing is not part of this package; if the stock host hits the named-profile bug, use the default profile for testing and report the Hermes build information rather than modifying credentials or access checks.

## Five tools

| Tool | Purpose |
| --- | --- |
| `fact_create` | Create a full project or a lightweight Work. |
| `fact_read` | Read one target via `overview`, `work`, `goal`, `task`, `record`, or `evidence`. |
| `fact_plan` | Propose, apply or reject changes to goals, tasks and dependencies. |
| `fact_record` | Record facts and update or start existing work items. |
| `fact_finish` | Prepare and confirm completion, archive or restore it. |

**Breaking API change:** the old `fact_read current/detail/list` contract is not retained. Use `work` for the Work and Goal directory, `goal` for a Goal (including `goal_id: null` for unassigned tasks), `task` for one Task, and `record`/`evidence` when you need supporting detail. See [action contracts](docs/action-contracts-v3.md). Mutation requests and approvals are version-bound; use a stable `request_id` for retry. The caller must obtain actual user confirmation when required.

## Data and compatibility

- A Work's `fact.db` is the only source of truth. `fact-index.db` and the derived catalog are for discovery. Profile-aware board routes read registered Hermes Project metadata to scope the visible files. The plugin does not add telemetry, access credentials, call an external service, or auto-update.
- **Trust boundary:** this release is for one trusted operator and trusted Agent profiles. The board scopes requests to the active profile's Projects, but the five Agent tools can still discover Works from the shared Fact index and do not apply the board's Project membership boundary. Do not use a shared index between mutually untrusted profiles or treat this as a multi-tenant authorization system.
- An already migrated schema-3 Work can be read in place. The new reader adds indexes, lane-revision metadata and triggers without rewriting business rows or changing `PRAGMA user_version`. Back up before upgrading. Do not restore an older database just to roll back plugin code. For an intentional offline database restoration, rotate the pagination epoch using `scripts/fact_maintenance.py board-reset-cursors --work /path/to/fact.db` before reopening it.
- Older schemas require an explicit offline migration and reviewed handoff. See [migration mapping](docs/migration-mapping-v3.md) and [central handoff](docs/central-handoff-rollout-readiness-zh.md). The desktop UI uses the public Desktop SDK, but the Python host integration still includes legacy registration and depends on private Hermes Project/admission helpers. That is a compatibility limitation and the reason this snapshot is not submitted to Market as-is.
- Local references do not upload, delete or move files. Dragging a Task to the deletion lane cancels it with history preserved; it does not delete the record.

## Feedback

[Report a bug or suggest an improvement](https://github.com/Aris-qin/hermes-fact-infra/issues/new/choose). Include the plugin version, Hermes Desktop and Gateway versions, OS, whether you used the default or a named profile, and minimal reproduction steps with synthetic project data. Do not attach real research databases, private file paths, credentials or unredacted logs.

MIT licensed. See the [changelog](CHANGELOG.md).

The optional developer-only `scripts/completion_harness.py` model test is not needed for installation. Its model mode sends synthetic inputs through a configured model provider and may use credentials or incur provider charges; routine local tests do not use that mode.
