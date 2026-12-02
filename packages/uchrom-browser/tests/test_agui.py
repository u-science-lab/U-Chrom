"""Gate 1 tests for AG-UI RFC 6902 diff/patch, live SSE state sync, activity, and multi-tab routing."""

import json
import socket
import threading
import time

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")
requests = pytest.importorskip("requests")

from uchrom_browser import client as ubc  # noqa: E402
from uchrom_browser import create_app  # noqa: E402
from uchrom_browser.agui import apply_json_patch, json_patch_diff  # noqa: E402


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def server():
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            if requests.get(base + "/api/health", timeout=0.2).ok:
                break
        except requests.ConnectionError:
            time.sleep(0.05)
    yield base
    srv.should_exit = True
    th.join(5)


class StatefulFakePage(threading.Thread):
    """Fake browser page supporting actions, activity events, and state sync."""

    def __init__(self, base: str, page: str):
        super().__init__(daemon=True)
        self.base = base
        self.page = page
        self.ready = threading.Event()
        self.activities = []
        self.rev = 0
        self.state = {
            "dataset": {"id": "d1", "name": "toy", "overlay_revision": 0},
            "views": [{"pane": "P1", "type": "3d"}],
            "active_view": "P1",
            "layout": "grid",
            "focus": {"cell": None, "group": None},
            "selection": None,
            "locus": {"chrom": "chr1", "start": 0, "end": 10000},
        }
        self._stop = False

    def push_state(self):
        self.rev += 1
        requests.post(
            f"{self.base}/api/control/state",
            json={"page": self.page, "revision": self.rev, "state": self.state},
            timeout=5,
        )

    def handle_action(self, name, args):
        if name == "describe_workspace":
            return dict(self.state, page=self.page, revision=self.rev)
        if name == "set_locus":
            self.state["locus"] = {"chrom": args["chrom"], "start": args["start"], "end": args["end"]}
            self.push_state()
            return self.state["locus"]
        if name == "select_cells":
            cells = list(args["cells"])
            self.state["selection"] = {"group": "g1", "n_cells": len(cells), "cells": cells}
            self.state["focus"] = {"cell": None, "group": "g1"}
            self.push_state()
            return {"group": "g1", "cells": cells, "n_cells": len(cells), "n_unknown": 0}
        if name == "focus":
            self.state["focus"] = {"cell": args.get("cell"), "group": args.get("group")}
            self.push_state()
            return dict(self.state["focus"])
        if name == "open_view":
            pid = f"P{len(self.state['views']) + 1}"
            self.state["views"] = [*self.state["views"], {"pane": pid, "type": args["type"]}]
            self.state["active_view"] = pid
            self.push_state()
            return {"pane": pid}
        if name == "close_view":
            self.state["views"] = [v for v in self.state["views"] if v["pane"] != args["pane"]]
            self.state["active_view"] = self.state["views"][0]["pane"]
            self.push_state()
            return {"pane": args["pane"]}
        if name == "arrange":
            self.state["layout"] = args["layout"]
            self.push_state()
            return {"layout": args["layout"]}
        return {}

    def run(self):
        with requests.get(f"{self.base}/api/control/events", params={"page": self.page}, stream=True, timeout=30) as r:
            event = None
            for line in r.iter_lines(decode_unicode=True):
                if self._stop:
                    break
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: ") and event == "hello":
                    self.push_state()
                    self.ready.set()
                elif line.startswith("data: ") and event == "action":
                    msg = json.loads(line[6:])
                    try:
                        body = {"ok": True, "result": self.handle_action(msg["name"], msg["args"])}
                    except Exception as exc:  # noqa: BLE001
                        body = {"ok": False, "error": str(exc)}
                    requests.post(f"{self.base}/api/control/results/{msg['id']}", json=body, timeout=5)
                elif line.startswith("data: ") and event == "activity":
                    self.activities.append(json.loads(line[6:]))


