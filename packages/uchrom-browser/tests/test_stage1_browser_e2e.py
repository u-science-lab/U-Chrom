"""Gate 3 & Gate 4 real headless Chromium E2E tests for Stage 1 AG-UI + custom views + overlays + diagnostics."""

import base64
import hashlib
import os
import socket
import sys
import threading
import time
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("requests")
playwright_sync = pytest.importorskip("playwright.sync_api")
PIL_Image = pytest.importorskip("PIL.Image")

import requests  # noqa: E402
import uvicorn  # noqa: E402
from chromdata import ChromData  # noqa: E402
from uchrom_browser import client as ubc  # noqa: E402
from uchrom_browser import create_app  # noqa: E402
from uchrom_browser.data import DatasetStore  # noqa: E402

def _kim2020_path() -> Path:
    direct = os.environ.get("UCHROM_KIM2020_ZARR")
    if direct:
        return Path(direct).expanduser()
    root = Path(os.environ.get("UCHROM_DATA", Path.home() / ".cache" / "uchrom")).expanduser()
    candidates = [root / "kim2020_scihic.chromdata.zarr", root / "kim2020_scihic" / "kim2020_scihic.chromdata.zarr"]
    candidates.extend(root.glob("**/kim2020_scihic.chromdata.zarr")) if root.exists() else None
    return next((path for path in candidates if path.exists()), candidates[0])


KIM2020_ZARR = _kim2020_path()


def _find_chromium_executable() -> str | None:
    override = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    caches = [Path.home() / ".cache" / "ms-playwright", Path.home() / "Library" / "Caches" / "ms-playwright"]
    if override and override != "0":
        caches.insert(0, Path(override).expanduser())
    patterns = (
        "chromium-*/chrome-linux/chrome",
        "chromium-*/chrome-linux-*/chrome",
        "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        "chromium-*/chrome-mac-*/Chromium.app/Contents/MacOS/Chromium",
        "chromium-*/chrome-mac-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        "chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell",
    )
    for cache in caches:
        hits = [hit for pattern in patterns for hit in cache.glob(pattern) if hit.is_file()]
        if hits:
            return str(max(hits, key=lambda hit: (hit.stat().st_mtime_ns, hit.name == "chrome-headless-shell")))
    return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _launch_browser(p):
    kwargs = {
        "headless": True,
        "args": [
            "--use-gl=angle",
            "--use-angle=swiftshader",
            "--enable-unsafe-swiftshader",
            "--enable-webgl",
            "--ignore-gpu-blocklist",
        ],
    }
    try:
        return p.chromium.launch(**kwargs)
    except playwright_sync.Error:
        exe = _find_chromium_executable()
        if not exe:
            raise
        args = kwargs["args"]
        if sys.platform == "darwin":
            args = ["--single-process", "--enable-webgl", "--ignore-gpu-blocklist"]
        return p.chromium.launch(headless=True, executable_path=exe, args=args)


def _start_server(store: DatasetStore):
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(store), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            if requests.get(f"{base}/api/health", timeout=0.5).ok:
                break
        except requests.RequestException:
            time.sleep(0.05)
    return base, srv, th


