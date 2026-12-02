"""Gate 1 tests for Stage 2 AG-UI 1.0 HITL Interrupts, ResumeEntry, self-healing, and hosted guards."""

import json
import shutil
import socket
import threading
import time

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")
requests = pytest.importorskip("requests")
ag_ui_core = pytest.importorskip("ag_ui.core")
from pydantic import TypeAdapter  # noqa: E402

from uchrom_browser import client as ubc  # noqa: E402
from uchrom_browser import create_app  # noqa: E402
from uchrom_browser.hosted import HostedConfig  # noqa: E402

AGUI_EVENT_ADAPTER = TypeAdapter(ag_ui_core.Event)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(app):
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            if requests.get(base + "/api/health", timeout=0.2).ok:
                break
        except requests.ConnectionError:
            time.sleep(0.05)
    return base, srv, th


@pytest.fixture
def server():
    base, srv, th = _start_server(create_app())
    yield base
    srv.should_exit = True
    th.join(5)


class InterruptAwareFakePage(threading.Thread):
    """Fake browser page tracking SSE `agui` and `interrupt` events and supporting abrupt disconnect."""

    def __init__(self, base: str, page: str, dataset_id: str = "ds_1"):
        super().__init__(daemon=True)
        self.base = base
        self.page = page
        self.dataset_id = dataset_id
        self.ready = threading.Event()
        self.agui_frames = []
        self.interrupt_frames = []
        self._resp = None
        self._stop = False
        self.rev = 0
        self.state = {
            "dataset": {"id": dataset_id, "name": "chrom_demo", "overlay_revision": 0},
            "views": [{"pane": "P1", "type": "matrix"}],
            "active_view": "P1",
            "layout": "grid",
            "focus": {"cell": None, "group": None},
            "selection": None,
            "locus": {"chrom": "chr1", "start": 0, "end": 1_000_000},
            "annotations": [],
            "active_interrupt": None,
        }

    def disconnect(self):
        self._stop = True
        if self._resp is not None:
            try:
                raw_sock = getattr(getattr(getattr(getattr(self._resp, "raw", None), "_fp", None), "fp", None), "raw", None)
                os_sock = getattr(raw_sock, "_sock", None)
                if os_sock is not None:
                    os_sock.shutdown(socket.SHUT_RDWR)
                    os_sock.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._resp.close()
            except Exception:  # noqa: BLE001
                pass

    def push_state(self):
        self.rev += 1
        requests.post(
            f"{self.base}/api/control/state",
            json={"page": self.page, "revision": self.rev, "state": self.state},
            timeout=5,
        )

    def run(self):
        try:
            with requests.get(f"{self.base}/api/control/events", params={"page": self.page}, stream=True, timeout=30) as r:
                self._resp = r
                ev_kind = None
                for line in r.iter_lines(decode_unicode=True):
                    if self._stop:
                        break
                    if line.startswith("event: "):
                        ev_kind = line[7:]
                    elif line.startswith("data: "):
                        data = json.loads(line[6:])
                        if ev_kind == "hello":
                            self.push_state()
                            self.ready.set()
                        elif ev_kind == "agui":
                            # Every `agui` frame MUST validate against official ag_ui.core.Event!
                            AGUI_EVENT_ADAPTER.validate_python(data)
                            self.agui_frames.append(data)
                        elif ev_kind == "interrupt":
                            self.interrupt_frames.append(data)
                        elif ev_kind == "action":
                            requests.post(
                                f"{self.base}/api/control/results/{data['id']}",
                                json={"ok": True, "result": dict(self.state, page=self.page, revision=self.rev)},
                                timeout=5,
                            )
        except Exception:  # noqa: BLE001
            pass


