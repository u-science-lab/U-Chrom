"""Gate 3 & Gate 4 real headless Chromium + WebGL E2E tests for Stage 2:
- Two-tab isolation, dataset-mismatch guard, and page-disconnect self-healing
- Non-modal Visual Triage Queue (keyboard shortcuts + live 3D camera co-inspection) & Interactive QC Gate
- Bidirectional Visual Annotations across 3D, Matrix, Genome, and Embedding/Spatial views + SVG/PDF/PNG vector export
- Real chromatin dataset (`kim2020_scihic.chromdata.zarr`) end-to-end human-AI co-driving workflow + zero disk mutation
"""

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


def _make_synthetic_store(tmp_path: Path, name: str = "synth") -> Path:
    """Create a 4-cell 3D + tracks + UMAP + spatial synthetic .chromdata.zarr store."""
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
    coords = np.vstack([base * (1.0 + 0.45 * k) + np.array([k * 0.5, k * 0.2, 0.0]) for k in range(4)])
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
        },
        index=pd.Index(["c1", "c2", "c3", "c4"], name="cell_id"),
    )
    cd = ChromData(coords, spots, spot_tracks=tracks, cells=cells, uns={"xyz_unit": "um"})
    cd.set_cell_positions(
        np.array([[100.0, 120.0], [220.0, 180.0], [340.0, 260.0], [460.0, 320.0]], dtype=float),
        unit="px",
        frame="tissue",
        y_axis="down",
    )
    zarr_path = tmp_path / f"{name}.chromdata.zarr"
    cd.write(zarr_path)
    return zarr_path


def _snapshot_tree(root: Path) -> dict[str, tuple[int, int, str]]:
    snap: dict[str, tuple[int, int, str]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_mtime_ns, st.st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _wait_until(pred, timeout: float = 12.0, step: float = 0.05):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = pred()
        if last:
            return last
        time.sleep(step)
    raise AssertionError(f"condition timed out after {timeout}s (last={last!r})")


def _wait_for_pages(ws: ubc.Workspace, expected_count: int, timeout: float = 12.0) -> list[dict]:
    def _check():
        pages = ws.pages()
        return pages if len(pages) >= expected_count else None

    return _wait_until(_check, timeout=timeout)


def _wait_for_dataset_ready(ws: ubc.Workspace, page: str | None = None, timeout: float = 15.0) -> dict:
    def _ready():
        try:
            d = ws.describe(page=page)
            return d if d.get("dataset") else None
        except ubc.BrowserError:
            return None

    return _wait_until(_ready, timeout=timeout)


def _attach_error_logs(page, errors: list[str]) -> None:
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" and "favicon" not in msg.text else None,
    )