def _make_synthetic_store(tmp_path: Path) -> Path:
    """Create a 4-cell 3D + tracks + embeddings synthetic .chromdata.zarr store."""
    base = np.array(
        [
            [0.0, 0.0, 0.0],
            [1.0, 0.4, 0.0],
            [2.0, 0.0, 0.5],
            [2.8, -0.3, 0.8],
            [3.5, 0.2, 0.1],
        ],
        dtype=float,
    )
    # Scale each cell's conformation differently so per-trace radius of gyration varies smoothly.
    coords = np.vstack([base * (1.0 + 0.5 * k) + np.array([k * 0.6, k * 0.2, 0.0]) for k in range(4)])
    chroms = ["chr1", "chr1", "chr1", "chr1", "chr2"] * 4
    starts = [0, 200_000, 400_000, 600_000, 0] * 4
    ends = [200_000, 400_000, 600_000, 800_000, 200_000] * 4
    spots = pd.DataFrame(
        {
            "chrom": chroms,
            "start": starts,
            "end": ends,
            "trace_id": np.repeat(["t1", "t2", "t3", "t4"], 5),
            "cell_id": np.repeat(["c1", "c2", "c3", "c4"], 5),
        }
    )
    tracks = pd.DataFrame({"signal": np.linspace(1.0, 10.0, 20)})
    cells = pd.DataFrame(
        {
            "cell_type": ["A", "A", "B", "B"],
            "qc_score": [0.95, 0.88, 0.42, 0.35],
            "umap_1": [-1.2, -0.8, 0.9, 1.3],
            "umap_2": [0.4, -0.3, 0.7, -0.5],
        },
        index=pd.Index(["c1", "c2", "c3", "c4"], name="cell_id"),
    )
    cd = ChromData(coords, spots, spot_tracks=tracks, cells=cells, uns={"xyz_unit": "um"})
    zarr_path = tmp_path / "synth.chromdata.zarr"
    cd.write(zarr_path)
    return zarr_path


def _snapshot_tree(root: Path) -> dict[str, tuple[int, int, str]]:
    snap: dict[str, tuple[int, int, str]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_mtime_ns, st.st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _wait_until(pred, timeout: float = 10.0, step: float = 0.05):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = pred()
        if last:
            return last
        time.sleep(step)
    raise AssertionError(f"condition timed out after {timeout}s (last={last!r})")


def _wait_for_pages(ws: ubc.Workspace, expected_count: int, timeout: float = 12.0) -> list[dict]:
    return _wait_until(lambda: (pages := ws.pages()) if len(pages := ws.pages()) >= expected_count else None, timeout=timeout)


def _wait_for_dataset_ready(ws: ubc.Workspace, page: str | None = None, timeout: float = 15.0) -> dict:
    def _ready():
        try:
            d = ws.describe(page=page)
            return d if d.get("dataset") else None
        except ubc.BrowserError:
            return None

    return _wait_until(_ready, timeout=timeout)


def _attach_error_logs(page, errors: list[str], warnings: list[str]) -> None:
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: warnings.append(msg.text) if msg.type in ("error", "warning") else None,
    )


def _decode_png(b64: str):
    raw = base64.b64decode(b64)
    img = PIL_Image.open(BytesIO(raw))
    img.load()
    return img, hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# Test 1 (Gate 3): Two-tab isolation, focus routing & live AG-UI state delta
