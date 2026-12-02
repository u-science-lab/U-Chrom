"""Chromium workflows for the Stage 3 cross-scale workbench."""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("requests")
playwright_sync = pytest.importorskip("playwright.sync_api")
cooler = pytest.importorskip("cooler")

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
    candidates = [
        root / "kim2020_scihic.chromdata.zarr",
        root / "kim2020_scihic" / "kim2020_scihic.chromdata.zarr",
    ]
    if root.exists():
        candidates.extend(root.glob("**/kim2020_scihic.chromdata.zarr"))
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


def _launch_browser(playwright):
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
        return playwright.chromium.launch(**kwargs)
    except playwright_sync.Error:
        executable = _find_chromium_executable()
        if not executable:
            raise
        args = kwargs["args"]
        if sys.platform == "darwin":
            # The cached macOS browser can run without Mach port registration for child processes.
            args = ["--single-process", "--enable-webgl", "--ignore-gpu-blocklist"]
        return playwright.chromium.launch(headless=True, executable_path=executable, args=args)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_server(store: DatasetStore):
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_app(store, atlas=""), host="127.0.0.1", port=port, log_level="warning", timeout_graceful_shutdown=15)
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            if requests.get(f"{base}/api/health", timeout=0.5).ok:
                return base, server, thread
        except requests.RequestException:
            time.sleep(0.05)
    raise AssertionError("U-Chrom server did not become ready")


def _make_multimodal_workbench_store(tmp_path: Path) -> Path:
    """Build six cells with 3D, tissue, UMAP, tracks, and a contact map."""
    cell_ids = [f"c{i}" for i in range(1, 7)]
    starts = [0, 100_000, 200_000, 300_000]
    spots = pd.DataFrame(
        {
            "chrom": ["chr1"] * (len(cell_ids) * len(starts)),
            "start": starts * len(cell_ids),
            "end": [value + 100_000 for value in starts] * len(cell_ids),
            "trace_id": [f"t{i}" for i in range(1, 7) for _ in starts],
            "cell_id": [cell for cell in cell_ids for _ in starts],
        }
    )
    base = np.array([[0.0, 0.0, 0.0], [1.0, 0.3, 0.2], [1.8, -0.2, 0.7], [2.5, 0.4, 1.1]])
    coords = np.vstack([base * (1.0 + i * 0.12) + [i * 0.4, i * 0.2, 0.0] for i in range(6)])
    cells = pd.DataFrame(
        {
            "cell_type": ["A", "A", "B", "B", "C", "C"],
            "qc_score": [0.25, 0.45, 0.60, 0.72, 0.86, 0.95],
        },
        index=pd.Index(cell_ids, name="cell_id"),
    )
    cd = ChromData(
        coords,
        spots,
        cells=cells,
        cellm={"umap": np.array([[0.1, 0.2, 0.3], [0.4, 0.1, 0.5], [0.8, 0.6, 0.2], [1.0, 0.8, 0.7], [1.3, 1.1, 0.9], [1.6, 1.4, 1.2]])},
        spot_tracks=pd.DataFrame({"signal": np.linspace(1.0, 6.0, len(spots))}),
        uns={"xyz_unit": "um", "genome_assembly": "fixture"},
    )
    cd.set_cell_positions(
        np.array([[100.0, 120.0], [180.0, 160.0], [260.0, 210.0], [340.0, 270.0], [420.0, 330.0], [500.0, 390.0]]),
        key="spatial",
        unit="px",
        frame="tissue",
        y_axis="down",
    )

    contact_path = tmp_path / "fixture_contacts.cool"
    bins = pd.DataFrame({"chrom": ["chr1"] * 4, "start": starts, "end": [value + 100_000 for value in starts]})
    pixels = pd.DataFrame(
        {
            "bin1_id": [0, 0, 0, 1, 1, 2],
            "bin2_id": [0, 1, 2, 1, 3, 3],
            "count": [12, 8, 4, 10, 5, 3],
        }
    )
    cooler.create_cooler(str(contact_path), bins, pixels, ordered=True)
    cd.link_cool(contact_path, key="contacts", label="Fixture contacts")
    store_path = tmp_path / "multimodal.chromdata.zarr"
    cd.write(store_path, embed=True)
    return store_path


