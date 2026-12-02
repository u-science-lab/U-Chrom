"""Drive the open web browser from Python: ``ws = uchrom_browser.connect()``.

The same actions the page's GUI uses (``ui_tools.json``) — read the researcher's selection, open
and arrange views, push ephemeral overlays, open custom Vega-Lite/compare panes, capture views
with diagnostics, and subscribe to live AG-UI state events.
"""

from __future__ import annotations

import base64
import contextlib
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence

DEFAULT_URL = "http://127.0.0.1:8765"
#: written by ``uchrom_browser.serve`` so that clients find a server on a non-default port
STATE_FILE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "uchrom" / "browser.json"


class BrowserError(RuntimeError):
    """The server or the page refused an action."""


def _default_url() -> str:
    if os.environ.get("UCHROM_BROWSER_URL"):
        return os.environ["UCHROM_BROWSER_URL"]
    try:
        return json.loads(STATE_FILE.read_text())["url"]
    except (OSError, ValueError, KeyError):
        return DEFAULT_URL


def _json_clean(value: Any) -> Any:
    """Convert numpy/pandas scalars and non-finite floats to JSON-safe values."""
    if value is None:
        return None
    if isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int,)):
        return value
    if isinstance(value, float):
        return None if not math.isfinite(value) else value
    if hasattr(value, "item"):
        try:
            return _json_clean(value.item())
        except Exception:
            pass
    if isinstance(value, dict):
        return {str(k): _json_clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_clean(v) for v in value]
    try:
        import pandas as pd

        if pd.isna(value):
            return None
    except Exception:
        pass
    return value


def _df_to_records(df) -> List[Dict[str, Any]]:
    import numpy as np
    import pandas as pd

    out: List[Dict[str, Any]] = []
    cols = [str(c) for c in df.columns]
    for row in df.itertuples(index=False, name=None):
        rec: Dict[str, Any] = {}
        for c, v in zip(cols, row):
            if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(v)) or pd.isna(v):
                rec[c] = None
            elif isinstance(v, (np.integer,)):
                rec[c] = int(v)
            elif isinstance(v, (np.floating, float)):
                rec[c] = float(v)
            elif isinstance(v, (np.bool_, bool)):
                rec[c] = bool(v)
            else:
                rec[c] = v if isinstance(v, (int, str)) else str(v)
        out.append(rec)
    return out


