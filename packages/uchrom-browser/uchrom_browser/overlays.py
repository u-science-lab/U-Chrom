"""In-memory ephemeral overlays and custom-view artifacts for ``Dataset``.

Overlays (``cell_field``, ``track``, ``intervals``, ``matrix``) and artifacts
(Vega-Lite specs, image comparisons, sandbox HTML) live exclusively in the
server's bounded memory so backed ``.chromdata.zarr`` stores remain untouched.
"""

from __future__ import annotations

import base64
import copy
import time
import uuid
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

OVERLAY_MAX_BYTES = 128 * 1024 * 1024
GENOME = "*"
MAX_MATRIX_BINS = 1000

VALID_OVERLAY_KINDS = ("cell_field", "track", "intervals", "matrix")
VALID_MATRIX_VALUE_KINDS = (
    "distance",
    "count",
    "balanced",
    "contact_frequency",
    "log2_ratio",
    "diff",
    "zscore",
)


def _estimate_bytes(obj: Any) -> int:
    """Approximate memory footprint of an overlay or artifact record."""
    if isinstance(obj, np.ndarray):
        return int(obj.nbytes)
    if isinstance(obj, pd.DataFrame):
        return int(obj.memory_usage(deep=True).sum())
    if isinstance(obj, (bytes, bytearray)):
        return len(obj)
    if isinstance(obj, str):
        return len(obj.encode("utf-8"))
    if isinstance(obj, dict):
        return sum(_estimate_bytes(k) + _estimate_bytes(v) for k, v in obj.items()) + 64
    if isinstance(obj, (list, tuple)):
        return sum(_estimate_bytes(v) for v in obj) + 32
    return 16


def _natural_key(text: str):
    import re
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"(\d+)", str(text)) if t]


def _canonical_cells(dataset) -> List[str]:
    table = dataset._cells_table()
    if len(table):
        return [str(c) for c in table.index]
    return sorted(dataset.known_cells(), key=_natural_key)


def _known_chrom_lengths(dataset) -> Dict[str, int]:
    lengths: Dict[str, int] = {}
    for c in dataset.genome_layout():
        lengths[str(c["name"])] = max(lengths.get(str(c["name"]), 0), int(c["length"]))
    for c in dataset.chrom_table():
        lengths[str(c["name"])] = max(lengths.get(str(c["name"]), 0), int(c["end"]))
    return lengths