def _snapshot_tree(root: Path) -> dict[str, tuple[int, int, str]]:
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            stat = path.stat()
            with path.open("rb") as infile:
                digest = hashlib.file_digest(infile, "sha256").hexdigest()
            result[path.relative_to(root).as_posix()] = (stat.st_size, stat.st_mtime_ns, digest)
    return result


def _wait_until(predicate, timeout: float = 15.0, step: float = 0.05):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(step)
    raise AssertionError(f"condition timed out after {timeout}s, last={last!r}")


def _wait_for_pages(ws: ubc.Workspace, count: int) -> list[dict]:
    def ready():
        pages = ws.pages()
        return pages if len(pages) >= count else None

    return _wait_until(ready, timeout=30.0)


def _wait_for_dataset(ws: ubc.Workspace, page: str) -> dict:
    def ready():
        try:
            description = ws.describe(page=page)
            return description if description.get("dataset") else None
        except ubc.BrowserError:
            return None

    return _wait_until(ready, timeout=30.0)


def _attach_errors(page, errors: list[str]) -> None:
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def report_console(message):
        if message.type == "error" and "favicon" not in message.text and "https://example.invalid" not in message.text:
            errors.append(message.text)

    page.on("console", report_console)


def _approve_candidate(page, ws, page_id, dataset_id, candidate, title):
    with ThreadPoolExecutor(max_workers=1) as executor:
        request = executor.submit(
            ws.request_triage, [candidate], title=title, page=page_id,
            dataset_id=dataset_id, wait=True, timeout=20,
        )
        dock = page.get_by_role("region", name=title)
        submit = dock.get_by_role("button", name="Submit Review")
        submit.focus(timeout=10_000)
        page.keyboard.press("y")
        submit.press("Enter")
        result = request.result(timeout=10)
        assert result["status"] == "resolved"
        assert result["result"]["accepted_ids"] == [candidate["id"]]
        dock.wait_for(state="detached")