# ---------------------------------------------------------------------------
def test_e2e_two_tab_isolation_focus_and_agui_delta(tmp_path):
    store_path = _make_synthetic_store(tmp_path)
    store = DatasetStore()
    store.load(store_path)
    base, srv, th = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            context = browser.new_context(viewport={"width": 1280, "height": 860})
            errs_a, warns_a = [], []
            errs_b, warns_b = [], []

            tab_a = context.new_page()
            _attach_error_logs(tab_a, errs_a, warns_a)
            tab_a.goto(base, wait_until="domcontentloaded")
            tab_a.wait_for_selector('.pane-body[data-pane="P1"]', timeout=15000)

            ws = ubc.connect(base, timeout=15)
            pages1 = _wait_for_pages(ws, 1)
            tab_a_id = pages1[0]["page"]
            _wait_for_dataset_ready(ws, page=tab_a_id)

            tab_b = context.new_page()
            _attach_error_logs(tab_b, errs_b, warns_b)
            tab_b.goto(base, wait_until="domcontentloaded")
            tab_b.wait_for_selector('.pane-body[data-pane="P1"]', timeout=15000)

            pages2 = _wait_for_pages(ws, 2)
            ids = {pg["page"] for pg in pages2}
            assert tab_a_id in ids and len(ids) == 2
            tab_b_id = next(i for i in ids if i != tab_a_id)
            _wait_for_dataset_ready(ws, page=tab_b_id)

            # Wait until both pages have synced initial canonical state
            _wait_until(lambda: ws.state(page=tab_a_id).get("revision", 0) >= 1 and ws.state(page=tab_b_id).get("revision", 0) >= 1)
            init_b = ws.describe(page=tab_b_id)

            # Subscribe to AG-UI events on Tab A
            agui_events: list[dict] = []
            stop_sub = threading.Event()

            def _reader():
                try:
                    for ev in ws.subscribe(page=tab_a_id, timeout=15):
                        agui_events.append(ev)
                        if stop_sub.is_set():
                            break
                except (TimeoutError, OSError, ubc.BrowserError):
                    pass
                finally:
                    stop_sub.set()

            sub_th = threading.Thread(target=_reader, daemon=True)
            sub_th.start()
            _wait_until(lambda: len(agui_events) >= 2 and agui_events[1]["type"] == "STATE_SNAPSHOT")

            # Mutate Tab A explicitly
            res_view = ws.open_custom_view(
                {
                    "kind": "vega-lite",
                    "title": "Tab A Plot",
                    "data": {"values": [{"x": 1, "y": 2, "cell_id": "c1"}, {"x": 2, "y": 4, "cell_id": "c2"}]},
                    "mark": {"type": "point", "filled": True, "size": 90},
                    "encoding": {"x": {"field": "x", "type": "quantitative"}, "y": {"field": "y", "type": "quantitative"}},
                },
                page=tab_a_id,
            )
            custom_pane_id = res_view["pane"]
            ws.call("set_locus", _page=tab_a_id, chrom="chr1", start=100_000, end=600_000)

            tab_a.wait_for_selector(f'.pane-body[data-pane="{custom_pane_id}"] .custom-vega-mount svg', timeout=15000)
            assert tab_b.locator(f'.pane-body[data-pane="{custom_pane_id}"]').count() == 0

            state_a_1 = ws.state(page=tab_a_id)
            state_b_1 = ws.state(page=tab_b_id)
            assert state_a_1["state"]["locus"] == {"chrom": "chr1", "start": 100_000, "end": 600_000}
            assert any(v["pane"] == custom_pane_id for v in state_a_1["state"]["views"])
            assert state_b_1["state"]["locus"] == init_b["locus"]
            assert len(state_b_1["state"]["views"]) == len(init_b["views"])

            # Wait for STATE_DELTA on Tab A and verify patched_state matches canonical state & describe(tab_a_id)
            canonical_a = ws.describe(page=tab_a_id)
            canonical_state_a = ws.state(page=tab_a_id)["state"]
            _wait_until(
                lambda: any(
                    ev.get("type") == "STATE_DELTA"
                    and ev.get("patched_state") == canonical_state_a
                    and {k: v for k, v in ev["patched_state"].items() if k not in ("page", "revision")} == canonical_a
                    for ev in list(agui_events)
                )
            )
            rev_a_before_focus = state_a_1["revision"]
            rev_b_before_focus = state_b_1["revision"]

            # Switch focus to Tab B and call without explicit page
            r_act = requests.post(f"{base}/api/control/active", params={"page": tab_b_id}, timeout=5)
            assert r_act.ok
            ws.set_locus("chr1", start=200_000, end=700_000)

            _wait_until(lambda: ws.state(page=tab_b_id)["state"]["locus"]["start"] == 200_000)
            state_a_2 = ws.state(page=tab_a_id)
            state_b_2 = ws.state(page=tab_b_id)
            assert state_b_2["state"]["locus"] == {"chrom": "chr1", "start": 200_000, "end": 700_000}
            assert state_b_2["revision"] > rev_b_before_focus
            assert state_a_2["state"]["locus"] == {"chrom": "chr1", "start": 100_000, "end": 600_000}
            assert state_a_2["revision"] >= rev_a_before_focus

            stop_sub.set()
            # Trigger one harmless activity on Tab A so subscriber loop wakes and sees stop_sub
            with ws.activity("Sync check", page=tab_a_id):
                pass
            sub_th.join(3)

            combined_logs = errs_a + errs_b + warns_a + warns_b
            assert not any("STALE_SERVER_MESSAGE" in m for m in combined_logs), f"Console had stale error: {combined_logs}"
            assert not errs_a and not errs_b
            browser.close()
    finally:
        srv.should_exit = True
        th.join(5)


