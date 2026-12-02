"""Control channel & AG-UI event bus: let code and agents drive the open browser page.

The page stays the owner of what is on screen.  A caller (``uchrom_browser.connect()``, a test, a
script, an AG-UI agent) posts an action; the server forwards it to the active (or targeted) page over
Server-Sent Events; the page runs it with the same functions as its GUI (``frontend/src/actions.ts``)
and posts the result back, which the server returns to the caller.  In addition, the page syncs its
canonical workspace state (``POST /api/control/state``) so subscribers on ``/api/agui/events`` receive
``STATE_SNAPSHOT`` / RFC 6902 ``STATE_DELTA``, ``TOOL_CALL_*``, and ``ACTIVITY_*`` events in real time.
"""

import asyncio
import copy
import itertools
import json
import math
import re
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

from .agui import (
    PROTOCOL_VERSION,
    ActivityDeltaEvent,
    ActivitySnapshotEvent,
    CustomEvent,
    EventType,
    Interrupt as AguiInterrupt,
    ResumeEntry,
    RunAgentInput,
    RunFinishedEvent,
    RunFinishedInterruptOutcome,
    RunFinishedSuccessOutcome,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
    build_capabilities,
    encode_event_json,
    format_sse,
    json_patch_diff,
    now_ms,
)

TOOLS_PATH = Path(__file__).with_name("ui_tools.json")
KEEPALIVE_S = 15.0

MAX_TRIAGE_ITEMS = 200
MAX_QC_CONTROLS = 32
MAX_INTERRUPT_BYTES = 256 * 1024
MAX_COMPLETED_INTERRUPTS = 64
MAX_LABEL_LEN = 160
MAX_NOTE_LEN = 1000


def load_tools() -> Dict[str, Any]:
    return json.loads(TOOLS_PATH.read_text())


class NoPage(RuntimeError):
    """No browser page is connected."""


class ActionError(RuntimeError):
    """The page ran the action and reported an error."""


@dataclass
class _Page:
    id: str
    queue: asyncio.Queue
    since: float = field(default_factory=time.time)
    active_at: float = field(default_factory=time.time)
    revision: int = 0
    state: Optional[Dict[str, Any]] = None
    activities: set = field(default_factory=set)
    ui_events: deque = field(default_factory=lambda: deque(maxlen=100))
    ui_seq: int = 0
    ui_cond: Optional[asyncio.Condition] = None


@dataclass
class _AguiSubscriber:
    id: str
    queue: asyncio.Queue
    page_id: Optional[str] = None
    last_page_id: Optional[str] = None
    last_state: Optional[Dict[str, Any]] = None
    activities: set = field(default_factory=set)
    announced_interrupts: set = field(default_factory=set)
    thread_id: str = ""
    active_run_id: Optional[str] = None
    run_seq: int = 0


@dataclass
class _Interrupt:
    id: str
    page_id: str
    dataset_id: Optional[str]
    kind: str
    title: str
    prompt: Optional[str]
    items: List[Dict[str, Any]]
    controls: List[Dict[str, Any]]
    auto_navigate: bool
    future: asyncio.Future
    status: str = "pending"
    reason: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    created_at: float = field(default_factory=time.time)
    resolved_at: Optional[float] = None

    def public_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": self.id,
            "page": self.page_id,
            "dataset_id": self.dataset_id,
            "kind": self.kind,
            "title": self.title,
            "prompt": self.prompt,
            "items": copy.deepcopy(self.items),
            "controls": copy.deepcopy(self.controls),
            "auto_navigate": self.auto_navigate,
            "status": self.status,
            "reason": self.reason,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
        }
        if self.result is not None:
            out["result"] = copy.deepcopy(self.result)
            out.update(copy.deepcopy(self.result))
        return out


def _clean_text(val: Any, field_name: str, max_len: int, *, required: bool = False) -> Optional[str]:
    if val is None:
        if required:
            raise ValueError(f"{field_name} is required")
        return None
    s = str(val).strip()
    if required and not s:
        raise ValueError(f"{field_name} must be non-empty")
    if len(s) > max_len:
        raise ValueError(f"{field_name} exceeds maximum length of {max_len} characters")
    return s if s else None


def _finite_float(val: Any, field_name: str, default: Optional[float] = None) -> float:
    if val is None:
        if default is not None:
            return float(default)
        raise ValueError(f"{field_name} must be a finite number")
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_name} must be a finite number")
    fv = float(val)
    if not math.isfinite(fv):
        raise ValueError(f"{field_name} must be a finite number")
    return fv


def _strict_bool(val: Any, field_name: str, default: Optional[bool] = None) -> bool:
    if val is None:
        if default is not None:
            return bool(default)
        raise ValueError(f"{field_name} must be a boolean")
    if not isinstance(val, bool):
        raise ValueError(f"{field_name} must be a boolean (true or false)")
    return val


