"""Stage 3 backend UI events, AG-UI ordering, MCP, CLI, and portability checks."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("fastapi")
requests = pytest.importorskip("requests")
from chromdata import ChromData  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from tests.test_mcp import FakeSSEPage, _call_tool, server  # noqa: E402,F401
from uchrom_browser.hosted import HostedConfig  # noqa: E402
from uchrom_browser.mcp import McpServer, PageConflictError  # noqa: E402
from uchrom_browser.server import create_app  # noqa: E402


def _make_dataset(tmp_path):
    spots = pd.DataFrame({"chrom": ["chr1"] * 4, "start": [0, 100, 200, 300],
                          "end": [100, 200, 300, 400], "trace_id": ["t0"] * 4,
                          "cell_id": ["c0", "c1", "c2", "c3"]})
    path = tmp_path / "tiny.chromdata.zarr"
    ChromData(np.arange(12, dtype=np.float32).reshape(4, 3), spots,
              cells=pd.DataFrame(index=["c0", "c1", "c2", "c3"])).write(path)
    return path


def _http_event(base, page="stage3", **values):
    body = {"page": page, "name": "uchrom.ui.action", "payload": {"ok": True}, **values}
    return requests.post(base + "/api/control/ui-events", json=body, timeout=5)


def test_ui_event_routes_validation_wait_disconnect_and_timeout(server):  # noqa: F811
    page = FakeSSEPage(server, lambda name, args: {}, "stage3")
    page.start()
    assert page.ready.wait(5)
    posted = _http_event(server, pane="P1", custom_state={"x": 2})
    assert posted.status_code == 200 and posted.json()["seq"] == 1
    assert requests.get(server + "/api/control/ui-events", params={"page": "stage3"}).json()["events"][0]["payload"] == {"ok": True}
    assert _http_event(server, name="bad name").status_code == 422
    assert _http_event(server, payload={"nested": [{"__proto__": {"x": 1}}]}).status_code == 422
    assert _http_event(server, payload={"long": "x" * 33000}).status_code == 413
    assert _http_event(server, custom_state={"ok_big": "a" * 40000}).status_code == 200
    assert _http_event(server, custom_state={"too_big": "a" * 66000}).status_code == 413

    # Same-page SSE reconnect keeps monotonic ui_seq cursors even if the old stream closed first.
    page.close()
    for _ in range(30):
        if all(item["page"] != "stage3" for item in requests.get(server + "/api/control/pages", timeout=5).json()):
            break
        time.sleep(0.05)
    else:
        raise AssertionError("old SSE stream did not disconnect before reconnect")
    reconnect_page = FakeSSEPage(server, lambda name, args: {}, "stage3")
    reconnect_page.start()
    assert reconnect_page.ready.wait(5)
    reposted = _http_event(server, payload={"after_reconnect": True})
    assert reposted.status_code == 200 and reposted.json()["seq"] == 3
    assert len(requests.get(server + "/api/control/ui-events", params={"page": "stage3", "after_seq": 2}, timeout=5).json()["events"]) == 1
    page = reconnect_page

    waiter = threading.Thread(target=lambda: requests.get(
        server + "/api/control/ui-events", params={"page": "stage3", "after_seq": 3, "wait": "true", "timeout": 2}, timeout=8
    ), daemon=True)
    waiter.start()
    time.sleep(0.1)
    assert _http_event(server, payload={"later": True}).status_code == 200
    waiter.join(5)
    timeout = requests.get(server + "/api/control/ui-events", params={
        "page": "stage3", "after_seq": 4, "wait": "true", "timeout": 0.05,
    }, timeout=3)
    assert timeout.status_code == 504, timeout.text

    disconnected = {}
    def wait_then_disconnect():
        disconnected["response"] = requests.get(server + "/api/control/ui-events", params={
            "page": "stage3", "after_seq": 4, "wait": "true", "timeout": 10,
        }, timeout=12)
    waiting = threading.Thread(target=wait_then_disconnect, daemon=True)
    waiting.start()
    time.sleep(0.15)
    page.close()
    waiting.join(5)
    assert disconnected["response"].status_code == 409


def test_agui_custom_events_resume_after_interrupt_and_state_delta(server, tmp_path):  # noqa: F811
    dataset_path = _make_dataset(tmp_path)
    dataset = requests.post(server + "/api/datasets", json={"path": str(dataset_path)}, timeout=10).json()
    page = FakeSSEPage(server, lambda name, args: {}, "agui-stage3")
    page.start()
    assert page.ready.wait(5)
    requests.post(server + "/api/control/state", json={
        "page": "agui-stage3", "revision": 1,
        "state": {"dataset": {"id": dataset["id"]}, "value": 1},
    }, timeout=5)
    stream = requests.get(server + "/api/agui/events", params={"page": "agui-stage3"}, stream=True, timeout=15)
    lines = iter(stream.iter_lines(decode_unicode=True))

    def next_event():
        for line in lines:
            if line.startswith("data: "):
                return json.loads(line[6:])
        raise AssertionError("AG-UI stream ended")

    first = next_event()
    snapshot = next_event()
    requests.post(server + "/api/control/state", json={
        "page": "agui-stage3", "revision": 2,
        "state": {"dataset": {"id": dataset["id"]}, "value": 2},
    }, timeout=5)
    delta = next_event()
    assert delta["type"] == "STATE_DELTA"
    assert first["type"] == "RUN_STARTED"
    assert _http_event(server, page="agui-stage3", payload={"phase": "before"}).status_code == 200
    before_custom = next_event()
    intr = requests.post(server + "/api/agui/interrupts", json={
        "kind": "triage", "title": "Review", "items": [{"id": "c0"}], "wait": False,
        "page": "agui-stage3", "dataset_id": dataset["id"],
    }, timeout=5).json()
    opened = next_event()
    finished = next_event()
    assert opened["type"] == "CUSTOM" and opened["name"] == "uchrom.interrupt.opened"
    assert finished["type"] == "RUN_FINISHED" and finished["outcome"]["type"] == "interrupt"
    assert _http_event(server, page="agui-stage3", payload={"phase": "after"}).status_code == 200
    resumed = next_event()
    after_custom = next_event()
    assert resumed["type"] == "RUN_STARTED"
    assert resumed["runId"] != first["runId"]
    assert after_custom["type"] == "CUSTOM" and after_custom["name"] == "uchrom.ui.action"
    assert before_custom["type"] == "CUSTOM"

    # Cross-tab isolation: a page-less subscriber pinned to tab A ignores tab B UI events.
    tab_b = FakeSSEPage(server, lambda name, args: {}, "agui-stage3-b")
    tab_b.start()
    assert tab_b.ready.wait(5)
    pageless = requests.get(server + "/api/agui/events", stream=True, timeout=15)
    pl_lines = iter(pageless.iter_lines(decode_unicode=True))
    def next_pl():
        for line in pl_lines:
            if line.startswith("data: "):
                return json.loads(line[6:])
        raise AssertionError("pageless stream ended")
    assert next_pl()["type"] == "RUN_STARTED"
    act_resp = requests.post(server + "/api/control/active", params={"page": "agui-stage3"}, timeout=5)
    assert act_resp.status_code == 200 and act_resp.json()["ok"] is True
    assert next_pl()["type"] == "STATE_SNAPSHOT"
    assert _http_event(server, page="agui-stage3-b", payload={"tab": "b"}).status_code == 200
    assert _http_event(server, page="agui-stage3", payload={"tab": "a"}).status_code == 200
    routed_only = next_pl()
    assert routed_only["type"] == "CUSTOM" and routed_only["value"]["payload"] == {"tab": "a"}
    pageless.close()
    tab_b.close()

    # Drain the tab A UI event that arrived on `stream` before settling the open interrupt.
    tab_a_custom = next_event()
    assert tab_a_custom["type"] == "CUSTOM" and tab_a_custom["value"]["payload"] == {"tab": "a"}

    # Settling an interrupt after a UI event must NOT emit RUN_FINISHED(interrupt) twice.
    assert requests.post(server + f"/api/agui/interrupts/{intr['id']}/resolve", json={
        "page": "agui-stage3", "decisions": [{"id": "c0", "decision": "accept"}],
    }, timeout=5).status_code == 200
    settle_events = [next_event(), next_event(), next_event()]
    assert [e["type"] for e in settle_events] == ["RUN_FINISHED", "RUN_STARTED", "CUSTOM"]
    assert settle_events[0]["outcome"]["type"] == "success"
    assert settle_events[2]["name"] == "uchrom.interrupt.resolved"

    all_events = [first, snapshot, delta, before_custom, opened, finished, resumed, after_custom, tab_a_custom, *settle_events]
    try:
        from ag_ui.core import Event
        from pydantic import TypeAdapter
        for event in all_events:
            TypeAdapter(Event).validate_python(event)
    except ImportError:
        pytest.skip("AG-UI protocol package is unavailable")

    fe_dir = Path(__file__).resolve().parents[1] / "uchrom_browser" / "frontend"
    if shutil.which("node") and (fe_dir / "node_modules" / "@ag-ui" / "client").exists():
        script = ('import fs from "node:fs"; import { from, lastValueFrom, toArray } from "rxjs"; '
                  'import { verifyEvents } from "@ag-ui/client"; const e=JSON.parse(fs.readFileSync(0,"utf8")); '
                  'const out=await lastValueFrom(from(e).pipe(verifyEvents(),toArray())); if(out.length!==e.length)process.exit(2);')
        checked = subprocess.run(["node", "--input-type=module", "-e", script], input=json.dumps(all_events),
                                 text=True, capture_output=True, cwd=fe_dir, timeout=15)
        assert checked.returncode == 0, checked.stderr
    stream.close()
    page.close()


def test_mcp_cli_stage3_tools_and_pure_stdlib(server, tmp_path):  # noqa: F811
    (tmp_path / "a").mkdir(exist_ok=True)
    (tmp_path / "b").mkdir(exist_ok=True)
    dataset_path_a = _make_dataset(tmp_path / "a")
    dataset_path_b = _make_dataset(tmp_path / "b")
    dataset = requests.post(server + "/api/datasets", json={"path": str(dataset_path_a)}, timeout=10).json()
    dataset_b = requests.post(server + "/api/datasets", json={"path": str(dataset_path_b)}, timeout=10).json()
    refreshed = []
    def handle_action(name, args):
        if name == "refresh_dataset":
            refreshed.append(args.get("dataset_id"))
        if name == "describe_workspace":
            return {"dataset": {"id": dataset["id"]}}
        return {}
    def handle_other(name, args):
        if name == "describe_workspace":
            return {"dataset": {"id": dataset_b["id"]}}
        return {}
    page = FakeSSEPage(server, handle_action, "mcp-stage3")
    other = FakeSSEPage(server, handle_other, "mcp-stage3-b")
    page.start(); other.start()
    assert page.ready.wait(5) and other.ready.wait(5)
    requests.post(server + "/api/control/state", json={
        "page": "mcp-stage3", "revision": 1, "state": {"dataset": {"id": dataset["id"]}},
    }, timeout=5)
    requests.post(server + "/api/control/state", json={
        "page": "mcp-stage3-b", "revision": 1, "state": {"dataset": {"id": dataset_b["id"]}},
    }, timeout=5)

    srv = McpServer(url=server, timeout=2)
    with pytest.raises(PageConflictError):
        srv._resolve_page_and_dataset(None)
    assert _call_tool(srv, 1, "uchrom_push_overlay", {"kind": "matrix", "key": "mat", "chrom": "chr1",
        "starts": [0, 100, 200], "ends": [100, 200, 300], "matrix": [[1, 2, 3], [2, 4, 5], [3, 5, None]],
        "page": "mcp-stage3"})["isError"] is False
    assert refreshed[-1] == dataset["id"]
    srv.bound_page = "mcp-stage3"
    overlay = srv._overlay_request("list", {}, None)
    assert overlay["page"] == "mcp-stage3"
    assert any(item["key"] == "mat" for item in overlay["overlays"])
    from uchrom_browser.data import decode_matrix
    raw_matrix = requests.get(server + f"/api/datasets/{dataset['id']}/contacts/mat",
                              params={"chrom": "chr1", "start": 0, "end": 300}, timeout=5)
    assert raw_matrix.status_code == 200, raw_matrix.text
    decoded = decode_matrix(raw_matrix.content)["matrix"]
    assert np.isnan(decoded[-1, -1]) and decoded[0, 0] == 1
    assert requests.get(server + f"/api/datasets/{dataset_b['id']}/overlays", timeout=5).json() == []
    srv._overlay_request("remove", {"key": "mat", "kind": "matrix"}, None)
    assert len(refreshed) == 2
    srv._overlay_request("push", {"kind": "track", "key": "to_clear", "chrom": "chr1",
                                   "starts": [0], "ends": [100], "values": [1]}, None)
    assert srv._overlay_request("clear", {}, None)["removed"]
    assert len(refreshed) == 4

    # Simulated page refresh_dataset failure after overlay remove/clear must surface as an error (M11).
    from uchrom_browser import BrowserError
    from uchrom_browser.mcp import ActionExecutionError
    orig_request = srv._request
    def fail_refresh_request(method, path, body=None, **kwargs):
        if method == "POST" and path == "/api/control/actions" and (body or {}).get("name") == "refresh_dataset":
            raise BrowserError("simulated page refresh failure")
        return orig_request(method, path, body, **kwargs)
    srv._request = fail_refresh_request
    try:
        err_res = _call_tool(srv, 99, "uchrom_push_overlay", {
            "kind": "track", "key": "fail_ref", "chrom": "chr1", "starts": [0], "ends": [100], "values": [1.0],
        })
        assert err_res["isError"] is True
        with pytest.raises(ActionExecutionError):
            srv._overlay_request("remove", {"key": "fail_ref", "kind": "track"}, None)
    finally:
        srv._request = orig_request
    srv._overlay_request("clear", {}, None)

    triage = _call_tool(srv, 10, "uchrom_request_triage", {
        "title": "T", "items": [{"id": "c0"}], "wait": False, "page": "mcp-stage3",
    })
    interrupt_id = triage["structuredContent"]["id"]
    assert _call_tool(srv, 11, "uchrom_get_interrupt", {"interrupt_id": interrupt_id})["isError"] is False
    assert _call_tool(srv, 110, "uchrom_get_interrupt", {"interrupt_id": interrupt_id, "page": "mcp-stage3-b"})["isError"] is True
    assert _call_tool(srv, 120, "uchrom_cancel_interrupt", {"interrupt_id": interrupt_id, "page": "mcp-stage3-b"})["isError"] is True
    assert _call_tool(srv, 12, "uchrom_cancel_interrupt", {"interrupt_id": interrupt_id})["isError"] is False

    # Bound Python client fails closed instead of silently switching dataset when its page closes.
    from uchrom_browser import BrowserError, connect as ubc_connect
    ws_bound = ubc_connect(server, timeout=2).bind_page("mcp-stage3-b")
    assert ws_bound._resolve_dataset_id() == dataset_b["id"]
    other.close()
    time.sleep(0.1)
    with pytest.raises(BrowserError):
        ws_bound._resolve_dataset_id()
    other = FakeSSEPage(server, handle_other, "mcp-stage3-b")
    other.start()
    assert other.ready.wait(5)
    requests.post(server + "/api/control/state", json={
        "page": "mcp-stage3-b", "revision": 1, "state": {"dataset": {"id": dataset_b["id"]}},
    }, timeout=5)
    assert _call_tool(srv, 13, "uchrom_request_qc_gate", {
        "title": "Q", "controls": [{"key": "x", "min": 0, "max": 1}],
        "wait": False, "page": "mcp-stage3",
    })["isError"] is False
    assert _call_tool(srv, 2, "uchrom_get_agui_state", {"page": "mcp-stage3"})["isError"] is False
    assert _call_tool(srv, 3, "uchrom_poll_ui_events", {"page": "mcp-stage3"})["isError"] is False
    assert _call_tool(srv, 4, "uchrom_wait_ui_event", {"page": "mcp-stage3", "timeout": 0.05})["isError"] is True

    pkg_root = str(Path(__file__).resolve().parents[1])
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env["PYTHONPATH"] = pkg_root
    for module, args in (("uchrom_browser.mcp", ["--help"]), ("uchrom_browser.cli", ["--help"]),
                         ("uchrom_browser.cli", ["--url", "http://127.0.0.1:1", "tools"])):
        proc = subprocess.run([sys.executable, "-S", "-m", module, *args], env=env,
                               text=True, capture_output=True, timeout=10)
        assert proc.returncode == 0, proc.stderr

    from tests.test_ctl_cli import _run_ctl
    state_path = tmp_path / "cli-state.json"
    def cli(*args):
        proc = _run_ctl("--page", "mcp-stage3", *args, state_file=state_path, url=server,
                        cwd=Path(__file__).resolve().parents[1])
        return proc
    assert cli("state").returncode == 0
    assert cli("overlays", "push", "--json", json.dumps({"kind": "track", "key": "cli_track", "chrom": "chr1",
        "starts": [0], "ends": [100], "values": [1]})).returncode == 0
    assert "cli_track" in cli("overlays", "list").stdout
    assert cli("overlays", "remove", "cli_track", "--kind", "track").returncode == 0
    assert cli("overlays", "push", "--json", json.dumps({"kind": "track", "key": "cli_clear", "chrom": "chr1",
        "starts": [0], "ends": [100], "values": [1]})).returncode == 0
    assert "cli_clear" in cli("overlays", "clear").stdout
    assert cli("events", "poll").returncode == 0
    assert cli("events", "wait", "--wait-seconds", "0.05").returncode == 3
    assert cli("triage", "--json", json.dumps({"title": "CLI triage", "items": [{"id": "c0"}], "wait": False})).returncode == 0
    cli_timeout = _run_ctl("--timeout", "0.05", "--page", "mcp-stage3", "triage", "--json",
                           json.dumps({"title": "CLI timeout", "items": [{"id": "c0"}], "wait": True}),
                           state_file=state_path, url=server, cwd=Path(__file__).resolve().parents[1])
    assert cli_timeout.returncode == 3
    assert cli("qc-gate", "--json", json.dumps({"title": "CLI QC", "controls": [{"key": "cut", "min": 0, "max": 1}], "wait": False})).returncode == 0
    conflict = _run_ctl("state", state_file=state_path, url=server,
                        cwd=Path(__file__).resolve().parents[1])
    assert conflict.returncode == 4
    for path in ("test_stage1_browser_e2e.py", "test_stage2_browser_e2e.py"):
        assert "/Users/" not in (Path(__file__).parent / path).read_text()
    page.close(); other.close()


def test_hosted_control_forbidden_and_artifacts_cookie_isolated(tmp_path):
    dataset_path = _make_dataset(tmp_path)
    app = create_app(atlas=str(tmp_path), hosted=HostedConfig(allowed_prefixes=[str(tmp_path)]))
    visitor_a, visitor_b = TestClient(app), TestClient(app)
    opened = visitor_a.post("/api/datasets", json={"path": str(dataset_path)})
    assert opened.status_code == 200
    dataset_id = opened.json()["id"]
    assert visitor_a.post("/api/datasets", json={"path": str(dataset_path)}).status_code == 200
    artifact = visitor_a.post(f"/api/datasets/{dataset_id}/artifacts", json={"title": "private", "spec": {"kind": "vega-lite"}})
    assert artifact.status_code == 200
    artifact_id = artifact.json()["id"]
    assert visitor_a.get(f"/api/datasets/{dataset_id}/artifacts/{artifact_id}").status_code == 200
    assert visitor_b.get(f"/api/datasets/{dataset_id}/artifacts/{artifact_id}").status_code == 404
    blocked = visitor_a.post("/api/control/ui-events", json={"page": "p", "name": "x"})
    assert blocked.status_code == 403
