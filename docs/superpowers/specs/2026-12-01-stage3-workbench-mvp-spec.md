# U-Chrom Stage 3 Specification: Cross-Scale Interactive Workbench & Releasable MVP

**Date:** 2026-12-01 (Gate R1 Revised)  
**Baseline:** `origin/main` (`32b7b612`, including `uchrom-web` CLI/MCP, `stats/ps`, `chrom_scope="window"`, `rg_unit`, and ORCA spatial trace layout) + Stage 1 (`overlays`, `'custom'` Vega-Lite/image/sandbox, diagnostics) + Stage 2 (`ag-ui-protocol` v1.0 HITL & cross-scale `VisualAnnotation`)  
**Cross-Model Reviewer / Implementation Delegate:** `gpt 6.2 sol`

---

## 1. Product Goal & Hypothesis Framing

Upgrade `uchrom-browser` into an installable, CI-verified, multi-agent-operable **Shared Cross-Scale Scientific Workbench (MVP `v0.2.0`)** spanning:
1. **AG-UI Interactive Custom UI & Bidirectional Collaboration**: Declarative scientific `workbench` custom views + hardened bidirectional `window.uchrom` sandbox bridge + AG-UI `STATE_DELTA` / `CustomEvent` (`uchrom.ui.*`) round-trips.
2. **Phase A (Releasable MVP Closure)**: Full parity across MCP (`uchrom-web mcp`), CLI (`uchrom-web`), and Python (`ub.connect()`) with strict multi-tab safety and pure-stdlib CLI/MCP startup (`python -S`); hosted deployment dependency parity; portable headless Chromium E2E tests and Linux CI workflow; isolated Wheel build/install verification.
3. **Phase B (End-to-End Scientific Workbench Co-Driving Validation)**: Two reproducible multi-scale chromatin analysis workflows verified across all four layers mandated by `AGENTS.md`.

> **Validation Framing (`AGENTS.md`):** Until external domain scientists complete unassisted research tasks using this workbench, product-value expectations (faster subpopulation verification, reduced false positives in sparse single-cell Hi-C) are treated strictly as **testable hypotheses**, never inferred from unit-test counts or demo completion alone.

---

## 2. AG-UI Interactive Custom UI & Collaboration (`S3-1`)

### 2.1 Shared `custom_state`, Automatic Pane-Close Cleanup & AG-UI State Sync
- **Store (`frontend/src/store.ts`)**:
  - Dataset- and pane-scoped workbench state: `customState: Record<string, Record<string, Record<string, unknown>>>` (`datasetId -> paneId -> key -> value`).
  - Mutators:
    - `setCustomState(paneId, patch, opts?: { replace?: boolean; datasetId?: string })`: validates plain object, recursively rejects `__proto__` / `constructor` / `prototype` keys and non-finite numbers, enforces serialized JSON `<= 64 KB` per pane, and writes into `customState[targetDatasetId][paneId]`.
    - `clearCustomState(paneId, datasetId?)`: removes state for `paneId`.
  - **UI & Action Pane-Close Leak Prevention (Gate R1-3)**:
    - Because `Workspace.tsx` closes panes via `setWorkspace((w) => removePane(w, p.id))` and `workspace.ts` `nextId()` reuses vacant pane IDs (`P2`, `P3`, ...), `store.setWorkspace` MUST diff `prev.panes` vs `next.panes` and automatically clear `customState[activeDatasetId][removedId]` and `customSpecs[removedId]` whenever a pane is removed (covering both UI `×` clicks and `close_view` actions). `removeDataset(id)` also deletes `customState[id]`.
- **Actions & Canonical Snapshot (`frontend/src/actions.ts`, `ui_tools.json`)**:
  - `getWorkspaceSnapshot()` exposes `custom_state: Record<string, Record<string, unknown>>` for the active dataset (`s.customState[ds.id] ?? {}`), restricted to currently open panes so stale keys never appear.
  - `get_custom_state({ pane? })`: returns `{ dataset_id, pane, state }`.
  - `set_custom_state({ pane?, state, replace? })`: updates `customState[ds.id][pane]` and triggers canonical `POST /api/control/state` -> RFC 6902 `STATE_DELTA` at `/custom_state/<paneId>`.
  - `open_view` (`type: 'custom'`) & `update_view`: accept `spec` with `kind: 'workbench'` alongside `'vega-lite'`, `'image_compare'`, and `'sandbox_html'`, seeding `initialState` + control defaults and optional `custom_state` argument cleanly.