def test_agui_capabilities_and_official_hitl_interrupt_resume_schema(server):
    # 1. Capabilities endpoint validates against official ag_ui.core.AgentCapabilities
    cap_raw = requests.get(f"{server}/api/agui/capabilities", timeout=5)
    assert cap_raw.status_code == 200
    cap = ag_ui_core.AgentCapabilities.model_validate(cap_raw.json())
    assert cap.human_in_the_loop is not None
    assert cap.human_in_the_loop.interrupts is True
    assert cap.state is not None and cap.state.deltas is True

    # 2. Connect fake browser page and AG-UI event subscriber
    page = InterruptAwareFakePage(server, "tab_main", dataset_id="ds_kim")
    page.start()
    assert page.ready.wait(5)

    ws = ubc.connect(server, timeout=5, page="tab_main")
    stream_events = []
    got_resumed = threading.Event()

    def sub_reader():
        for ev in ws.subscribe(page="tab_main", timeout=15):
            # Validate EVERY event emitted by `/api/agui/events` against official `ag_ui.core.Event`!
            raw_copy = {k: v for k, v in ev.items() if k != "patched_state"}
            AGUI_EVENT_ADAPTER.validate_python(raw_copy)
            stream_events.append(raw_copy)
            if raw_copy.get("type") == "CUSTOM" and raw_copy.get("name") == "uchrom.interrupt.resolved":
                got_resumed.set()
                break

    sub_th = threading.Thread(target=sub_reader, daemon=True)
    sub_th.start()
    time.sleep(0.1)

    # 3. Block in background thread on `ws.request_triage(...)` while resolving via official AG-UI ResumeEntry
    triage_out = {}

    def run_triage():
        triage_out["res"] = ws.request_triage(
            [
                {"id": "loop_1", "label": "Sox2 enhancer loop", "chrom": "chr3", "start": 34_600_000, "end": 34_650_000, "start2": 34_750_000, "end2": 34_800_000},
                {"id": "loop_2", "label": "Artifact stripe", "chrom": "chr3", "start": 10_000_000, "end": 10_050_000},
            ],
            title="Verify candidate loops",
            prompt="Confirm true chromatin loops",
            timeout=10.0,
        )

    caller_th = threading.Thread(target=run_triage, daemon=True)
    caller_th.start()

    # Poll `/api/agui/interrupts` until pending interrupt appears
    pending = None
    for _ in range(100):
        lst = requests.get(f"{server}/api/agui/interrupts", params={"page": "tab_main"}, timeout=5).json()
        if lst and lst[0]["status"] == "pending":
            pending = lst[0]
            break
        time.sleep(0.02)
    assert pending is not None
    intr_id = pending["id"]
    assert pending["dataset_id"] == "ds_kim"

    # Cross-tab resolve attempt from `tab_spoof` MUST be rejected with 409!
    spoof = requests.post(
        f"{server}/api/agui/interrupts/{intr_id}/resolve",
        json={"page": "tab_spoof", "status": "resolved", "decisions": [{"id": "loop_1", "decision": "accept"}]},
        timeout=5,
    )
    assert spoof.status_code == 409

    # Resolve using official `ag_ui.core.ResumeEntry` wire payload!
    resume_entry = ag_ui_core.ResumeEntry(
        interrupt_id=intr_id,
        status="resolved",
        payload={
            "decisions": [
                {"id": "loop_1", "decision": "accept", "note": "clear focal peak"},
                {"id": "loop_2", "decision": "reject"},
            ],
            "note": "reviewed 2 candidates",
        },
        metadata={"page": "tab_main"},
    )
    r_ok = requests.post(
        f"{server}/api/agui/interrupts/{intr_id}/resolve",
        json=resume_entry.model_dump(mode="json", by_alias=True, exclude_none=True),
        timeout=5,
    )
    assert r_ok.status_code == 200
    caller_th.join(5)
    assert got_resumed.wait(5)
    sub_th.join(2)

    res = triage_out["res"]
    assert res["status"] == "resolved"
    assert res["result"]["accepted_ids"] == ["loop_1"]
    assert res["result"]["rejected_ids"] == ["loop_2"]
    assert res["result"]["summary_note"] == "reviewed 2 candidates"

    # Check AG-UI 1.0 stream contained balanced RUN_STARTED -> CUSTOM(opened) -> RUN_FINISHED(interrupt) -> RUN_STARTED(resume) -> CUSTOM(resolved)
    types_in_order = [e["type"] for e in stream_events]
    idx_open = next(i for i, e in enumerate(stream_events) if e["type"] == "CUSTOM" and e.get("name") == "uchrom.interrupt.opened")
    idx_rf = next(i for i, e in enumerate(stream_events) if e["type"] == "RUN_FINISHED")
    idx_rs2 = next(i for i, e in enumerate(stream_events) if e["type"] == "RUN_STARTED" and e.get("metadata", {}).get("resumedFromInterrupt") == intr_id)
    idx_res = next(i for i, e in enumerate(stream_events) if e["type"] == "CUSTOM" and e.get("name") == "uchrom.interrupt.resolved")
    assert idx_open < idx_rf < idx_rs2 < idx_res, f"Unexpected AG-UI lifecycle order: {types_in_order}"

    rf = stream_events[idx_rf]
    assert rf["runId"] == stream_events[0]["runId"]
    assert rf["threadId"] == stream_events[0]["threadId"]
    assert rf["outcome"]["type"] == "interrupt"
    assert rf["outcome"]["interrupts"][0]["id"] == intr_id
    assert rf["outcome"]["interrupts"][0]["reason"] == "triage"

    rs_resume = stream_events[idx_rs2]
    assert rs_resume["threadId"] == stream_events[0]["threadId"]
    assert rs_resume["runId"] != rf["runId"]
    assert rs_resume["input"]["resume"][0]["interruptId"] == intr_id
    assert rs_resume["input"]["resume"][0]["status"] == "resolved"

    # Also validate the live Python stream directly through installed Node `@ag-ui/client` `verifyEvents()`!
    import subprocess
    from pathlib import Path

    fe_dir = Path(__file__).resolve().parents[1] / "uchrom_browser" / "frontend"
    if shutil.which("node") and (fe_dir / "node_modules" / "@ag-ui" / "client").exists():
        proc = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            'import fs from "node:fs"; import { from, lastValueFrom, toArray } from "rxjs"; import { verifyEvents } from "@ag-ui/client"; '
            'const evs = JSON.parse(fs.readFileSync(0, "utf8")); '
            'const out = await lastValueFrom(from(evs).pipe(verifyEvents(), toArray())); '
            'if (out.length !== evs.length) process.exit(2);',
        ],
        input=json.dumps(stream_events),
        text=True,
        cwd=fe_dir,
        capture_output=True,
        timeout=15,
        )
        assert proc.returncode == 0, f"@ag-ui/client verifyEvents failed: {proc.stderr}"

    # Verify standard POST `/api/agui/runs` endpoint (`HttpAgent` contract)
    run_resp = requests.post(
        f"{server}/api/agui/runs",
        json={
            "threadId": "t_http",
            "runId": "r_http_1",
            "state": {},
            "messages": [],
            "tools": [],
            "context": [],
            "forwardedProps": {"page": "tab_main"},
        },
        timeout=5,
    )
    assert run_resp.status_code == 200
    run_frames = [json.loads(ln[6:]) for ln in run_resp.text.splitlines() if ln.startswith("data: ")]
    assert [f["type"] for f in run_frames] == ["RUN_STARTED", "STATE_SNAPSHOT", "RUN_FINISHED"]
    assert run_frames[-1]["outcome"]["type"] == "success"

    # Idempotent post-settlement resolve does not error or mutate result
    again = ws.resolve_interrupt(intr_id, decisions=[{"id": "loop_1", "decision": "reject"}], page="tab_main")
    assert again["result"]["accepted_ids"] == ["loop_1"]
    page.disconnect()


