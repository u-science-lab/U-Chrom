"""uchrom.fea.contact_ps: contact decay P(s) of linked / embedded maps (per-cell and bulk), genomic windows;
radius_of_gyration on a genomic window."""

import numpy as np
import pandas as pd
import pytest

cooler = pytest.importorskip("cooler")

from chromdata import ChromData  # noqa: E402
from chromdata.testing import LINKED_RES, linked_store  # noqa: E402

from uchrom.fea import contact_ps, log_bin_ps, radius_of_gyration  # noqa: E402


def _dense(uri, chrom):
    return np.triu(cooler.Cooler(uri).matrix(balance=False).fetch(chrom)).astype(float)


def _reference(mats, b0=None, b1=None):
    """P(s) summed directly over dense upper-triangle matrices (one per chromosome)."""
    diag, pairs = {}, {}
    total = 0.0
    for m in mats:
        m = m[b0:b1, b0:b1]
        n = m.shape[0]
        total += m.sum()
        for k in range(1, n):
            diag[k] = diag.get(k, 0.0) + np.diagonal(m, k).sum()
            pairs[k] = pairs.get(k, 0) + n - k
    ks = sorted(diag)
    p = np.array([diag[k] / pairs[k] / total for k in ks])
    s = np.array(ks) * LINKED_RES
    ok = p > 0
    slope = np.polyfit(np.log10(s[ok]), np.log10(p[ok]), 1)[0]
    return p, slope, total


@pytest.fixture(scope="module")
def stores(tmp_path_factory):
    pytest.importorskip("anndata")
    from chromdata.embedded import embed_links

    d = tmp_path_factory.mktemp("ps")
    linked, emb = linked_store(d)
    embed_links(emb)
    return d, ChromData.read(linked), ChromData.read(emb, backed=True)


def test_per_cell_maps_summed_match_a_direct_sum(stores):
    d, cd, _ = stores
    scool = str(d / "cells.scool")
    for cells in (None, ["c0", "c2"]):
        names = cells or ["c0", "c1", "c2"]
        for chrom in (None, "chr1"):
            mats = [sum(_dense(f"{scool}::/cells/{c}", ch) for c in names)
                    for ch in ([chrom] if chrom else ["chr1", "chr2"])]
            p, slope, total = _reference(mats)
            t = contact_ps(cd, "cells", chrom=chrom, cells=cells)
            np.testing.assert_allclose(t["p"].to_numpy(), p, rtol=1e-12)
            assert t.attrs["slope"] == pytest.approx(slope, rel=1e-12)
            assert t.attrs["total_cis_contacts"] == total
            assert t.attrs["n_cells"] == len(names) and t.attrs["resolution"] == LINKED_RES
            assert list(t["s_bp"]) == [k * LINKED_RES for k in range(1, len(t) + 1)]


def test_window_keeps_pixels_with_both_bins_inside(stores):
    d, cd, _ = stores
    scool = str(d / "cells.scool")
    m = sum(_dense(f"{scool}::/cells/{c}", "chr1") for c in ("c0", "c1", "c2"))
    # [150, 520) overlaps bins 1..5 (100 bp bins)
    p, slope, total = _reference([m], 1, 6)
    t = contact_ps(cd, "cells", chrom="chr1", start=150, end=520)
    np.testing.assert_allclose(t["p"].to_numpy(), p, rtol=1e-12)
    assert t.attrs["total_cis_contacts"] == total
    assert (t.attrs["start"], t.attrs["end"]) == (150, 520)
    with pytest.raises(ValueError, match="one chromosome"):
        contact_ps(cd, "cells", start=0, end=100)
    with pytest.raises(ValueError, match="greater"):
        contact_ps(cd, "cells", chrom="chr1", start=300, end=200)
    with pytest.raises(ValueError, match="unknown chromosome"):
        contact_ps(cd, "cells", chrom="chrZ")