def test_workflow_b1_workbench_slider_vega_candidate_triage_and_svg_capture(tmp_path):
    store = DatasetStore()
    store_path = _make_multimodal_workbench_store(tmp_path)
    store.load(store_path)
    base, server, thread = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            errors: list[str] = []
            _attach_errors(page, errors)
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector("#root .app", timeout=30_000)
            ws = ubc.connect(base, timeout=20)
            page_id = _wait_for_pages(ws, 1)[0]["page"]
            description = _wait_for_dataset(ws, page_id)
            dataset_id = description["dataset"]["id"]
            assert description["dataset"]["n_cells"] == 6
            assert "umap" in description["dataset"]["embeddings"]
            assert "signal" in description["dataset"]["tracks"]
            ws.arrange(layout="tabs", page=page_id)

            group = ws.select_cells(["c1", "c2", "c3"], page=page_id)["group"]
            ws.focus(group=group, page=page_id)
            ws.push_overlay(
                "matrix",
                "delta_d",
                np.array([[0.0, 1.0, 0.3, 0.1], [1.0, 0.0, 0.8, 0.2], [0.3, 0.8, 0.0, 0.9], [0.1, 0.2, 0.9, 0.0]]),
                dataset_id=dataset_id,
                page=page_id,
                chrom="chr1",
                starts=[0, 100_000, 200_000, 300_000],
                ends=[100_000, 200_000, 300_000, 400_000],
                label="ΔD",
            )
            ws.push_overlay(
                "cell_field",
                "derived_qc",
                {cell: value for cell, value in zip(["c1", "c2", "c3", "c4", "c5", "c6"], [0.2, 0.4, 0.6, 0.7, 0.85, 0.95])},
                dataset_id=dataset_id,
                page=page_id,
                label="Derived QC",
            )
            with page.expect_response(lambda response: "/contacts/delta_d?" in response.url) as matrix:
                ws.open_view("matrix", source="delta_d", cells=group, page=page_id)
            assert matrix.value.ok
            with page.expect_response(lambda response: "/stats/rg?" in response.url) as rg:
                ws.open_view("stats", stats="rg", chrom_scope="window", rg_unit="cell", cells=group, page=page_id)
            assert rg.value.ok and rg.value.json()["rg"]
            with page.expect_response(lambda response: "/stats/ps?" in response.url) as ps:
                ws.open_view("stats", stats="ps", chrom_scope="window", source="contacts", page=page_id)
            assert ps.value.ok and ps.value.json()["sep_bp"]
            candidate = {"id": "candidate-1", "label": "Candidate 1", "chrom": "chr1",
                         "start": 200_000, "end": 300_000, "cells": ["c4", "c5"], "metrics": {"score": 0.91}}
            workbench = ws.open_workbench(
                {
                    "title": "Candidate Workbench",
                    "subtitle": "Cross-scale candidate triage",
                    "metrics": [{"label": "Cells", "value": 3, "unit": "selected"}, {"label": "ΔD", "value": 0.42}],
                    "controls": [{"key": "min_delta", "label": "Minimum delta D", "kind": "slider", "min": 0.0, "max": 1.0, "step": 0.1, "default": 0.3, "previewField": "derived_qc", "previewOp": ">="}],
                    "plot": {
                        "kind": "vega-lite",
                        "title": "Candidate scores",
                        "data": {"values": [{"x": 0.1, "y": 0.2}, {"x": 0.4, "y": 0.5}, {"x": 0.8, "y": 0.9}]},
                        "transform": [{"filter": "datum.y >= workbench_min_delta"}],
                        "mark": "point",
                        "encoding": {"x": {"field": "x", "type": "quantitative"}, "y": {"field": "y", "type": "quantitative"}},
                    },
                    "candidates": [candidate],
                    "actions": [{"id": "send_to_triage", "label": "Send to triage", "variant": "primary"}],
                },
                page=page_id,
            )["pane"]
            pane_selector = f'.pane-body[data-pane="{workbench}"]'
            pane = page.locator(pane_selector)
            expect = playwright_sync.expect
            plot = pane.locator(".custom-vega-mount svg")
            points = plot.locator(".mark-symbol.role-mark path")
            expect(points).to_have_count(2, timeout=15_000)
            mounted_svg = plot.element_handle()
            assert mounted_svg is not None
            slider = pane.get_by_role("slider", name="Minimum delta D")
            expect(slider).to_have_attribute("data-capture", "skip")
            slider.fill("0.8")
            assert ws.get_custom_state(pane=workbench, page=page_id)["state"] == {"min_delta": 0.8}
            _wait_until(lambda: ws.state(page=page_id)["state"]["custom_state"].get(workbench) == {"min_delta": 0.8})
            expect(points).to_have_count(1)
            assert mounted_svg.evaluate("svg => svg.isConnected")
            expect(pane.locator(".workbench-preview")).to_have_text("2 cells match")
            # Re-push overlay through MCP (auto-refreshes dataset and invalidates loader cache).
            from uchrom_browser.mcp import McpServer
            mcp = McpServer(url=base, timeout=5)
            mcp._overlay_request("push", {
                "kind": "cell_field", "key": "derived_qc", "label": "Derived QC",
                "cell_ids": ["c1", "c2", "c3", "c4", "c5", "c6"],
                "values": [0.9, 0.9, 0.9, 0.9, 0.9, 0.9],
            }, page_id)
            expect(pane.locator(".workbench-preview")).to_have_text("6 cells match", timeout=10_000)
            ws.push_overlay(
                "cell_field", "derived_qc",
                {cell: value for cell, value in zip(["c1", "c2", "c3", "c4", "c5", "c6"], [0.2, 0.4, 0.6, 0.7, 0.85, 0.95])},
                dataset_id=dataset_id, page=page_id, label="Derived QC",
            )
            expect(pane.locator(".workbench-preview")).to_have_text("2 cells match", timeout=10_000)
            expect(pane.locator(".error")).to_have_count(0)

            pane.get_by_role("row", name="Candidate 1", exact=False).click()
            assert ws.describe(page=page_id)["locus"] == {"chrom": "chr1", "start": 165_000, "end": 335_000}
            _wait_until(lambda: ws.selected_cells(page=page_id) == ["c4", "c5"])
            pin = pane.get_by_role("button", name="Pin Candidate 1")
            expect(pin).to_have_attribute("data-capture", "skip")
            assert ws.annotations(author="user", page=page_id) == []
            pin.click()
            annotation, = ws.annotations(author="user", page=page_id)
            assert (annotation["label"], annotation["kind"], annotation["cells"]) == ("Candidate 1", "locus", ["c4", "c5"])

            action = pane.get_by_role("button", name="Send to triage")
            expect(action).to_have_attribute("data-capture", "skip")
            capture = ws.capture(pane=workbench, path=str(tmp_path / "workbench.svg"), format="svg",
                                 include_diagnostics=True, page=page_id)
            root = ET.fromstring(Path(capture["path"]).read_bytes())
            svg_text = ["".join(node.itertext()).strip() for node in root.findall(".//{*}text")]
            assert {"Cells", "Minimum delta D", "0.8", "2 cells match"} <= set(svg_text)
            point, = root.findall(".//{*}path[@aria-roledescription='point']")
            assert point.get("d") and point.get("aria-label") == "x: 0.8; y: 0.9"
            assert not any(node.tag.rsplit("}", 1)[-1] in {"button", "input", "select", "textarea"} for node in root.iter())
            assert "Send to triage" not in svg_text and "📌" not in svg_text
            assert capture["diagnostics"]["type"] == "custom"

            after_seq = ws.poll_ui_events(page=page_id)["next_seq"]
            with ThreadPoolExecutor(max_workers=1) as executor:
                waiting = executor.submit(ws.wait_ui_event, after_seq=after_seq, timeout=10, page=page_id)
                action.click(timeout=5_000)
                event, = waiting.result(timeout=3)["events"]
            assert (event["name"], event["action_id"]) == ("uchrom.ui.action", "send_to_triage")
            assert (event["page"], event["pane"], event["dataset_id"]) == (page_id, workbench, dataset_id)
            assert event["custom_state"] == {"min_delta": 0.8}
            assert event["payload"]["selection_count"] == 2
            _approve_candidate(page, ws, page_id, dataset_id, candidate, "Review workbench candidate")
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)