def _validate_interrupt_payload(
    kind: str,
    title: str,
    prompt: Optional[str],
    items: Optional[List[Dict[str, Any]]],
    controls: Optional[List[Dict[str, Any]]],
) -> tuple:
    if kind not in ("triage", "qc_gate"):
        raise ValueError("interrupt kind must be 'triage' or 'qc_gate'")
    clean_title = _clean_text(title, "title", MAX_LABEL_LEN, required=True)
    clean_prompt = _clean_text(prompt, "prompt", MAX_NOTE_LEN, required=False)

    raw_bytes = len(json.dumps({"title": clean_title, "prompt": clean_prompt, "items": items, "controls": controls}, default=str))
    if raw_bytes > MAX_INTERRUPT_BYTES:
        raise ValueError(f"interrupt payload ({raw_bytes} B) exceeds limit ({MAX_INTERRUPT_BYTES} B)")

    norm_items: List[Dict[str, Any]] = []
    norm_controls: List[Dict[str, Any]] = []

    if kind == "triage":
        if not isinstance(items, list) or not (1 <= len(items) <= MAX_TRIAGE_ITEMS):
            raise ValueError(f"triage requires 1..{MAX_TRIAGE_ITEMS} items")
        seen_ids = set()
        for idx, raw in enumerate(items):
            if not isinstance(raw, dict):
                raise ValueError(f"items[{idx}] must be an object")
            iid = _clean_text(raw.get("id"), f"items[{idx}].id", MAX_LABEL_LEN, required=True)
            if iid in seen_ids:
                raise ValueError(f"duplicate triage item id: {iid!r}")
            seen_ids.add(iid)
            label = _clean_text(raw.get("label") or iid, f"items[{idx}].label", MAX_LABEL_LEN, required=True)
            note = _clean_text(raw.get("note"), f"items[{idx}].note", MAX_NOTE_LEN, required=False)
            entry = dict(raw)
            entry["id"] = iid
            entry["label"] = label
            if note is not None:
                entry["note"] = note
            norm_items.append(entry)
    else:
        if not isinstance(controls, list) or not (1 <= len(controls) <= MAX_QC_CONTROLS):
            raise ValueError(f"qc_gate requires 1..{MAX_QC_CONTROLS} controls")
        seen_keys = set()
        for idx, raw in enumerate(controls):
            if not isinstance(raw, dict):
                raise ValueError(f"controls[{idx}] must be an object")
            ckey = _clean_text(raw.get("key"), f"controls[{idx}].key", MAX_LABEL_LEN, required=True)
            if ckey in seen_keys:
                raise ValueError(f"duplicate control key: {ckey!r}")
            seen_keys.add(ckey)
            clabel = _clean_text(raw.get("label") or ckey, f"controls[{idx}].label", MAX_LABEL_LEN, required=True)
            ckind = str(raw.get("kind") or "slider")
            if ckind not in ("slider", "number", "select", "boolean"):
                raise ValueError(f"controls[{idx}].kind must be slider, number, select, or boolean")
            entry = dict(raw)
            entry["key"] = ckey
            entry["label"] = clabel
            entry["kind"] = ckind
            if ckind in ("slider", "number"):
                lo = _finite_float(raw["min"], f"controls[{idx}].min") if "min" in raw else 0.0
                hi = _finite_float(raw["max"], f"controls[{idx}].max") if "max" in raw else 1.0
                if not (hi > lo):
                    raise ValueError(f"controls[{idx}] requires finite min < max")
                default = _finite_float(raw["default"], f"controls[{idx}].default") if "default" in raw else lo
                entry["min"] = lo
                entry["max"] = hi
                entry["default"] = max(lo, min(hi, default))
                if "step" in raw and raw["step"] is not None:
                    step = _finite_float(raw["step"], f"controls[{idx}].step")
                    if not (step > 0):
                        raise ValueError(f"controls[{idx}].step must be > 0")
                    entry["step"] = step
                elif "step" in raw and raw["step"] is None:
                    entry.pop("step", None)
            elif ckind == "select":
                opts = raw.get("options")
                if not isinstance(opts, list) or not opts:
                    raise ValueError(f"controls[{idx}] select requires non-empty options")
                norm_opts = []
                for o_idx, o in enumerate(opts):
                    if isinstance(o, dict):
                        if "value" not in o or o["value"] is None or str(o["value"]).strip() == "":
                            raise ValueError(f"controls[{idx}].options[{o_idx}] requires non-empty 'value'")
                        norm_opts.append({"value": str(o["value"]), "label": str(o.get("label", o["value"]))})
                    elif o is not None and str(o).strip() != "":
                        norm_opts.append({"value": str(o), "label": str(o)})
                    else:
                        raise ValueError(f"controls[{idx}].options[{o_idx}] must be non-empty")
                entry["options"] = norm_opts
                valid_vals = {o["value"] for o in norm_opts}
                if "default" in raw and raw["default"] is not None:
                    dval = str(raw["default"])
                    if dval not in valid_vals:
                        raise ValueError(f"controls[{idx}].default {dval!r} must be one of {sorted(valid_vals)}")
                    entry["default"] = dval
                else:
                    entry["default"] = norm_opts[0]["value"]
            elif ckind == "boolean":
                entry["default"] = _strict_bool(raw["default"], f"controls[{idx}].default") if "default" in raw else False
            norm_controls.append(entry)

    return clean_title, clean_prompt, norm_items, norm_controls