def test_embedded_copy_equals_linked_files(stores):
    _, cd, emb = stores
    assert "cells" in emb.embedded_links()["contacts"]
    for kw in ({}, {"chrom": "chr2"}, {"chrom": "chr1", "start": 100, "end": 500}, {"cells": ["c1"]}):
        a = contact_ps(cd, "cells", **kw)
        b = contact_ps(emb, "cells", **kw)
        pd.testing.assert_frame_equal(a, b)
        assert a.attrs == b.attrs
    for res in (LINKED_RES, 2 * LINKED_RES):              # a bulk multi-resolution map
        a = contact_ps(cd, "bulk", resolution=res)
        b = contact_ps(emb, "bulk", resolution=res)
        pd.testing.assert_frame_equal(a, b)
        assert a.attrs["resolution"] == res and a.attrs["n_cells"] is None
    assert contact_ps(cd, "bulk").attrs["resolution"] == LINKED_RES   # the finest level that fits
    with pytest.raises(ValueError, match="not per-cell"):
        contact_ps(cd, "bulk", cells=["c0"])
    with pytest.raises(KeyError):
        contact_ps(cd, "nope")


def test_bulk_map_matches_a_direct_sum(stores):
    d, cd, _ = stores
    uri = f"{d / 'bulk.mcool'}::/resolutions/{LINKED_RES}"
    p, slope, _ = _reference([_dense(uri, "chr1"), _dense(uri, "chr2")])
    t = contact_ps(cd, "bulk", resolution=LINKED_RES)
    np.testing.assert_allclose(t["p"].to_numpy(), p, rtol=1e-12)
    assert t.attrs["slope"] == pytest.approx(slope, rel=1e-12)


def test_log_bins_and_results(stores):
    _, cd, _ = stores
    t = contact_ps(cd, "cells")
    b = log_bin_ps(t, n_bins=3)
    assert b["n_contacts"].sum() == t["n_contacts"].sum()
    np.testing.assert_allclose(b["p"], b["n_contacts"] / b["n_pairs"] / t.attrs["total_cis_contacts"])
    out = contact_ps(cd, "cells", key_added="ps.cells", copy=True)
    assert isinstance(out, ChromData) and "ps.cells" in out.results and "ps.cells" not in cd.results


def test_browser_stats_ps_gives_the_same_numbers(stores):
    data = pytest.importorskip("uchrom_browser.data")
    _, cd, emb = stores
    for obj in (cd, emb):
        ds = data.Dataset(id="d1", name="x", path=str(obj._links_from()), cd=obj)
        for kw in ({}, {"chrom": "chr1"}, {"chrom": "chr1", "start": 150, "end": 520}):
            r = ds.stats_ps("cells", **kw)
            t = contact_ps(obj, "cells", **kw)
            assert t.attrs["slope"] == r["slope"]
            assert t.attrs["total_cis_contacts"] == r["total_cis_contacts"]
            b = log_bin_ps(t)
            np.testing.assert_array_equal(b["p"].to_numpy(), np.asarray(r["p"]))
            np.testing.assert_array_equal(b["s_bp"].to_numpy(), np.asarray(r["sep_bp"]))


def test_rg_on_a_window():
    rng = np.random.default_rng(0)
    starts = np.arange(0, 1000, 100)
    rows = []
    for t in ("t0", "t1"):
        for s in starts:
            rows.append(("chr1", s, s + 100, t, "c0"))
    spots = pd.DataFrame(rows, columns=["chrom", "start", "end", "trace_id", "cell_id"])
    xyz = rng.normal(size=(len(spots), 3))
    cd = ChromData(xyz, spots)
    rg = radius_of_gyration(cd, "chr1", start=250, end=520)    # bins 200, 300, 400, 500
    for t in ("t0", "t1"):
        sel = (spots["trace_id"] == t) & (spots["end"] > 250) & (spots["start"] < 520)
        pos = xyz[sel.to_numpy()]
        assert rg[t] == pytest.approx(np.sqrt(((pos - pos.mean(0)) ** 2).sum(1).mean()))
    df = cd.to_dataframe()
    pd.testing.assert_series_equal(radius_of_gyration(df, "chr1", start=250, end=520), rg)
    assert radius_of_gyration(cd, "chr1", start=950, end=1000).isna().all()    # one spot per trace
    with pytest.raises(ValueError, match="one chromosome"):
        radius_of_gyration(cd, start=0, end=10)