def _normalize_cell_field(dataset, payload: Dict[str, Any]) -> Dict[str, Any]:
    key = str(payload.get("key") or "").strip()
    if not key:
        raise ValueError("overlay key must be a non-empty string")
    if key in dataset._cells_table().columns:
        raise ValueError(f"{key!r} already exists in dataset; choose a distinct overlay key")

    cell_ids = payload.get("cell_ids")
    values = payload.get("values")
    if not isinstance(cell_ids, list) or not isinstance(values, list) or len(cell_ids) != len(values):
        raise ValueError("cell_field overlay requires equal-length cell_ids and values lists")

    known = dataset.known_cells()
    mapping: Dict[str, Any] = {}
    for cid, val in zip(cell_ids, values):
        scid = str(cid)
        if scid in known:
            mapping[scid] = val
    if not mapping:
        raise LookupError("none of these cells are in the dataset")

    canonical = _canonical_cells(dataset)
    field_kind = payload.get("field_kind")
    if field_kind is None:
        non_null = [v for v in mapping.values() if v is not None and not (isinstance(v, float) and np.isnan(v))]
        if all(isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) for v in non_null):
            field_kind = "numeric"
        else:
            field_kind = "category"
    if field_kind not in ("numeric", "category"):
        raise ValueError("field_kind must be 'numeric' or 'category'")

    group, _, label = key.partition(".")
    if not label:
        group, label = "overlay", key
    display_label = str(payload.get("label") or label)

    if field_kind == "numeric":
        arr = np.full(len(canonical), np.nan, dtype=np.float64)
        for i, cid in enumerate(canonical):
            v = mapping.get(cid)
            if v is None or isinstance(v, bool):
                continue
            try:
                f = float(v)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"non-numeric value {v!r} for numeric cell_field {key!r}") from exc
            if np.isfinite(f):
                arr[i] = f
        valid = arr[np.isfinite(arr)]
        if not len(valid):
            raise ValueError(f"numeric cell_field {key!r} has no finite values")
        descriptor = {
            "name": key,
            "group": group,
            "label": display_label,
            "kind": "numeric",
            "min": float(valid.min()),
            "max": float(valid.max()),
            "n_valid": int(len(valid)),
            "overlay": True,
        }
        return {
            "kind": "cell_field",
            "key": key,
            "label": display_label,
            "field_kind": "numeric",
            "cell_ids": canonical,
            "array": arr,
            "by_cell": {cid: (None if not np.isfinite(v) else float(v)) for cid, v in zip(canonical, arr)},
            "descriptor": descriptor,
        }

    cat_vals: List[Optional[str]] = []
    counts: Dict[str, int] = {}
    for cid in canonical:
        v = mapping.get(cid)
        if v is None or (isinstance(v, float) and np.isnan(v)):
            cat_vals.append(None)
        else:
            sv = str(v)
            cat_vals.append(sv)
            counts[sv] = counts.get(sv, 0) + 1
    if not counts:
        raise ValueError(f"category cell_field {key!r} has no non-null values")
    if len(counts) > 200:
        raise ValueError(f"category cell_field {key!r} has {len(counts)} categories (max 200)")
    descriptor = {
        "name": key,
        "group": group,
        "label": display_label,
        "kind": "category",
        "categories": [{"value": k, "count": int(v)} for k, v in sorted(counts.items(), key=lambda kv: _natural_key(kv[0]))],
        "n_valid": int(sum(counts.values())),
        "overlay": True,
    }
    return {
        "kind": "cell_field",
        "key": key,
        "label": display_label,
        "field_kind": "category",
        "cell_ids": canonical,
        "values": cat_vals,
        "by_cell": dict(zip(canonical, cat_vals)),
        "descriptor": descriptor,
    }


def _normalize_track(dataset, payload: Dict[str, Any]) -> Dict[str, Any]:
    key = str(payload.get("key") or "").strip()
    if not key:
        raise ValueError("overlay key must be a non-empty string")
    if key in dataset._base_track_names():
        raise ValueError(f"{key!r} already exists in dataset; choose a distinct overlay key")

    known_chroms = _known_chrom_lengths(dataset)
    starts = payload.get("starts")
    ends = payload.get("ends")
    values = payload.get("values")
    chrom = payload.get("chrom")
    chroms = payload.get("chroms")
    if not isinstance(starts, list) or not isinstance(ends, list) or not isinstance(values, list):
        raise ValueError("track overlay requires starts, ends, and values lists")
    n = len(starts)
    if len(ends) != n or len(values) != n:
        raise ValueError("track overlay starts, ends, and values must have the same length")
    if n == 0:
        raise ValueError("track overlay cannot be empty")
    if chroms is not None:
        if not isinstance(chroms, list) or len(chroms) != n:
            raise ValueError("track overlay chroms must match starts length")
        chrom_arr = np.asarray([str(c) for c in chroms], dtype=object)
    elif chrom is not None:
        chrom_arr = np.full(n, str(chrom), dtype=object)
    else:
        raise ValueError("track overlay requires chrom or chroms")

    starts_arr = np.asarray(starts, dtype=np.int64)
    ends_arr = np.asarray(ends, dtype=np.int64)
    if np.any(starts_arr < 0) or np.any(ends_arr <= starts_arr):
        raise ValueError("track bins must satisfy 0 <= start < end")
    vals_arr = np.array([np.nan if v is None else float(v) for v in values], dtype=np.float64)
    vals_arr[~np.isfinite(vals_arr)] = np.nan

    by_chrom: Dict[str, Tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
    for ch in pd.unique(chrom_arr):
        if str(ch) not in known_chroms:
            raise ValueError(f"unknown chromosome {ch!r}")
        mask = chrom_arr == ch
        order = np.argsort(starts_arr[mask], kind="stable")
        by_chrom[str(ch)] = (starts_arr[mask][order], ends_arr[mask][order], vals_arr[mask][order])

    label = str(payload.get("label") or key)
    return {
        "kind": "track",
        "key": key,
        "label": label,
        "by_chrom": by_chrom,
        "descriptor": {"name": key, "level": "overlay", "grid": f"overlay:{key}", "label": label, "overlay": True},
    }


def _normalize_intervals(dataset, payload: Dict[str, Any]) -> Dict[str, Any]:
    key = str(payload.get("key") or "").strip()
    if not key:
        raise ValueError("overlay key must be a non-empty string")
    if key in dataset._base_interval_keys():
        raise ValueError(f"{key!r} already exists in dataset; choose a distinct overlay key")

    columns = payload.get("columns")
    rows = payload.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list):
        raise ValueError("intervals overlay requires columns and rows lists")
    cols = [str(c) for c in columns]
    if not {"chrom", "start", "end"} <= set(cols):
        raise ValueError("intervals overlay requires chrom, start, and end columns")
    df = pd.DataFrame(rows, columns=cols)
    if len(df):
        known_chroms = _known_chrom_lengths(dataset)
        bad_chroms = set(df["chrom"].astype(str).unique()) - set(known_chroms)
        if bad_chroms:
            raise ValueError(f"unknown chromosome(s): {sorted(bad_chroms)}")
        s = pd.to_numeric(df["start"], errors="raise").to_numpy(dtype=np.int64)
        e = pd.to_numeric(df["end"], errors="raise").to_numpy(dtype=np.int64)
        if np.any(s < 0) or np.any(e <= s):
            raise ValueError("intervals must satisfy 0 <= start < end")
        df["chrom"] = df["chrom"].astype(str)
        df["start"] = s
        df["end"] = e

    ikind = payload.get("interval_kind")
    label = str(payload.get("label") or key)
    return {
        "kind": "intervals",
        "key": key,
        "label": label,
        "interval_kind": ikind,
        "df": df,
        "descriptor": {"key": key, "n": int(len(df)), "kind": ikind, "overlay": True},
    }