# ---------------------------------------------------------------------------
# Test 1 (Gate 3): Two-tab isolation, dataset-mismatch guard & disconnect self-healing
# ---------------------------------------------------------------------------
def test_e2e_two_tab_isolation_mismatch_guard_and_disconnect_healing(tmp_path):
    p1 = _make_synthetic_store(tmp_path, "alpha")
    p2 = _make_synthetic_store(tmp_path, "beta")
    store = DatasetStore()
    ds1 = store.load(p1)
    ds2 = store.load(p2)
    base, srv, th = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            context = browser.new_context(viewport={"width": 1280, "height": 860})
            errs_a: list[str] = []
            errs_b: list[str] = []

            tab_a = context.new_page()
            _attach_error_logs(tab_a, errs_a)
            tab_a.goto(base, wait_until="domcontentloaded")
            tab_a.wait_for_selector('.pane-body[data-pane="P1"]', timeout=15000)

            ws = ubc.connect(base, timeout=15)
            tab_a_id = _wait_for_pages(ws, 1)[0]["page"]
            _wait_for_dataset_ready(ws, page=tab_a_id)

            tab_b = context.new_page()
            _attach_error_logs(tab_b, errs_b)
            tab_b.goto(base, wait_until="domcontentloaded")
            tab_b.wait_for_selector('.pane-body[data-pane="P1"]', timeout=15000)

            pages2 = _wait_for_pages(ws, 2)
            tab_b_id = next(pg["page"] for pg in pages2 if pg["page"] != tab_a_id)
            _wait_for_dataset_ready(ws, page=tab_b_id)
            _wait_until(lambda: ws.state(page=tab_a_id).get("revision", 0) >= 1 and ws.state(page=tab_b_id).get("revision", 0) >= 1)
            state_b_before = ws.state(page=tab_b_id)

            # Subscribe to AG-UI stream on Tab A to verify real STATE_DELTA replay matches canonical state
            sub_events: list[dict] = []
            stop_sub = threading.Event()

            def _sub_loop():
                try:
                    for ev in ws.subscribe(page=tab_a_id, timeout=15):
                        sub_events.append(ev)
                        if stop_sub.is_set():
                            break
                except Exception:  # noqa: BLE001
                    pass

            sub_th = threading.Thread(target=_sub_loop, daemon=True)
            sub_th.start()
            _wait_until(lambda: len(sub_events) >= 2 and sub_events[1]["type"] == "STATE_SNAPSHOT")

            # 1. Annotation isolation across two tabs + exact STATE_DELTA replay verification
            ws.annotate("Only Tab A", chrom="chr1", start=200_000, end=400_000, page=tab_a_id)
            assert len(ws.annotations(page=tab_a_id)) == 1
            assert ws.annotations(page=tab_b_id) == []
            canonical_a = ws.state(page=tab_a_id)["state"]
            _wait_until(
                lambda: any(
                    ev.get("type") == "STATE_DELTA" and ev.get("patched_state") == canonical_a
                    for ev in list(sub_events)
                )
            )
            # Tab B's canonical state and revision are 100% untouched
            assert ws.state(page=tab_b_id) == state_b_before

            # 2. Interrupt opened on Tab A (initially viewing `ds2` / "beta") never renders on Tab B
            assert ws.describe(page=tab_a_id)["dataset"]["id"] == ds2.id
            intr = ws.request_triage(
                [{"id": "item_1", "label": "Candidate 1", "chrom": "chr1", "start": 200_000, "end": 400_000}],
                title="Tab A Review",
                dataset_id=ds2.id,
                wait=False,
                page=tab_a_id,
            )
            tab_a.wait_for_selector(".triage-dock", timeout=10000)
            assert tab_b.locator(".triage-dock").count() == 0

            # 3. Dataset-mismatch guard: switch Tab A to `ds1` ("alpha") via UI -> submit disabled & server rejects resolve with 409!
            tab_a.locator("button.ds-switch").click()
            tab_a.locator(".ds-menu button.ds-pick", has_text="alpha").click()
            tab_a.wait_for_selector(".triage-mismatch", timeout=5000)
            assert tab_a.locator(".triage-submit").is_disabled()
            _wait_until(lambda: ws.state(page=tab_a_id)["state"]["dataset"]["id"] == ds1.id)
            r_mismatch_srv = requests.post(
                f"{base}/api/agui/interrupts/{intr['id']}/resolve",
                json={"page": tab_a_id, "status": "resolved", "decisions": [{"id": "item_1", "decision": "accept"}]},
                timeout=5,
            )
            assert r_mismatch_srv.status_code == 409

            # Click "Switch back" inside mismatch banner -> returns to ds2 ("beta") and re-enables submit
            tab_a.locator(".triage-mismatch button", has_text="Switch back").click()
            tab_a.wait_for_selector(".triage-mismatch", state="detached", timeout=5000)
            assert not tab_a.locator(".triage-submit").is_disabled()

            # 4. Abruptly closing Tab A while waiting immediately cancels interrupt (`page_disconnected`)
            wait_holder = {}

            def _waiter():
                wait_holder["res"] = ws.get_interrupt(intr["id"], wait=True, timeout=20.0)

            w_th = threading.Thread(target=_waiter, daemon=True)
            w_th.start()
            time.sleep(0.1)
            t0 = time.monotonic()
            tab_a.close()
            w_th.join(20)
            elapsed = time.monotonic() - t0
            assert elapsed < 3.0
            assert wait_holder["res"]["status"] == "cancelled"
            assert wait_holder["res"]["reason"] == "page_disconnected"

            # Tab B stays healthy and its canonical state is still 100% identical to `state_b_before`
            stop_sub.set()
            assert ws.state(page=tab_b_id) == state_b_before
            assert not errs_a and not errs_b
            browser.close()
    finally:
        srv.should_exit = True
        th.join(20)


