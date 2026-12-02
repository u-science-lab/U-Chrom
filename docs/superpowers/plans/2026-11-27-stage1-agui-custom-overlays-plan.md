# Stage 1 Implementation Plan: Ephemeral Overlays, Custom Vega-Lite/Compare Pane, Visual Diagnostics & AG-UI Bus

> Spec: [`docs/superpowers/specs/2026-11-27-stage1-agui-custom-overlays-spec.md`](../specs/2026-11-27-stage1-agui-custom-overlays-spec.md)

## Phase 0 — Environment & Baseline (Verified)
- Python venv: `.worktrees/browser-mcp-server/.venv/bin/python` (pytest 9.2.0, FastAPI, Uvicorn, Zarr, Pandas, NumPy, Cooler, AnnData, Pillow, Playwright).
- Frontend dir: `packages/uchrom-browser/uchrom_browser/frontend` (Node v22.23.1, Vitest 5.0.1, Vite 8.3.0).
- Baseline: `pytest packages/uchrom-browser/tests` (108 passed, 2 skipped); `npm test` (40 files, 337 tests passed).
- Cross-review model: `gpt 6.2 sol` via `NO_PROXY=127.0.0.1,localhost codex exec -c 'model_reasoning_effort="high"' -s read-only`.

## Phase 1 — Cross-Review Gate R1 (Spec & Plan Audit)
- Run `gpt 6.2 sol` against `spec.md`, `plan.md`, and current source files (`data.py`, `server.py`, `control.py`, `hosted.py`, `client.py`, `store.ts`, `workspace.ts`, `actions.ts`, `GenomeView.tsx`, `capture.ts`).
- Inspect and verify any reported gaps/races/security risks against current code and patch `spec.md` / `plan.md` before coding.

## Phase 2 — Pillar F1: Ephemeral Derived Overlays & Scale Synchronization
1. **Backend (`packages/uchrom-browser/uchrom_browser/`)**:
   - `hosted.py`: add `max_overlay_bytes: int = 16 * 1024 * 1024` to `HostedConfig`; configure `DatasetStore` / loaded `Dataset` with this cap in `SessionStores`.
   - `data.py`:
     - Add `OVERLAY_MAX_BYTES = 128 * 1024 * 1024` and `Dataset` fields `_overlays`, `_artifacts`, `_overlay_bytes`, `_overlay_rev`, `max_overlay_bytes`, `_overlay_lock`.
     - Implement `upsert_overlay(payload)`, `list_overlays()`, `remove_overlay(key, kind=None)` with strict immutability of `self.cd`, built-in key collision check (`ValueError`), oversize check (`MemoryError`), LRU eviction, and cache invalidation (`cell_fields`, `contact_maps`, `genome_contacts`, `pseudobulk`, `store_tree` unaffected).
     - Implement `upsert_artifact(payload)`, `get_artifact(artifact_id)`, `remove_artifact(artifact_id)` sharing the memory budget & lock.
     - Integrate overlays into `cell_fields()`, `cell_values()`, `cell_info()`, `group_cells()` / `group_info()`, `track_names()`, `tracks()` (handling `level == "overlay"` BEFORE `self._index_segments()` backed-store sampling delegation!), `_interval_table()`, `interval_tables()`, `contact_maps()`, `contacts()`, and `summary()` (`overlay_revision`, `overlays`).
   - `server.py`:
     - Add `/api/datasets/{id}/overlays` (`GET`, `POST`), `/api/datasets/{id}/overlays/{key}` (`DELETE`), `/api/datasets/{id}/artifacts` (`POST`), `/api/datasets/{id}/artifacts/{artifact_id}` (`GET`, `DELETE`), mapping `MemoryError` → `413`, `ValueError`/`LookupError` → `422`, `KeyError` → `404`.
   - `client.py`:
     - Add `ws.push_overlay(kind, key, data=None, *, dataset_id=None, page=None, **kwargs)` supporting `np.ndarray`, `pd.DataFrame`, `pd.Series`, `dict`, and tuples; auto-refresh connected browser page via `refresh_dataset`.
     - Add `ws.list_overlays`, `ws.remove_overlay`.
2. **Frontend (`packages/uchrom-browser/uchrom_browser/frontend/src/`)**:
   - `types.ts`: add `overlay?: boolean`, `revision?: number`, `OverlayInfo`, `overlay_revision?: number`, `overlays?: OverlayInfo[]`.
   - `api.ts`: add `listOverlays`, `postOverlay`, `deleteOverlay`, `postArtifact`, `fetchArtifact`, `deleteArtifact`; accept `overlayRev` optional cache-buster in `fetchContacts`.
   - `matrix.ts` & `colormaps.ts`: map `'diff' | 'zscore'` → `'ratio'`; in `autoRange` for diverging `'ratio'`, enforce symmetric `[-m, m]` whenever any finite non-zero value exists (even if all visible values share a sign).
   - `genomeRows.ts` & `workspace.ts`: add `scaleGroup?: string | null` on `GenomeRow` and `PaneOptions`, preserved in `parseRows` and `parseWorkspace`.
   - `store.ts`: add `refreshDatasetSummary`, `scaleEntries`, `setScaleEntry`, `effectiveRanges`, `setEffectiveRange`, `clearEffectiveRange`, and `customSpecs` registry.
   - `ColorScaleControls.tsx`, `GenomeView.tsx`, `MatrixView.tsx`: compute joint `scaleGroup` range across mounted entries of matching `(datasetId, kindFamily, scaleGroup)`, clean up on unmount, include `overlay_revision` in ALL overlay-backed request dependencies, `matrixCache` keys, and query `rev` params (`GenomeView` tracks/intervals/matrix rows + `MatrixView`), and show Scale Group selector in inspector controls.
   - `ui_tools.json` & `actions.ts`: add `scale_group` to `open_view` / `rows` and add `refresh_dataset`, `push_overlay`, `remove_overlay` tools.