### 2.2 Declarative `kind: 'workbench'` Spec & Capture Semantics (`customSpec.ts`, `CustomView.tsx`)
Zero arbitrary HTML; strict schema validation via `parseCustomSpec`:
- `metrics` (max 12): `{ label, value, unit?, delta?, hint? }`.
- `controls` (max 24):
  - `slider | number`: `{ key, label, kind, min, max, step?, default?, previewField?, previewOp?: '>=' | '<=' | '==' }` (strict finite `min <= max`).
  - `boolean`: `{ key, label, kind: 'boolean', default? }` (strict boolean).
  - `select`: `{ key, label, kind: 'select', options: [{ label, value }], default? }` (non-empty options with string `value`).
- `plot` (optional): `VegaLiteCustomSpec` receiving reactive Vega signals `workbench_<sanitizedKey>` (for primitive control values in `customState[dsId][pane.id]`) alongside global `locus` and `selectedCells`.
- `candidates` (max 500): `{ id, label, chrom?, start?, end?, chrom2?, start2?, end2?, cell_id?, cells?, space?, metrics? }`. Clicking a row focuses its locus/cells across linked views; clicking its `📌` button creates a user `VisualAnnotation`.
- `actions` (max 12): `{ id, label, variant?: 'primary' | 'default', payload? }`. Clicking posts `{ page: CONTROLPAGE_ID, pane: pane.id, dataset_id: dsId, name: 'uchrom.ui.action', action_id: act.id, label: act.label, custom_state, payload }` to `POST /api/control/ui-events`.
- **Deterministic `capture_view` Contract (Gate R1-6)**:
  - Because `capture.ts` intentionally skips `<label>`, `<input>`, `<button>`, `<select>`, and `<textarea>`, `WorkbenchPane` MUST render control names, current formatted values, and `previewField` cell-match counts inside plain `<div>`/`<span>` elements (marking only the interactive `<input>`/`<select>`/`<button>` widgets `data-capture="skip"`). This guarantees `capture_view` (`svg`/`pdf`/`png`) captures KPI cards, active control labels & values, candidate table text, and the embedded Vega-Lite vector SVG.
  - `sandbox_html` runs inside an opaque-origin `<iframe>` whose interior is not traversed by parent `capture_view`; vector-exportable custom dashboards must use `kind: 'workbench'` or `'vega-lite'`.

### 2.3 Hardened Bidirectional `window.uchrom` Bridge in `sandbox_html` (`customSpec.ts`, `CustomView.tsx`)
- **Explicit CSP Injection (Gate R1-5)**:
  - `buildSandboxSrcDoc` MUST inject `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:;">` in `<head>`, and `<iframe>` keeps `sandbox="allow-scripts"` (NEVER `allow-same-origin`) and `referrerPolicy="no-referrer"`.
- **Bridge API (`window.uchrom`)**:
  - `getState()` / `onState(cb)`: receives `{ datasetId, paneId, focusCell, focusGroup, selection, locus, annotations, customState, theme }`.
  - `setState(patch)` -> host `set_state`; `emit(name, payload?)` -> host `POST /api/control/ui-events` (validated event name `^[a-zA-Z0-9_.-]{1,64}$`); whitelisted host helpers `selectCells(cells, name?)`, `focus(opts)`, `setLocus(chrom, start, end)`, `annotate(pin)`.
- **Host-Side Identity Binding & Validation (Gate R1-5)**:
  - `SandboxHtmlPane` MUST verify `ev.source === iframeRef.current?.contentWindow`.
  - Host NEVER trusts `page`, `pane`, or `datasetId` fields from iframe messages: if `msg.datasetId` is present and differs from active `dsId`, reject the message; always bind state writes and `/api/control/ui-events` posts to the host's captured `CONTROLPAGE_ID`, `pane.id`, and `dsId`.
  - Host validates per-command payload shapes/sizes (`<= 64 KB` state, `<= 32 KB` event), finite numbers, and recursively rejects `__proto__`, `constructor`, `prototype` keys on every incoming message.