# ---------------------------------------------------------------------------
# Test 2 (Gate 3): Non-modal Triage Queue (keyboard + 3D co-inspection) & QC Gate
# ---------------------------------------------------------------------------
def test_e2e_non_modal_triage_keyboard_and_live_qc_gate(tmp_path):
    store_path = _make_synthetic_store(tmp_path)
    store = DatasetStore()
    store.load(store_path)
    base, srv, th = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1360, "height": 880})
            errs: list[str] = []
            _attach_error_logs(page, errs)
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector('.pane-body[data-pane="P1"] canvas', timeout=15000)

            ws = ubc.connect(base, timeout=15)
            page_id = _wait_for_pages(ws, 1)[0]["page"]
            _wait_for_dataset_ready(ws, page=page_id)

            # Part A: Interactive QC Gate with live cell-match preview (`qc_score` = [0.95, 0.88, 0.42, 0.35])
            qc_holder = {}

            def _run_qc():
                qc_holder["res"] = ws.request_qc_gate(
                    [
                        {
                            "key": "min_qc",
                            "label": "Minimum QC Score",
                            "kind": "slider",
                            "min": 0.0,
                            "max": 1.0,
                            "step": 0.05,
                            "default": 0.5,
                            "preview_field": "qc_score",
                            "preview_op": ">=",
                        }
                    ],
                    title="Filter low-quality cells",
                    timeout=20.0,
                    page=page_id,
                )

            qc_th = threading.Thread(target=_run_qc, daemon=True)
            qc_th.start()

            page.wait_for_selector(".triage-dock .qc-slider-wrap input[type='range']", timeout=10000)
            _wait_until(lambda: "2 / 4 cells match" in page.locator(".triage-dock").inner_text())

            # Adjust slider to 0.90 in React and click "highlight in views"
            page.eval_on_selector(
                ".triage-dock .qc-slider-wrap input[type='range']",
                """(el) => {
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(el, '0.9');
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }""",
            )
            _wait_until(lambda: "1 / 4 cells match" in page.locator(".triage-dock").inner_text())
            page.locator(".triage-dock button.link", has_text="highlight in views").click()
            _wait_until(lambda: ws.selected_cells(page=page_id) == ["c1"])

            page.locator(".triage-dock .triage-submit").click()
            qc_th.join(20)
            assert qc_holder["res"]["status"] == "resolved"
            assert qc_holder["res"]["result"]["values"]["min_qc"] == pytest.approx(0.9)
            page.wait_for_selector(".triage-dock", state="detached", timeout=5000)

            # Part B: Non-modal Triage Queue with keyboard shortcuts & simultaneous 3D camera rotation
            ws.open_view("matrix", page=page_id)
            ws.arrange("grid", page=page_id)
            page.wait_for_selector('.pane-body[data-pane="P1"] canvas', timeout=10000)

            triage_holder = {}

            def _run_triage():
                triage_holder["res"] = ws.request_triage(
                    [
                        {"id": "L1", "label": "Loop 1", "chrom": "chr1", "start": 0, "end": 100_000, "start2": 200_000, "end2": 300_000, "score": 0.94},
                        {"id": "L2", "label": "Loop 2", "chrom": "chr1", "start": 300_000, "end": 400_000, "start2": 600_000, "end2": 750_000, "score": 0.41},
                        {"id": "L3", "label": "Boundary", "chrom": "chr2", "start": 0, "end": 150_000, "score": 0.67},
                    ],
                    title="Audit loops",
                    auto_navigate=True,
                    timeout=25.0,
                    page=page_id,
                )

            tr_th = threading.Thread(target=_run_triage, daemon=True)
            tr_th.start()

            page.wait_for_selector(".triage-dock", timeout=10000)
            _wait_until(lambda: ws.describe(page=page_id)["locus"]["chrom"] == "chr1" and ws.describe(page=page_id)["locus"]["end"] <= 600_000)

            # Verify non-modal 3D co-inspection while TriageDock is open: drag 3D canvas and check camera rotated!
            cam_before = ws.call("capture_view", _page=page_id, pane="P1", include_diagnostics=True)["diagnostics"]["camera"]["quaternion"]
            box3d = page.locator('.pane-body[data-pane="P1"] canvas').bounding_box()
            assert box3d is not None
            cx = box3d["x"] + box3d["width"] * 0.5
            cy = box3d["y"] + box3d["height"] * 0.4
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx + 90, cy + 55, steps=6)
            page.mouse.up()
            cam_after = ws.call("capture_view", _page=page_id, pane="P1", include_diagnostics=True)["diagnostics"]["camera"]["quaternion"]
            assert cam_after != cam_before
            assert page.locator(".triage-dock").is_visible()

            # Keyboard shortcuts: 'y' on L1 -> advances to L2; 'n' on L2 -> advances to L3 (chr2!); 'u' on L3
            page.keyboard.press("y")
            _wait_until(lambda: "2 / 3" in page.locator(".triage-dock .triage-item-title").inner_text())
            page.keyboard.press("n")
            _wait_until(lambda: ws.describe(page=page_id)["locus"]["chrom"] == "chr2")
            page.keyboard.press("u")

            page.locator(".triage-dock .triage-summary-input").fill("all 3 checked")
            page.locator(".triage-dock .triage-submit").click()
            tr_th.join(20)

            out = triage_holder["res"]
            assert out["status"] == "resolved"
            assert out["result"]["accepted_ids"] == ["L1"]
            assert out["result"]["rejected_ids"] == ["L2"]
            assert out["result"]["unsure_ids"] == ["L3"]
            assert out["result"]["summary_note"] == "all 3 checked"
            assert not errs
            browser.close()
    finally:
        srv.should_exit = True
        th.join(20)


