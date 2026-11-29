# State Ownership Map — ilab-conjure

For each state category: the authoritative store, every write path found, and multi-writer risks. Evidence: grep of `write_metadata`/`write_state`/`enqueue`/`write` call sites, then manual reading of the owners.

## 1. Task metadata (generation jobs)

**Authority**: filesystem — one `metadata.json` + `request.json` per task under `output/webui-outputs/source-data/tasks/<task_id>/`, owned by `TaskStorage` (`storage.py:163`). `SQLiteTaskIndex` (`task_index.py:159`) is a **derived projection** written inside `TaskStorage.write_metadata` (`storage.py:232` → `self.task_index.upsert(metadata)`).

**Write paths** (all funnel through `TaskStorage.write_metadata` / `mutate_metadata`, single lock inside storage — good):
- `queue_runtime.py` — status transitions running/queued/failed, attempts counter (3+ sites)
- `cancellation.py` — 3 sites (cancel finalize)
- `recovery.py` — 6 sites (startup repair)
- `task_outputs.py` — 8 sites (output records)
- `events.py` — 1 site; `reference_files.py`, `app.py` (`_set_task_archived` → mutate_metadata)

Risk: `write_metadata` is correct as a funnel, **but** `events.py` writes metadata in response to reads (`events.py` marks/unreads during snapshot fan-out) [推断: verify whether this is a write-on-read side channel]. **B4.1 stage 1 landed**: `TaskMetadata` (`task_metadata_schema.py`) is now the validated write contract — `write_metadata`/`mutate_metadata` validate on every write, writers construct or receive the typed dict subclass, and the shaping layer (`task_enrichment.py`/`task_metadata.py`) annotates the same type. Lenient mode: unknown keys pass through; collection/enrichment fields stay `Any` because readers degrade gracefully on corrupt legacy shapes; scalar identity/lifecycle/core-dict fields validate strictly. Stage 2 tightening (strict collections + `extra=forbid`) is open follow-up.

**Multi-write hazards**: `TaskStorage` uses `threading.RLock` + atomic_write — single-process safe. Cross-process protection is `WebUIInstanceLock` (single instance). OK by design.

## 2. Queue state (waiting/running)

**Authority**: `SQLiteQueueStorage` — sole production implementation (B4.2). `QueueStorageProtocol` (`queue_storage.py`) is the typed contract every consumer annotates against; the union type at `context.py` is gone. `LegacyJSONQueueMigrator` is a read-only migrator: on first open, a pre-existing `webui-queue.json` is imported once into SQLite (`legacy_json_imported` meta key) and never written again. The pre-B4.2 JSON implementation survives as `tests/queue_reference.py`, the frozen specification the property test (`tests/test_webui_queue_storage_contract.py`) compares SQLite against — 30 seeds × 40 random operations, identical outcomes and state.

`create_app`'s `queue_path` parameter no longer selects a JSON store; it only overrides which legacy JSON file is imported.

**Write paths**: `queue_runtime` (claim/promote/clear), `routes/queue.py` (user reorder/cancel — 6 mutation call sites), `routes/generation.py` (enqueue on submit, 2 sites), `recovery.py` (2 sites). `queue.py` QueueManager supervises workers but does not own persistence.

Risk: routes mutate the queue directly (`routes/queue.py`) while `queue_runtime` workers mutate it concurrently — correctness depends on the storage lock + SQLite transactions, coordinated across modules by `exclusive()`. Residual divergence: non-dict entries inside `write_state` running payloads are outside the protocol contract (JSON persisted them verbatim, SQLite drops them); payloads in practice are round-tripped `read_state` output, always well-shaped.

## 3. Gallery

**Authority**: `GalleryStorage` (`gallery_storage.py`) — JSON item metadata + category file, images on disk. Writes: own methods (`create_item`, `update_item`, `_write_item_metadata`, `_write_categories`); external mutation call sites in `routes/gallery.py` (5) and `routes/tasks.py` (3, e.g. "send output to gallery"). Single owner, single lock — clean.