class Workspace:
    """A connection to a running browser server (and, through it, to its open page)."""

    def __init__(self, url: Optional[str] = None, timeout: float = 30.0, page: Optional[str] = None):
        self.url = (url or _default_url()).rstrip("/")
        self.timeout = timeout
        self.page = page
        self._tools = {t["name"]: t for t in self._request("GET", "/api/control/tools")["tools"]}

    def bind_page(self, page: Optional[str]) -> "Workspace":
        """Pin (or clear with None) the target browser tab ID for subsequent calls."""
        self.page = page
        return self

    # -- transport ---------------------------------------------------------
    def _request(self, method: str, path: str, body: Any = None, timeout: Optional[float] = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=(timeout or self.timeout) + 5) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as exc:
            try:
                detail = json.loads(exc.read()).get("detail", exc.reason)
            except ValueError:
                detail = exc.reason
            raise BrowserError(f"{exc.code}: {detail}") from None
        except urllib.error.URLError as exc:
            raise BrowserError(f"cannot reach the browser server at {self.url} ({exc.reason}); "
                               "start it with `python -m uchrom_browser data.chromdata.zarr`") from None

    def call(self, action: str, /, _page: Optional[str] = None, *, page: Optional[str] = None, **args) -> Any:
        """Run one browser action (see :meth:`tools`) on the active or targeted page and return its result."""
        if action not in self._tools:
            raise BrowserError(f"unknown action {action!r}; available: {', '.join(self._tools)}")
        args = {k: v for k, v in args.items() if v is not None}
        payload: Dict[str, Any] = {"name": action, "args": args, "timeout": self.timeout}
        target_page = page if page is not None else (_page if _page is not None else self.page)
        if target_page is not None:
            payload["page"] = target_page
        return self._request("POST", "/api/control/actions", payload)["result"]

    def tools(self) -> List[Dict[str, Any]]:
        """The action definitions (name, description, input schema)."""
        return list(self._tools.values())

    def pages(self) -> List[Dict[str, Any]]:
        """Connected browser pages (the first is the one that receives actions)."""
        return self._request("GET", "/api/control/pages")

    def __getattr__(self, name: str):
        tools = self.__dict__.get("_tools", {})
        if name.startswith("_") or name not in tools:
            raise AttributeError(name)
        required = tools[name]["inputSchema"].get("required", [])

        def action(*pos, **args):
            """Positional arguments fill the schema's required fields in order (open_view("genome", …))."""
            if len(pos) > len(required):
                raise TypeError(f"{name}() takes at most {len(required)} positional argument(s): {required}")
            for k, v in zip(required, pos):
                if k in args:
                    raise TypeError(f"{name}() got {k!r} both positionally and by keyword")
                args[k] = v
            return self.call(name, **args)

        action.__name__ = name
        action.__doc__ = tools[name]["description"]
        return action

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(self._tools))

    # -- conveniences ------------------------------------------------------
    def _resolve_dataset_id(self, dataset_id: Optional[str] = None, page: Optional[str] = None) -> str:
        if dataset_id:
            return dataset_id
        target_page = page if page is not None else self.page
        if target_page is not None:
            return str(self.describe(page=target_page)["dataset"]["id"])
        pages = self.pages()
        if len(pages) >= 2:
            raise BrowserError("multiple browser pages are connected; specify page=... or bind_page(...)")
        if len(pages) == 1:
            return str(self.describe(page=str(pages[0]["page"]))["dataset"]["id"])
        ds_list = self._request("GET", "/api/datasets")
        if not ds_list:
            raise BrowserError("no dataset is open on the server") from None
        return str(ds_list[0]["id"])

    def describe(self, page: Optional[str] = None) -> Dict[str, Any]:
        return self.call("describe_workspace", page=page)

    def selected_cells(self, page: Optional[str] = None) -> List[str]:
        """Cell ids of the current selection (lasso, focused group or cell); [] when none."""
        return list(self.call("get_selection", page=page)["cells"])

    def dataset(self, page: Optional[str] = None):
        """The ChromData the browser has open (read from the same file, in this process)."""
        from chromdata import ChromData
        path = self.describe(page=page)["dataset"]["path"]
        if not path:
            raise BrowserError("the open dataset has no file path")
        return ChromData.read(path)

    # -- AG-UI state & activity -------------------------------------------
    def state(self, page: Optional[str] = None) -> Dict[str, Any]:
        """Latest canonical state snapshot synced from the page (or fall back to describe_workspace)."""
        target_page = page if page is not None else self.page
        q = f"?{urllib.parse.urlencode({'page': target_page})}" if target_page else ""
        res = self._request("GET", f"/api/control/state{q}")
        if res.get("state") is None:
            snap = self.describe(page=target_page)
            return {"page": res.get("page"), "revision": res.get("revision", 0), "state": snap}
        return res

    def get_custom_state(self, pane: Optional[str] = None, page: Optional[str] = None) -> Dict[str, Any]:
        args: Dict[str, Any] = {}
        if pane is not None:
            args["pane"] = pane
        return self.call("get_custom_state", page=page, **args)

    def set_custom_state(self, state: Dict[str, Any], pane: Optional[str] = None,
                         replace: bool = False, page: Optional[str] = None) -> Dict[str, Any]:
        args: Dict[str, Any] = {"state": state, "replace": replace}
        if pane is not None:
            args["pane"] = pane
        return self.call("set_custom_state", page=page, **args)

    def poll_ui_events(self, after_seq: int = 0, limit: int = 50,
                       page: Optional[str] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = {"after_seq": after_seq, "limit": limit}
        target_page = page if page is not None else self.page
        if target_page is not None:
            params["page"] = target_page
        return self._request("GET", f"/api/control/ui-events?{urllib.parse.urlencode(params)}")

    def wait_ui_event(self, after_seq: int = 0, timeout: float = 25.0,
                      limit: int = 50, page: Optional[str] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = {"after_seq": after_seq, "limit": limit, "wait": "true", "timeout": timeout}
        target_page = page if page is not None else self.page
        if target_page is not None:
            params["page"] = target_page
        return self._request("GET", f"/api/control/ui-events?{urllib.parse.urlencode(params)}", timeout=timeout)

    def open_workbench(self, spec_or_kwargs: Optional[Dict[str, Any]] = None, *,
                       page: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        spec = dict(spec_or_kwargs or kwargs.pop("spec", {}) or {})
        spec["kind"] = "workbench"
        return self.open_custom_view(spec, page=page, **kwargs)

    def subscribe(self, page: Optional[str] = None, thread_id: Optional[str] = None,
                  max_events: Optional[int] = None, timeout: Optional[float] = None) -> Iterator[Dict[str, Any]]:
        """Stream AG-UI events from ``/api/agui/events`` while maintaining ``patched_state``."""
        target_page = page if page is not None else self.page
        params: Dict[str, str] = {}
        if target_page:
            params["page"] = target_page
        if thread_id:
            params["thread_id"] = thread_id
        q = f"?{urllib.parse.urlencode(params)}" if params else ""
        req = urllib.request.Request(self.url + f"/api/agui/events{q}", method="GET")
        current_state: Optional[Dict[str, Any]] = None
        count = 0
        from .agui import apply_json_patch

        with urllib.request.urlopen(req, timeout=timeout or max(self.timeout, 60.0)) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line.startswith("data: "):
                    continue
                ev = json.loads(line[6:])
                etype = ev.get("type")
                if etype == "STATE_SNAPSHOT":
                    current_state = ev.get("snapshot")
                elif etype == "STATE_DELTA" and current_state is not None:
                    current_state = apply_json_patch(current_state, ev.get("delta") or [])
                if current_state is not None:
                    ev["patched_state"] = current_state
                yield ev
                count += 1
                if max_events is not None and count >= max_events:
                    break

    @contextlib.contextmanager
    def activity(self, text: str, hint: Optional[str] = None, page: Optional[str] = None,
                 activity_id: Optional[str] = None):
        """Show a live non-blocking activity card in the browser while Python computes."""
        aid = activity_id or f"py_{uuid.uuid4().hex[:10]}"
        target_page = page if page is not None else self.page

        def _post(status: str, msg: str, h: Optional[str] = None) -> None:
            body: Dict[str, Any] = {"id": aid, "status": status, "text": msg, "hint": h}
            if target_page is not None:
                body["page"] = target_page
            self._request("POST", "/api/agui/activity", body)

        _post("running", text, hint)

        def update(new_text: str, new_hint: Optional[str] = None) -> None:
            _post("running", new_text, new_hint if new_hint is not None else hint)

        try:
            yield update
        except Exception:
            try:
                _post("error", text, hint)
            except BrowserError:
                pass
            raise
        else:
            try:
                _post("done", text, hint)
            except BrowserError:
                pass

    # -- Ephemeral overlays & custom views --------------------------------
    def push_overlay(self, kind: str, key: str, data: Any = None, *,
                     dataset_id: Optional[str] = None, page: Optional[str] = None,
                     label: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        """Push an in-memory ``cell_field``, ``track``, ``intervals`` or ``matrix`` overlay.

        Accepts ``pandas.Series``, ``pandas.DataFrame``, ``numpy.ndarray`` or dicts/lists.
        Never modifies the underlying ``.chromdata.zarr`` store on disk.
        """
        import numpy as np
        import pandas as pd

        ds_id = self._resolve_dataset_id(dataset_id, page=page)
        payload: Dict[str, Any] = {"kind": kind, "key": key}
        if label is not None:
            payload["label"] = label

        if kind == "cell_field":
            if isinstance(data, pd.Series):
                payload["cell_ids"] = [str(i) for i in data.index]
                payload["values"] = [_json_clean(v) for v in data.tolist()]
            elif isinstance(data, pd.DataFrame):
                col = kwargs.pop("column", None) or data.columns[0]
                payload["cell_ids"] = [str(i) for i in data.index]
                payload["values"] = [_json_clean(v) for v in data[col].tolist()]
            elif isinstance(data, dict):
                payload["cell_ids"] = [str(k) for k in data.keys()]
                payload["values"] = [_json_clean(v) for v in data.values()]
            elif isinstance(data, tuple) and len(data) == 2:
                payload["cell_ids"] = [str(c) for c in data[0]]
                payload["values"] = [_json_clean(v) for v in list(data[1])]
            elif data is not None:
                raise TypeError("cell_field data must be Series, DataFrame, dict, or (cell_ids, values)")
            payload.update(kwargs)

        elif kind == "track":
            if isinstance(data, pd.DataFrame):
                val_col = kwargs.pop("column", None) or ("value" if "value" in data.columns else [c for c in data.columns if c not in ("chrom", "start", "end")][0])
                payload["chroms"] = [str(c) for c in data["chrom"]]
                payload["starts"] = [int(x) for x in data["start"]]
                payload["ends"] = [int(x) for x in data["end"]]
                payload["values"] = [_json_clean(v) for v in data[val_col]]
            elif isinstance(data, dict):
                payload.update(_json_clean(data))
            elif data is not None:
                payload["values"] = [_json_clean(v) for v in np.asarray(data).tolist()]
            if "starts" in kwargs:
                kwargs["starts"] = [int(x) for x in kwargs["starts"]]
            if "ends" in kwargs:
                kwargs["ends"] = [int(x) for x in kwargs["ends"]]
            if "values" in kwargs:
                kwargs["values"] = [_json_clean(v) for v in kwargs["values"]]
            payload.update(kwargs)

        elif kind == "intervals":
            if isinstance(data, pd.DataFrame):
                payload["columns"] = [str(c) for c in data.columns]
                payload["rows"] = [[_json_clean(v) for v in r] for r in data.itertuples(index=False, name=None)]
            elif isinstance(data, dict):
                payload.update(data)
            payload.update(kwargs)

        elif kind == "matrix":
            if isinstance(data, dict):
                by_chrom: Dict[str, Any] = {}
                for ch, item in data.items():
                    if isinstance(item, tuple) and len(item) == 3:
                        m, st, en = item
                    else:
                        m, st, en = item["matrix"], item["starts"], item["ends"]
                    arr = np.asarray(m, dtype="<f4")
                    arr = np.where(np.isfinite(arr), arr, np.nan).astype("<f4")
                    by_chrom[str(ch)] = {
                        "chrom": str(ch),
                        "starts": [int(x) for x in st],
                        "ends": [int(x) for x in en],
                        "matrix_b64": base64.b64encode(arr.tobytes()).decode("ascii"),
                    }
                payload["by_chrom"] = by_chrom
            elif data is not None:
                arr = np.asarray(data, dtype="<f4")
                if arr.ndim != 2 or arr.shape[0] != arr.shape[1]:
                    raise ValueError("matrix overlay data must be a square 2D array")
                arr = np.where(np.isfinite(arr), arr, np.nan).astype("<f4")
                payload["matrix_b64"] = base64.b64encode(arr.tobytes()).decode("ascii")
            if "starts" in kwargs:
                kwargs["starts"] = [int(x) for x in kwargs["starts"]]
            if "ends" in kwargs:
                kwargs["ends"] = [int(x) for x in kwargs["ends"]]
            payload.update(kwargs)
        else:
            raise ValueError(f"unknown overlay kind {kind!r}")

        res = self._request("POST", f"/api/datasets/{urllib.parse.quote(ds_id)}/overlays", payload)
        self._refresh_dataset_pages(ds_id, page=page)
        return res

    def _refresh_dataset_pages(self, ds_id: str, page: Optional[str] = None) -> None:
        target = page if page is not None else self.page
        if target is not None:
            self.call("refresh_dataset", _page=target, dataset_id=ds_id)
            return
        pages = self.pages()
        if not pages:
            return
        if len(pages) == 1:
            self.call("refresh_dataset", _page=pages[0]["page"], dataset_id=ds_id)
            return
        for entry in pages:
            pid = str(entry["page"])
            st = self._request("GET", f"/api/control/state?{urllib.parse.urlencode({'page': pid})}")
            ds = (st.get("state") or {}).get("dataset") if isinstance(st, dict) else None
            if isinstance(ds, dict) and ds.get("id") == ds_id:
                self.call("refresh_dataset", _page=pid, dataset_id=ds_id)

    def list_overlays(self, dataset_id: Optional[str] = None, page: Optional[str] = None) -> List[Dict[str, Any]]:
        ds_id = self._resolve_dataset_id(dataset_id, page=page)
        return self._request("GET", f"/api/datasets/{urllib.parse.quote(ds_id)}/overlays")

    def remove_overlay(self, key: str, kind: Optional[str] = None, *,
                       dataset_id: Optional[str] = None, page: Optional[str] = None) -> Dict[str, Any]:
        ds_id = self._resolve_dataset_id(dataset_id, page=page)
        q = f"?{urllib.parse.urlencode({'kind': kind})}" if kind else ""
        res = self._request("DELETE", f"/api/datasets/{urllib.parse.quote(ds_id)}/overlays/{urllib.parse.quote(key)}{q}")
        self._refresh_dataset_pages(ds_id, page=page)
        return res

    def open_custom_view(self, spec: Dict[str, Any], *, data: Any = None, title: Optional[str] = None,
                         cells: Optional[str] = None, dataset_id: Optional[str] = None,
                         page: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        """Open a ``'custom'`` pane from a Vega-Lite, ``image_compare``, or ``sandbox_html`` spec."""
        import pandas as pd

        full = dict(spec)
        if data is not None:
            if isinstance(data, pd.DataFrame):
                full["data"] = {"values": _df_to_records(data)}
            else:
                full["data"] = {"values": _json_clean(data)}
        else:
            full = _json_clean(full)

        if "kind" not in full:
            full["kind"] = "vega-lite"
        if title and "title" not in full:
            full["title"] = title

        raw_len = len(json.dumps(full, separators=(",", ":")))
        if raw_len > 16_384:
            ds_id = self._resolve_dataset_id(dataset_id, page=page)
            art = self._request("POST", f"/api/datasets/{urllib.parse.quote(ds_id)}/artifacts",
                                {"title": title or full.get("title"), "spec": full})
            return self.call("open_view", _page=page, type="custom", artifact_id=art["id"],
                             title=title, cells=cells, **kwargs)
        return self.call("open_view", _page=page, type="custom", spec=full, title=title, cells=cells, **kwargs)

    def capture(self, pane: Optional[str] = None, path: Optional[str] = None, format: Optional[str] = None,
                *, include_diagnostics: bool = False, camera_presets: Optional[Sequence[str]] = None,
                page: Optional[str] = None) -> Dict[str, Any]:
        """Save a view (default: the active one) to ``path`` (default: a temporary file).

        ``format`` is ``"png"`` (pixels, as on screen), ``"svg"`` or ``"pdf"`` (editable vectors for
        Illustrator / Inkscape); by default it follows the suffix of ``path``, else PNG.
        """
        fmt = _capture_format(format, path)
        call_args: Dict[str, Any] = {"pane": pane, "format": fmt}
        if include_diagnostics:
            call_args["include_diagnostics"] = True
        if camera_presets is not None:
            call_args["camera_presets"] = list(camera_presets)
        r = self.call("capture_view", page=page, **call_args)
        data = base64.b64decode(r.get("data_base64") or r["png_base64"])
        if not path:
            import tempfile
            path = tempfile.NamedTemporaryFile(prefix="uchrom_view_", suffix=f".{fmt}", delete=False).name
        Path(path).write_bytes(data)
        out = {
            "path": str(path),
            "pane": pane,
            "format": fmt,
            "width": r["width"],
            "height": r["height"],
            "bytes": len(data),
            "notes": list(r.get("notes") or []),
        }
        if "diagnostics" in r:
            out["diagnostics"] = r["diagnostics"]
        if "views" in r:
            out["views"] = r["views"]
        return out

    # -- Bidirectional visual annotations & HITL interrupts ---------------
    def annotate(
        self,
        label: str,
        *,
        kind: Optional[str] = None,
        note: Optional[str] = None,
        color: Optional[str] = None,
        author: str = "agent",
        chrom: Optional[str] = None,
        start: Optional[int] = None,
        end: Optional[int] = None,
        chrom2: Optional[str] = None,
        start2: Optional[int] = None,
        end2: Optional[int] = None,
        cell_id: Optional[str] = None,
        cells: Optional[Sequence[str]] = None,
        space: Optional[str] = None,
        x: Optional[float] = None,
        y: Optional[float] = None,
        x2: Optional[float] = None,
        y2: Optional[float] = None,
        position: Optional[Sequence[float]] = None,
        focus: bool = False,
        dataset_id: Optional[str] = None,
        page: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Place a cross-view visual pin/box annotation and optionally jump to it."""
        return self.call(
            "add_annotation",
            _page=page,
            dataset_id=dataset_id,
            kind=kind,
            author=author,
            label=label,
            note=note,
            color=color,
            chrom=chrom,
            start=int(start) if start is not None else None,
            end=int(end) if end is not None else None,
            chrom2=chrom2,
            start2=int(start2) if start2 is not None else None,
            end2=int(end2) if end2 is not None else None,
            cell_id=cell_id,
            cells=[str(c) for c in cells] if cells is not None else None,
            space=space,
            x=float(x) if x is not None else None,
            y=float(y) if y is not None else None,
            x2=float(x2) if x2 is not None else None,
            y2=float(y2) if y2 is not None else None,
            position=[float(v) for v in position] if position is not None else None,
            focus=focus if focus else None,
        )

    def annotations(
        self,
        *,
        author: Optional[str] = None,
        kind: Optional[str] = None,
        dataset_id: Optional[str] = None,
        page: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """List canonical visual annotations on the open (or specified) dataset."""
        res = self.call("list_annotations", _page=page, dataset_id=dataset_id, author=author, kind=kind)
        return list(res.get("annotations") or [])

    def remove_annotation(
        self,
        annotation_id: Optional[str] = None,
        *,
        clear_all: bool = False,
        dataset_id: Optional[str] = None,
        page: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.call(
            "remove_annotation",
            _page=page,
            dataset_id=dataset_id,
            id=annotation_id,
            clear_all=True if clear_all else None,
        )

    def focus_annotation(
        self,
        annotation_id: str,
        *,
        dataset_id: Optional[str] = None,
        page: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.call("focus_annotation", _page=page, dataset_id=dataset_id, id=annotation_id)

    def request_triage(
        self,
        items: Any,
        *,
        title: str = "Review candidate structures",
        prompt: Optional[str] = None,
        auto_navigate: bool = True,
        dataset_id: Optional[str] = None,
        wait: bool = True,
        timeout: float = 300.0,
        page: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Pause and ask the researcher to visually triage candidate loops/domains/subgroups."""
        import pandas as pd

        if isinstance(items, pd.DataFrame):
            norm_items = _df_to_records(items)
        else:
            norm_items = [_json_clean(dict(it)) for it in items]
        target_page = page if page is not None else self.page
        body: Dict[str, Any] = {
            "kind": "triage",
            "title": title,
            "prompt": prompt,
            "items": norm_items,
            "auto_navigate": bool(auto_navigate),
            "wait": bool(wait),
            "timeout": float(timeout),
        }
        if dataset_id is not None:
            body["dataset_id"] = dataset_id
        if target_page is not None:
            body["page"] = target_page
        return self._request("POST", "/api/agui/interrupts", body, timeout=timeout if wait else self.timeout)

    def request_qc_gate(
        self,
        controls: Sequence[Dict[str, Any]],
        *,
        title: str = "Confirm QC parameters",
        prompt: Optional[str] = None,
        dataset_id: Optional[str] = None,
        wait: bool = True,
        timeout: float = 300.0,
        page: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Pause and ask the researcher to confirm or tune interactive QC thresholds."""
        target_page = page if page is not None else self.page
        body: Dict[str, Any] = {
            "kind": "qc_gate",
            "title": title,
            "prompt": prompt,
            "controls": [_json_clean(dict(c)) for c in controls],
            "wait": bool(wait),
            "timeout": float(timeout),
        }
        if dataset_id is not None:
            body["dataset_id"] = dataset_id
        if target_page is not None:
            body["page"] = target_page
        return self._request("POST", "/api/agui/interrupts", body, timeout=timeout if wait else self.timeout)

    def get_interrupt(self, interrupt_id: str, *, wait: bool = False, timeout: float = 300.0,
                      page: Optional[str] = None) -> Dict[str, Any]:
        params: Dict[str, Any] = {"wait": "true" if wait else "false", "timeout": timeout}
        target_page = page if page is not None else self.page
        if target_page is not None:
            params["page"] = target_page
        q = f"?{urllib.parse.urlencode(params)}"
        return self._request("GET", f"/api/agui/interrupts/{urllib.parse.quote(interrupt_id)}{q}", timeout=timeout if wait else self.timeout)

    def resolve_interrupt(
        self,
        interrupt_id: str,
        *,
        status: str = "resolved",
        decisions: Optional[Sequence[Dict[str, Any]]] = None,
        values: Optional[Dict[str, Any]] = None,
        note: Optional[str] = None,
        page: Optional[str] = None,
    ) -> Dict[str, Any]:
        target_page = page if page is not None else self.page
        if target_page is None:
            pages = self.pages()
            if pages:
                target_page = str(pages[0]["page"])
        body: Dict[str, Any] = {"status": status}
        if target_page is not None:
            body["page"] = target_page
        if decisions is not None:
            body["decisions"] = [_json_clean(dict(d)) for d in decisions]
        if values is not None:
            body["values"] = _json_clean(dict(values))
        if note is not None:
            body["note"] = note
        return self._request("POST", f"/api/agui/interrupts/{urllib.parse.quote(interrupt_id)}/resolve", body)

    def cancel_interrupt(self, interrupt_id: str, *, page: Optional[str] = None) -> Dict[str, Any]:
        target_page = page if page is not None else self.page
        q = f"?{urllib.parse.urlencode({'page': target_page})}" if target_page is not None else ""
        return self._request("DELETE", f"/api/agui/interrupts/{urllib.parse.quote(interrupt_id)}{q}")

    def __repr__(self) -> str:
        return f"Workspace({self.url!r})"


CAPTURE_FORMATS = ("png", "svg", "pdf")


def _capture_format(format: Optional[str], path: Optional[str]) -> str:
    """The file format of a capture: ``format`` if given, else the suffix of ``path``, else PNG."""
    if format is None:
        suffix = Path(path).suffix.lower().lstrip(".") if path else ""
        format = suffix if suffix in CAPTURE_FORMATS else "png"
    format = format.lower()
    if format not in CAPTURE_FORMATS:
        raise ValueError(f"format must be one of {CAPTURE_FORMATS}, not {format!r}")
    return format


def connect(url: Optional[str] = None, timeout: float = 30.0, page: Optional[str] = None) -> Workspace:
    """Connect to a running browser: ``url`` > $UCHROM_BROWSER_URL > the last server started > :8765."""
    return Workspace(url, timeout=timeout, page=page)


def write_state(url: str) -> None:
    """Record the running server's URL for :func:`connect` (best effort)."""
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({"url": url.rstrip("/"), "pid": os.getpid()}))
    except OSError:
        pass


def clear_state(url: str) -> None:
    try:
        if json.loads(STATE_FILE.read_text()).get("url") == url.rstrip("/"):
            STATE_FILE.unlink()
    except (OSError, ValueError):
        pass