# ---------------------------------------------------------------------------
# Test 2 (Gate 3): Custom View Modes (Vega-Lite, >5k SVG/PDF, Image Compare, Sandbox CSP)
# ---------------------------------------------------------------------------
def test_e2e_custom_view_modes_and_sandbox_csp(tmp_path):
    store_path = _make_synthetic_store(tmp_path)
    store = DatasetStore()
    store.load(store_path)
    base, srv, th = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector('.pane-body[data-pane="P1"]', timeout=15000)

            ws = ubc.connect(base, timeout=15)
            _wait_for_pages(ws, 1)
            _wait_for_dataset_ready(ws)

            # A. Interactive Vega-Lite SVG: click -> focus/locus; select_cells -> SVG opacity
            rows = [
                {"x": 1.0, "y": 2.0, "cell_id": "c1", "chrom": "chr1", "start": 100_000, "end": 250_000},
                {"x": 4.0, "y": 5.0, "cell_id": "c2", "chrom": "chr1", "start": 400_000, "end": 600_000},
                {"x": 8.0, "y": 7.0, "cell_id": "c3", "chrom": "chr1", "start": 500_000, "end": 750_000},
            ]
            vl_pane = ws.open_custom_view(
                {
                    "kind": "vega-lite",
                    "title": "Volcano Interactive",
                    "bindings": {"cellField": "cell_id", "chromField": "chrom", "startField": "start", "endField": "end"},
                    "mark": {"type": "point", "filled": True, "size": 320},
                    "encoding": {
                        "x": {"field": "x", "type": "quantitative", "scale": {"domain": [0, 10]}},
                        "y": {"field": "y", "type": "quantitative", "scale": {"domain": [0, 10]}},
                    },
                },
                data=pd.DataFrame(rows),
            )["pane"]
            mark_loc = page.locator(f'.pane-body[data-pane="{vl_pane}"] .custom-vega-mount svg path[role="graphics-symbol"]')
            _wait_until(lambda: mark_loc.count() >= 3)

            # Click the 2nd mark (c2, chr1:400k-600k)
            mark_loc.nth(1).click(force=True)
            _wait_until(lambda: ws.describe()["focus"]["cell"] == "c2")
            desc_after_click = ws.describe()
            assert desc_after_click["locus"] == {"chrom": "chr1", "start": 400_000, "end": 600_000}

            # Python select_cells -> Vega opacity updates via uchrom_selected signal
            ws.select_cells(["c2", "c3"])
            opacities = _wait_until(
                lambda: page.evaluate(
                    """(paneId) => {
                      const paths = [...document.querySelectorAll(`.pane-body[data-pane="${paneId}"] .custom-vega-mount svg path[role="graphics-symbol"]`)];
                      return paths.map(p => Number(p.getAttribute('fill-opacity') ?? p.getAttribute('opacity') ?? getComputedStyle(p).fillOpacity));
                    }""",
                    vl_pane,
                )
            )
            # One cell unselected (~0.18), two cells selected (~0.92)
            _wait_until(
                lambda: (
                    vals := page.evaluate(
                        """(paneId) => [...document.querySelectorAll(`.pane-body[data-pane="${paneId}"] .custom-vega-mount svg path[role="graphics-symbol"]`)]
                          .map(p => Number(p.getAttribute('fill-opacity') ?? p.getAttribute('opacity') ?? getComputedStyle(p).fillOpacity))""",
                        vl_pane,
                    )
                )
                and any(v < 0.3 for v in vals)
                and any(v > 0.8 for v in vals)
            )

            # B. >5000 points Vega-Lite renders Canvas on screen, yet exports Vector SVG & PDF
            big_df = pd.DataFrame(
                {
                    "x": np.linspace(0.0, 100.0, 5200),
                    "y": np.sin(np.linspace(0.0, 20.0, 5200)),
                }
            )
            big_pane = ws.open_custom_view(
                {
                    "kind": "vega-lite",
                    "title": "Large Scatter",
                    "mark": {"type": "point", "size": 12},
                    "encoding": {"x": {"field": "x", "type": "quantitative"}, "y": {"field": "y", "type": "quantitative"}},
                },
                data=big_df,
            )["pane"]
            page.wait_for_selector(f'.pane-body[data-pane="{big_pane}"] .custom-vega-mount canvas', timeout=15000)
            svg_cap = ws.capture(pane=big_pane, format="svg", path=str(tmp_path / "big.svg"))
            pdf_cap = ws.capture(pane=big_pane, format="pdf", path=str(tmp_path / "big.pdf"))
            svg_bytes = Path(svg_cap["path"]).read_bytes()
            pdf_bytes = Path(pdf_cap["path"]).read_bytes()
            root = ET.fromstring(svg_bytes)
            assert root.tag.endswith("svg")
            paths = [el for el in root.iter() if el.tag.endswith("path")]
            assert len(paths) >= 100, f"expected vector <path> marks, got {len(paths)}"
            assert pdf_bytes.startswith(b"%PDF-") and len(pdf_bytes) > 1000

            # C. image_compare swipe -> blend mode switch
            svg_a = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="#224488"/></svg>'
            svg_b = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="#dd5533"/></svg>'
            cmp_pane = ws.open_custom_view(
                {
                    "kind": "image_compare",
                    "title": "Map Compare",
                    "mode": "swipe",
                    "swipe": 0.4,
                    "primary": {"svg": svg_a, "label": "Cond A"},
                    "secondary": {"svg": svg_b, "label": "Cond B"},
                }
            )["pane"]
            page.wait_for_selector(f'.pane-body[data-pane="{cmp_pane}"] .compare-divider', timeout=10000)
            clip_style = page.locator(f'.pane-body[data-pane="{cmp_pane}"] .compare-layer').nth(1).evaluate("el => el.style.clipPath")
            assert "40%" in clip_style

            ws.update_view(pane=cmp_pane, compare_mode="blend", opacity=0.35)
            _wait_until(
                lambda: page.locator(f'.pane-body[data-pane="{cmp_pane}"] .compare-layer').nth(1).evaluate("el => el.style.opacity") == "0.35"
            )

            # D. sandbox_html CSP isolation + window.uchrom bridge
            sandbox_html = """<!doctype html><html><body>
            <button id="go" onclick="window.uchrom.selectCells(['c1','c4'])">Select</button>
            <script>
              var blockedParent = false;
              var blockedStorage = false;
              try { void window.parent.document.cookie; } catch (e) { blockedParent = true; }
              try { window.localStorage.setItem('x', '1'); } catch (e) { blockedStorage = true; }
              document.body.dataset.isolated = (blockedParent && blockedStorage) ? 'true' : 'false';
            </script></body></html>"""
            sb_pane = ws.open_custom_view({"kind": "sandbox_html", "title": "Safe Sandbox", "html": sandbox_html})["pane"]
            iframe_loc = page.locator(f'.pane-body[data-pane="{sb_pane}"] iframe.custom-sandbox-frame')
            iframe_loc.wait_for(state="visible", timeout=10000)
            sandbox_attr = iframe_loc.get_attribute("sandbox") or ""
            assert "allow-scripts" in sandbox_attr and "allow-same-origin" not in sandbox_attr

            frame = page.frame_locator(f'.pane-body[data-pane="{sb_pane}"] iframe.custom-sandbox-frame')
            _wait_until(lambda: frame.locator("body").get_attribute("data-isolated") == "true")
            frame.locator("#go").click()
            _wait_until(lambda: ws.selected_cells() == ["c1", "c4"])
            desc_final = ws.describe()
            grp_id = desc_final["selection"]["group"]
            r_grp = requests.get(f"{base}/api/datasets/{desc_final['dataset']['id']}/group_cells", params={"group": grp_id}, timeout=5)
            assert r_grp.ok and r_grp.json()["cells"] == ["c1", "c4"]

            browser.close()
    finally:
        srv.should_exit = True
        th.join(5)