def _decode_matrix_block(block: Dict[str, Any], known_chroms: Dict[str, int]) -> Dict[str, Any]:
    chrom = str(block.get("chrom") or "").strip()
    if chrom not in known_chroms:
        raise ValueError(f"unknown chromosome {chrom!r}")
    starts = block.get("starts")
    ends = block.get("ends")
    if not isinstance(starts, list) or not isinstance(ends, list) or len(starts) != len(ends) or not starts:
        raise ValueError(f"matrix overlay for {chrom!r} requires non-empty equal-length starts and ends")
    s_arr = np.asarray(starts, dtype=np.int64)
    e_arr = np.asarray(ends, dtype=np.int64)
    if np.any(s_arr < 0) or np.any(e_arr <= s_arr):
        raise ValueError("matrix bins must satisfy 0 <= start < end")
    n = len(s_arr)
    if block.get("matrix_b64") is not None:
        raw = base64.b64decode(str(block["matrix_b64"]))
        if len(raw) != 4 * n * n:
            raise ValueError(f"matrix_b64 length {len(raw)} does not match {n}x{n} float32 ({4 * n * n})")
        mat = np.frombuffer(raw, dtype="<f4").reshape(n, n).copy()
    elif block.get("matrix") is not None:
        rows = block["matrix"]
        if not isinstance(rows, list) or len(rows) != n or any(not isinstance(r, list) or len(r) != n for r in rows):
            raise ValueError(f"matrix must be {n}x{n}")
        mat = np.array([[np.nan if v is None else float(v) for v in r] for r in rows], dtype=np.float32)
    else:
        raise ValueError("matrix overlay requires matrix or matrix_b64")
    mat[~np.isfinite(mat)] = np.nan
    res = int(np.median(e_arr - s_arr)) if n else 0
    return {"chrom": chrom, "starts": s_arr, "ends": e_arr, "matrix": mat, "resolution": res, "length": known_chroms[chrom]}