def test_workflow_b2_spatial_pin_sandbox_sdk_csp_and_twotab_isolation(tmp_path):
    store = DatasetStore()
    (tmp_path / "tab_a").mkdir(exist_ok=True)
    (tmp_path / "tab_b").mkdir(exist_ok=True)
    path_a = _make_multimodal_workbench_store(tmp_path / "tab_a").rename(tmp_path / "tab_a_ds.chromdata.zarr")
    path_b = _make_multimodal_workbench_store(tmp_path / "tab_b").rename(tmp_path / "tab_b_ds.chromdata.zarr")
    ds_a = store.load(path_a)
    ds_b = store.load(path_b)
    base, server, thread = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            context = browser.new_context(viewport={"width": 1400, "height": 900})
            tab_a = context.new_page()
            errors: list[str] = []
            _attach_errors(tab_a, errors)
            tab_a.goto(base, wait_until="domcontentloaded")
            tab_a.wait_for_selector("#root .app", timeout=30_000)
            ws = ubc.connect(base, timeout=20)
            tab_a_id = _wait_for_pages(ws, 1)[0]["page"]
            _wait_for_dataset(ws, tab_a_id)
            tab_a.locator("button.ds-switch").click()
            tab_a.get_by_role("menuitemradio", name="tab_a_ds", exact=False).click()
            _wait_until(lambda: ws.state(page=tab_a_id)["state"]["dataset"]["id"] == ds_a.id)

            tab_b = context.new_page()
            _attach_errors(tab_b, errors)
            tab_b.goto(base, wait_until="domcontentloaded")
            tab_b.wait_for_selector("#root .app", timeout=30_000)
            tab_b_id = next(item["page"] for item in _wait_for_pages(ws, 2) if item["page"] != tab_a_id)
            _wait_for_dataset(ws, tab_b_id)
            tab_b.locator("button.ds-switch").click()
            tab_b.get_by_role("menuitemradio", name="tab_b_ds", exact=False).click()
            _wait_until(lambda: ws.state(page=tab_b_id)["state"]["dataset"]["id"] == ds_b.id)
            state_b_before = ws.state(page=tab_b_id)
            ds_a_id = ds_a.id
            assert ds_a_id != ds_b.id

            spatial_pane = ws.open_view("spatial", spatial="spatial", page=tab_a_id)["pane"]
            spatial = tab_a.locator(f'.pane-body[data-pane="{spatial_pane}"]')
            spatial.wait_for()
            spatial.locator(".embedding-view canvas").first.wait_for()
            spatial.get_by_role("button", name="Pin annotation").click()
            box = spatial.locator(".embedding-view canvas").first.bounding_box()
            assert box is not None
            tab_a.mouse.move(box["x"] + box["width"] * 0.2, box["y"] + box["height"] * 0.2)
            tab_a.mouse.down()
            tab_a.mouse.move(box["x"] + box["width"] * 0.75, box["y"] + box["height"] * 0.75, steps=6)
            tab_a.mouse.up()
            spatial.get_by_placeholder("Annotation label…").fill("Tissue ROI")
            spatial.get_by_role("button", name="Save", exact=True).click()
            pin, = ws.annotations(author="user", page=tab_a_id)
            assert (pin["kind"], pin["label"]) == ("spatial_box", "Tissue ROI")
            assert pin["space"].startswith("spatial:spatial:")
            assert pin["x"] < pin["x2"] and pin["y"] < pin["y2"]

            sandbox_html = """<!-- <head><title>spoof</title></head> -->
              <button id="exercise">Review ROI</button>
              <script>
                const ui = window.uchrom;
                window.initial = ui.getState();
                document.querySelector('#exercise').onclick = () => {
                  const unsubscribe = ui.onState((state) => {
                    if (state.customState.reviewed !== true) return;
                    unsubscribe();
                    ui.emit('uchrom.ui.roi_reviewed', {pin: state.annotations[0].label});
                  });
                  window.addEventListener('securitypolicyviolation', (event) => {
                    if (event.blockedURI === 'https://example.invalid/') {
                      window.violation = event.effectiveDirective;
                    }
                  });
                  fetch('https://example.invalid').then(
                    () => { window.fetchResult = 'allowed'; },
                    () => { window.fetchResult = 'blocked'; },
                  );
                  parent.postMessage({source: 'uchrom-sandbox', type: 'set_state',
                    datasetId: 'ds_FORGED', payload: {unexpectedDataset: true}}, '*');
                  parent.postMessage({source: 'uchrom-sandbox', type: 'set_state',
                    paneId: 'P999', payload: {unexpectedPane: true}}, '*');
                  ui.setState({reviewed: true});
                };
              </script>
            """
            sandbox_pane = ws.open_custom_view(
                {"kind": "sandbox_html", "title": "Sandbox", "html": sandbox_html}, page=tab_a_id,
            )["pane"]
            iframe = tab_a.locator(f'.pane-body[data-pane="{sandbox_pane}"] iframe')
            ready = iframe.content_frame.get_by_role("button", name="Review ROI")
            ready.wait_for()
            assert iframe.get_attribute("sandbox") == "allow-scripts"
            initial = ready.evaluate("() => window.initial")
            assert initial["datasetId"] == ds_a_id
            assert initial["paneId"] == sandbox_pane
            assert [annotation["id"] for annotation in initial["annotations"]] == [pin["id"]]
            state_a_before = ws.state(page=tab_a_id)["state"]
            cursor = ws.poll_ui_events(page=tab_a_id)["next_seq"]
            stream_ready = threading.Event()

            def collect_events():
                events = []
                state_updated = False
                custom_received = False
                for event in ws.subscribe(page=tab_a_id, timeout=10):
                    patched = event.pop("patched_state", {})
                    events.append(event)
                    if event["type"] == "STATE_SNAPSHOT":
                        assert event["snapshot"]["page"] == tab_a_id
                        stream_ready.set()
                    if event["type"] == "STATE_DELTA":
                        state_updated |= patched["custom_state"].get(sandbox_pane) == {"reviewed": True}
                    if event["type"] == "CUSTOM":
                        custom_received |= event.get("name") == "uchrom.ui.roi_reviewed"
                    if state_updated and custom_received:
                        return events
                raise AssertionError("AG-UI stream ended before the state update and UI event")

            with ThreadPoolExecutor(max_workers=2) as executor:
                stream = executor.submit(collect_events)
                assert stream_ready.wait(5)
                waiting = executor.submit(ws.wait_ui_event, after_seq=cursor, timeout=8, page=tab_a_id)
                ready.click(timeout=5_000)
                event, = waiting.result(timeout=10)["events"]
                events = stream.result(timeout=10)
            assert (event["name"], event["page"], event["pane"]) == ("uchrom.ui.roi_reviewed", tab_a_id, sandbox_pane)
            assert event["payload"] == {"pin": "Tissue ROI"}
            assert ws.poll_ui_events(after_seq=cursor, page=tab_a_id)["events"] == [event]
            assert [item["value"] for item in events if item.get("name") == event["name"]] == [event]
            _verify_agui_events(events)

            _wait_until(lambda: ready.evaluate("() => window.fetchResult === 'blocked' && window.violation === 'connect-src'"))
            assert ws.get_custom_state(pane=sandbox_pane, page=tab_a_id)["state"] == {"reviewed": True}
            state_a_after = ws.state(page=tab_a_id)["state"]
            expected_a = {**state_a_before, "revision": state_a_after["revision"],
                          "custom_state": {**state_a_before["custom_state"], sandbox_pane: {"reviewed": True}}}
            assert state_a_after == expected_a
            assert ws.state(page=tab_b_id) == state_b_before
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(5)