## Phase 3 — Pillar F2: `'custom'` Pane (`vega-lite`, `image_compare`, `sandbox_html`)
1. Install `vega` and `vega-lite` in `packages/uchrom-browser/uchrom_browser/frontend`.
2. Add `frontend/src/customSpec.ts` (pure TypeScript types, spec parser, data sanitizer, SVG sanitizer, primary-key extractor) and `frontend/src/vegaRuntime.ts` (dynamic import target for Vega/Vega-Lite compilation, theme config, selection signal/predicate injection, `view.toSVG()`, remote URL blocker).
3. Add `frontend/src/components/CustomView.tsx`:
   - `vega-lite` renderer (auto-size, auto-theme, bidirectional `cell_id` / `locus` sync, vector SVG hook for >5000 points);
   - `image_compare` renderer (`single | split | swipe | blend`, sanitized SVG, optional `locusBounds` crop alignment);
   - `sandbox_html` renderer (`<iframe sandbox="allow-scripts" referrerPolicy="no-referrer">`, `postMessage` bridge with `event.source` validation).
4. Wire `'custom'` into `workspace.ts`, `inspector.ts`, `Inspector.tsx`, `Workspace.tsx`, `capture.ts` (including `inlineSvg` fix for hidden helper nodes and `<g opacity>`), `actions.ts` (`open_view` + `update_view`), `ui_tools.json`, and `client.py` (`ws.open_custom_view`).

## Phase 4 — Pillar F3: Visual Diagnostics & Lossless Multi-Angle 3D Capture
1. `capture.ts`: extend `capturePane` / add `collectPaneDiagnostics(body, pane)` & `capturePaneMultiAngle(...)` computing `effective_ranges`, `nan_fraction`, `clipped_low_fraction`, `clipped_high_fraction`, `visible_n_cells`, `selected_n_cells`, `canvas_non_bg_fraction`, `warnings`, and 3D `camera`.
2. `Viewport.tsx`: register `CameraHook` (`getCameraState`, `capturePresets(["current", "xy", "xz", "yz"])`) that switches off LOD, captures presets, and restores exact `position`, `up`, `quaternion`, `target`, `near`, `far` in `finally` without calling `controls.update()`.
3. `actions.ts` & `ui_tools.json` & `client.py`: add optional `include_diagnostics` and `camera_presets` on `capture_view` / `ws.capture(...)` while preserving 100% backward compatibility when omitted.

## Phase 5 — Pillar F4: AG-UI Bidirectional Event & Control Bus
1. `packages/uchrom-browser/uchrom_browser/agui.py`: RFC 6901 pointer escaping, RFC 6902 `json_patch_diff` & `apply_json_patch`, AG-UI event constructors & SSE formatter.
2. `control.py` & `server.py`:
   - Hosted mode guardrail: return blanket `403` on ALL `/api/control/*` and `/api/agui/*` routes when `hosted is not None` (never expose process-wide `ActionBroker` across hosted sessions).
   - Per-page canonical `state` & `revision` tracking (`POST /api/control/state`, `GET /api/control/state`).
   - AG-UI subscriber queues emitting `RUN_STARTED`, `STATE_SNAPSHOT`, `STATE_DELTA`, `TOOL_CALL_*`, `ACTIVITY_SNAPSHOT`/`ACTIVITY_DELTA` on `GET /api/agui/events`.
   - `POST /api/agui/activity` pushing `event: activity` to browser `/api/control/events` and AG-UI streams.
3. `frontend/src/actions.ts` & `control.ts`:
   - Shared `getWorkspaceSnapshot()` with `page` & `revision`.
   - Debounced (40ms) state sync on store changes + immediate flush after `runAction` before `/api/control/results/{id}` reply.
   - `es.addEventListener('activity', ...)` driving `useActivity` / `ActivityCard.tsx`.
4. `client.py`: add `page` binding (`ub.connect(page=...)`, `ws.bind_page(...)`, per-call `_page`), `ws.state(...)`, `ws.subscribe(...)` (yielding AG-UI events with local patched state), and `with ws.activity(...)`.

## Phase 6 — Build, 4-Gate Acceptance Verification & Gate R2 Cross-Review
1. Update `packages/uchrom-browser/uchrom_browser/API.md`.
2. Run `npm test && npm run build` in `frontend/` and verify `vegaRuntime-*.js` is a separate lazy chunk.
3. Author and run Gate 1–4 test suites:
   - `packages/uchrom-browser/tests/test_overlays.py`
   - `packages/uchrom-browser/tests/test_agui.py`
   - `packages/uchrom-browser/uchrom_browser/frontend/src/{customSpec,scaleGroup,diagnostics}.test.ts`
   - `packages/uchrom-browser/tests/test_stage1_browser_e2e.py` (real Playwright Chromium: Two-Tab isolation, Custom View bidirectional sync, sandbox CSP, PNG/SVG/PDF export, diagnostics & 3D camera restoration, real chromatin dataset scientific workflow).
4. Run **Cross-Review Gate R2** with `gpt 6.2 sol`, validate and fix any real findings, rebuild if needed, and re-run full verification (`npm test && npm run build` + full `pytest packages/uchrom-browser/tests`).