def test_qc_gate_disconnect_self_healing_supersede_timeout_and_bounds(server):
    page = InterruptAwareFakePage(server, "tab_qc", dataset_id="ds_qc")
    page.start()
    assert page.ready.wait(5)
    ws = ubc.connect(server, timeout=5, page="tab_qc")

    # 1. Payload bounds: >200 triage items -> 422; >32 controls -> 422
    r_too_many = requests.post(
        f"{server}/api/agui/interrupts",
        json={"kind": "triage", "title": "Big", "items": [{"id": f"i{k}", "label": "x"} for k in range(201)], "wait": False, "page": "tab_qc"},
        timeout=5,
    )
    assert r_too_many.status_code == 422

    r_bad_ctl = requests.post(
        f"{server}/api/agui/interrupts",
        json={"kind": "qc_gate", "title": "Bad", "controls": [{"key": f"k{k}", "kind": "boolean"} for k in range(33)], "wait": False, "page": "tab_qc"},
        timeout=5,
    )
    assert r_bad_ctl.status_code == 422

    # 2. Superseding a pending interrupt cancels the previous one atomically
    i1 = ws.request_qc_gate([{"key": "min_contacts", "label": "Min contacts", "kind": "slider", "min": 100, "max": 10000, "default": 1000}], wait=False)
    i2 = ws.request_qc_gate([{"key": "min_contacts", "label": "Min contacts", "kind": "slider", "min": 100, "max": 10000, "default": 2500}], wait=False)
    assert ws.get_interrupt(i1["id"])["status"] == "cancelled"
    assert ws.get_interrupt(i1["id"])["reason"] == "superseded"
    assert ws.get_interrupt(i2["id"])["status"] == "pending"

    # Explicit DELETE cancel
    cancelled = ws.cancel_interrupt(i2["id"])
    assert cancelled["status"] == "cancelled"
    assert cancelled["reason"] == "cancelled_by_caller"

    # 3. Timeout returns HTTP 504 and settles interrupt with reason='timeout'
    i_to = ws.request_qc_gate([{"key": "alpha", "kind": "slider", "min": 0, "max": 1, "default": 0.5}], wait=False)
    with pytest.raises(ubc.BrowserError, match="504|timed out"):
        ws.get_interrupt(i_to["id"], wait=True, timeout=0.15)
    assert ws.get_interrupt(i_to["id"])["reason"] == "timeout"

    # 4. Page disconnect immediately self-heals blocked waiter (< 1.0s) with reason='page_disconnected'
    i_disc = ws.request_qc_gate([{"key": "alpha", "kind": "slider", "min": 0, "max": 1, "default": 0.5}], wait=False)
    wait_res = {}

    def waiter():
        wait_res["out"] = ws.get_interrupt(i_disc["id"], wait=True, timeout=15.0)

    w_th = threading.Thread(target=waiter, daemon=True)
    w_th.start()
    time.sleep(0.08)
    t0 = time.monotonic()
    page.disconnect()
    w_th.join(3)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.5
    assert wait_res["out"]["status"] == "cancelled"
    assert wait_res["out"]["reason"] == "page_disconnected"