# ---------------------------------------------------------------------------
# Test 3 (Gate 3): PNG/SVG/PDF Exports, Quantitative Diagnostics & 3D Camera Presets
# ---------------------------------------------------------------------------
def test_e2e_diagnostics_scale_group_and_3d_camera_presets(tmp_path):
    store_path = _make_synthetic_store(tmp_path)
    store = DatasetStore()
    store.load(store_path)
    base, srv, th = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector('.pane-body[data-pane="P1"] canvas', timeout=15000)

            ws = ubc.connect(base, timeout=15)
            _wait_for_pages(ws, 1)
            _wait_for_dataset_ready(ws)

            # Rotate 3D camera slightly away from default via pointer drag on P1 canvas
            box = page.locator('.pane-body[data-pane="P1"] canvas').bounding_box()
            assert box is not None
            cx, cy = box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx + 45, cy - 30, steps=5)
            page.mouse.up()
            time.sleep(0.15)

            pre_cap = ws.capture(pane="P1", format="png", include_diagnostics=True, path=str(tmp_path / "p1_pre.png"))
            pre_img, _ = _decode_png(base64.b64encode(Path(pre_cap["path"]).read_bytes()).decode())
            assert pre_img.width > 100 and pre_img.height > 100
            pre_cam = pre_cap["diagnostics"]["camera"]

            multi = ws.capture(
                pane="P1",
                format="png",
                include_diagnostics=True,
                camera_presets=["current", "xy", "xz", "yz"],
                path=str(tmp_path / "p1_multi.png"),
            )
            assert set(multi["views"].keys()) == {"current", "xy", "xz", "yz"}
            hashes = {}
            for k, v in multi["views"].items():
                im, h = _decode_png(v["data_base64"])
                assert im.width > 50 and im.height > 50
                hashes[k] = h
            assert len({hashes["xy"], hashes["xz"], hashes["yz"]}) >= 2

            # Verify camera restored to < 1e-6 of pre-preset state
            post_cam = ws.capture(pane="P1", format="png", include_diagnostics=True)["diagnostics"]["camera"]
            for axis in range(3):
                assert abs(post_cam["position"][axis] - pre_cam["position"][axis]) < 1e-6
            for qi in range(4):
                assert abs(post_cam["quaternion"][qi] - pre_cam["quaternion"][qi]) < 1e-6

            # 3D SVG & PDF vector captures
            p1_svg = ws.capture(pane="P1", format="svg", path=str(tmp_path / "p1.svg"))
            p1_pdf = ws.capture(pane="P1", format="pdf", path=str(tmp_path / "p1.pdf"))
            svg_raw = Path(p1_svg["path"]).read_bytes()
            pdf_raw = Path(p1_pdf["path"]).read_bytes()
            root = ET.fromstring(svg_raw)
            assert root.tag.endswith("svg")
            assert len([el for el in root.iter() if el.tag.endswith(("path", "polyline", "circle"))]) > 0
            assert b"<foreignObject" not in svg_raw
            assert pdf_raw.startswith(b"%PDF-") and len(pdf_raw) > 500

            # Push matrix overlays for scaleGroup locking, saturation, and all-NaN checks
            bins_starts = [0, 200_000, 400_000, 600_000]
            bins_ends = [200_000, 400_000, 600_000, 800_000]
            mat_a = np.full((4, 4), 1.5, dtype=np.float32)
            mat_a[0, 1] = mat_a[1, 0] = 2.0
            mat_b = np.full((4, 4), 4.0, dtype=np.float32)
            mat_b[2, 3] = mat_b[3, 2] = 10.0
            mat_nan = np.full((4, 4), np.nan, dtype=np.float32)

            ws.push_overlay("matrix", "ov_mat_a", mat_a, chrom="chr1", starts=bins_starts, ends=bins_ends, value="diff")
            ws.push_overlay("matrix", "ov_mat_b", mat_b, chrom="chr1", starts=bins_starts, ends=bins_ends, value="diff")
            ws.push_overlay("matrix", "ov_mat_nan", mat_nan, chrom="chr1", starts=bins_starts, ends=bins_ends, value="diff")

            ws.set_locus("chr1", start=0, end=800_000)

            # Locked genome rows share identical min/max across scale_group='lock1'
            g_locked = ws.open_view(
                "genome",
                cells="all",
                rows=[
                    {"kind": "contacts", "source": "ov_mat_a", "scale_group": "lock1"},
                    {"kind": "contacts", "source": "ov_mat_b", "scale_group": "lock1"},
                ],
            )["pane"]
            _wait_until(
                lambda: (diag := ws.capture(pane=g_locked, format="png", include_diagnostics=True).get("diagnostics"))
                and len(diag.get("effective_ranges", [])) == 2
                and abs(diag["effective_ranges"][0]["max"] - diag["effective_ranges"][1]["max"]) < 1e-6
                and diag["effective_ranges"][0]["max"] >= 9.9
            )
            diag_locked = ws.capture(pane=g_locked, format="png", include_diagnostics=True)["diagnostics"]
            r0, r1 = diag_locked["effective_ranges"][0], diag_locked["effective_ranges"][1]
            assert abs(r0["min"] - r1["min"]) < 1e-6 and abs(r0["max"] - r1["max"]) < 1e-6

            # Intentional saturation triggers clipped_high_fraction > 0.5 + scale_saturated_high
            g_sat = ws.open_view(
                "genome",
                cells="all",
                rows=[{"kind": "contacts", "source": "ov_mat_b", "color": {"min": 0.0, "max": 0.1}}],
            )["pane"]
            diag_sat = _wait_until(
                lambda: (d := ws.capture(pane=g_sat, format="png", include_diagnostics=True)["diagnostics"])
                if ws.capture(pane=g_sat, format="png", include_diagnostics=True)["diagnostics"].get("effective_ranges")
                else None
            )
            assert diag_sat["clipped_high_fraction"] > 0.5
            assert "scale_saturated_high" in diag_sat["warnings"]

            # Intentional all-NaN matrix triggers nan_fraction == 1.0 + all_nan
            g_nan = ws.open_view(
                "genome",
                cells="all",
                rows=[{"kind": "contacts", "source": "ov_mat_nan"}],
            )["pane"]
            diag_nan = _wait_until(
                lambda: (d := ws.capture(pane=g_nan, format="png", include_diagnostics=True)["diagnostics"])
                if ws.capture(pane=g_nan, format="png", include_diagnostics=True)["diagnostics"].get("effective_ranges")
                else None
            )
            assert diag_nan["nan_fraction"] == 1.0
            assert "all_nan" in diag_nan["warnings"]

            browser.close()
    finally:
        srv.should_exit = True
        th.join(5)