# ---------------------------------------------------------------------------
# Test 3 (Gate 3): Bidirectional Visual Annotations & Multi-View Vector Export
# ---------------------------------------------------------------------------
def test_e2e_bidirectional_annotations_and_vector_exports(tmp_path):
    store_path = _make_synthetic_store(tmp_path)
    store = DatasetStore()
    store.load(store_path)
    base, srv, th = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            errs: list[str] = []
            _attach_error_logs(page, errs)
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector('.pane-body[data-pane="P1"] canvas', timeout=15000)

            ws = ubc.connect(base, timeout=15)
            page_id = _wait_for_pages(ws, 1)[0]["page"]
            _wait_for_dataset_ready(ws, page=page_id)

            # Focus single cell c1 so clicking on a 3D trace opens PickLabel
            ws.focus(cell="c1", page=page_id)
            time.sleep(0.55)  # allow fly animation to settle on c1

            # 1. Human -> AI in 3D Viewport: click trace -> PickLabel -> 📌 Pin annotation
            box3d = page.locator('.pane-body[data-pane="P1"] canvas').bounding_box()
            assert box3d is not None
            picked = False
            for dx in (0, -25, 25, -50, 50):
                for dy in (0, -25, 25, -50, 50):
                    page.mouse.click(box3d["x"] + box3d["width"] / 2 + dx, box3d["y"] + box3d["height"] / 2 + dy)
                    if page.locator(".pick-label .pick-pin-btn").count() > 0:
                        picked = True
                        break
                if picked:
                    break
            assert picked, "Expected clicking focused 3D cell trace to open PickLabel"
            page.locator(".pick-label .pick-pin-btn").click()
            inputs = page.locator(".pick-pin-form input")
            inputs.nth(0).fill("Human 3D Locus Pin")
            inputs.nth(1).fill("Check 3D extrusion here")
            page.locator(".pick-pin-actions button", has_text="Save Pin").click()

            _wait_until(lambda: len(ws.annotations(author="user", page=page_id)) == 1)

            # 2. Human -> AI in MatrixView: toggle 📌 Pin and drag selection box
            mat_pane = ws.open_view("matrix", source="distance", page=page_id)["pane"]
            mat_sel = f'.pane-body[data-pane="{mat_pane}"]'
            page.wait_for_selector(f"{mat_sel} .matrix-pin-btn", timeout=10000)
            page.locator(f"{mat_sel} .matrix-pin-btn").click()

            mbox = page.locator(f"{mat_sel} canvas").first.bounding_box()
            assert mbox is not None
            page.mouse.move(mbox["x"] + 120, mbox["y"] + 110)
            page.mouse.down()
            page.mouse.move(mbox["x"] + 240, mbox["y"] + 210, steps=5)
            page.mouse.up()

            page.wait_for_selector(f"{mat_sel} .pin-popover input", timeout=5000)
            page.locator(f"{mat_sel} .pin-popover input").first.fill("Human Matrix Box")
            page.locator(f"{mat_sel} .pin-popover button", has_text="Save").click()

            _wait_until(lambda: len(ws.annotations(author="user", page=page_id)) == 2)

            # 3. Human -> AI in SpatialView (`yDown=true`): toggle 📌 tool and drag tissue region box
            sp_pane = ws.open_view("spatial", page=page_id)["pane"]
            sp_sel = f'.pane-body[data-pane="{sp_pane}"]'
            page.wait_for_selector(f'{sp_sel} button[aria-label="Pin annotation"]', timeout=10000)
            page.locator(f'{sp_sel} button[aria-label="Pin annotation"]').click()

            sbox = page.locator(f"{sp_sel} canvas").first.bounding_box()
            assert sbox is not None
            page.mouse.move(sbox["x"] + 40, sbox["y"] + 40)
            page.mouse.down()
            page.mouse.move(sbox["x"] + sbox["width"] - 40, sbox["y"] + sbox["height"] - 40, steps=5)
            page.mouse.up()

            page.wait_for_selector(f"{sp_sel} .pin-popover input", timeout=5000)
            page.locator(f"{sp_sel} .pin-popover input").first.fill("Human Tissue ROI")
            page.locator(f"{sp_sel} .pin-popover button", has_text="Save").click()

            user_anns = _wait_until(lambda: a if len(a := ws.annotations(author="user", page=page_id)) == 3 else None)
            assert [a["label"] for a in user_anns] == ["Human 3D Locus Pin", "Human Matrix Box", "Human Tissue ROI"]
            # Canonical AG-UI state snapshot also carries all 3 user annotations
            _wait_until(lambda: len(ws.state(page=page_id)["state"].get("annotations", [])) == 3)

            # Verify LeftSidebar 'Pins' tab displays all 3 annotations
            page.locator('button[role="tab"][aria-label*="Pins"]').click()
            page.wait_for_selector(".annotations-list .annotation-item", timeout=5000)
            assert page.locator(".annotations-list .annotation-item").count() == 3

            # 4. AI -> Human: place a cross-scale loop annotation & verify SVG/PDF/PNG vector exports
            ai_ann = ws.annotate(
                "AI Anchor Loop",
                chrom="chr1",
                start=200_000,
                end=350_000,
                chrom2="chr1",
                start2=400_000,
                end2=550_000,
                color="#38bdf8",
                focus=True,
                page=page_id,
            )
            assert ai_ann["id"]

            gv_pane = ws.open_view(
                "genome",
                rows=[{"kind": "distance"}, {"kind": "track", "track": "signal"}],
                page=page_id,
            )["pane"]
            ws.arrange("grid", page=page_id)
            time.sleep(0.5)

            # Matrix SVG / PDF / PNG vector verification
            mat_svg_bytes = Path(ws.capture(pane=mat_pane, format="svg", page=page_id)["path"]).read_bytes()
            mat_svg_txt = mat_svg_bytes.decode("utf-8")
            ET.fromstring(mat_svg_txt)
            assert "AI Anchor Loop" in mat_svg_txt
            assert "#38bdf8" in mat_svg_txt.lower()
            assert "📌 Pin" not in mat_svg_txt  # toolbar buttons marked data-capture="skip" never leak!

            mat_pdf_bytes = Path(ws.capture(pane=mat_pane, format="pdf", page=page_id)["path"]).read_bytes()
            assert mat_pdf_bytes.startswith(b"%PDF-") and len(mat_pdf_bytes) > 600

            mat_png_bytes = Path(ws.capture(pane=mat_pane, format="png", page=page_id)["path"]).read_bytes()
            img = PIL_Image.open(BytesIO(mat_png_bytes))
            img.load()
            assert img.width > 100 and img.height > 100

            # GenomeView (triangle MatrixRow + TrackRow) SVG vector verification
            gv_svg_txt = Path(ws.capture(pane=gv_pane, format="svg", page=page_id)["path"]).read_bytes().decode("utf-8")
            ET.fromstring(gv_svg_txt)
            assert "AI Anchor Loop" in gv_svg_txt
            assert "#38bdf8" in gv_svg_txt.lower()

            # SpatialView SVG vector verification
            sp_svg_txt = Path(ws.capture(pane=sp_pane, format="svg", page=page_id)["path"]).read_bytes().decode("utf-8")
            ET.fromstring(sp_svg_txt)
            assert "Human Tissue ROI" in sp_svg_txt

            # 3D Viewport SVG vector verification (spheres -> <circle>, loop link -> <path> with endpoints matching sphere centers!)
            v3d_svg_txt = Path(ws.capture(pane="P1", format="svg", page=page_id)["path"]).read_bytes().decode("utf-8")
            root_3d = ET.fromstring(v3d_svg_txt)
            assert "#38bdf8" in v3d_svg_txt.lower()
            circles_3d = [el for el in root_3d.iter() if el.tag.endswith("circle") and el.attrib.get("fill", "").lower() == "#38bdf8"]
            paths_3d = [el for el in root_3d.iter() if el.tag.endswith("path") and el.attrib.get("stroke", "").lower() == "#38bdf8"]
            assert len(circles_3d) == 2, "Expected two 3D vector <circle> anchors for AI Anchor Loop"
            assert len(paths_3d) == 1, "Expected 3D vector <path> connecting AI Anchor Loop anchors"
            c_centers_before = [(float(c.attrib["cx"]), float(c.attrib["cy"])) for c in circles_3d]
            # Verify `<path d="M x1 y1 L x2 y2">` endpoints match the two `<circle>` centers!
            d_nums = [float(tok) for tok in paths_3d[0].attrib["d"].replace("M", " ").replace("L", " ").split()]
            assert len(d_nums) >= 4
            p_start, p_end = (d_nums[0], d_nums[1]), (d_nums[2], d_nums[3])
            c0, c1 = c_centers_before[0], c_centers_before[1]
            assert (
                (
                    abs(p_start[0] - c0[0]) < 1.5
                    and abs(p_start[1] - c0[1]) < 1.5
                    and abs(p_end[0] - c1[0]) < 1.5
                    and abs(p_end[1] - c1[1]) < 1.5
                )
                or (
                    abs(p_start[0] - c1[0]) < 1.5
                    and abs(p_start[1] - c1[1]) < 1.5
                    and abs(p_end[0] - c0[0]) < 1.5
                    and abs(p_end[1] - c0[1]) < 1.5
                )
            )

            # Verify Matrix SVG vector coordinates shift vertically when panning MatrixView (`yOff != 0`)!
            mat_root_1 = ET.fromstring(mat_svg_txt)
            mat_rects_1 = [float(el.attrib["y"]) for el in mat_root_1.iter() if el.tag.endswith("rect") and el.attrib.get("stroke", "").lower() == "#38bdf8"]
            assert mat_rects_1
            mbox_now = page.locator(f"{mat_sel} canvas").first.bounding_box()
            assert mbox_now is not None
            page.mouse.move(mbox_now["x"] + 150, mbox_now["y"] + 150)
            page.mouse.down()
            page.mouse.move(mbox_now["x"] + 150, mbox_now["y"] + 195, steps=4)
            page.mouse.up()
            time.sleep(0.15)
            mat_svg_panned = Path(ws.capture(pane=mat_pane, format="svg", page=page_id)["path"]).read_bytes().decode("utf-8")
            mat_rects_2 = [float(el.attrib["y"]) for el in ET.fromstring(mat_svg_panned).iter() if el.tag.endswith("rect") and el.attrib.get("stroke", "").lower() == "#38bdf8"]
            assert mat_rects_2 and mat_rects_2[0] != mat_rects_1[0], "Expected Matrix annotation vector <rect> y-coord to follow vertical pan (yOff)"

            assert not errs
            browser.close()
    finally:
        srv.should_exit = True
        th.join(20)