def _normalize_matrix(dataset, payload: Dict[str, Any]) -> Dict[str, Any]:
    key = str(payload.get("key") or "").strip()
    if not key:
        raise ValueError("overlay key must be a non-empty string")
    if key == "distance" or key in dataset._base_contact_map_keys():
        raise ValueError(f"{key!r} already exists in dataset; choose a distinct overlay key")

    value_kind = str(payload.get("value_kind") or "diff")
    if value_kind not in VALID_MATRIX_VALUE_KINDS:
        raise ValueError(f"value_kind must be one of {VALID_MATRIX_VALUE_KINDS}")

    known_chroms = _known_chrom_lengths(dataset)
    by_chrom: Dict[str, Dict[str, Any]] = {}
    if isinstance(payload.get("by_chrom"), dict) and payload["by_chrom"]:
        for ch, blk in payload["by_chrom"].items():
            b = dict(blk)
            b.setdefault("chrom", ch)
            dec = _decode_matrix_block(b, known_chroms)
            by_chrom[dec["chrom"]] = dec
    else:
        dec = _decode_matrix_block(payload, known_chroms)
        by_chrom[dec["chrom"]] = dec

    resolutions = sorted({b["resolution"] for b in by_chrom.values() if b["resolution"] > 0}) or [1]
    chroms_meta = [{"name": ch, "length": b["length"]} for ch, b in sorted(by_chrom.items())]
    label = str(payload.get("label") or key)
    unit = None if payload.get("unit") is None else str(payload.get("unit"))
    return {
        "kind": "matrix",
        "key": key,
        "label": label,
        "value_kind": value_kind,
        "unit": unit,
        "by_chrom": by_chrom,
        "resolutions": resolutions,
        "chroms": chroms_meta,
    }


def _invalidate_for_kind(dataset, kind: str) -> None:
    if kind == "cell_field":
        dataset._cache.pop("cell_fields", None)
    elif kind == "matrix":
        dataset._cache.pop("contact_maps", None)
        dataset._cache.pop("genome_contacts", None)
        dataset._cache.pop("pseudobulk", None)


def _evict_to_fit(dataset, incoming_bytes: int, replace_key: Optional[Tuple[str, str]] = None) -> List[Dict[str, str]]:
    if incoming_bytes > dataset.max_overlay_bytes:
        raise MemoryError(
            f"payload ({incoming_bytes} B) exceeds max_overlay_bytes ({dataset.max_overlay_bytes} B)"
        )
    evicted: List[Dict[str, str]] = []
    # Keep total bytes of overlays + artifacts within max_overlay_bytes via LRU eviction.
    while dataset._overlay_bytes + incoming_bytes > dataset.max_overlay_bytes:
        if dataset._overlays:
            # Prefer evicting overlays other than the one being replaced, oldest first.
            victim = next((k for k in dataset._overlays if k != replace_key), None)
            if victim is not None:
                old = dataset._overlays.pop(victim)
                dataset._overlay_bytes = max(0, dataset._overlay_bytes - old["bytes"])
                _invalidate_for_kind(dataset, old["kind"])
                evicted.append({"kind": old["kind"], "key": old["key"]})
                continue
        if dataset._artifacts:
            aid, old_art = dataset._artifacts.popitem(last=False)
            dataset._overlay_bytes = max(0, dataset._overlay_bytes - old_art["bytes"])
            evicted.append({"kind": "artifact", "key": aid})
            continue
        break
    if dataset._overlay_bytes + incoming_bytes > dataset.max_overlay_bytes:
        raise MemoryError(
            f"overlay memory budget exceeded ({dataset._overlay_bytes + incoming_bytes} > {dataset.max_overlay_bytes} B)"
        )
    return evicted