### 2.4 Backend UI Event Bus, AG-UI Run Ordering & Hosted Policy (`control.py`, `server.py`)
- **`POST /api/control/ui-events`**:
  - Validates connected `page` (`409` if unknown/disconnected), `name` (`^[a-zA-Z0-9_.-]{1,64}$`, `422`), recursive safe/finite JSON, and serialized size `<= 32 KB` (`413` if exceeded).
  - Appends event `{ event_id, seq, page, pane, dataset_id, name, action_id?, label?, custom_state, payload, timestamp }` to `page.ui_events` (`deque(maxlen=100)`) with monotonic `page.ui_seq`, and notifies `page.ui_cond`.
  - **AG-UI `verifyEvents()` Ordering Rule (Gate R1-1)**: For each matching `_AguiSubscriber`, call `self._ensure_sub_run(sub)` **first** (which enqueues `RUN_STARTED` if `sub.active_run_id is None`, including after `RUN_FINISHED(interrupt)`), and **then** enqueue `CustomEvent(type=EventType.CUSTOM, name=..., value=..., timestamp=now_ms())` onto `sub.queue`. Never emit `CUSTOM` outside an active run and never emit duplicate `RUN_STARTED` on an already-open run.
- **`GET /api/control/ui-events`**:
  - Query: `page` (required unless single connected page when `page` omitted? Wait: server resolves `page` or rejects `409` if 0 or 2+ pages connected), `after_seq: int = 0`, `wait: bool = False`, `timeout: float = 25.0`, `limit: int = 50`.
  - Returns `{ page, events, next_seq }` immediately if events with `seq > after_seq` exist; when `wait=True`, awaits `page.ui_cond` up to `timeout` (`504` on timeout; `409` immediately if `page` disconnects while waiting).
- **Hosted Policy Consistency (Gate R1-2)**:
  - Reconciled with `hosted.py` and `test_overlays.py`: in `--hosted` mode, `/api/datasets/{id}/overlays` and `/api/datasets/{id}/artifacts` remain **enabled and strictly isolated per visitor cookie session** (`16 MiB` LRU budget per visitor). `HostedMiddleware` returns `403` on all `/api/control/*` (including `/api/control/ui-events`) and `/api/agui/*` routes.

---

## 3. Phase A: Full MCP / CLI / Python Parity & Packaging/CI Closure (`S3-2`)

### 3.1 Pure-Stdlib `mcp.py` & `cli.py` + Multi-Tab Page-First Resolution (Gate R1-4 / R1-9 / R1-10)
- **Pure-Stdlib Invariant**: `python -S -m uchrom_browser.mcp --help`, `python -S -m uchrom_browser.cli --help`, and `python -S -m uchrom_browser.cli tools` MUST succeed with zero external packages.
- **Strict Two-Tab Page-First Rule**:
  - Every new MCP tool and `uchrom-web` subcommand (`uchrom_push_overlay`, `uchrom_list_overlays`, `uchrom_remove_overlay`, `uchrom_clear_overlays`, `uchrom_request_triage`, `uchrom_request_qc_gate`, `uchrom_get_interrupt`, `uchrom_cancel_interrupt`, `uchrom_get_agui_state`, `uchrom_poll_ui_events`, `uchrom_wait_ui_event`) MUST resolve `target_page = self._resolve_page(explicit_page)` **first** (raising `PageConflictError` / exit `4` when 2+ tabs are open without `page` or `bound_page`), and derive `dataset_id` from that `target_page`'s canonical workspace (`GET /api/control/state?page=...` or `describe_workspace` on `target_page`) — NEVER falling back to `datasets[0]` of another tab! (`Workspace._resolve_dataset_id` in `client.py` follows the same ambiguity rule when 2+ pages are open without explicit `dataset_id` or `page`/`self.page`.)