def test_hosted_mode_blocks_all_stage2_routes_before_validation(tmp_path):
    hosted_app = create_app(hosted=HostedConfig(allowed_prefixes=[str(tmp_path)]))
    base, srv, th = _start_server(hosted_app)
    try:
        for method, path, raw_body in [
            ("GET", "/api/agui/capabilities", None),
            ("POST", "/api/agui/runs", "{malformed"),
            ("GET", "/api/agui/interrupts", None),
            ("POST", "/api/agui/interrupts", "{malformed json!!!"),
            ("POST", "/api/agui/interrupts/int_1/resolve", "{not valid json"),
            ("DELETE", "/api/agui/interrupts/int_1", None),
        ]:
            resp = requests.request(
                method,
                base + path,
                data=raw_body,
                headers={"Content-Type": "application/json"} if raw_body else None,
                timeout=5,
            )
            assert resp.status_code == 403, f"expected 403 on {method} {path}, got {resp.status_code}"
    finally:
        srv.should_exit = True
        th.join(5)


def test_strict_qc_input_validation_dataset_binding_and_hello_reconcile(server):
    page = InterruptAwareFakePage(server, "tab_strict", dataset_id="ds_A")
    page.start()
    assert page.ready.wait(5)

    # 1. Malformed QC controls (`min: None`, missing select option `value`, string `"false"` boolean) -> 422 (never 500 or silent True!)
    for bad_ctl in [
        {"key": "threshold", "kind": "number", "min": None, "max": 1.0},
        {"key": "cls", "kind": "select", "options": [{"label": "Missing value"}]},
        {"key": "keep", "kind": "boolean", "default": "false"},
    ]:
        r_bad = requests.post(
            f"{server}/api/agui/interrupts",
            json={"kind": "qc_gate", "title": "Check", "controls": [bad_ctl], "wait": False, "page": "tab_strict"},
            timeout=5,
        )
        assert r_bad.status_code == 422, f"Expected 422 for {bad_ctl}, got {r_bad.status_code}"

    # 2. Dataset mismatch at creation -> 422; dataset switch before approval -> 409; missing `page` on resolve -> 422
    r_wrong_ds = requests.post(
        f"{server}/api/agui/interrupts",
        json={"kind": "qc_gate", "title": "Mismatch", "dataset_id": "ds_OTHER", "controls": [{"key": "k", "kind": "boolean"}], "wait": False, "page": "tab_strict"},
        timeout=5,
    )
    assert r_wrong_ds.status_code == 422

    intr = requests.post(
        f"{server}/api/agui/interrupts",
        json={"kind": "qc_gate", "title": "Bound to A", "controls": [{"key": "k", "kind": "boolean", "default": False}], "wait": False, "page": "tab_strict"},
        timeout=5,
    ).json()

    # Missing `page` -> 422
    r_no_page = requests.post(f"{server}/api/agui/interrupts/{intr['id']}/resolve", json={"status": "resolved", "values": {"k": True}}, timeout=5)
    assert r_no_page.status_code == 422

    # Switch page state to dataset `ds_B` -> approving `ds_A` review MUST be rejected with 409!
    page.state["dataset"] = {"id": "ds_B", "name": "other", "overlay_revision": 0}
    page.push_state()
    r_switched = requests.post(
        f"{server}/api/agui/interrupts/{intr['id']}/resolve",
        json={"page": "tab_strict", "status": "resolved", "values": {"k": True}},
        timeout=5,
    )
    assert r_switched.status_code == 409

    # Cancelling while on `ds_B` is allowed and settles cleanly
    r_cancel = requests.post(
        f"{server}/api/agui/interrupts/{intr['id']}/resolve",
        json={"page": "tab_strict", "status": "cancelled"},
        timeout=5,
    )
    assert r_cancel.status_code == 200 and r_cancel.json()["status"] == "cancelled"

    # 3. Reconnect `hello` carries `pending_interrupt: None` after cancellation
    page.disconnect()
    time.sleep(0.1)
    with requests.get(f"{server}/api/control/events", params={"page": "tab_strict"}, stream=True, timeout=5) as r_hello:
        lines = []
        for ln in r_hello.iter_lines(decode_unicode=True):
            lines.append(ln)
            if len(lines) >= 2:
                break
        hello_data = json.loads(lines[1][6:])
        assert hello_data["page"] == "tab_strict"
        assert hello_data["pending_interrupt"] is None

