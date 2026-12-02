# uchrom-browser

The U-Chrom web browser: open a `.chromdata.zarr` / `.cdz` store (on disk or over HTTP) and explore its cells in
linked views -- the tissue, embeddings, 3-D structures and chromatin traces, contact and distance maps, tracks.  A
selection made in one view (a lasso, a cell type) re-scopes every view.

```bash
pip install -e packages/chromdata -e packages/uchrom-browser   # from a clone of the repository (not on PyPI yet)
uchrom-browser data.chromdata.zarr                 # or: python -m uchrom_browser data.chromdata.zarr
uchrom-browser --atlas https://uchrom-atlas-r2.u-science.org      # the Open dialog lists an atlas
```

Coding agents and Python drive an open browser through actions defined in `ui_tools.json`. The CLI and stdio MCP server use the Python standard library. The Python client's data helpers also accept NumPy and pandas objects.

- **Control CLI (`uchrom-web`)** — strict JSON output and semantic exit codes for terminal agents:
  ```bash
  uchrom-web doctor                          # check server reachability, tabs & proxy env
  uchrom-web pages                           # connected tabs + active dataset summary
  uchrom-web bind <page_id>                  # when multiple tabs are open
  uchrom-web selection                       # current lasso / focused cells
  uchrom-web state                           # canonical workspace snapshot
  uchrom-web overlays list                   # ephemeral fields, tracks, intervals and matrices
  uchrom-web events wait --after-seq 0        # wait for a custom pane event
  uchrom-web triage --json '{"title":"Review candidates","items":[{"id":"candidate-1","label":"Candidate 1"}],"wait":false}'
  uchrom-web qc-gate --json '{"title":"Confirm cutoff","controls":[{"key":"cutoff","min":0,"max":1}],"wait":false}'
  uchrom-web call open_view --json '{"type":"stats","stats":"rg","compare_groups":["field:cell_type=Purkinje","field:cell_type=Granule"]}'
  uchrom-web batch --steps-json '[{"action":"arrange","args":{"layout":"grid"}}]'
  uchrom-web capture --out rg.svg
  ```
- **Stdio MCP server (`uchrom-web mcp`)** — JSON-RPC 2.0 server exposing browser tools and multi-tab safety:
  ```bash
  uchrom-web mcp --print-config json         # or: codex (TOML)
  uchrom-web mcp --doctor                    # check server health, connected tabs & proxy env
  ```
  Use `uchrom_push_overlay` to show a computed result, `uchrom_get_agui_state` to read the workspace, `uchrom_wait_ui_event` to receive pane actions, and `uchrom_request_triage` or `uchrom_request_qc_gate` to ask the researcher for a decision.
- **Python client (`uchrom_browser.connect()`)**:
  ```python
  import uchrom_browser as ub
  ws = ub.connect()
  pane = ws.open_workbench({
      "title": "Candidate review",
      "metrics": [{"label": "Selected cells", "value": len(ws.selected_cells())}],
      "actions": [{"id": "review", "label": "Request review", "variant": "primary"}],
  })["pane"]
  state = ws.get_custom_state(pane=pane)["state"]
  ```

Custom panes support `vega-lite` charts, `image_compare` panels, `sandbox_html` micro-apps with the `window.uchrom` bridge, and declarative `workbench` panels with metrics, controls, plots, candidate pins, and action buttons. `get_custom_state` and `set_custom_state` read and update pane state. The browser publishes actions through `POST /api/control/ui-events`. Clients can poll or long-poll `GET /api/control/ui-events` or subscribe to AG-UI events.

The server's HTTP, CLI, and MCP contracts live in [`uchrom_browser/API.md`](uchrom_browser/API.md); the front end (`uchrom_browser/frontend`, React + Three.js) is built with `npm run build` into `uchrom_browser/static`, which is committed.