- **Pure-Stdlib Matrix Overlay & `clear_overlays` Contracts**:
  - `uchrom_push_overlay` (`kind="matrix"`): accepts either pre-encoded `matrix_b64` or nested 2D JSON rows `matrix: [[number | null, ...], ...]` (square `N x N`, `1 <= N <= 4096`, rectangularity verified, `None` -> `NaN`, non-finite floats rejected before encoding, packed via little-endian `struct.pack(f"<{N*N}f", ...)` + `base64.b64encode`, matching `overlays.py` `<f4`), or `by_chrom` mapping each chromosome to `{ starts, ends?, matrix | matrix_b64 }`.
  - `uchrom_clear_overlays`: lists overlays via `GET /api/datasets/{ds_id}/overlays`, deletes each via `DELETE /api/datasets/{ds_id}/overlays/{key}?kind={kind}`, and returns `{ dataset_id, page, removed, failed }` (raising `ActionExecutionError` if `failed` is non-empty).
- **Socket Timeout Margin**:
  - Add `+ 5.0s` socket timeout slack over the server `timeout` parameter in both `mcp.py._request` and `client.py._request` for blocking wait endpoints (`/api/control/actions`, `/api/control/ui-events`, `/api/agui/interrupts`) so client sockets never race server timeouts.
- **Unified `uchrom-web` CLI Subcommands**:
  - `uchrom-web state`
  - `uchrom-web overlays list | push --json '{...}' | remove KEY [--kind KIND] | clear`
  - `uchrom-web events poll [--after-seq N] | wait [--after-seq N] [--wait-seconds S]`
  - `uchrom-web triage --json '{...}'`
  - `uchrom-web qc-gate --json '{...}'`

### 3.2 Packaging, Hosted Requirements & CI Portability (Gate R1-7 / R1-8)
1. **`apps/hosted-browser/requirements-hosted.txt`**: add pinned compatible versions matching `.venv` (`ag-ui-protocol`, `pydantic`, `jsonpatch`, `jsonpointer`, etc.) so `--no-deps` hosted image installs import `uchrom_browser.server` cleanly.
2. **Guard Node `verifyEvents()` Subprocess in Python-Only CI**: check `shutil.which("node")` and `(fe_dir / "node_modules" / "@ag-ui" / "client").exists()` in Python protocol tests; in `.github/workflows/tests.yml`, the new `web-browser-e2e` job runs `npm ci && npm run build` in `frontend/` BEFORE running `pytest` so `verifyEvents()` executes in CI!
3. **Zero User-Specific Paths**: remove all `/Users/...` literals from `test_stage1_browser_e2e.py`, `test_stage2_browser_e2e.py`, and `test_stage3_workbench_e2e.py` (asserted in unit tests).

---

## 4. Phase B: Cross-Scale Workbench Workflows & Four-Layer Verification (`S3-3`)

- **Deterministic Multi-Modal Fixture (`_make_multimodal_workbench_store`)**: synthetic 6-cell `.chromdata.zarr` with 3D coordinates, `spatial` tissue coordinates (`y_axis="down"`), `umap` 3-D embedding, genomic `signal` track, per-cell contacts or distance variation, and `cell_type` / numeric QC fields — used by both Workflow B1 and Workflow B2 in Linux CI.
- **Optional Real Dataset Co-Driving Check**: `kim2020_scihic.chromdata.zarr` resolved via `UCHROM_KIM2020_ZARR` / `UCHROM_DATA` / `~/.cache/uchrom`, verifying read-only immutability via directory manifest hash before and after.
- **Four Verification Layers (`AGENTS.md`)**:
  1. Layer 1: Vitest + `npm run build` (`static/` clean) + full `pytest` unit/protocol suite (`verifyEvents()` included).
  2. Layer 2: Playwright Headless Chromium + SwiftShader WebGL E2E across Stage 1, Stage 2, and Stage 3 (Workflows B1 & B2 + two-tab isolation).
  3. Layer 3: Live connected Playwright Chromium tab + real `gpt 6.2 sol` agent turn over stdio `uchrom-web mcp` -> canonical browser state & exported SVG readback.
  4. Layer 4: Isolated `$TMPDIR` clean `venv` wheel build & install of `chromdata` + `uchrom-browser`, checking `python -S`, CLI, MCP `initialize`/`tools/list`, packaged `static/`, and `--hosted` `403` + session-isolated overlays.