# ---------------------------------------------------------------------------
# Test 4 (Gate 4): Real Chromatin Dataset Workflow (kim2020_scihic) & Zarr Immutability
# ---------------------------------------------------------------------------
@pytest.mark.skipif(not KIM2020_ZARR.exists(), reason="cached kim2020_scihic.chromdata.zarr not present")
def test_e2e_gate4_real_kim2020_scihic_workflow(tmp_path):
    pre_snap = _snapshot_tree(KIM2020_ZARR)
    store = DatasetStore()
    ds = store.load(KIM2020_ZARR)
    base, srv, th = _start_server(store)
    try:
        cells_sorted = sorted(ds.known_cells())
        group_a = cells_sorted[:15]
        group_b = cells_sorted[15:30]

        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector(".workspace", timeout=15000)

            ws = ubc.connect(base, timeout=20)
            _wait_for_pages(ws, 1)
            _wait_for_dataset_ready(ws)

            # Jump to chr21 and compute ephemeral differential analysis overlays while showing live activity card
            ws.set_locus("chr21", start=15_000_000, end=25_000_000)
            ws.select_cells(group_a, name="cohort_A")
            ws.select_cells(group_b, name="cohort_B")

            n_bins = 20
            bin_edges = np.linspace(15_000_000, 25_000_000, n_bins + 1, dtype=int)
            starts = bin_edges[:-1]
            ends = bin_edges[1:]

            with ws.activity("Computing chr21 differential contact map…", hint="15 vs 15 scHi-C cells"):
                _wait_until(lambda: page.locator(".activity-card").is_visible())
                assert "Computing chr21 differential contact map" in page.locator(".activity-card").inner_text()

                # Ephemeral cell_field (pd.Series), track (pd.DataFrame), and matrix (np.ndarray diff)
                scores = pd.Series(
                    np.r_[np.ones(15), -np.ones(15)],
                    index=group_a + group_b,
                    name="cohort_score",
                )
                ws.push_overlay("cell_field", "analysis.cohort_score", scores)

                diff_vals = np.linspace(-1.5, 2.5, n_bins)
                track_df = pd.DataFrame({"chrom": "chr21", "start": starts, "end": ends, "value": diff_vals})
                ws.push_overlay("track", "diff_zscore", track_df)

                rng = np.random.default_rng(7)
                diff_mat = rng.normal(0.0, 0.4, size=(n_bins, n_bins)).astype(np.float32)
                diff_mat = 0.5 * (diff_mat + diff_mat.T)
                diff_mat[6:10, 6:10] += 3.2
                ws.push_overlay(
                    "matrix",
                    "diff_AB",
                    diff_mat,
                    chrom="chr21",
                    starts=starts.tolist(),
                    ends=ends.tolist(),
                    value="diff",
                )

            _wait_until(lambda: page.locator(".activity-card").count() == 0)

            # Open GenomeView with locked scale_group + overlay track + linked Vega-Lite volcano plot
            g_pane = ws.open_view(
                "genome",
                cells="all",
                rows=[
                    {"kind": "contacts", "source": "diff_AB", "scale_group": "diff_cmp"},
                    {"kind": "track", "track": "diff_zscore"},
                ],
            )["pane"]

            volcano_df = pd.DataFrame(
                {
                    "log2fc": [-1.2, 0.4, 2.6],
                    "neglog10p": [1.5, 1.1, 6.2],
                    "chrom": ["chr21", "chr21", "chr21"],
                    "start": [16_000_000, 18_500_000, 19_000_000],
                    "end": [17_500_000, 20_000_000, 22_000_000],
                    "window": ["win_low", "win_mid", "win_peak"],
                }
            )
            vl_pane = ws.open_custom_view(
                {
                    "kind": "vega-lite",
                    "title": "chr21 Differential Windows",
                    "bindings": {"chromField": "chrom", "startField": "start", "endField": "end"},
                    "mark": {"type": "point", "filled": True, "size": 300},
                    "encoding": {
                        "x": {"field": "log2fc", "type": "quantitative", "scale": {"domain": [-3, 4]}},
                        "y": {"field": "neglog10p", "type": "quantitative", "scale": {"domain": [0, 8]}},
                    },
                },
                data=volcano_df,
            )["pane"]

            marks = page.locator(f'.pane-body[data-pane="{vl_pane}"] .custom-vega-mount svg path[role="graphics-symbol"]')
            _wait_until(lambda: marks.count() == 3)
            # Click peak point -> GenomeView jumps to chr21:19,000,000-22,000,000
            marks.nth(2).click(force=True)
            _wait_until(lambda: ws.describe()["locus"] == {"chrom": "chr21", "start": 19_000_000, "end": 22_000_000})

            # Export GenomeView & CustomView SVG with diagnostics
            g_svg = ws.capture(pane=g_pane, format="svg", include_diagnostics=True, path=str(tmp_path / "kim_genome.svg"))
            c_svg = ws.capture(pane=vl_pane, format="svg", path=str(tmp_path / "kim_volcano.svg"))
            assert ET.fromstring(Path(g_svg["path"]).read_bytes()).tag.endswith("svg")
            assert ET.fromstring(Path(c_svg["path"]).read_bytes()).tag.endswith("svg")
            assert len(g_svg["diagnostics"]["effective_ranges"]) >= 1

            browser.close()
    finally:
        srv.should_exit = True
        th.join(5)

    post_snap = _snapshot_tree(KIM2020_ZARR)
    assert post_snap == pre_snap, "Source .chromdata.zarr store must remain 100% immutable!"