def test_rfc6902_diff_and_patch_roundtrip():
    prev = {
        "a/b": [1, 2, {"x~y": True}],
        "flag": False,
        "keep": None,
        "drop": 42,
    }
    curr = {
        "a/b": [1, 3, {"x~y": False}, 4],
        "flag": 0,  # bool False -> int 0 must NOT be conflated!
        "keep": None,
        "added": {"nested": ["k"]},
    }
    ops = json_patch_diff(prev, curr)
    assert ops
    patched = apply_json_patch(prev, ops)
    assert patched == curr
    assert type(patched["flag"]) is int

    # RFC 6902 move, copy, test ops
    ext = apply_json_patch(
        {"a": [1, 2], "b": {"x": 10}},
        [
            {"op": "test", "path": "/b/x", "value": 10},
            {"op": "copy", "from": "/b", "path": "/c"},
            {"op": "move", "from": "/a/1", "path": "/c/moved"},
        ],
    )
    assert ext == {"a": [1], "b": {"x": 10}, "c": {"x": 10, "moved": 2}}
    with pytest.raises(ValueError):
        apply_json_patch({"x": 1}, [{"op": "test", "path": "/x", "value": 2}])


def test_agui_10_step_state_delta_matches_describe_and_activity(server):
    page = StatefulFakePage(server, "p_alpha")
    page.start()
    assert page.ready.wait(5)

    ws = ubc.connect(server, timeout=5, page="p_alpha")
    events = []
    done = threading.Event()

    def reader():
        for ev in ws.subscribe(page="p_alpha", timeout=15):
            events.append(ev)
            if ev.get("type") == "ACTIVITY_DELTA" and ev.get("patch", [{}])[0].get("value") == "done":
                done.set()
                break

    sub_th = threading.Thread(target=reader, daemon=True)
    sub_th.start()

    # Wait briefly for RUN_STARTED + initial STATE_SNAPSHOT
    deadline = time.time() + 5
    while len(events) < 2 and time.time() < deadline:
        time.sleep(0.02)
    assert [e["type"] for e in events[:2]] == ["RUN_STARTED", "STATE_SNAPSHOT"]

    # Execute 10 sequential mutations
    ws.set_locus("chr1", start=100, end=2000)
    ws.select_cells(["c1", "c2"])
    ws.focus(cell="c1")
    ws.open_view("genome")
    ws.arrange("tabs")
    ws.set_locus("chr1", start=500, end=3000)
    ws.open_view("custom")
    ws.select_cells(["c2"])
    ws.close_view("P2")
    ws.arrange("grid")

    with ws.activity("Computing stats…", hint="step 1"):
        time.sleep(0.05)

    assert done.wait(5)
    sub_th.join(2)

    final_patched = next(e["patched_state"] for e in reversed(events) if "patched_state" in e)
    canonical = ws.describe()
    assert final_patched == canonical
    assert any(e["type"] == "STATE_DELTA" for e in events)
    assert any(e["type"] == "TOOL_CALL_START" for e in events)
    assert any(e["type"] == "TOOL_CALL_RESULT" for e in events)
    assert [a["status"] for a in page.activities] == ["running", "done"]


def test_stale_revision_rejected_and_two_tab_routing(server):
    p1 = StatefulFakePage(server, "tab_1")
    p2 = StatefulFakePage(server, "tab_2")
    p1.start()
    p2.start()
    assert p1.ready.wait(5) and p2.ready.wait(5)

    # Stale revision rejected
    r_stale = requests.post(f"{server}/api/control/state", json={"page": "tab_1", "revision": 1, "state": {}}, timeout=5)
    assert r_stale.status_code == 200 and r_stale.json()["accepted"] is False

    ws = ubc.connect(server, timeout=5)
    ws.call("set_locus", _page="tab_1", chrom="chr1", start=10, end=500)
    assert ws.state(page="tab_1")["state"]["locus"] == {"chrom": "chr1", "start": 10, "end": 500}
    assert ws.state(page="tab_2")["state"]["locus"] == {"chrom": "chr1", "start": 0, "end": 10000}
