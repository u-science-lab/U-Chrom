---
name: show-in-browser
description: Only when a U-Chrom web browser is running or the user asks to show results in it — read the researcher's selection, open / arrange / capture views. Not for computing answers.
---

# Show results in the researcher's browser

The browser is visualization only; analysis stays in Python (`uchrom`). Choose the control transport in this order:

1. **MCP tools (`uchrom_*`)** — when connected via `uchrom-web mcp` (stdio: includes session tools `uchrom_list_pages` / `uchrom_bind_page` / `uchrom_wait_for_page` / `uchrom_batch`, and file-backed `uchrom_capture_view(path=...)`), or when running inside a WebMCP browser tab (exposes `ui_tools.json` actions directly; `uchrom_capture_view` returns base64 rather than writing files).
2. **Control CLI (`uchrom-web`)** — in terminal coding agents (Claude Code, Codex) without MCP config. Zero setup, compact JSON on stdout/stderr, semantic exit codes (`0` ok, `2` bad args, `3` unreachable/no tab, `4` multi-tab conflict or disconnected tab, `5` action/file error).
3. **Python client (`uchrom_browser.connect()`)** — inside Python scripts that already compute on `chromdata`/`uchrom` (`ws = ub.connect()`; use `ws.capture(path=...)` for file-backed figure exports and `page=...` when multiple tabs are open).

```bash
# Terminal / CLI path (zero Python boilerplate, pure stdlib)
uchrom-web doctor
uchrom-web pages
uchrom-web bind <page_id>                  # required when 2+ browser tabs are open
uchrom-web selection                       # read researcher's lassoed / focused cells
uchrom-web state                           # read canonical workspace state
uchrom-web overlays list                   # see ephemeral results on the selected dataset
uchrom-web events poll --after-seq 0        # read buffered custom pane events
uchrom-web events wait --after-seq 0        # wait for researcher interaction
uchrom-web call set_locus --json '{"chrom":"chr15","start":3000000,"end":33000000}'
uchrom-web call open_view --json '{"type":"stats","stats":"rg","chrom_scope":"locus","compare_groups":["g123","field:cell_type=Granule"]}'
uchrom-web batch --steps-json '[{"action":"arrange","args":{"layout":"grid"}},{"action":"capture_view","args":{"path":"overview.svg"}}]'
uchrom-web capture --out fig.svg
```

```python
import uchrom_browser as ub
ws = ub.connect()                    # finds the running server; ub.connect("http://127.0.0.1:8765")
ws.describe()                        # dataset (path, cell fields, tracks, maps), views, focus, selection
cells = ws.selected_cells()          # what the researcher lassoed / focused ([] if nothing)
cd = ws.dataset()                    # the same ChromData, for analysis
```

## Actions (via `uchrom_<name>`, `uchrom-web call <name> --json '{...}'`, or `ws.<name>(**args)`; schema: `uchrom-web tools --schema <name>` / `ws.tools()`)
| action | use |
|---|---|
| `select_cells(cells=[...], name=None)` | register + focus a group (like a lasso); returns the canonical server-accepted cell ids, group ref, and counts |
| `focus(cell=…)` / `focus(group=ref)` / `focus()` | focus / release |
| `set_locus(chrom, start, end)` | genomic window of Genome / Matrix / Stats views |
| `open_view(type, cells=…, rows=[…], stats=…, chrom_scope="all"|"locus"|"window", source=…, rg_unit="trace"|"cell", compare_groups=[…], field_x, field_y, embedding)` | new view (`stats`: `rg \| scaling \| ps \| hist \| scatter`, `source`: contact-map key for `ps` or matrix); returns `{"pane": id}` |
| `arrange(layout="grid")`, `show_view(pane)`, `close_view(pane)` | layout |
| `color_by(field)` | colour cells by a field |
| `open_view(type="custom", spec=…)` / `update_view(pane=…, spec=…)` | open or update a custom pane |
| `get_custom_state(pane=…)` / `set_custom_state(pane=…, state=…, replace=False)` | read or merge pane state, or replace it with `replace=True` |
| `capture_view` (`ws.capture(pane, path, format=None)`) | save PNG/SVG/PDF (`uchrom-web mcp` / `uchrom-web capture --out` refuse overwriting, `..`, and symlinks; `ws.capture` writes to `path` or a temp file directly; WebMCP returns base64) |