# ---------------------------------------------------------------------------
# Test 4 (Gate 4): Real `kim2020_scihic.chromdata.zarr` Human-AI Co-Driving Workflow
# ---------------------------------------------------------------------------
@pytest.mark.skipif(not KIM2020_ZARR.exists(), reason="kim2020_scihic.chromdata.zarr cache not present")
def test_e2e_kim2020_real_dataset_human_ai_codriving_workflow():
    before_snap = _snapshot_tree(KIM2020_ZARR)
    store = DatasetStore()
    ds = store.load(KIM2020_ZARR)
    base, srv, th = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = _launch_browser(p)
            page = browser.new_page(viewport={"width": 1360, "height": 880})
            try:
                errs: list[str] = []
                _attach_error_logs(page, errs)
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_selector(".pane-body", timeout=20000)

                ws = ubc.connect(base, timeout=20)
                page_id = _wait_for_pages(ws, 1)[0]["page"]
                desc = _wait_for_dataset_ready(ws, page=page_id, timeout=20.0)
                assert desc["dataset"]["n_cells"] == 1931

                # Step 1: AI computes a single-cell score over real Kim2020 cells and pushes ephemeral overlay
                cells_resp = requests.get(f"{base}/api/datasets/{ds.id}/cells", params={"offset": 0, "limit": 2000}, timeout=10).json()
                cell_ids = [c["cell_id"] for c in cells_resp["cells"]]
                assert len(cell_ids) == 1931
                scores = pd.Series(np.linspace(0.0, 1.0, len(cell_ids)), index=cell_ids)
                ws.push_overlay("cell_field", "ai_subpop_score", scores, label="AI Subpopulation Score", page=page_id)
                ws.refresh_dataset(page=page_id)

                # Wait for browser cell list to finish loading so QC preview evaluates all 1,931 cells
                _wait_until(
                    lambda: page.evaluate("() => window.__uchrom_cells_loaded ?? true")
                    and len(requests.get(f"{base}/api/datasets/{ds.id}/cell_values", params={"field": "ai_subpop_score"}, timeout=5).json()["values"]) == 1931
                )

                # Step 2: AI pauses at Interactive QC Gate; researcher tunes threshold to 0.75 & approves
                qc_res: dict = {}

                def _qc_step():
                    try:
                        qc_res["out"] = ws.request_qc_gate(
                            [
                                {
                                    "key": "cutoff",
                                    "label": "Subpopulation Score Cutoff",
                                    "kind": "slider",
                                    "min": 0.0,
                                    "max": 1.0,
                                    "step": 0.05,
                                    "default": 0.5,
                                    "preview_field": "ai_subpop_score",
                                    "preview_op": ">=",
                                }
                            ],
                            title="Select high-scoring Kim2020 subpopulation",
                            timeout=25.0,
                            page=page_id,
                        )
                    except Exception as exc:
                        qc_res["err"] = repr(exc)

                qc_th = threading.Thread(target=_qc_step, daemon=True)
                qc_th.start()
                page.wait_for_selector(".triage-dock .qc-slider-wrap input[type='range']", timeout=15000)
                _wait_until(lambda: "/ 1931 cells match" in page.locator(".triage-dock").inner_text(), timeout=15.0)

                page.eval_on_selector(
                    ".triage-dock .qc-slider-wrap input[type='range']",
                    """(el) => {
                        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                        setter.call(el, '0.75');
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                        el.dispatchEvent(new Event('change', { bubbles: true }));
                    }""",
                )
                page.locator(".triage-dock .triage-submit").click()
                qc_th.join(20)
                assert not qc_th.is_alive(), "QC gate thread did not finish within 20s"
                assert "err" not in qc_res, qc_res.get("err")
                page.wait_for_selector(".triage-dock", state="detached", timeout=10000)
                cutoff = qc_res["out"]["result"]["values"]["cutoff"]
                assert cutoff == pytest.approx(0.75)

                # Step 3: AI injects differential matrix overlay on chr1 (20Mb..30Mb at 500kb = 20 bins) & opens Matrix pane
                starts = np.arange(20_000_000, 30_000_000, 500_000, dtype=np.int64)
                ends = starts + 500_000
                n_bins = len(starts)
                diff_mat = np.zeros((n_bins, n_bins), dtype=np.float32)
                diff_mat[2:4, 12:14] = 2.8  # focal candidate loop 1 (21..22Mb x 26..27Mb)
                diff_mat[12:14, 2:4] = 2.8
                diff_mat[6, :] = -1.2       # stripe artifact candidate 2
                ws.push_overlay(
                    "matrix",
                    "ai_kim_diff",
                    diff_mat,
                    chrom="chr1",
                    starts=starts.tolist(),
                    ends=ends.tolist(),
                    value="diff",
                    label="AI Subpop Diff (chr1)",
                    page=page_id,
                )
                ws.refresh_dataset(page=page_id)
                mat_pane = ws.open_view("matrix", source="ai_kim_diff", page=page_id)["pane"]
                ws.set_locus("chr1", start=20_000_000, end=30_000_000, page=page_id)

                # Step 4: AI pauses at Visual Triage Queue; researcher accepts Loop 1 ('y') and rejects Stripe ('n')
                candidates = [
                    {
                        "id": "kim_loop_1",
                        "label": "chr1:21-22Mb × 26-27Mb focal loop",
                        "chrom": "chr1",
                        "start": 21_000_000,
                        "end": 22_000_000,
                        "chrom2": "chr1",
                        "start2": 26_000_000,
                        "end2": 27_000_000,
                        "score": 2.8,
                    },
                    {
                        "id": "kim_stripe_2",
                        "label": "chr1:23Mb depleted stripe",
                        "chrom": "chr1",
                        "start": 23_000_000,
                        "end": 23_500_000,
                        "score": -1.2,
                    },
                ]
                tr_res: dict = {}

                def _triage_step():
                    try:
                        tr_res["out"] = ws.request_triage(candidates, title="Verify Kim2020 differential loops", timeout=25.0, page=page_id)
                    except Exception as exc:
                        tr_res["err"] = repr(exc)

                tr_th = threading.Thread(target=_triage_step, daemon=True)
                tr_th.start()
                page.get_by_role("region", name="Verify Kim2020 differential loops").wait_for(timeout=10000)
                page.keyboard.press("y")
                _wait_until(lambda: "2 / 2" in page.locator(".triage-dock .triage-item-title").inner_text())
                page.keyboard.press("n")
                _wait_until(lambda: "✓ 1 · ✕ 1" in page.locator(".triage-dock").inner_text())
                page.locator(".triage-dock .triage-submit").click()
                tr_th.join(20)
                assert not tr_th.is_alive(), "Triage thread did not finish within 20s"
                assert "err" not in tr_res, tr_res.get("err")
                page.wait_for_selector(".triage-dock", state="detached", timeout=10000)
                assert tr_res["out"]["result"]["accepted_ids"] == ["kim_loop_1"]
                assert tr_res["out"]["result"]["rejected_ids"] == ["kim_stripe_2"]

                # Step 5: AI pins the accepted loop onto the workspace & exports publication-ready SVG
                ws.annotate(
                    "Confirmed Kim2020 Loop",
                    chrom="chr1",
                    start=21_000_000,
                    end=22_000_000,
                    chrom2="chr1",
                    start2=26_000_000,
                    end2=27_000_000,
                    focus=True,
                    page=page_id,
                )
                time.sleep(0.4)
                svg_txt = Path(ws.capture(pane=mat_pane, format="svg", page=page_id)["path"]).read_bytes().decode("utf-8")
                ET.fromstring(svg_txt)
                assert "Confirmed Kim2020 Loop" in svg_txt

                assert not errs
            finally:
                page.close()
                browser.close()
    finally:
        srv.should_exit = True
        th.join(20)
    del ds, store

    # Hard immutability check: zero bytes, mtimes, or files modified inside kim2020_scihic.chromdata.zarr!
    after_snap = _snapshot_tree(KIM2020_ZARR)
    assert after_snap == before_snap
