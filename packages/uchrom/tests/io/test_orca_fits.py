"""uchrom.io.read_orca_fits on ChromTracer tables of Buckley et al. 2026 (tests/fixtures/orca_fits: rows as deposited
of six traces of Expt1 FOV 52 and four of Expt4 FOV 1), checked against the files read with the csv module and a
literal transcription of the authors' MATLAB (TableToDistMap + RemoveBadPts, getGoodIndices)."""

import csv
import math
import shutil

import numpy as np
import pandas as pd
import pytest

from uchrom.datasets._load_imaging import buckley2026_barcodes
from uchrom.io import read_orca_fits
from uchrom.io.orca_fits import remove_bad_points

from tests import FIXTURES

EXPT1 = FIXTURES / "orca_fits" / "expt1" / "052_ORCA_Fits.csv"
EXPT4 = FIXTURES / "orca_fits" / "expt4" / "fov001_ORCA_Fits.csv"
COMBINE, POLYMER = "CombineFOVdataFromFolder", "TableToPolymer"


def _rows(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def _matlab_strays(points, max_jump=250.0, max_dist=2000.0):
    """RemoveBadPts on one trace, line by line: points {barcode (1-based): xyz}, the map as wide as the largest
    barcode; returns the stray barcodes."""
    n = max(points)
    d = [[math.nan] * n for _ in range(n)]
    for i, p in points.items():
        for j, q in points.items():
            d[i - 1][j - 1] = math.dist(p, q)
    jumps = [d[k][k + 1] > max_jump for k in range(n - 1)]                    # NaN > x is false
    stray = set()
    for k in range(1, n - 1):                                                 # [0; diff(jumps)==0] & jumps==1
        if jumps[k] and jumps[k] == jumps[k - 1]:
            stray.add(k + 1)
    for j in range(n):
        col = [v for v in (d[i][j] for i in range(n)) if not math.isnan(v)]
        if col and float(np.median(col)) > max_dist:
            stray.add(j + 1)
    return stray


def test_combine_fov_data_follows_the_authors():
    rows = _rows(EXPT1)
    cd = read_orca_fits(EXPT1, buckley2026_barcodes(), method=COMBINE, trace_prefix="e1_")
    assert cd.uns["xyz_unit"] == "nm" and cd.uns["orca_fits"]["method"] == COMBINE
    by_s = {}
    for r in rows:
        by_s.setdefault(int(r["s"]), {})[int(r["hybe"])] = tuple(float(r[c]) for c in "xyz")
    assert cd.n_traces == len(by_s) and list(cd.traces["s"]) == sorted(by_s)
    assert list(cd.traces["fov"].unique()) == [52]                            # the table's fov is empty: file name
    assert list(cd.traces["stack_index"]) == list(range(1, len(by_s) + 1))
    beyond = sum(1 for r in rows if int(r["hybe"]) > 90)
    assert beyond and cd.uns["orca_fits"]["rows_beyond_loci"] == beyond
    assert cd.n_spots == len(rows) - beyond
    s = cd.spots_with_loci()
    loci = buckley2026_barcodes()
    n_strays = 0
    for k, (sid, pts) in enumerate(sorted(by_s.items())):
        tid = f"e1_f52_s{sid}"
        here = np.flatnonzero(s["trace_id"].astype(str).to_numpy() == tid)
        assert len(here) == sum(1 for b in pts if b <= 90)
        strays = _matlab_strays(pts)
        n_strays += len(strays)
        for i in here:
            b = int(s["bin_id"].iloc[i]) + 1
            assert s["start"].iloc[i] == loci["start"].iloc[b - 1]
            assert np.allclose(cd.coords[i], pts[b])
            assert bool(cd.spot_tracks["stray"].iloc[i]) == (b in strays)
        n_det = sum(1 for b in pts if b <= 90 and b not in strays)
        assert cd.traces.loc[tid, "n_detected"] == n_det
        assert bool(cd.traces.loc[tid, "qc_pass"]) == (25 <= n_det <= 86)
    assert n_strays > 10                                                      # the slice has strays of both kinds
    assert not cd.traces.loc["e1_f52_s370", "qc_pass"] and not cd.traces.loc["e1_f52_s388", "qc_pass"]
    first = next(r for r in rows if r["s"] == "25")
    assert cd.traces.loc["e1_f52_s25", "locus_x"] == float(first["locusX"])
    assert cd.spot_tracks["fitQuality"].notna().all()


def test_table_to_polymer_follows_the_authors():
    rows = _rows(EXPT4)
    cd = read_orca_fits(EXPT4, buckley2026_barcodes(), method=POLYMER)
    fs = sorted({int(r["s"]) for r in rows})                                  # every fs of the table is a polymer
    with_locus = sorted({int(r["s"]) for r in rows if int(r["readout"]) <= 90})
    assert len(with_locus) == len(fs) - 1                                     # one trace has barcode 91 only
    assert list(cd.traces["s"]) == with_locus
    assert cd.uns["orca_fits"]["traces_without_spots"] == 1
    assert list(cd.traces["stack_index"]) == [fs.index(s) + 1 for s in with_locus]
    assert (cd.spot_tracks["stray"] == False).all()                           # noqa: E712  (no RemoveBadPts)
    det = {s: len({int(r["readout"]) for r in rows if int(r["s"]) == s and int(r["readout"]) <= 90}) for s in fs}
    for s in with_locus:
        t = cd.traces[cd.traces["s"] == s].iloc[0]
        assert t["n_detected"] == det[s] and bool(t["qc_pass"]) == (25 <= det[s] <= 86)
    assert not cd.traces["qc_pass"].all() and cd.traces["qc_pass"].any()
    r = next(r for r in rows if r["s"] == "2")
    i = np.flatnonzero((cd.spots["trace_id"].astype(str) == "f1_s2").to_numpy()
                       & (cd.spots["bin_id"].to_numpy() == int(r["readout"]) - 1))
    assert len(i) == 1 and np.allclose(cd.coords[i[0]], [float(r[c]) for c in "xyz"])
    assert np.isclose(cd.spot_tracks["h"].iloc[i[0]], float(r["h"]), rtol=1e-6)


def test_a_chromatic_shift_is_added_by_table_to_polymer_only(tmp_path):
    t = pd.read_csv(EXPT4)
    t["xcShift"], t["ycShift"], t["zcShift"] = 10.0, -20.0, 5.0
    path = tmp_path / "fov001_ORCA_Fits.csv"
    t.to_csv(path, index=False)
    plain = read_orca_fits(EXPT4, buckley2026_barcodes(), method=POLYMER)
    shifted = read_orca_fits(path, buckley2026_barcodes(), method=POLYMER)
    assert np.allclose(shifted.coords - plain.coords, [10.0, -20.0, 5.0])
    combined = read_orca_fits(path, buckley2026_barcodes(), method=COMBINE)
    raw = read_orca_fits(EXPT4, buckley2026_barcodes(), method=COMBINE)
    assert np.allclose(combined.coords, raw.coords)


def test_only_the_widest_fovs_are_stacked(tmp_path):
    """CombineFOVdataFromFolder concatenates only the FOVs whose distance maps have the most barcodes."""
    a = tmp_path / "052_ORCA_Fits.csv"
    shutil.copy(EXPT1, a)
    t = pd.read_csv(EXPT1)
    b = tmp_path / "053_ORCA_Fits.csv"
    t[t["hybe"] < 93].to_csv(b, index=False)                                 # 92 barcodes: left out of the stack
    empty = tmp_path / "054_ORCA_Fits.csv"
    empty.write_text("")
    cd = read_orca_fits([a, b, empty], buckley2026_barcodes(), method=COMBINE)
    tr = cd.traces
    assert cd.uns["orca_fits"]["empty_files"] == 1 and cd.uns["orca_fits"]["barcodes_per_fov"] == [92, 93]
    assert tr.loc[tr["fov"] == 52, "in_stack"].all() and not tr.loc[tr["fov"] == 53, "in_stack"].any()
    assert tr.loc[tr["fov"] == 53, "stack_index"].isna().all() and not tr.loc[tr["fov"] == 53, "qc_pass"].any()


def test_remove_bad_points_on_a_toy_trace():
    p = np.zeros((1, 6, 3))
    p[0, :, 0] = [0, 100, 600, 200, 300, 400]                                 # barcode 3 jumps out and back
    p[0, 5] = np.nan
    stray = remove_bad_points(p, max_jump=250, max_dist=2000)
    assert stray[0].tolist() == [False, False, True, False, False, False]
    q = np.zeros((1, 4, 3))
    q[0, :, 0] = [0, 10, 20, 9000]                                            # the last is far from the others
    assert remove_bad_points(q)[0].tolist() == [False, False, False, True]


def test_unknown_method_is_refused():
    with pytest.raises(ValueError, match="method"):
        read_orca_fits(EXPT4, buckley2026_barcodes(), method="byHybe")


def test_strays_flagged_for_table_to_polymer_are_still_counted():
    plain = read_orca_fits(EXPT1, buckley2026_barcodes(), method=POLYMER)
    flagged = read_orca_fits(EXPT1, buckley2026_barcodes(), method=POLYMER, flag_strays=True)
    assert flagged.spot_tracks["stray"].any() and not plain.spot_tracks["stray"].any()
    assert (flagged.traces["n_detected"] == plain.traces["n_detected"]).all()
    assert flagged.uns["orca_fits"]["strays_flagged"] and not flagged.uns["orca_fits"]["strays_counted_out"]
