"""Gate 1 tests for ephemeral overlays, custom artifacts, LRU bounds, and hosted isolation."""

import hashlib
import struct
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from chromdata import ChromData  # noqa: E402
from uchrom_browser.data import DatasetStore, decode_matrix  # noqa: E402
from uchrom_browser.hosted import HostedConfig  # noqa: E402
from uchrom_browser.server import create_app  # noqa: E402


def _snapshot_dir(root: Path):
    snap = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            st = p.stat()
            snap[str(p.relative_to(root))] = (st.st_mtime_ns, st.st_size, hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _make_store(tmp_path: Path, name: str = "toy.chromdata.zarr", n_cells: int = 4) -> Path:
    rng = np.random.default_rng(7)
    n_bins = 6
    rows = []
    coords = []
    for ci in range(n_cells):
        cid = f"c{ci}"
        for bi in range(n_bins):
            rows.append({
                "chrom": "chr1",
                "start": bi * 1000,
                "end": (bi + 1) * 1000,
                "trace_id": f"{cid}_t0",
                "cell_id": cid,
            })
            coords.append(rng.normal(size=3) + ci * 2.0)
    spots = pd.DataFrame(rows)
    cells = pd.DataFrame({"cell_type": ["A" if i < n_cells // 2 else "B" for i in range(n_cells)]},
                         index=[f"c{i}" for i in range(n_cells)])
    cd = ChromData(np.asarray(coords, dtype=np.float32), spots, cells=cells, uns={"xyz_unit": "um"})
    path = tmp_path / name
    cd.write(path)
    return path


def test_all_four_overlay_kinds_and_source_zarr_immutability(tmp_path):
    store_path = _make_store(tmp_path)
    before = _snapshot_dir(store_path)

    client = TestClient(create_app())
    ds = client.post("/api/datasets", json={"path": str(store_path)}).json()
    ds_id = ds["id"]

    # 1. cell_field (category + numeric) + field:<key>=<val> group query
    r = client.post(f"/api/datasets/{ds_id}/overlays", json={
        "kind": "cell_field",
        "key": "ai_subtype",
        "cell_ids": ["c0", "c1", "c2", "c3"],
        "values": ["hot", "hot", "cold", "cold"],
    })
    assert r.status_code == 200
    assert r.json()["summary"]["overlay_revision"] == 1
    assert any(f["name"] == "ai_subtype" and f.get("overlay") for f in r.json()["summary"]["cell_fields"])
    cv = client.get(f"/api/datasets/{ds_id}/cell_values", params={"field": "ai_subtype"}).json()
    assert cv["values"] == ["hot", "hot", "cold", "cold"]
    gc = client.get(f"/api/datasets/{ds_id}/group_cells", params={"group": "field:ai_subtype=hot"}).json()
    assert gc["cells"] == ["c0", "c1"]

    # 2. track (works on backed store without hitting sampling error!)
    r = client.post(f"/api/datasets/{ds_id}/overlays", json={
        "kind": "track",
        "key": "diff_insulation",
        "chrom": "chr1",
        "starts": [0, 1000, 2000, 3000],
        "ends": [1000, 2000, 3000, 4000],
        "values": [-0.5, 0.25, None, 1.2],
    })
    assert r.status_code == 200
    tr = client.get(f"/api/datasets/{ds_id}/tracks", params={"names": "diff_insulation", "chrom": "chr1", "start": 500, "end": 3500}).json()
    assert tr["bin_starts"] == [0, 1000, 2000, 3000]
    assert tr["values"]["diff_insulation"] == [-0.5, 0.25, None, 1.2]
    # Whole-genome track route also works cleanly
    trg = client.get(f"/api/datasets/{ds_id}/tracks", params={"names": "diff_insulation", "chrom": "*"}).json()
    assert len(trg["bin_starts"]) == 4

    # 3. intervals
    r = client.post(f"/api/datasets/{ds_id}/overlays", json={
        "kind": "intervals",
        "key": "ai_loops",
        "interval_kind": "pair",
        "columns": ["chrom", "start", "end", "start2", "end2", "label"],
        "rows": [["chr1", 0, 1000, 3000, 4000, "loop1"]],
    })
    assert r.status_code == 200
    iv = client.get(f"/api/datasets/{ds_id}/intervals/ai_loops", params={"chrom": "chr1", "start": 0, "end": 5000}).json()
    assert iv["rows"] == [["chr1", 0, 1000, 3000, 4000, "loop1"]]

    # 4. matrix (signed diff)
    mat = np.array([[0.0, -1.5, 0.8], [-1.5, 0.0, 2.0], [0.8, 2.0, np.nan]], dtype="<f4")
    import base64
    r = client.post(f"/api/datasets/{ds_id}/overlays", json={
        "kind": "matrix",
        "key": "delta_d",
        "value_kind": "diff",
        "unit": "um",
        "chrom": "chr1",
        "starts": [0, 1000, 2000],
        "ends": [1000, 2000, 3000],
        "matrix_b64": base64.b64encode(mat.tobytes()).decode("ascii"),
    })
    assert r.status_code == 200
    buf = client.get(f"/api/datasets/{ds_id}/contacts/delta_d", params={"chrom": "chr1", "start": 0, "end": 3000}).content
    dec = decode_matrix(buf)
    assert dec["header"]["value"] == "diff"
    assert dec["header"]["overlay"] is True
    np.testing.assert_allclose(dec["matrix"], mat, equal_nan=True)

    # Whole-genome matrix route
    buf_all = client.get(f"/api/datasets/{ds_id}/contacts/delta_d", params={"chrom": "*"}).content
    dec_all = decode_matrix(buf_all)
    assert dec_all["header"]["chrom"] == "*"
    assert dec_all["matrix"].shape == (3, 3)

    # Built-in key collision rejected (422)
    r_col = client.post(f"/api/datasets/{ds_id}/overlays", json={
        "kind": "cell_field",
        "key": "cell_type",
        "cell_ids": ["c0"],
        "values": ["X"],
    })
    assert r_col.status_code == 422

    # Delete overlay -> 404 on subsequent read
    r_del = client.delete(f"/api/datasets/{ds_id}/overlays/delta_d")
    assert r_del.status_code == 200
    assert client.get(f"/api/datasets/{ds_id}/contacts/delta_d", params={"chrom": "chr1"}).status_code == 404

    # Verify source .chromdata.zarr is 100% untouched
    after = _snapshot_dir(store_path)
    assert before == after


def test_overlay_lru_eviction_and_oversize_413(tmp_path):
    store_path = _make_store(tmp_path)
    store = DatasetStore(max_overlay_bytes=4096)
    client = TestClient(create_app(store=store))
    ds = client.post("/api/datasets", json={"path": str(store_path)}).json()
    ds_id = ds["id"]

    # Oversize single overlay -> 413
    big = np.zeros((64, 64), dtype="<f4")
    import base64
    r_big = client.post(f"/api/datasets/{ds_id}/overlays", json={
        "kind": "matrix",
        "key": "too_big",
        "chrom": "chr1",
        "starts": list(range(0, 6400, 100)),
        "ends": list(range(100, 6500, 100)),
        "matrix_b64": base64.b64encode(big.tobytes()).decode("ascii"),
    })
    assert r_big.status_code == 413

    # LRU eviction across multiple moderate tracks
    for i in range(5):
        r = client.post(f"/api/datasets/{ds_id}/overlays", json={
            "kind": "track",
            "key": f"tr_{i}",
            "chrom": "chr1",
            "starts": list(range(0, 400, 10)),
            "ends": list(range(10, 410, 10)),
            "values": [float(i)] * 40,
        })
        assert r.status_code == 200
    listed = [o["key"] for o in client.get(f"/api/datasets/{ds_id}/overlays").json()]
    assert "tr_0" not in listed
    assert "tr_4" in listed

    # Reading an older overlay refreshes its LRU recency so the untouched newer one is evicted instead
    lru_store = DatasetStore(max_overlay_bytes=4096)
    lru_client = TestClient(create_app(store=lru_store))
    lru_ds = lru_client.post("/api/datasets", json={"path": str(store_path)}).json()["id"]
    for name in ("ov_a", "ov_b"):
        assert lru_client.post(f"/api/datasets/{lru_ds}/overlays", json={
            "kind": "track",
            "key": name,
            "chrom": "chr1",
            "starts": list(range(0, 600, 10)),
            "ends": list(range(10, 610, 10)),
            "values": [1.0] * 60,
        }).status_code == 200
    # Touch ov_a via read
    assert lru_client.get(f"/api/datasets/{lru_ds}/tracks", params={"names": "ov_a", "chrom": "chr1"}).status_code == 200
    # Insert ov_c forcing eviction of 1 item -> ov_b (LRU) should be evicted while ov_a survives
    assert lru_client.post(f"/api/datasets/{lru_ds}/overlays", json={
        "kind": "track",
        "key": "ov_c",
        "chrom": "chr1",
        "starts": list(range(0, 600, 10)),
        "ends": list(range(10, 610, 10)),
        "values": [3.0] * 60,
    }).status_code == 200
    surviving = [o["key"] for o in lru_client.get(f"/api/datasets/{lru_ds}/overlays").json()]
    assert "ov_a" in surviving and "ov_b" not in surviving and "ov_c" in surviving


def test_hosted_overlay_isolation_and_blanket_403_control(tmp_path):
    store_path = _make_store(tmp_path, name="toy.chromdata.zarr")
    app = create_app(atlas=str(tmp_path), hosted=HostedConfig(allowed_prefixes=[str(tmp_path)], max_overlay_bytes=65536))
    a, b = TestClient(app), TestClient(app)

    da = a.post("/api/datasets", json={"path": str(store_path)}).json()
    db = b.post("/api/datasets", json={"path": str(store_path)}).json()

    ra = a.post(f"/api/datasets/{da['id']}/overlays", json={
        "kind": "cell_field",
        "key": "secret_score",
        "cell_ids": ["c0", "c1"],
        "values": [1.0, 2.0],
    })
    assert ra.status_code == 200
    assert len(a.get(f"/api/datasets/{da['id']}/overlays").json()) == 1
    assert b.get(f"/api/datasets/{db['id']}/overlays").json() == []
    assert b.get(f"/api/datasets/{db['id']}/cell_values", params={"field": "secret_score"}).status_code == 404

    # Blanket 403 on all /api/control/* and /api/agui/* routes in hosted mode
    assert a.get("/api/control/tools").status_code == 403
    assert a.get("/api/control/pages").status_code == 403
    assert a.get("/api/control/events", params={"page": "p1"}).status_code == 403
    assert a.post("/api/control/state", json={"page": "p1", "revision": 1, "state": {}}).status_code == 403
    assert a.get("/api/control/state").status_code == 403
    assert a.post("/api/control/actions", json={"name": "describe_workspace"}).status_code == 403
    assert a.get("/api/agui/events").status_code == 403
    assert a.post("/api/agui/activity", json={"id": "a1", "status": "running", "text": "x"}).status_code == 403