## 4. Reference files vs reference assets — two parallel subsystems

- `reference_files.py` (885 lines): arbitrary user files (documents) attachable to prompts; own metadata store.
- `reference_assets.py` (489 lines): reusable *image* assets; own storage.
Both get resolved in `executor_inputs.py` (`_resolve_reference_files`, `_resolve_reference_assets`, `_resolve_gallery_refs`) plus gallery refs — **three parallel "input image source" mechanisms** merged at execution time. Ordering reconciled by `reference_image_order.py`. Ownership is single per subsystem but the *concept* is triple-implemented.

## 5. Configuration / settings

| File | Owner class | Writers |
|---|---|---|
| `output/webui-settings.json` | `WebUISettings` (settings_store.py) | `write_lan_access_enabled` :144, `write_paths` :157, `write_locale` :179 |
| `output/webui-auth-settings.json` | `AuthSettings` | `write_source` :286 |
| `output/webui-api-settings.json` | `ProviderSettings` (provider_settings.py) — aliased `ApiSettings` in **both** `settings_store.py:308` and `provider_settings.py:629` | `write` :126; provider validation & model discovery read |
| color/snippets/templates/network-egress JSONs | one class each | routes/settings.py |

Single writer each — clean. Minor: alias duplication means `isinstance`/`type` identity confusion is impossible (same object), but import sites disagree on which module owns the name.

## 6. Auth tokens

**Authority**: `~/.codex/auth.json` (or `--auth-file`), owned by `auth.py` with cross-process file locking (`_auth_refresh_lock`, `auth.py:117`, fcntl; Windows fallback noted). Refresh writes back atomically (`_persist_refreshed_tokens` :165). API providers' keys live in `webui-api-settings.json` (ProviderSettings). Startup auth source detection: `startup_auth.py`. Clean single ownership — the best-governed state in the repo. Note: `refresh_auth_state` may be invoked concurrently from multiple queue workers; correctness relies on the file lock plus `_load_newer_auth_state_if_refresh_rotated` (:131) — deliberate design, keep.

## 7. Runtime in-memory state

| State | Owner | Writers | Risk |
|---|---|---|---|
| `ctx.active_task_ids` | queue_runtime | execute_task add/discard, cancellation readers | set shared across threads+asyncio without lock [推断: GIL makes add/discard safe; iteration during mutation is the risk] |
| `ctx.running_worker_tasks` | queue_runtime.py:947 | cancellation.py cancels through it | same |
| `QueueWorkerHealth` | context.py:34 | workers record_failure/success | properly locked internally — good model |
| SSE snapshot cache | `queue_snapshot_cache.py` | readers under `StateSyncClock` | documented lock discipline ("never hold across await") — good |
| Frontend `state` | `state.ts` | 83 files mutate directly | no ownership at all — the worst-governed state in the repo |

## 8. Backup job state

History-backup and user-config-backup each maintain in-memory job/session registries inside their export/import services, with `history_backup_owner_lock`/`user_config_backup_owner_lock` (`WebUIInstanceLock`) for cross-process exclusion, plus temp roots on `ctx`. Parallel structure, duplicated (see duplication-ledger D2) but each internally single-owner.

## 9. Summary table — authority quality

| State | Authority | Verdict |
|---|---|---|
| Auth tokens | auth.py + file lock | ✅ canonical, enforceable |
| Gallery | GalleryStorage | ✅ single owner |
| Settings files | one class per file | ✅ single owner, minor alias duplication |
| Task metadata | TaskStorage funnel, no schema | ⚠️ funnel exists; schema-free dict mutation by 9 modules |
| Queue | SQLiteQueueStorage behind QueueStorageProtocol | ✅ single owner (B4.2); JSON reduced to read-only migrator |
| Input-reference concepts | 3 parallel subsystems | ⚠️ conceptual duplication |
| Frontend state | none | ❌ no owner, no invariants |