Group references: the `group` returned by `select_cells`, `field:<column>=<value>`, or `all`.
Genome rows: `{"kind": "track", "track": "H3K27ac", "cells": ref}`, `{"kind": "distance", "cells": ref}`,
`{"kind": "contacts", "source": key, "cells": ref}`, `{"kind": "intervals", "key": "tads"}`.

## Custom panes and researcher input

- Use `vega-lite` for linked charts, `image_compare` for side-by-side, swipe or blend comparisons, and `workbench` for declarative metrics, controls, plots, and candidate rows. Workbench candidate rows can focus a locus or cells and create user pins. Control keys such as `min_delta` are available to the plot as `workbench_min_delta`.
- Use `sandbox_html` for a micro-app in a network-blocked iframe. `window.uchrom.getState()` reads the host snapshot, `onState(callback)` subscribes to updates, `setState(patch)` merges pane state, and `emit(name, payload)` publishes an event. Use `workbench` or `vega-lite` for vector figure capture.
- Use `uchrom_push_overlay` / `uchrom_list_overlays` / `uchrom_remove_overlay` / `uchrom_clear_overlays` or `uchrom-web overlays push --json`, `list`, `remove KEY`, and `clear` for ephemeral results. Use `uchrom_get_agui_state` or `uchrom-web state` to read back the workspace.
- Workbench buttons publish `uchrom.ui.action` via `POST /api/control/ui-events`. Read the events with `uchrom_poll_ui_events`, `uchrom_wait_ui_event`, or `uchrom-web events poll|wait` via `GET /api/control/ui-events`. Pass the last processed event `seq` as `after_seq` or `--after-seq` when continuing.
- Use `uchrom_request_triage` or `uchrom-web triage --json` with `title` and `items` for candidate decisions. Use `uchrom_request_qc_gate` or `uchrom-web qc-gate --json` with `title` and `controls` for parameter approval. With `wait:false`, use `uchrom_get_interrupt` to read the result or `uchrom_cancel_interrupt` to cancel the request.

## Multi-tab & readiness checks
- If 2+ browser tabs are connected, NEVER guess: pass explicit `page` / `--page` or bind once (`uchrom_bind_page` / `uchrom-web bind <page_id>`). If a bound tab closes, rebind or unbind explicitly instead of silently falling back to another tab.
- When you just started `uchrom-browser`, call `uchrom_wait_for_page` / `uchrom-web wait` to wait for the browser tab to attach.

## Recipe: show a two-group comparison
```python
g = ws.select_cells(cells=cells)["group"]
ws.set_locus(chrom="chr15", start=3_000_000, end=33_000_000)
genome = ws.open_view("genome", cells=g, rows=[{"kind": "track", "track": "H3K27ac"},
                                              {"kind": "distance", "cells": g},
                                              {"kind": "distance", "cells": "field:cell_type=Granule"}])
stats = ws.open_view("stats", stats="rg", chrom_scope="window", rg_unit="cell", compare_groups=[g, "field:cell_type=Granule"])
ws.arrange(layout="grid")
```

## Checks
- `chrom_scope="locus"` summarizes the whole current locus chromosome; `chrom_scope="window"` restricts Rg / scaling / P(s) to the displayed `[start, end)` locus interval; `"all"` includes every chromosome.
- For `stats="ps"`, pick `source` to match the analyzed contact map key; bulk `.cool`/`.mcool` maps only show population curves (no cell/group overlays).
- If the open stats view shows a sampling/pooling disclosure badge (`.pane-badge` note), report it alongside the figure and numbers.
- Show what the answer claims: the views must use the same groups and chromosome scope as the numbers.
- Don't close or rearrange the researcher's existing views unless asked; add views.
- Name the pane ids in the answer so the researcher can find them.
- No browser open (`BrowserError: 409`, exit code `3`, or `uchrom_list_pages` empty `pages`) → give the result without views and say so.
