# U-Chrom Stage 3 Implementation Plan: Interactive AG-UI Workbench & Releasable MVP

**Spec:** [2026-12-01-stage3-workbench-mvp-spec.md](file:///Users/bakezq/Coding/U-Chrom/docs/superpowers/specs/2026-12-01-stage3-workbench-mvp-spec.md) (Gate R1 Revised)  
**Model Rule:** Strictly refer to the review/delegation model as `gpt 6.2 sol` in all files, comments, tests, and reports.

---

## Pre-Implementation Index Cleanup
- Clean git index via `git reset HEAD` (preserving working-tree edits) and confirm zero `<<<<<<<` markers across `packages/` and `docs/`.

---

## Workstream A: Backend UI-Events, Pure-Stdlib MCP/CLI Parity & Portability Fixes
- **Owner:** `gpt 6.2 sol` (`workspace-write`) + primary agent verification.
- **Owned Files:**
  - `packages/uchrom-browser/uchrom_browser/control.py` (NO `from __future__ import annotations`):
    - Add `_Page.ui_events: deque(maxlen=100)`, `_Page.ui_seq: int = 0`, `_Page.ui_cond: asyncio.Condition`.
    - Add `ActionBroker.push_ui_event(...)` and `ActionBroker.wait_ui_events(...)` / `poll_ui_events(...)`; wire `async def` routes `POST /api/control/ui-events` and `GET /api/control/ui-events`.
    - Enforce Gate R1-1 AG-UI ordering: call `self._ensure_sub_run(sub)` FIRST (emitting `RUN_STARTED` if `sub.active_run_id is None`, including after `RUN_FINISHED(interrupt)`), THEN enqueue `CustomEvent(name=..., value=...)`.
    - Reject `__proto__` / `constructor` / `prototype` keys and non-finite numbers recursively; cap payload `<= 32 KB` (`413`); wake waiting `GET /api/control/ui-events?wait=true` callers on page disconnect (`409`) and timeout (`504`).
  - `packages/uchrom-browser/uchrom_browser/client.py`:
    - Keep `.agui` imported lazily inside `subscribe()`.
    - Add `+ 5.0s` socket timeout slack on blocking wait requests; enforce two-tab ambiguity check in `_resolve_dataset_id` when `2+` pages are connected and neither `dataset_id` nor `page`/`self.page` is given.
    - Add `get_custom_state`, `set_custom_state`, `poll_ui_events`, `wait_ui_event`, and `open_workbench`.
  - `packages/uchrom-browser/uchrom_browser/mcp.py` & `cli.py` (100% pure stdlib; `python -S` safe):
    - Enforce `_resolve_page` FIRST on every new tool/command (`PageConflictError` / exit `4` on 2+ tabs without binding/explicit `page`), deriving `dataset_id` from that resolved page's canonical state.
    - Add `+ 5.0s` socket timeout slack when `wait=true` on `/api/control/ui-events` and `/api/agui/interrupts`.
    - Add pure-stdlib `<f4` little-endian matrix packing (`struct.pack` + `base64`) with rectangularity & size checks (`N <= 4096`), plus `uchrom_push_overlay`, `uchrom_list_overlays`, `uchrom_remove_overlay`, `uchrom_clear_overlays`, `uchrom_request_triage`, `uchrom_request_qc_gate`, `uchrom_get_interrupt`, `uchrom_cancel_interrupt`, `uchrom_get_agui_state`, `uchrom_poll_ui_events`, `uchrom_wait_ui_event`.
    - Add matching `uchrom-web` CLI subcommands: `state`, `overlays` (`list|push|remove|clear`), `events` (`poll|wait`), `triage`, `qc-gate`.
  - `apps/hosted-browser/requirements-hosted.txt`:
    - Add pinned compatible versions of `pydantic`, `annotated-types`, `pydantic-core`, `typing-extensions`, `typing-inspection`, `jsonpointer`, `jsonpatch`, `ag-ui-protocol` matching the tested `.venv` so `--no-deps` hosted installs import `uchrom_browser` cleanly. (Keep `/overlays` and `/artifacts` session-isolated per visitor cookie as tested in `test_overlays.py`; `/api/control/*` and `/api/agui/*` return `403`.)
  - `packages/uchrom-browser/tests/test_stage1_browser_e2e.py`, `test_stage2_browser_e2e.py`, `test_stage2_hitl_annotations.py`:
    - Remove all hardcoded `/Users/...` strings; use portable env/XDG dataset discovery (`UCHROM_KIM2020_ZARR` / `UCHROM_DATA` / `Path.home() / ".cache" / "uchrom"`) and standard Playwright Chromium launch with portable cache fallback.
    - Guard Node `@ag-ui/client` subprocess check when `frontend/node_modules/@ag-ui/client` is absent.
  - `packages/uchrom-browser/tests/test_stage3_workbench_agui.py`:
    - Test `ui-events` push/poll/wait, disconnect wakeup (`409`), timeout (`504`), hosted `403` on `/api/control/ui-events` + hosted session isolation on `/artifacts`, `@ag-ui/client` `verifyEvents()` with `CUSTOM` events both during active run and right after `RUN_FINISHED(interrupt)` + interleaved `STATE_DELTA`, MCP & CLI overlay/triage/state/event tools (including two-tab conflict `4` and pure-stdlib `<f4` matrix overlay round-trip), `python -S` checks for `mcp --help`, `cli --help`, and `cli tools`, and zero `/Users/` literals across Stage 1/2/3 E2E test files.

---

## Workstream B: Frontend `kind: 'workbench'`, Hardened `window.uchrom` Sandbox & Leak-Free `customState`
- **Owner:** `gpt 6.2 sol` (`workspace-write`) + primary agent verification.
- **Owned Files:**
  - `packages/uchrom-browser/uchrom_browser/frontend/src/customSpec.ts`:
    - Add `WorkbenchCustomSpec` types, strict control/metric/candidate/action validation, recursive dangerous-key rejection (`__proto__`, `constructor`, `prototype`), default-state extractor `extractWorkbenchInitialState`, CSP `<meta>` injection + `window.uchrom` client inside `buildSandboxSrcDoc`.
  - `packages/uchrom-browser/uchrom_browser/frontend/src/store.ts`:
    - Add `customState` (`datasetId -> paneId -> state`), `setCustomState`, `clearCustomState`.
    - In `setWorkspace`, detect removed pane IDs and automatically clear `customState[activeDatasetId][id]` and `customSpecs[id]` (preventing reuse leaks on both UI `×` close and `close_view`). Clean up `customState[id]` in `removeDataset`.
  - `packages/uchrom-browser/uchrom_browser/frontend/src/vegaRuntime.ts`:
    - Accept optional `workbenchParams?: Record<string, string | number | boolean | null>` in `mountVegaLite` (injecting top-level Vega-Lite `params` `workbench_<key>` and exposing `updateWorkbenchParams(next)` via `view.signal(...)` for 1-frame live updates without remounting).
  - `packages/uchrom-browser/uchrom_browser/frontend/src/actions.ts` & `packages/uchrom-browser/uchrom_browser/ui_tools.json`:
    - Expose `custom_state` (restricted to open panes of the active dataset) in `getWorkspaceSnapshot()`.
    - Add `get_custom_state` and `set_custom_state` actions & schemas; support `kind: 'workbench'` and optional `custom_state` in `open_view` / `update_view`.
  - `packages/uchrom-browser/uchrom_browser/frontend/src/components/CustomView.tsx` & `src/index.css`:
    - Render `WorkbenchPane` with plain `<div>`/`<span>` control headers & formatted active values (visible to `capture.ts`!) and `data-capture="skip"` on raw `<input>`/`<select>`/`<button>` controls, live `previewField` cell match counts, reactive embedded `VegaLitePane`, clickable `candidates` rows + `📌` pin button, and `actions` buttons posting to `/api/control/ui-events` with `CONTROLPAGE_ID`.
    - Harden `SandboxHtmlPane`: verify `ev.source === iframeRef.current?.contentWindow`, reject mismatched `datasetId` or dangerous keys on host side, always bind `CONTROLPAGE_ID` / `pane.id` / `dsId` from host props, and handle `set_state`, `emit`, `select_cells`, `focus`, `set_locus`, `annotate`.
  - `packages/uchrom-browser/uchrom_browser/frontend/src/customSpec.test.ts`:
    - Unit tests for `kind: 'workbench'`, CSP + `window.uchrom` injection, dangerous-key rejection, `set_custom_state` / `get_custom_state`, and UI `removePane` state cleanup.

---

## Workstream C: Phase B E2E Workflows, CI Job & Documentation
- **Owner:** `gpt 6.2 sol` (`workspace-write`) + primary agent verification.
- **Owned Files:**
  - `packages/uchrom-browser/tests/test_stage3_workbench_e2e.py`:
    - Deterministic `_make_multimodal_workbench_store(tmp_path)` fixture.
    - Workflow B1 E2E (`stats="ps"` / `chrom_scope="window"`, `push_overlay("matrix")`, `open_workbench`, slider mutation -> `STATE_DELTA` + Vega signal update -> candidate focus & `📌` pin -> action button -> `wait_ui_event` -> `request_triage` keyboard approval -> `capture_view` SVG verifying KPI + active control label/value + Vega vector output + diagnostics).
    - Workflow B2 E2E (two tabs `Tab A` & `Tab B`, `SpatialView` ROI pin, `sandbox_html` CSP verification — external fetch blocked — + forged `datasetId`/`pane` rejection + `window.uchrom.setState`/`emit` round-trip + `@ag-ui/client` `verifyEvents()` on captured AG-UI stream + `Tab B` state invariance).
    - Portable optional `kim2020_scihic.chromdata.zarr` Workbench E2E + zero-mutation manifest hash check.
  - `.github/workflows/tests.yml`:
    - Add `web-browser-e2e` job on `ubuntu-latest` that runs `npm ci && npm run build` in `frontend/` first, installs Python packages + Playwright Chromium, and executes Stage 1/2/3 Playwright E2E + `test_stage2_hitl_annotations.py` + `test_stage3_workbench_agui.py` (with Node `verifyEvents()` active!).
  - `skills/show-in-browser/SKILL.md`, `packages/uchrom-browser/README.md`, `packages/uchrom-browser/uchrom_browser/API.md`.

---

## Final Four-Layer Verification & Gate R2 (`gpt 6.2 sol`)
1. Layer 1: `npm test && npm run build` + full `packages/uchrom-browser/tests` pytest suite.
2. Layer 2: Stage 1 + Stage 2 + Stage 3 Chromium WebGL E2E suite.
3. Layer 3: Live connected Chromium tab + external `gpt 6.2 sol` process invoking stdio `uchrom-web mcp` tools -> canonical state & SVG readback.
4. Layer 4: Isolated `$TMPDIR` clean `venv` wheel build & install smoke check (`python -S`, CLI, MCP, `static/`, `--hosted`).
5. Gate R2: Independent read-only review by `gpt 6.2 sol`; fix any HIGH/MEDIUM findings and rebuild `static/` if needed.