class ActionBroker:
    """Routes actions to a page, tracks canonical page state, and fans out AG-UI events."""

    def __init__(self):
        self._pages: Dict[str, _Page] = {}
        self._page_ui_history: "OrderedDict[str, tuple[int, deque]]" = OrderedDict()
        self._pending: Dict[str, asyncio.Future] = {}
        self._subscribers: Dict[str, _AguiSubscriber] = {}
        self._interrupts: "OrderedDict[str, _Interrupt]" = OrderedDict()
        self._ids = itertools.count(1)
        self._sub_ids = itertools.count(1)

    def _pick_page(self, page_id: Optional[str] = None) -> _Page:
        if page_id is not None:
            page = self._pages.get(page_id)
            if page is None:
                raise NoPage(f"browser page {page_id!r} is not connected")
            return page
        page = max(self._pages.values(), key=lambda p: p.active_at, default=None)
        if page is None:
            raise NoPage("no browser page is connected; open the browser (python -m uchrom_browser …)")
        return page

    def _target_subscribers(self, page_id: str) -> List[_AguiSubscriber]:
        active = max(self._pages.values(), key=lambda p: p.active_at, default=None)
        matched: List[_AguiSubscriber] = []
        for sub in list(self._subscribers.values()):
            target = sub.page_id or sub.last_page_id or (active.id if active else None)
            if target == page_id:
                if sub.page_id is None and sub.last_page_id is None:
                    sub.last_page_id = page_id
                matched.append(sub)
        return matched

    def _ensure_sub_run(self, sub: _AguiSubscriber) -> str:
        if sub.active_run_id is None:
            sub.run_seq += 1
            sub.active_run_id = f"run_{sub.id}_{sub.run_seq}"
            sub.queue.put_nowait(
                RunStartedEvent(
                    thread_id=sub.thread_id,
                    run_id=sub.active_run_id,
                    protocol_version=PROTOCOL_VERSION,
                    timestamp=now_ms(),
                )
            )
        return sub.active_run_id

    def _emit_for_page(self, page_id: str, event: Any) -> None:
        for sub in self._target_subscribers(page_id):
            self._ensure_sub_run(sub)
            sub.queue.put_nowait(event)

    # -- pages -----------------------------------------------------------
    async def events(self, page_id: str, is_disconnected: Any = None) -> AsyncIterator[str]:
        prev = self._pages.get(page_id)
        page = _Page(page_id, asyncio.Queue())
        if prev is not None:
            page.ui_events = prev.ui_events
            page.ui_seq = prev.ui_seq
            page.revision = prev.revision
            page.state = prev.state
        elif page_id in self._page_ui_history:
            hist_seq, hist_events = self._page_ui_history.pop(page_id)
            page.ui_seq = hist_seq
            page.ui_events = hist_events
        self._pages[page_id] = page
        if prev is not None and prev.ui_cond is not None:
            async with prev.ui_cond:
                prev.ui_cond.notify_all()
        try:
            pending_intrs = [intr for intr in self._interrupts.values() if intr.page_id == page_id and intr.status == "pending"]
            pending_pub = pending_intrs[-1].public_dict() if pending_intrs else None
            yield f"event: hello\ndata: {json.dumps({'page': page_id, 'pending_interrupt': pending_pub})}\n\n"
            # Idempotently replay any pending interrupt owned by this page_id on SSE reconnect.
            for intr in pending_intrs:
                pub = intr.public_dict()
                rf_ev = RunFinishedEvent(
                    thread_id=f"thread_{page_id}",
                    run_id=f"run_{intr.id}",
                    timestamp=now_ms(),
                    outcome=RunFinishedInterruptOutcome(
                        type="interrupt",
                        interrupts=[
                            AguiInterrupt(
                                id=intr.id,
                                reason=intr.kind,
                                message=intr.prompt or intr.title,
                                metadata={"page": page_id, "dataset_id": intr.dataset_id, "interrupt": pub},
                            )
                        ],
                    ),
                    metadata={"page": page_id, "dataset_id": intr.dataset_id},
                )
                yield f"event: agui\ndata: {json.dumps(encode_event_json(rf_ev))}\n\n"
                yield f"event: interrupt\ndata: {json.dumps({'action': 'open', 'interrupt': pub})}\n\n"
            last_keepalive = time.monotonic()
            while True:
                if is_disconnected is not None and await is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(page.queue.get(), 0.25)
                except asyncio.TimeoutError:
                    if time.monotonic() - last_keepalive >= KEEPALIVE_S:
                        last_keepalive = time.monotonic()
                        yield ": keepalive\n\n"
                    continue
                kind, msg = item if isinstance(item, tuple) else ("action", item)
                if kind == "action":
                    fut = self._pending.get(msg.get("id"))
                    if fut is None or fut.done():
                        continue
                last_keepalive = time.monotonic()
                yield f"event: {kind}\ndata: {json.dumps(msg)}\n\n"
        finally:
            if self._pages.get(page_id) is page:
                del self._pages[page_id]
                self._page_ui_history[page_id] = (page.ui_seq, page.ui_events)
                self._page_ui_history.move_to_end(page_id)
                while len(self._page_ui_history) > 200:
                    self._page_ui_history.popitem(last=False)
                if page.ui_cond is not None:
                    async with page.ui_cond:
                        page.ui_cond.notify_all()
                for intr in list(self._interrupts.values()):
                    if intr.page_id == page_id and intr.status == "pending":
                        self._settle_interrupt(intr.id, status="cancelled", reason="page_disconnected")

    def mark_active(self, page_id: str) -> bool:
        page = self._pages.get(page_id)
        if not page:
            return False
        page.active_at = time.time()
        # Subscribers following the active page get a fresh snapshot if the active tab changed.
        if page.state is not None:
            for sub in list(self._subscribers.values()):
                if sub.page_id is None and sub.last_page_id != page.id:
                    self._ensure_sub_run(sub)
                    sub.last_page_id = page.id
                    sub.last_state = copy.deepcopy(page.state)
                    sub.queue.put_nowait(StateSnapshotEvent(snapshot=copy.deepcopy(page.state), timestamp=now_ms()))
        return True

    def pages(self) -> List[Dict[str, Any]]:
        order = sorted(self._pages.values(), key=lambda p: -p.active_at)
        return [{
            "page": p.id,
            "since": p.since,
            "active_at": p.active_at,
            "active": i == 0,
            "revision": p.revision,
        } for i, p in enumerate(order)]

    # -- canonical state sync & AG-UI stream -----------------------------
    def update_state(self, page_id: str, revision: int, state: Dict[str, Any]) -> Dict[str, Any]:
        page = self._pages.get(page_id)
        if page is None:
            return {"accepted": False, "reason": "unknown_page", "revision": 0}
        if revision < page.revision or (revision == page.revision and page.state is not None):
            return {"accepted": False, "reason": "stale_revision", "revision": page.revision}
        snap = copy.deepcopy(state)
        snap.setdefault("page", page_id)
        snap["revision"] = int(revision)
        page.revision = int(revision)
        page.state = snap

        active = max(self._pages.values(), key=lambda p: p.active_at, default=None)
        for sub in list(self._subscribers.values()):
            target = sub.page_id or (active.id if active else None)
            if target != page_id:
                continue
            if sub.last_page_id != page_id or sub.last_state is None:
                self._ensure_sub_run(sub)
                sub.last_page_id = page_id
                sub.last_state = copy.deepcopy(snap)
                sub.queue.put_nowait(StateSnapshotEvent(snapshot=copy.deepcopy(snap), timestamp=now_ms()))
            else:
                delta = json_patch_diff(sub.last_state, snap)
                if delta:
                    self._ensure_sub_run(sub)
                    sub.last_state = copy.deepcopy(snap)
                    sub.queue.put_nowait(StateDeltaEvent(delta=delta, timestamp=now_ms()))
        return {"accepted": True, "revision": page.revision}

    def get_state(self, page_id: Optional[str] = None) -> Dict[str, Any]:
        page = self._pick_page(page_id)
        return {
            "page": page.id,
            "revision": page.revision,
            "state": copy.deepcopy(page.state),
        }

    async def agui_events(self, page_id: Optional[str] = None,
                          thread_id: Optional[str] = None) -> AsyncIterator[str]:
        sub_id = f"sub{next(self._sub_ids)}"
        try:
            page = self._pick_page(page_id)
        except NoPage:
            page = None
        tid = thread_id or f"thread_{page.id if page else sub_id}"
        rid = f"run_{sub_id}_1"
        initial_snap = copy.deepcopy(page.state) if (page is not None and page.state is not None) else None
        sub = _AguiSubscriber(
            id=sub_id,
            queue=asyncio.Queue(),
            page_id=page_id,
            last_page_id=page.id if (page is not None and initial_snap is not None) else None,
            last_state=copy.deepcopy(initial_snap) if initial_snap is not None else None,
            thread_id=tid,
            active_run_id=rid,
            run_seq=1,
        )
        self._subscribers[sub_id] = sub
        try:
            yield format_sse(RunStartedEvent(thread_id=tid, run_id=rid, protocol_version=PROTOCOL_VERSION, timestamp=now_ms()))
            if initial_snap is not None:
                yield format_sse(StateSnapshotEvent(snapshot=initial_snap, timestamp=now_ms()))
            while True:
                try:
                    ev = await asyncio.wait_for(sub.queue.get(), KEEPALIVE_S)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                yield format_sse(ev)
        finally:
            self._subscribers.pop(sub_id, None)

    async def push_activity(self, activity_id: str, status: str, text: str,
                            hint: Optional[str] = None, page_id: Optional[str] = None) -> Dict[str, Any]:
        page = self._pick_page(page_id)
        payload = {"id": activity_id, "status": status, "text": text, "hint": hint}
        msg_id = f"act_{activity_id}"
        if activity_id not in page.activities:
            page.activities.add(activity_id)
            page_ev = ActivitySnapshotEvent(
                message_id=msg_id,
                activity_type="uchrom.task",
                content={"status": status, "text": text, "hint": hint, "page": page.id},
                replace=True,
                timestamp=now_ms(),
            )
        else:
            page_ev = ActivityDeltaEvent(
                message_id=msg_id,
                activity_type="uchrom.task",
                patch=[
                    {"op": "replace", "path": "/status", "value": status},
                    {"op": "replace", "path": "/text", "value": text},
                    {"op": "replace", "path": "/hint", "value": hint},
                ],
                timestamp=now_ms(),
            )
        if status in ("done", "error"):
            page.activities.discard(activity_id)
        await page.queue.put(("agui", encode_event_json(page_ev)))
        await page.queue.put(("activity", payload))
        active = max(self._pages.values(), key=lambda p: p.active_at, default=None)
        for sub in list(self._subscribers.values()):
            target = sub.page_id or sub.last_page_id or (active.id if active else None)
            if target != page.id:
                continue
            self._ensure_sub_run(sub)
            if activity_id not in sub.activities:
                sub.activities.add(activity_id)
                sub.queue.put_nowait(ActivitySnapshotEvent(
                    message_id=msg_id,
                    activity_type="uchrom.task",
                    content={"status": status, "text": text, "hint": hint, "page": page.id},
                    replace=True,
                    timestamp=now_ms(),
                ))
            else:
                sub.queue.put_nowait(ActivityDeltaEvent(
                    message_id=msg_id,
                    activity_type="uchrom.task",
                    patch=[
                        {"op": "replace", "path": "/status", "value": status},
                        {"op": "replace", "path": "/text", "value": text},
                        {"op": "replace", "path": "/hint", "value": hint},
                    ],
                    timestamp=now_ms(),
                ))
            if status in ("done", "error"):
                sub.activities.discard(activity_id)
        return {"ok": True, "page": page.id, "id": activity_id, "status": status}

    # -- actions ---------------------------------------------------------
    async def call(self, name: str, args: Dict[str, Any], timeout: float = 30.0,
                   page_id: Optional[str] = None) -> Any:
        page = self._pick_page(page_id)
        action_id = f"a{next(self._ids)}"
        fut = asyncio.get_running_loop().create_future()
        self._pending[action_id] = fut
        clean_args = args or {}
        self._emit_for_page(page.id, ToolCallStartEvent(tool_call_id=action_id, tool_call_name=name, timestamp=now_ms()))
        self._emit_for_page(page.id, ToolCallArgsEvent(
            tool_call_id=action_id, delta=json.dumps(clean_args, separators=(",", ":")), timestamp=now_ms()
        ))
        self._emit_for_page(page.id, ToolCallEndEvent(tool_call_id=action_id, timestamp=now_ms()))
        await page.queue.put(("action", {"id": action_id, "name": name, "args": clean_args}))
        try:
            ok, payload = await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(action_id, None)
        if not ok:
            self._emit_for_page(page.id, ToolCallResultEvent(
                message_id=f"res_{action_id}",
                tool_call_id=action_id,
                role="tool",
                content=json.dumps({"ok": False, "error": str(payload)}),
                timestamp=now_ms(),
            ))
            raise ActionError(str(payload))
        self._emit_for_page(page.id, ToolCallResultEvent(
            message_id=f"res_{action_id}",
            tool_call_id=action_id,
            role="tool",
            content=json.dumps({"ok": True, "keys": sorted(payload.keys()) if isinstance(payload, dict) else None}),
            timestamp=now_ms(),
        ))
        return payload

    def resolve(self, action_id: str, ok: bool, payload: Any) -> bool:
        fut = self._pending.get(action_id)
        if fut is None or fut.done():
            return False
        fut.set_result((ok, payload))
        return True

    async def push_ui_event(
        self, page_id: str, name: str, payload: Any = None, *, pane: Optional[str] = None,
        dataset_id: Optional[str] = None, action_id: Optional[str] = None,
        label: Optional[str] = None, custom_state: Any = None,
    ) -> Dict[str, Any]:
        page = self._pick_page(page_id)
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", name):
            raise ValueError("name must match [a-zA-Z0-9_.-]{1,64}")

        def validate(value: Any) -> None:
            if isinstance(value, dict):
                if any(k in ("__proto__", "constructor", "prototype") for k in value):
                    raise ValueError("dangerous object key")
                for child in value.values():
                    validate(child)
            elif isinstance(value, (list, tuple)):
                for child in value:
                    validate(child)
            elif isinstance(value, float) and not math.isfinite(value):
                raise ValueError("numbers must be finite")

        validate(payload)
        validate(custom_state)
        stamp = now_ms()
        event = {
            "event_id": f"uie_{uuid.uuid4().hex}", "seq": page.ui_seq + 1, "page": page.id,
            "pane": pane, "dataset_id": dataset_id, "name": name,
            "custom_state": custom_state, "payload": payload, "timestamp": stamp,
        }
        if action_id is not None:
            event["action_id"] = action_id
        if label is not None:
            event["label"] = label
        if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")) > 32768:
            raise OverflowError("UI event payload exceeds 32768 bytes")
        if len(json.dumps(custom_state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")) > 65536:
            raise OverflowError("UI event custom_state exceeds 65536 bytes")
        encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(encoded.encode("utf-8")) > 131072:
            raise OverflowError("UI event exceeds 131072 bytes")
        page.ui_seq += 1
        page.ui_events.append(event)
        if page.ui_cond is None:
            page.ui_cond = asyncio.Condition()
        async with page.ui_cond:
            page.ui_cond.notify_all()
        custom = CustomEvent(type=EventType.CUSTOM, name=name, value=event, timestamp=stamp)
        for sub in self._target_subscribers(page.id):
            self._ensure_sub_run(sub)
            sub.queue.put_nowait(custom)
        return event

    async def get_ui_events(self, page_id: Optional[str] = None, after_seq: int = 0,
                            wait: bool = False, timeout: float = 25.0,
                            limit: int = 50) -> Dict[str, Any]:
        if page_id is None:
            if len(self._pages) != 1:
                raise NoPage("page is required unless exactly one browser page is connected")
            page = next(iter(self._pages.values()))
        else:
            page = self._pick_page(page_id)

        def matching() -> List[Dict[str, Any]]:
            return [copy.deepcopy(e) for e in page.ui_events if e["seq"] > after_seq][:limit]

        events = matching()
        if events or not wait:
            return {"page": page.id, "events": events, "next_seq": page.ui_seq}
        if page.ui_cond is None:
            page.ui_cond = asyncio.Condition()
        try:
            async with page.ui_cond:
                await asyncio.wait_for(
                    page.ui_cond.wait_for(lambda: bool(matching()) or self._pages.get(page.id) is not page),
                    timeout=max(0.0, timeout),
                )
        except asyncio.TimeoutError:
            raise
        if self._pages.get(page.id) is not page:
            raise NoPage(f"browser page {page.id!r} disconnected while waiting for UI events")
        return {"page": page.id, "events": matching(), "next_seq": page.ui_seq}

    # -- HITL interrupts (Visual Triage & QC Gate) -----------------------
    def _prune_completed_interrupts(self) -> None:
        completed = [iid for iid, intr in self._interrupts.items() if intr.status != "pending"]
        while len(completed) > MAX_COMPLETED_INTERRUPTS:
            victim = completed.pop(0)
            self._interrupts.pop(victim, None)

    def _settle_interrupt(
        self,
        interrupt_id: str,
        *,
        status: str,
        reason: Optional[str] = None,
        decisions: Optional[List[Dict[str, Any]]] = None,
        values: Optional[Dict[str, Any]] = None,
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        intr = self._interrupts.get(interrupt_id)
        if intr is None:
            raise KeyError(interrupt_id)
        if intr.status != "pending":
            return intr.public_dict()
        if status not in ("resolved", "cancelled"):
            raise ValueError("interrupt terminal status must be 'resolved' or 'cancelled'")

        clean_summary_note = _clean_text(note, "note", MAX_NOTE_LEN, required=False)
        res_payload: Dict[str, Any] = {}
        if clean_summary_note is not None:
            res_payload["summary_note"] = clean_summary_note

        if status == "resolved":
            raw_size = len(json.dumps({"d": decisions, "v": values, "n": clean_summary_note}, separators=(",", ":"), default=str).encode("utf-8"))
            if raw_size > MAX_INTERRUPT_BYTES:
                raise ValueError(f"resolve payload exceeds {MAX_INTERRUPT_BYTES} bytes")
            if intr.kind == "triage":
                if decisions is not None and (not isinstance(decisions, list) or len(decisions) > MAX_TRIAGE_ITEMS):
                    raise ValueError(f"decisions must be a list of at most {MAX_TRIAGE_ITEMS} entries")
                valid_ids = {it["id"] for it in intr.items}
                by_id: Dict[str, Dict[str, Any]] = {}
                for raw in (decisions or []):
                    if not isinstance(raw, dict):
                        raise ValueError("each triage decision must be an object")
                    iid = str(raw.get("id") or "")
                    if iid not in valid_ids:
                        raise ValueError(f"unknown triage item id: {iid!r}")
                    dec = str(raw.get("decision") or "unsure")
                    if dec not in ("accept", "reject", "unsure"):
                        raise ValueError(f"decision must be accept, reject, or unsure (got {dec!r})")
                    dnote = _clean_text(raw.get("note"), f"decision[{iid}].note", MAX_NOTE_LEN, required=False)
                    by_id[iid] = {"id": iid, "decision": dec, **({"note": dnote} if dnote else {})}
                ordered = [by_id.get(it["id"], {"id": it["id"], "decision": "unsure"}) for it in intr.items]
                res_payload["decisions"] = ordered
                res_payload["accepted_ids"] = [d["id"] for d in ordered if d["decision"] == "accept"]
                res_payload["rejected_ids"] = [d["id"] for d in ordered if d["decision"] == "reject"]
                res_payload["unsure_ids"] = [d["id"] for d in ordered if d["decision"] == "unsure"]
            else:
                if values is not None and (not isinstance(values, dict) or len(values) > MAX_QC_CONTROLS):
                    raise ValueError(f"values must be an object of at most {MAX_QC_CONTROLS} keys")
                raw_vals = values if isinstance(values, dict) else {}
                norm_vals: Dict[str, Any] = {}
                for ctl in intr.controls:
                    k = ctl["key"]
                    ckind = ctl["kind"]
                    v = raw_vals[k] if k in raw_vals else ctl.get("default")
                    if ckind in ("slider", "number"):
                        fv = _finite_float(v, f"control {k!r}")
                        norm_vals[k] = max(float(ctl["min"]), min(float(ctl["max"]), fv))
                    elif ckind == "select":
                        if v is None:
                            raise ValueError(f"control {k!r} cannot be null")
                        sv = str(v)
                        allowed = {o["value"] for o in ctl["options"]}
                        if sv not in allowed:
                            raise ValueError(f"control {k!r} value {sv!r} not in allowed options")
                        norm_vals[k] = sv
                    elif ckind == "boolean":
                        norm_vals[k] = _strict_bool(v, f"control {k!r}")
                res_payload["values"] = norm_vals

        intr.status = status
        intr.reason = reason
        intr.resolved_at = time.time()
        intr.result = res_payload
        out = intr.public_dict()

        if not intr.future.done():
            intr.future.set_result(out)

        resume_entry = ResumeEntry(
            interrupt_id=intr.id,
            status=status,
            payload=res_payload,
            metadata={"page": intr.page_id, "dataset_id": intr.dataset_id, "reason": reason},
        )
        page_tid = f"thread_{intr.page_id}"
        page_rid = f"run_{intr.id}_resume"
        page_rs_event = RunStartedEvent(
            thread_id=page_tid,
            run_id=page_rid,
            protocol_version=PROTOCOL_VERSION,
            timestamp=now_ms(),
            input=RunAgentInput(
                thread_id=page_tid,
                run_id=page_rid,
                state={},
                messages=[],
                tools=[],
                context=[],
                forwarded_props={},
                resume=[resume_entry],
            ),
            metadata={"page": intr.page_id, "dataset_id": intr.dataset_id, "resumedFromInterrupt": intr.id},
        )

        page = self._pages.get(intr.page_id)
        if page is not None:
            page.queue.put_nowait(("agui", encode_event_json(page_rs_event)))
            page.queue.put_nowait(("interrupt", {"action": "close", "id": intr.id, "status": status, "reason": reason}))

        # Emit strictly balanced AG-UI 1.0 lifecycle events per subscriber (`RUN_STARTED` -> `CUSTOM`)
        for sub in self._target_subscribers(intr.page_id):
            if sub.active_run_id is not None:
                if intr.id in sub.announced_interrupts:
                    # Run was reopened after interrupt (e.g. by UI event); close normally without duplicating the interrupt.
                    sub.queue.put_nowait(
                        RunFinishedEvent(
                            thread_id=sub.thread_id,
                            run_id=sub.active_run_id,
                            timestamp=now_ms(),
                            outcome=RunFinishedSuccessOutcome(type="success"),
                            metadata={"page": intr.page_id, "dataset_id": intr.dataset_id},
                        )
                    )
                else:
                    # Subscriber joined while interrupt was already open: close its initial run with the interrupt first.
                    agui_intr_late = AguiInterrupt(
                        id=intr.id,
                        reason=intr.kind,
                        message=intr.prompt or intr.title,
                        metadata={"page": intr.page_id, "dataset_id": intr.dataset_id},
                    )
                    sub.queue.put_nowait(
                        RunFinishedEvent(
                            thread_id=sub.thread_id,
                            run_id=sub.active_run_id,
                            timestamp=now_ms(),
                            outcome=RunFinishedInterruptOutcome(type="interrupt", interrupts=[agui_intr_late]),
                            metadata={"page": intr.page_id, "dataset_id": intr.dataset_id},
                        )
                    )
                    sub.announced_interrupts.add(intr.id)
                sub.active_run_id = None
            sub.announced_interrupts.discard(intr.id)
            sub.run_seq += 1
            sub_rid = f"run_{sub.id}_{sub.run_seq}"
            sub.active_run_id = sub_rid
            sub.queue.put_nowait(
                RunStartedEvent(
                    thread_id=sub.thread_id,
                    run_id=sub_rid,
                    protocol_version=PROTOCOL_VERSION,
                    timestamp=now_ms(),
                    input=RunAgentInput(
                        thread_id=sub.thread_id,
                        run_id=sub_rid,
                        state={},
                        messages=[],
                        tools=[],
                        context=[],
                        forwarded_props={},
                        resume=[resume_entry],
                    ),
                    metadata={"page": intr.page_id, "dataset_id": intr.dataset_id, "resumedFromInterrupt": intr.id},
                )
            )
            sub.queue.put_nowait(
                CustomEvent(
                    name="uchrom.interrupt.resolved",
                    value=out,
                    metadata={"page": intr.page_id, "dataset_id": intr.dataset_id},
                    timestamp=now_ms(),
                )
            )
        self._prune_completed_interrupts()
        return out

    async def create_interrupt(
        self,
        *,
        kind: str,
        title: str,
        prompt: Optional[str] = None,
        items: Optional[List[Dict[str, Any]]] = None,
        controls: Optional[List[Dict[str, Any]]] = None,
        auto_navigate: bool = True,
        dataset_id: Optional[str] = None,
        page_id: Optional[str] = None,
    ) -> _Interrupt:
        clean_title, clean_prompt, norm_items, norm_controls = _validate_interrupt_payload(kind, title, prompt, items, controls)
        page = self._pick_page(page_id)
        page_ds: Optional[str] = None
        if isinstance(page.state, dict):
            ds_meta = page.state.get("dataset")
            if isinstance(ds_meta, dict) and ds_meta.get("id"):
                page_ds = str(ds_meta["id"])
        if dataset_id is not None and page_ds is not None and str(dataset_id) != page_ds:
            raise ValueError(f"target page {page.id!r} has active dataset {page_ds!r}, which does not match requested dataset_id {dataset_id!r}")
        resolved_ds = str(dataset_id) if dataset_id else page_ds
        if not resolved_ds:
            raise ValueError(f"target page {page.id!r} has no active dataset; open a dataset or pass dataset_id explicitly")

        # Supersede any prior pending interrupt on this same page atomically.
        for old in list(self._interrupts.values()):
            if old.page_id == page.id and old.status == "pending":
                self._settle_interrupt(old.id, status="cancelled", reason="superseded")

        intr_id = f"int_{uuid.uuid4().hex[:12]}"
        fut = asyncio.get_running_loop().create_future()
        intr = _Interrupt(
            id=intr_id,
            page_id=page.id,
            dataset_id=resolved_ds,
            kind=kind,
            title=clean_title,
            prompt=clean_prompt,
            items=norm_items,
            controls=norm_controls,
            auto_navigate=bool(auto_navigate),
            future=fut,
        )
        self._interrupts[intr_id] = intr
        pub = intr.public_dict()
        agui_intr = AguiInterrupt(
            id=intr.id,
            reason=intr.kind,
            message=intr.prompt or intr.title,
            metadata={"page": page.id, "dataset_id": resolved_ds, "interrupt": pub},
        )
        page_rf_event = RunFinishedEvent(
            thread_id=f"thread_{page.id}",
            run_id=f"run_{intr.id}",
            timestamp=now_ms(),
            outcome=RunFinishedInterruptOutcome(type="interrupt", interrupts=[agui_intr]),
            metadata={"page": page.id, "dataset_id": resolved_ds},
        )
        await page.queue.put(("agui", encode_event_json(page_rf_event)))
        await page.queue.put(("interrupt", {"action": "open", "interrupt": pub}))

        # Emit `CUSTOM(uchrom.interrupt.opened)` BEFORE closing the active run with `RUN_FINISHED(interrupt)`!
        opened_custom = CustomEvent(
            name="uchrom.interrupt.opened",
            value=pub,
            metadata={"page": page.id, "dataset_id": resolved_ds},
            timestamp=now_ms(),
        )
        for sub in self._target_subscribers(page.id):
            sub_rid = self._ensure_sub_run(sub)
            sub.queue.put_nowait(opened_custom)
            sub.queue.put_nowait(
                RunFinishedEvent(
                    thread_id=sub.thread_id,
                    run_id=sub_rid,
                    timestamp=now_ms(),
                    outcome=RunFinishedInterruptOutcome(type="interrupt", interrupts=[agui_intr]),
                    metadata={"page": page.id, "dataset_id": resolved_ds},
                )
            )
            sub.announced_interrupts.add(intr.id)
            sub.active_run_id = None
        return intr

    def _assert_interrupt_page(self, interrupt_id: str, page_id: Optional[str]) -> _Interrupt:
        intr = self._interrupts.get(interrupt_id)
        if intr is None:
            raise KeyError(interrupt_id)
        if page_id is not None and intr.page_id != page_id:
            raise PermissionError(f"interrupt {interrupt_id!r} belongs to page {intr.page_id!r}, not {page_id!r}")
        return intr

    async def wait_interrupt(self, interrupt_id: str, timeout: float = 300.0, page_id: Optional[str] = None) -> Dict[str, Any]:
        intr = self._assert_interrupt_page(interrupt_id, page_id)
        if intr.status != "pending":
            return intr.public_dict()
        try:
            return await asyncio.wait_for(asyncio.shield(intr.future), timeout)
        except asyncio.TimeoutError:
            self._settle_interrupt(interrupt_id, status="cancelled", reason="timeout")
            raise

    def get_interrupt(self, interrupt_id: str, page_id: Optional[str] = None) -> Dict[str, Any]:
        return self._assert_interrupt_page(interrupt_id, page_id).public_dict()

    def list_interrupts(self, page_id: Optional[str] = None) -> List[Dict[str, Any]]:
        target = page_id
        if target is None:
            active = max(self._pages.values(), key=lambda p: p.active_at, default=None)
            target = active.id if active else None
        out = [intr.public_dict() for intr in self._interrupts.values() if target is None or intr.page_id == target]
        return list(reversed(out))

    def resolve_interrupt(
        self,
        interrupt_id: str,
        *,
        page_id: Optional[str],
        status: str = "resolved",
        decisions: Optional[List[Dict[str, Any]]] = None,
        values: Optional[Dict[str, Any]] = None,
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        intr = self._interrupts.get(interrupt_id)
        if intr is None:
            raise KeyError(interrupt_id)
        if intr.status != "pending":
            return intr.public_dict()
        if not page_id:
            raise ValueError("page is required to resolve an interrupt")
        if page_id != intr.page_id:
            raise PermissionError(f"interrupt {interrupt_id!r} belongs to page {intr.page_id!r}, not {page_id!r}")
        if status == "resolved":
            page = self._pages.get(intr.page_id)
            if page is None:
                raise PermissionError(f"owning page {intr.page_id!r} is no longer connected")
            if intr.dataset_id:
                cur_ds = None
                if isinstance(page.state, dict):
                    ds_meta = page.state.get("dataset")
                    if isinstance(ds_meta, dict) and ds_meta.get("id"):
                        cur_ds = str(ds_meta["id"])
                if cur_ds is not None and cur_ds != intr.dataset_id:
                    raise PermissionError(
                        f"interrupt {interrupt_id!r} is bound to dataset {intr.dataset_id!r}, "
                        f"but page {intr.page_id!r} is currently viewing {cur_ds!r}"
                    )
                if cur_ds is None and page.state is not None:
                    raise PermissionError(f"page {intr.page_id!r} has no active dataset matching {intr.dataset_id!r}")
        reason = "cancelled_by_user" if status == "cancelled" else None
        return self._settle_interrupt(interrupt_id, status=status, reason=reason, decisions=decisions, values=values, note=note)

    def cancel_interrupt(self, interrupt_id: str, page_id: Optional[str] = None) -> Dict[str, Any]:
        self._assert_interrupt_page(interrupt_id, page_id)
        return self._settle_interrupt(interrupt_id, status="cancelled", reason="cancelled_by_caller")


_MODELS = None


def _models():
    """Request bodies (module-level classes, so FastAPI resolves them; pydantic imported lazily)."""
    global _MODELS
    if _MODELS is None:
        from pydantic import BaseModel

        class ActionRequest(BaseModel):
            name: str
            args: Dict[str, Any] = {}
            timeout: float = 30.0
            page: Optional[str] = None

        class ResultRequest(BaseModel):
            ok: bool = True
            result: Any = None
            error: Optional[str] = None

        class StateRequest(BaseModel):
            page: str
            revision: int
            state: Dict[str, Any]

        class UiEventRequest(BaseModel):
            page: str
            name: str
            payload: Any = None
            pane: Optional[str] = None
            dataset_id: Optional[str] = None
            action_id: Optional[str] = None
            label: Optional[str] = None
            custom_state: Any = None

        class ActivityRequest(BaseModel):
            id: str
            status: str = "running"
            text: str
            hint: Optional[str] = None
            page: Optional[str] = None

        class InterruptCreateRequest(BaseModel):
            kind: str
            title: str
            prompt: Optional[str] = None
            items: Optional[List[Dict[str, Any]]] = None
            controls: Optional[List[Dict[str, Any]]] = None
            auto_navigate: bool = True
            dataset_id: Optional[str] = None
            page: Optional[str] = None
            wait: bool = True
            timeout: float = 300.0

        class InterruptResolveRequest(BaseModel):
            interruptId: Optional[str] = None
            page: Optional[str] = None
            status: str = "resolved"
            payload: Optional[Dict[str, Any]] = None
            metadata: Optional[Dict[str, Any]] = None
            decisions: Optional[List[Dict[str, Any]]] = None
            values: Optional[Dict[str, Any]] = None
            note: Optional[str] = None

        _MODELS = (ActionRequest, ResultRequest, StateRequest, ActivityRequest, InterruptCreateRequest, InterruptResolveRequest, UiEventRequest)
    return _MODELS


def add_routes(app, broker: ActionBroker, hosted: bool = False) -> None:
    """Mount the control and AG-UI endpoints on a FastAPI app."""
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse, StreamingResponse

    ActionRequest, ResultRequest, StateRequest, ActivityRequest, InterruptCreateRequest, InterruptResolveRequest, UiEventRequest = _models()  # no `from __future__ import annotations` here
    tools = load_tools()
    names = {t["name"] for t in tools["tools"]}

    if hosted:
        @app.middleware("http")
        async def _block_hosted_control_plane(request, call_next):
            p = request.url.path
            if p in ("/api/control", "/api/agui") or p.startswith(("/api/control/", "/api/agui/")):
                return JSONResponse({"detail": "control and AG-UI streams are disabled on a hosted server"}, status_code=403)
            return await call_next(request)

    def _guard_hosted() -> None:
        if hosted:
            raise HTTPException(403, "control and AG-UI streams are disabled on a hosted server")

    @app.get("/api/control/tools")
    async def control_tools() -> Dict[str, Any]:
        _guard_hosted()
        return tools

    @app.get("/api/control/pages")
    async def control_pages() -> List[Dict[str, Any]]:
        _guard_hosted()
        return broker.pages()

    @app.get("/api/control/events")
    async def control_events(page: str, request: Request) -> StreamingResponse:
        _guard_hosted()
        return StreamingResponse(broker.events(page, is_disconnected=request.is_disconnected), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/control/active")
    async def control_active(page: str) -> Dict[str, Any]:
        _guard_hosted()
        return {"ok": broker.mark_active(page)}

    @app.post("/api/control/state")
    async def control_post_state(req: StateRequest) -> Dict[str, Any]:
        _guard_hosted()
        return broker.update_state(req.page, req.revision, req.state)

    @app.get("/api/control/state")
    async def control_get_state(page: Optional[str] = None) -> Dict[str, Any]:
        _guard_hosted()
        try:
            return broker.get_state(page)
        except NoPage as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/control/ui-events")
    async def control_push_ui_event(req: UiEventRequest) -> Dict[str, Any]:
        _guard_hosted()
        try:
            return await broker.push_ui_event(
                req.page, req.name, req.payload, pane=req.pane, dataset_id=req.dataset_id,
                action_id=req.action_id, label=req.label, custom_state=req.custom_state,
            )
        except NoPage as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except OverflowError as exc:
            raise HTTPException(413, str(exc)) from None

    @app.get("/api/control/ui-events")
    async def control_get_ui_events(page: Optional[str] = None, after_seq: int = 0,
                                    wait: bool = False, timeout: float = 25.0,
                                    limit: int = 50) -> Dict[str, Any]:
        _guard_hosted()
        if after_seq < 0 or limit < 1:
            raise HTTPException(422, "after_seq must be non-negative and limit must be positive")
        try:
            return await broker.get_ui_events(page, after_seq, wait, timeout, limit)
        except NoPage as exc:
            raise HTTPException(409, str(exc)) from None
        except asyncio.TimeoutError:
            raise HTTPException(504, f"timed out after {timeout:g} s waiting for UI events") from None

    @app.post("/api/control/actions")
    async def control_action(req: ActionRequest) -> Dict[str, Any]:
        _guard_hosted()
        if req.name not in names:
            raise HTTPException(404, f"unknown action: {req.name}")
        try:
            result = await broker.call(req.name, req.args, req.timeout, req.page)
        except NoPage as exc:
            raise HTTPException(409, str(exc)) from None
        except asyncio.TimeoutError:
            raise HTTPException(504, f"the page did not answer {req.name} within {req.timeout:g} s") from None
        except ActionError as exc:
            raise HTTPException(422, str(exc)) from None
        return {"ok": True, "result": result}

    @app.post("/api/control/results/{action_id}")
    async def control_result(action_id: str, req: ResultRequest) -> Dict[str, Any]:
        _guard_hosted()
        return {"accepted": broker.resolve(action_id, req.ok, req.result if req.ok else req.error)}

    @app.get("/api/agui/capabilities")
    async def agui_capabilities() -> Dict[str, Any]:
        _guard_hosted()
        return build_capabilities().model_dump(mode="json", by_alias=True, exclude_none=True)

    @app.post("/api/agui/runs")
    async def agui_run_agent(input_data: RunAgentInput, page: Optional[str] = None) -> StreamingResponse:
        """Standard AG-UI 1.0 ``HttpAgent`` POST run endpoint (supports ``input.resume``)."""
        _guard_hosted()
        props = input_data.forwarded_props if isinstance(input_data.forwarded_props, dict) else {}
        target_page_id = page or (str(props["page"]) if props.get("page") else None)
        try:
            target_page = broker._pick_page(target_page_id)
        except NoPage as exc:
            raise HTTPException(409, str(exc)) from None

        if input_data.resume:
            for entry in input_data.resume:
                pld = entry.payload if isinstance(entry.payload, dict) else {}
                meta = entry.metadata if isinstance(entry.metadata, dict) else {}
                eff_page = str(meta.get("page") or target_page.id)
                try:
                    broker.resolve_interrupt(
                        entry.interrupt_id,
                        page_id=eff_page,
                        status=entry.status,
                        decisions=pld.get("decisions"),
                        values=pld.get("values"),
                        note=pld.get("note"),
                    )
                except KeyError:
                    raise HTTPException(404, f"unknown interrupt: {entry.interrupt_id}") from None
                except PermissionError as exc:
                    raise HTTPException(409, str(exc)) from None
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from None

        snap = copy.deepcopy(target_page.state)
        pending = [intr for intr in broker._interrupts.values() if intr.page_id == target_page.id and intr.status == "pending"]

        async def _run_stream() -> AsyncIterator[str]:
            yield format_sse(
                RunStartedEvent(
                    thread_id=input_data.thread_id,
                    run_id=input_data.run_id,
                    protocol_version=PROTOCOL_VERSION,
                    input=input_data,
                    timestamp=now_ms(),
                )
            )
            if snap is not None:
                yield format_sse(StateSnapshotEvent(snapshot=snap, timestamp=now_ms()))
            if pending:
                intr = pending[-1]
                pub = intr.public_dict()
                outcome: Any = RunFinishedInterruptOutcome(
                    type="interrupt",
                    interrupts=[
                        AguiInterrupt(
                            id=intr.id,
                            reason=intr.kind,
                            message=intr.prompt or intr.title,
                            metadata={"page": target_page.id, "dataset_id": intr.dataset_id, "interrupt": pub},
                        )
                    ],
                )
            else:
                outcome = RunFinishedSuccessOutcome(type="success")
            yield format_sse(
                RunFinishedEvent(
                    thread_id=input_data.thread_id,
                    run_id=input_data.run_id,
                    outcome=outcome,
                    timestamp=now_ms(),
                )
            )

        return StreamingResponse(
            _run_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/agui/events")
    async def agui_events(page: Optional[str] = None, thread_id: Optional[str] = None) -> StreamingResponse:
        _guard_hosted()
        return StreamingResponse(broker.agui_events(page_id=page, thread_id=thread_id),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/agui/activity")
    async def agui_activity(req: ActivityRequest) -> Dict[str, Any]:
        _guard_hosted()
        if req.status not in ("running", "done", "error"):
            raise HTTPException(422, "status must be running, done or error")
        try:
            return await broker.push_activity(req.id, req.status, req.text, hint=req.hint, page_id=req.page)
        except NoPage as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/agui/interrupts")
    async def agui_create_interrupt(req: InterruptCreateRequest) -> Dict[str, Any]:
        _guard_hosted()
        try:
            intr = await broker.create_interrupt(
                kind=req.kind,
                title=req.title,
                prompt=req.prompt,
                items=req.items,
                controls=req.controls,
                auto_navigate=req.auto_navigate,
                dataset_id=req.dataset_id,
                page_id=req.page,
            )
        except NoPage as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if not req.wait:
            return intr.public_dict()
        try:
            return await broker.wait_interrupt(intr.id, timeout=req.timeout)
        except asyncio.TimeoutError:
            raise HTTPException(504, f"interrupt {intr.id} timed out after {req.timeout:g} s") from None

    @app.get("/api/agui/interrupts")
    async def agui_list_interrupts(page: Optional[str] = None) -> List[Dict[str, Any]]:
        _guard_hosted()
        return broker.list_interrupts(page_id=page)

    @app.get("/api/agui/interrupts/{interrupt_id}")
    async def agui_get_interrupt(interrupt_id: str, wait: bool = False, timeout: float = 300.0,
                                 page: Optional[str] = None) -> Dict[str, Any]:
        _guard_hosted()
        try:
            if wait:
                return await broker.wait_interrupt(interrupt_id, timeout=timeout, page_id=page)
            return broker.get_interrupt(interrupt_id, page_id=page)
        except KeyError:
            raise HTTPException(404, f"unknown interrupt: {interrupt_id}") from None
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from None
        except asyncio.TimeoutError:
            raise HTTPException(504, f"interrupt {interrupt_id} timed out after {timeout:g} s") from None

    @app.post("/api/agui/interrupts/{interrupt_id}/resolve")
    async def agui_resolve_interrupt(interrupt_id: str, req: InterruptResolveRequest) -> Dict[str, Any]:
        _guard_hosted()
        if req.interruptId is not None and req.interruptId != interrupt_id:
            raise HTTPException(422, f"ResumeEntry.interruptId {req.interruptId!r} does not match URL {interrupt_id!r}")
        pld = req.payload if isinstance(req.payload, dict) else {}
        meta = req.metadata if isinstance(req.metadata, dict) else {}
        eff_page = req.page if req.page is not None else (str(meta["page"]) if meta.get("page") else None)
        eff_decisions = req.decisions if req.decisions is not None else pld.get("decisions")
        eff_values = req.values if req.values is not None else pld.get("values")
        eff_note = req.note if req.note is not None else pld.get("note")
        try:
            return broker.resolve_interrupt(
                interrupt_id,
                page_id=eff_page,
                status=req.status,
                decisions=eff_decisions,
                values=eff_values,
                note=eff_note,
            )
        except KeyError:
            raise HTTPException(404, f"unknown interrupt: {interrupt_id}") from None
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.delete("/api/agui/interrupts/{interrupt_id}")
    async def agui_cancel_interrupt(interrupt_id: str, page: Optional[str] = None) -> Dict[str, Any]:
        _guard_hosted()
        try:
            return broker.cancel_interrupt(interrupt_id, page_id=page)
        except KeyError:
            raise HTTPException(404, f"unknown interrupt: {interrupt_id}") from None
        except PermissionError as exc:
            raise HTTPException(409, str(exc)) from None