def upsert_overlay(dataset, payload: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(payload.get("kind") or "")
    if kind not in VALID_OVERLAY_KINDS:
        raise ValueError(f"overlay kind must be one of {VALID_OVERLAY_KINDS}")
    normalizers = {
        "cell_field": _normalize_cell_field,
        "track": _normalize_track,
        "intervals": _normalize_intervals,
        "matrix": _normalize_matrix,
    }
    rec = normalizers[kind](dataset, payload)
    nbytes = _estimate_bytes(rec)
    rec["bytes"] = nbytes
    rec["updated_at"] = time.time()

    with dataset._overlay_lock:
        map_key = (kind, rec["key"])
        existing = dataset._overlays.get(map_key)
        delta = nbytes - (existing["bytes"] if existing else 0)
        evicted = _evict_to_fit(dataset, max(0, delta), replace_key=map_key)
        if existing is not None:
            dataset._overlay_bytes = max(0, dataset._overlay_bytes - existing["bytes"])
            del dataset._overlays[map_key]
        dataset._overlay_rev += 1
        rec["revision"] = dataset._overlay_rev
        dataset._overlays[map_key] = rec
        dataset._overlay_bytes += nbytes
        _invalidate_for_kind(dataset, kind)
        info = overlay_info(rec)
    return {"overlay": info, "evicted": evicted}


def overlay_info(rec: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "kind": rec["kind"],
        "key": rec["key"],
        "label": rec.get("label") or rec["key"],
        "bytes": int(rec["bytes"]),
        "revision": int(rec["revision"]),
    }


def list_overlays(dataset) -> List[Dict[str, Any]]:
    with dataset._overlay_lock:
        return [overlay_info(rec) for rec in dataset._overlays.values()]


def remove_overlay(dataset, key: str, kind: Optional[str] = None) -> Dict[str, Any]:
    with dataset._overlay_lock:
        matches = [k for k in list(dataset._overlays) if k[1] == key and (kind is None or k[0] == kind)]
        if not matches:
            raise KeyError(key)
        removed = []
        for mk in matches:
            rec = dataset._overlays.pop(mk)
            dataset._overlay_bytes = max(0, dataset._overlay_bytes - rec["bytes"])
            _invalidate_for_kind(dataset, rec["kind"])
            removed.append({"kind": rec["kind"], "key": rec["key"]})
        dataset._overlay_rev += 1
        return {"removed": removed}


def slice_overlay_tracks(dataset, names: List[str], chrom: str, start, end, group=None) -> Dict[str, Any]:
    with dataset._overlay_lock:
        recs = []
        for n in names:
            dataset._overlays.move_to_end(("track", n))
            recs.append(dataset._overlays[("track", n)])
    # All overlay tracks requested together share the same grid (validated by caller).
    rec0 = recs[0]
    blk = rec0["by_chrom"].get(str(chrom))
    if blk is None:
        return {
            "chrom": str(chrom),
            "group": group,
            "bin_starts": [],
            "bin_ends": [],
            "n_spots": [],
            "values": {n: [] for n in names},
        }
    starts, ends, vals = blk
    mask = np.ones(len(starts), dtype=bool)
    if start is not None:
        mask &= ends > int(start)
    if end is not None:
        mask &= starts < int(end)
    s_out = starts[mask]
    e_out = ends[mask]
    v_out = vals[mask]
    return {
        "chrom": str(chrom),
        "group": group,
        "bin_starts": [int(x) for x in s_out],
        "bin_ends": [int(x) for x in e_out],
        "n_spots": [1] * len(s_out),
        "values": {
            names[0]: [None if not np.isfinite(x) else float(x) for x in v_out]
        },
    }


def slice_overlay_matrix(dataset, key: str, chrom: str, start, end, encode_fn, pool_fn) -> bytes:
    with dataset._overlay_lock:
        dataset._overlays.move_to_end(("matrix", key))
        rec = copy.deepcopy(dataset._overlays[("matrix", key)])
    if str(chrom) == GENOME:
        layout = dataset.genome_layout()
        offsets = {c["name"]: int(c["offset"]) for c in layout}
        blocks = []
        total_bins = 0
        for c in layout:
            blk = rec["by_chrom"].get(c["name"])
            if blk is not None:
                blocks.append((c["name"], offsets[c["name"]], blk))
                total_bins += len(blk["starts"])
        if not blocks:
            raise ValueError(f"overlay matrix {key!r} has no chromosome data")
        mat = np.full((total_bins, total_bins), np.nan, dtype=np.float32)
        starts_all = np.zeros(total_bins, dtype=np.int64)
        ends_all = np.zeros(total_bins, dtype=np.int64)
        cur = 0
        for _, off, blk in blocks:
            nb = len(blk["starts"])
            mat[cur:cur + nb, cur:cur + nb] = blk["matrix"]
            starts_all[cur:cur + nb] = blk["starts"] + off
            ends_all[cur:cur + nb] = blk["ends"] + off
            cur += nb
        reducer = np.nansum if rec["value_kind"] == "count" else np.nanmean
        mat, starts_all, ends_all, note = pool_fn(mat, starts_all, ends_all, reducer)
        total_len = sum(int(c["length"]) for c in layout)
        header = {
            "chrom": GENOME,
            "start": 0,
            "end": total_len,
            "resolution": int(rec["resolutions"][0]),
            "value": rec["value_kind"],
            "unit": rec["unit"],
            "overlay": True,
            "revision": rec["revision"],
            "note": "; ".join(x for x in ("whole genome", note) if x) or None,
        }
        return encode_fn(mat, starts_all, ends_all, header)

    blk = rec["by_chrom"].get(str(chrom))
    if blk is None:
        raise ValueError(f"overlay matrix {key!r} has no data on chromosome {chrom!r}")
    s_all, e_all, m_all = blk["starts"], blk["ends"], blk["matrix"]
    lo = 0 if start is None else max(0, int(start))
    hi = int(blk["length"]) if end is None else min(int(blk["length"]), int(end))
    if hi <= lo:
        raise ValueError("empty region")
    idx = np.flatnonzero((e_all > lo) & (s_all < hi))
    if len(idx) == 0:
        raise LookupError(f"no bins of overlay matrix {key!r} in {chrom}:{lo}-{hi}")
    sub = m_all[np.ix_(idx, idx)]
    s_out, e_out = s_all[idx], e_all[idx]
    reducer = np.nansum if rec["value_kind"] == "count" else np.nanmean
    sub, s_out, e_out, note = pool_fn(sub, s_out, e_out, reducer)
    header = {
        "chrom": str(chrom),
        "start": lo,
        "end": hi,
        "resolution": int(blk["resolution"]),
        "value": rec["value_kind"],
        "unit": rec["unit"],
        "overlay": True,
        "revision": rec["revision"],
        "note": note,
    }
    return encode_fn(sub, s_out, e_out, header)


# ----------------------------------------------------------------------
# Artifacts for custom panes (bounded in the same memory budget)
# ----------------------------------------------------------------------


def upsert_artifact(dataset, payload: Dict[str, Any]) -> Dict[str, Any]:
    spec = payload.get("spec")
    if not isinstance(spec, dict) or not spec.get("kind"):
        raise ValueError("artifact requires spec object with kind")
    aid = str(payload.get("id") or f"art_{uuid.uuid4().hex[:12]}")
    rec = {
        "id": aid,
        "kind": str(spec["kind"]),
        "title": payload.get("title") or spec.get("title"),
        "spec": spec,
        "updated_at": time.time(),
    }
    nbytes = _estimate_bytes(rec)
    rec["bytes"] = nbytes
    with dataset._overlay_lock:
        existing = dataset._artifacts.get(aid)
        delta = nbytes - (existing["bytes"] if existing else 0)
        evicted = _evict_to_fit(dataset, max(0, delta))
        if existing is not None:
            dataset._overlay_bytes = max(0, dataset._overlay_bytes - existing["bytes"])
            del dataset._artifacts[aid]
        dataset._artifacts[aid] = rec
        dataset._overlay_bytes += nbytes
    return {"id": aid, "kind": rec["kind"], "title": rec["title"], "bytes": nbytes, "evicted": evicted}


def get_artifact(dataset, artifact_id: str) -> Dict[str, Any]:
    with dataset._overlay_lock:
        rec = dataset._artifacts.get(artifact_id)
        if rec is None:
            raise KeyError(artifact_id)
        dataset._artifacts.move_to_end(artifact_id)
        return copy.deepcopy(rec)


def remove_artifact(dataset, artifact_id: str) -> Dict[str, Any]:
    with dataset._overlay_lock:
        rec = dataset._artifacts.pop(artifact_id, None)
        if rec is None:
            raise KeyError(artifact_id)
        dataset._overlay_bytes = max(0, dataset._overlay_bytes - rec["bytes"])
        return {"removed": artifact_id}