def _verify_agui_events(events):
    from ag_ui.core import Event
    from pydantic import TypeAdapter

    adapter = TypeAdapter(Event)
    for event in events:
        adapter.validate_python(event)

    node = shutil.which("node")
    frontend = Path(__file__).resolve().parents[1] / "uchrom_browser" / "frontend"
    if node is None or not (frontend / "node_modules" / "@ag-ui" / "client").is_dir():
        return
    script = """
        import fs from 'node:fs';
        import { from, lastValueFrom, toArray } from 'rxjs';
        import { verifyEvents } from '@ag-ui/client';
        const events = JSON.parse(fs.readFileSync(0, 'utf8'));
        const verified = await lastValueFrom(from(events).pipe(verifyEvents(), toArray()));
        if (verified.length !== events.length) throw new Error('verifyEvents dropped events');
    """
    checked = subprocess.run([node, "--input-type=module", "-e", script], input=json.dumps(events),
                             text=True, capture_output=True, cwd=frontend, timeout=20)
    assert checked.returncode == 0, checked.stderr


@pytest.mark.skipif(not KIM2020_ZARR.is_dir(), reason="kim2020_scihic.chromdata.zarr is not available")
def test_stage3_kim2020_real_dataset_workbench_and_zero_disk_mutation():
    before = _snapshot_tree(KIM2020_ZARR)
    assert before
    store = DatasetStore()
    dataset = store.load(KIM2020_ZARR)
    base, server, thread = _start_server(store)
    try:
        with playwright_sync.sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            errors: list[str] = []
            _attach_errors(page, errors)
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector("#root .app", timeout=30_000)
            ws = ubc.connect(base, timeout=20)
            page_id = _wait_for_pages(ws, 1)[0]["page"]
            description = _wait_for_dataset(ws, page_id)
            assert description["dataset"]["n_cells"] == 1931
            ws.arrange(layout="tabs", page=page_id)
            ws.set_locus("chr1", start=20_000_000, end=30_000_000, page=page_id)
            stats = ws.open_view("stats", stats="rg", chrom_scope="window", rg_unit="cell", page=page_id)["pane"]
            stats_view = next(view for view in ws.describe(page=page_id)["views"] if view["pane"] == stats)
            assert (stats_view["stats"], stats_view["chrom_scope"], stats_view["rg_unit"]) == ("rg", "window", "cell")

            counts = dataset.cd.cells["n_contacts"]
            derived = counts / counts.max()
            ws.push_overlay("cell_field", "relative_contact_depth", derived, label="Relative contact depth", page=page_id)
            assert any(field["name"] == "relative_contact_depth" and field["overlay"]
                       for field in ws.describe(page=page_id)["dataset"]["cell_fields"])
            candidate = {"id": "kim-candidate", "label": "Highest contact depth", "cell_id": str(derived.idxmax()),
                         "chrom": "chr1", "start": 21_000_000, "end": 22_000_000}
            workbench = ws.open_workbench(
                {"title": "Kim2020 Workbench", "metrics": [{"label": "Cells", "value": 1931}],
                 "candidates": [candidate]}, page=page_id,
            )["pane"]
            pane = page.locator(f'.pane-body[data-pane="{workbench}"]')
            pane.get_by_role("row", name="Highest contact depth", exact=False).click()
            focus = ws.describe(page=page_id)
            assert focus["focus"]["cell"] == candidate["cell_id"]
            assert focus["locus"] == {"chrom": "chr1", "start": 20_650_000, "end": 22_350_000}
            _approve_candidate(page, ws, page_id, dataset.id, candidate, "Review Kim2020 candidate")
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(20)
    del dataset, store
    assert _snapshot_tree(KIM2020_ZARR) == before
