"""uchrom.io.read_mina_mat on slices of Cheng et al. 2026's MATLAB v7.3 trace files (tests/fixtures/cheng2026_mina,
cut by apps/atlas/recipes/cheng2026_mina/trim_test_fixtures.py with the original layout): the per-cell layout
(``ChrFOVNew``, genome-wide DNA-MERFISH of a tonsil field) and the per-trace layout (``ChrAll``, 10-kb tracing of IGH,
IGL and the 3'RR in Ramos cells), read as the ``cheng2026_*`` loaders read them.  Expected values were read from the
original files with plain h5py; the fixtures are also walked here with h5py, independently of the reader."""

import h5py
import numpy as np
import pandas as pd
import pytest

from uchrom.datasets._load_imaging import _cheng2026_fine_loci, cheng2026_targets
from uchrom.io import read_mina_mat

from tests import FIXTURES

D = FIXTURES / "cheng2026_mina"
CELLS = D / "ChrFOV_withAnnotation_58_cells.mat"
IGH, IGL, RR3 = (D / f"ChrAll_{lib}_0hr_traces.mat" for lib in ("IGH", "IGL", "3RR"))

#: elements 0-9, 12, 39 of Tonsil_DNAMER/Rep4/ChrList/ChrFOV_withAnnotation_58.mat (97 cells), from the original:
#: (FOVid, CellID, TraceNum, traces with a detected locus, loci with r == 1)
ORIGINAL_CELLS = [(58, 2, 1, 1, 3), (58, 3, 2, 2, 12), (58, 10, 1, 1, 7), (58, 18, 2, 2, 23), (58, 20, 2, 2, 28),
                  (58, 21, 3, 3, 19), (58, 22, 1, 1, 7), (58, 36, 1, 1, 18), (58, 37, 4, 4, 39), (58, 38, 1, 1, 9),
                  (58, 46, 7, 7, 103), (58, 114, 11, 11, 187)]
#: (CellID, Traces entry = ChrID, copy, loci in the trace, detected, first detected locus (0-based), its x, y, z)
ORIGINAL_SPOTS = [
    (2, 21, 1, 13, 3, 2, (6.703101815489357, 10.324984756403358, 4.244650495773046)),
    (10, 23, 1, 23, 7, 0, (1.7897121233661093, 69.15025397079617, 5.633138897077088)),
    (46, 18, 1, 29, 7, 15, (6.076449318497844, 79.73415285159757, 5.406631698704075)),
    (46, 18, 2, 29, 7, 15, (9.322541674630958, 76.93988596420556, 4.128635069815812)),
    (114, 11, 3, 58, 29, 2, (23.878722505855905, 57.14916607614096, 1.4351683989648356)),
    (114, 23, 1, 23, 6, 2, (24.247714550849835, 53.3154050798858, 2.132544852464866)),
]
#: chromosome entries with a trace (cell -> ChrIDs; copies counted), from the original
ORIGINAL_CHROMS = {2: [21], 3: [19, 21], 10: [23], 18: [5, 18], 20: [4, 9], 21: [13, 20, 23], 22: [20], 36: [2],
                   37: [1, 20, 21, 23], 38: [18], 46: [4, 8, 13, 14, 18, 18, 20],
                   114: [2, 11, 11, 11, 12, 14, 17, 21, 22, 22, 23]}

#: per-trace layout, from the originals (Ramos_IgG_10kb/{IGH,IGL}/ChrAll_0hr.mat: 11,381 / 5,772 elements, replicate 2
#: from element 6958 / 3663; Ramos_3PRR_10kb/ChrAll_0hr.mat: 5,205, from 1024): the elements kept, as (element, FOV,
#: CellID, loci in the trace, detected, first detected locus (0-based), its x, y, z)
PER_TRACE = {
    "IGH": [
        (6948, 74, 155, 48, 38, 1, (51.07334334424415, 82.54236734973739, 6.206064046056152)),
        (6949, 74, 10, 48, 39, 0, (146.1321615420535, 1.155370147224244, 3.1420034653643114)),
        (6950, 74, 137, 48, 35, 2, (129.5353707769709, 65.10568148480242, 6.335041806795746)),
        (6951, 74, 353, 48, 25, 4, (111.42728439225499, 202.01159997002782, 6.194075375207424)),
        (6952, 74, 358, 48, 22, 7, (160.68122288527695, 205.55379731209095, 7.789761187072789)),
        (6953, 74, 47, 48, 43, 0, (200.83085270914674, 22.92996439527535, 3.9987045408883)),
        (6954, 74, 137, 48, 35, 0, (126.55372548524528, 70.5747031541993, 2.471866772088469)),
        (6955, 74, 9, 48, 34, 7, (101.80575298897107, 1.0723526288940053, 6.969661088585773)),
        (6956, 74, 197, 48, 36, 0, (155.7497869074041, 100.20548527304845, 4.051426675690802)),
        (6957, 74, 117, 48, 33, 13, (179.5873250469086, 54.457508779522584, 3.629335058623779)),
        (6958, 0, 6, 48, 29, 0, (108.14526346866107, 13.82098299213342, 1.6227091626554941)),
        (6959, 0, 131, 48, 27, 0, (113.618441729389, 129.52808929391344, 4.095912156079689)),
        (6960, 0, 115, 48, 29, 0, (113.41079266917663, 116.76768242886735, 4.645696396204663)),
        (6961, 0, 121, 48, 27, 0, (147.49024008951562, 119.2671603760704, 5.6273650464251945)),
        (6962, 0, 73, 48, 40, 0, (201.15993434964042, 71.72458674555989, 6.404350176686392)),
        (6963, 0, 6, 48, 30, 0, (109.76529097940839, 18.473976671271664, 3.4041644787233665)),
        (6964, 0, 69, 48, 25, 0, (209.57632266749374, 71.97478103955099, 8.76770776693287)),
        (6965, 0, 78, 48, 29, 0, (137.9223922080782, 80.24962437301221, 5.272619222933404)),
        (6966, 0, 129, 48, 30, 0, (97.05520751856884, 125.4079178369423, 6.66620510824989)),
        (6967, 0, 41, 48, 24, 0, (180.59013502079816, 46.16112941992273, 3.988951765687112)),
    ],
    "IGL": [
        (3653, 74, 306, 25, 13, 1, (216.3054127943551, 176.2892495398414, 5.744640421014476)),
        (3654, 74, 208, 25, 16, 0, (210.6247192146817, 104.73909728472277, 7.682431919450096)),
        (3655, 74, 241, 25, 11, 2, (197.1354111011009, 128.27868734427966, 5.441495042891651)),
        (3656, 74, 272, 25, 17, 1, (210.30614325952445, 154.39035474809393, 6.924530080482551)),
        (3657, 74, 337, 25, 12, 2, (119.19663995818051, 191.58254670740126, 5.263676673060537)),
        (3658, 74, 116, 25, 17, 1, (96.67014354669655, 56.34223585254011, 3.862241520535505)),
        (3659, 74, 190, 25, 14, 0, (213.17145193724798, 92.47481549014995, 4.885480670907595)),
        (3660, 74, 47, 25, 17, 0, (198.78121146382577, 25.247371943734574, 4.06719369457895)),
        (3661, 74, 241, 25, 12, 6, (196.4040070282131, 123.446959802935, 2.6899107110657274)),
        (3662, 74, 36, 25, 13, 7, (220.8651483233738, 14.189358762894626, 4.544762533546999)),
        (3663, 0, 129, 25, 16, 0, (96.54013388342547, 127.96754643365757, 4.9339400356181855)),
        (3664, 0, 115, 25, 13, 0, (108.16340833617096, 120.45082488496682, 5.254221158228724)),
        (3665, 0, 48, 25, 15, 0, (188.462407644142, 54.84684968630534, 4.112809875437311)),
        (3666, 0, 64, 25, 21, 0, (108.82289965355628, 68.01896985015355, 4.154997646558053)),
        (3667, 0, 115, 25, 15, 0, (110.56857047077007, 115.93211636394543, 7.292945233372712)),
        (3668, 0, 121, 25, 14, 0, (149.46170741633483, 121.25348095879976, 4.053361196001599)),
        (3669, 0, 71, 25, 13, 0, (178.15263361454473, 70.61424451510979, 8.116144656632803)),
        (3670, 0, 73, 25, 13, 0, (201.80618323091002, 75.34614926807157, 3.1746497854817477)),
        (3671, 0, 79, 25, 12, 0, (89.59241445328108, 78.57462080884252, 5.544194340998952)),
        (3672, 0, 84, 25, 11, 0, (10.164558868801777, 85.88315727581507, 2.837089436590825)),
    ],
    "3RR": [
        (1016, 20, 86, 8, 4, 2, (88.65493264547335, 28.536942606336414, 8.768278837752174)),
        (1017, 20, 136, 8, 8, 0, (197.89133364511173, 45.07469430168682, 2.153727253705797)),
        (1018, 20, 482, 8, 6, 0, (123.78535217865264, 190.74539267294384, 3.1031499337733326)),
        (1019, 20, 59, 8, 6, 2, (175.39618522936505, 16.384906808940354, 4.5921738773281175)),
        (1020, 20, 462, 8, 8, 0, (151.54617402165795, 184.73454405948584, 4.499720930588959)),
        (1021, 20, 425, 8, 6, 2, (96.54915930606231, 174.08942325896663, 1.6665487720406518)),
        (1022, 20, 302, 8, 7, 0, (88.55567998807155, 121.91199352278078, 4.879873054542376)),
        (1023, 20, 14, 8, 6, 0, (142.59719656628695, 1.4901919036802993, 5.3696791652981055)),
        (1024, 0, 196, 8, 7, 0, (85.82075005227944, 138.67255546757445, 1.6279412137155143)),
        (1025, 0, 265, 8, 5, 0, (10.401093156601961, 185.2920047567923, 2.2724303258584344)),
        (1026, 0, 236, 8, 7, 0, (56.072934456163814, 167.02863371266767, 2.725957403700538)),
        (1027, 0, 217, 8, 8, 0, (138.22833741775486, 155.71385920946577, 3.407271838913388)),
        (1028, 0, 78, 8, 6, 0, (11.720651947026141, 55.83384579910881, 3.2736657546760948)),
        (1029, 0, 180, 8, 5, 0, (76.90034476800857, 126.6600509485188, 5.658720330571441)),
        (1030, 0, 180, 8, 7, 0, (71.89573768272543, 123.70901652987429, 3.3646545347669665)),
        (1031, 0, 257, 8, 7, 0, (100.53311623585607, 179.29263668085764, 4.334789318405967)),
    ],
}
#: per-trace fields of a few elements, from the originals: rg, CellLableAssign, CellLableValues, Center
TRACE_FIELDS = {
    ("IGH", 6948): (0.28897957, 1, (10795.52441692, 4264.90156055, 3661.57210515, 1273.49164699), (473, 764)),
    ("IGH", 6967): (0.24542506, 1, (897.28057818, 181.83793552, 264.97727738, 151.39803895), (1673, 427)),
    ("IGL", 3654): (0.20826401, 1, (10636.14374445, 2301.93630637, 3524.87348561, 4338.96124337), (1950, 970)),
    ("3RR", 1016): (0.06158661, 1, (8726.30410169, 2007.71048974, 2734.57606837, 2756.01473895), (821, 264)),
}


def _vec(o):
    return np.asarray(o[()], float).ravel()


def _raw(path):
    """The elements of a fixture, walked with h5py: per-cell -> {CellID: [(ChrID, copy, r, xyz), ...]}, per-trace ->
    [dict of the element's fields]."""
    with h5py.File(path, "r") as f:
        name = next(k for k in f if not k.startswith("#"))
        g = f[name]
        refs = {k: g[k][()].ravel(order="F") for k in g}
        n = len(refs[next(iter(refs))])
        if name.startswith("ChrFOV"):
            out = {}
            for i in range(n):
                cell = int(_vec(f[refs["CellID"][i]])[0])
                rows = out.setdefault(cell, [])
                for ci, c in enumerate(f[refs["Traces"][i]][()].ravel(order="F"), start=1):
                    t = f[c]
                    if isinstance(t, h5py.Dataset):                  # empty cell entry
                        assert t.attrs.get("MATLAB_empty", 0)
                        continue
                    first = t[next(iter(t))]
                    if first.dtype == h5py.ref_dtype:                # struct array: one element per copy
                        copies = [{q: _vec(f[t[q][()].ravel(order="F")[j]]) for q in ("r", "x", "y", "z", "ChrID")}
                                  for j in range(first.size)]
                    else:
                        copies = [{q: _vec(t[q]) for q in ("r", "x", "y", "z", "ChrID")}]
                    for k, c2 in enumerate(copies, start=1):
                        rows.append((ci, int(c2["ChrID"][0]), k, c2["r"], np.stack([c2["x"], c2["y"], c2["z"]], 1)))
            return out
        return [{k: (None if f[refs[k][i]].attrs.get("MATLAB_empty", 0) else _vec(f[refs[k][i]])) for k in refs}
                for i in range(n)]


def _spots(cd):
    s = cd.spots_with_loci()
    s = s.assign(trace_id=s["trace_id"].astype(str), chrom=s["chrom"].astype(str),
                 x=cd.coords[:, 0], y=cd.coords[:, 1], z=cd.coords[:, 2])
    return s


# ---------------------------------------------------------------------------------------------------------- per cell

@pytest.fixture(scope="module")
def tonsil():
    """As build_cheng2026_tonsil reads a field of view."""
    return read_mina_mat(CELLS, cheng2026_targets(), cell_prefix="rep4_", cell_fields=("TraceNum",))


def test_per_cell_cells_and_counts(tonsil):
    cd = tonsil
    assert list(cd.cells.index) == [f"rep4_{fov}_{cid}" for fov, cid, *_ in ORIGINAL_CELLS]
    assert cd.cells["fov"].tolist() == [fov for fov, *_ in ORIGINAL_CELLS]
    assert cd.cells["cell_label"].tolist() == [cid for _, cid, *_ in ORIGINAL_CELLS]
    assert cd.cells["TraceNum"].tolist() == [tn for _, _, tn, *_ in ORIGINAL_CELLS]       # per-cell field carried over
    assert cd.cells["n_traces"].tolist() == [nt for *_, nt, _ in ORIGINAL_CELLS]
    assert len(cd.traces) == sum(nt for *_, nt, _ in ORIGINAL_CELLS) == 36
    assert len(cd.coords) == sum(ns for *_, ns in ORIGINAL_CELLS) == 455
    s = _spots(cd)
    per_cell = s.groupby(s["cell_id"].astype(str), sort=False).size()
    assert [per_cell[f"rep4_58_{cid}"] for _, cid, *_ in ORIGINAL_CELLS] == [ns for *_, ns in ORIGINAL_CELLS]
    assert cd.uns["xyz_unit"] == "micron" and cd.uns["genome_assembly"] == "hg38"
    assert len(cd.bins) == 1151                                                        # every target, detected or not


def test_per_cell_chromosomes(tonsil):
    """Traces entry i is ChrID i (X = 23); copies of a chromosome (struct arrays) are numbered 1, 2, ..."""
    loci = cheng2026_targets()
    name = loci.groupby("chrom_id")["chrom"].first()
    assert name[23] == "chrX" and name[1] == "chr1"
    want = []
    for cid, chroms in ORIGINAL_CHROMS.items():
        seen = {}
        for ci in chroms:
            seen[ci] = seen.get(ci, 0) + 1
            want.append((f"rep4_58_{cid}_{name[ci]}_{seen[ci]}", f"rep4_58_{cid}", name[ci], seen[ci]))
    t = tonsil.traces
    assert list(zip(t.index, t["cell_id"], t["chrom"], t["copy"])) == want


def test_per_cell_spots_from_the_original(tonsil):
    """A few spots against the x / y / z of the original file."""
    loci = cheng2026_targets()
    s = _spots(tonsil)
    for cid, ci, k, n_loci, n_det, first, xyz in ORIGINAL_SPOTS:
        rows = loci[loci["chrom_id"] == ci].reset_index(drop=True)
        assert len(rows) == n_loci
        tr = s[s["trace_id"] == f"rep4_58_{cid}_{rows.loc[0, 'chrom']}_{k}"]
        assert len(tr) == n_det
        hit = tr[tr["start"] == rows.loc[first, "start"]]
        assert len(hit) == 1
        assert tuple(hit[["x", "y", "z"]].to_numpy()[0]) == xyz                       # bit for bit
        assert tr["start"].min() == rows.loc[first, "start"]                            # loci before it undetected


def test_per_cell_every_spot(tonsil):
    """Every trace of the fixture walked with h5py: the spots are its loci with r == 1, in place, nothing else."""
    loci = cheng2026_targets()
    s = _spots(tonsil)
    raw = _raw(CELLS)
    assert sorted(raw) == sorted(ORIGINAL_CHROMS)
    n = 0
    for cid, rows in raw.items():
        for ci, chr_id, k, r, xyz in rows:
            assert chr_id == ci                                                         # ChrID = the entry
            lt = loci[loci["chrom_id"] == ci].reset_index(drop=True)
            det = np.flatnonzero(r == 1)
            tr = s[s["trace_id"] == f"rep4_58_{cid}_{lt.loc[0, 'chrom']}_{k}"].sort_values("start")
            if not len(det):
                assert tr.empty
                continue
            assert tr["chrom"].unique().tolist() == [lt.loc[0, "chrom"]]
            assert tr["start"].tolist() == lt.loc[det, "start"].tolist()                # undetected loci left out
            np.testing.assert_array_equal(tr[["x", "y", "z"]].to_numpy(), xyz[det])
            n += len(det)
    assert n == len(s)


def test_per_cell_wrong_loci():
    loci = cheng2026_targets()
    short = loci.drop(loci.index[(loci["chrom_id"] == 21)][-1:])                       # chr21 one locus short
    with pytest.raises(ValueError, match=r"chromosome 21: 13 loci in the trace, 12 in the locus table"):
        read_mina_mat(CELLS, short, cell_prefix="rep4_")
    without = loci[loci["chrom_id"] != 21]
    with pytest.raises(ValueError, match="chromosome entry 21 has no loci in the table"):
        read_mina_mat(CELLS, without, cell_prefix="rep4_")


# --------------------------------------------------------------------------------------------------------- per trace

def _expected_cells(libs):
    """Cell ids of the elements as the reader names them: replicates numbered within each file (FOV restarts)."""
    out = []
    for lib in libs:
        rep, last = 1, None
        for _, fov, cid, *_ in PER_TRACE[lib]:
            if last is not None and fov < last:
                rep += 1
            last = fov
            out.append((f"0hr_r{rep}_{fov}_{cid}", rep, fov, cid))
    return out


@pytest.fixture(scope="module")
def igh_igl():
    """As build_cheng2026_ramos_igh_igl reads one time point: two libraries traced in the same cells."""
    return read_mina_mat([IGH, IGL], [_cheng2026_fine_loci("IGH"), _cheng2026_fine_loci("IGL")], cell_prefix="0hr_",
                         replicates_by_fov_order=True)


def test_per_trace_traces_and_cells(igh_igl):
    cd = igh_igl
    want = _expected_cells(("IGH", "IGL"))
    assert len(cd.traces) == 40
    assert list(cd.traces.index) == [f"0hr_t{i}" for i in range(40)]
    assert cd.traces["cell_id"].tolist() == [c for c, *_ in want]
    assert cd.traces["chrom"].tolist() == ["chr14"] * 20 + ["chr22"] * 20               # IGH, IGL
    cells = list(dict.fromkeys(c for c, *_ in want))
    assert list(cd.cells.index) == cells
    info = {c: (rep, fov, cid) for c, rep, fov, cid in want}
    assert cd.cells["replicate"].tolist() == [info[c][0] for c in cells]
    assert cd.cells["fov"].tolist() == [info[c][1] for c in cells]
    assert cd.cells["cell_label"].tolist() == [info[c][2] for c in cells]
    counts = pd.Series([c for c, *_ in want]).value_counts()
    assert cd.cells["n_traces"].tolist() == [counts[c] for c in cells]
    # both replicates present; a cell traced in both libraries (IGH element 6966, IGL 3663) and two alleles of one
    # cell in one library (IGH elements 6958 and 6963) are one cell
    assert set(cd.cells["replicate"]) == {1, 2}
    assert cd.cells.loc["0hr_r2_0_129", "n_traces"] == 2
    assert cd.cells.loc["0hr_r2_0_6", "n_traces"] == 2
    assert len(cd.coords) == sum(r[4] for lib in ("IGH", "IGL") for r in PER_TRACE[lib]) == 915
    assert len(cd.bins) == 48 + 25


def test_per_trace_spots_from_the_original(igh_igl):
    s = _spots(igh_igl)
    i = 0
    for lib in ("IGH", "IGL"):
        loci = _cheng2026_fine_loci(lib)
        for _, _, _, n_loci, n_det, first, xyz in PER_TRACE[lib]:
            assert len(loci) == n_loci
            tr = s[s["trace_id"] == f"0hr_t{i}"]
            assert len(tr) == n_det
            assert tr["start"].min() == loci.loc[first, "start"]
            hit = tr[tr["start"] == loci.loc[first, "start"]]
            assert tuple(hit[["x", "y", "z"]].to_numpy()[0]) == xyz                   # bit for bit
            i += 1


def test_per_trace_fields(igh_igl):
    t = igh_igl.traces
    for (lib, element), (rg, assign, values, center) in TRACE_FIELDS.items():
        if lib == "3RR":
            continue
        k = [r[0] for r in PER_TRACE[lib]].index(element) + (20 if lib == "IGL" else 0)
        row = t.loc[f"0hr_t{k}"]
        assert row["rg"] == pytest.approx(rg, rel=1e-7)
        assert row["CellLableAssign"] == assign
        assert [row[f"label_value_{j}"] for j in range(1, 5)] == pytest.approx(values, rel=1e-10)
        assert (row["center_x"], row["center_y"]) == center
    # per-trace fields are scalars (CellLableValues and Center split into columns)
    assert {"rg", "CellLableAssign", "label_value_4", "center_y"} <= set(t.columns)


def test_per_trace_every_spot(igh_igl):
    """Every element of both fixtures walked with h5py: the spots are its loci with r == 1, nothing else."""
    s = _spots(igh_igl)
    i = 0
    for lib, path in (("IGH", IGH), ("IGL", IGL)):
        loci = _cheng2026_fine_loci(lib)
        raw = _raw(path)
        assert [int(e["CellID"][0]) for e in raw] == [r[2] for r in PER_TRACE[lib]]
        assert [int(e["FOV"][0]) for e in raw] == [r[1] for r in PER_TRACE[lib]]
        for e in raw:
            det = np.flatnonzero(e["r"] == 1)
            tr = s[s["trace_id"] == f"0hr_t{i}"].sort_values("start")
            assert tr["start"].tolist() == loci.loc[det, "start"].tolist()
            np.testing.assert_array_equal(tr[["x", "y", "z"]].to_numpy(),
                                          np.stack([e["x"], e["y"], e["z"]], 1)[det])
            assert igh_igl.traces.loc[f"0hr_t{i}", "rg"] == e["rg"][0]
            i += 1
    assert i == len(igh_igl.traces)


def test_per_trace_3rr():
    """The 3'RR library: 8 of the IGH bins (7-10, 19-22), as build_cheng2026_ramos_3rr reads them."""
    loci = _cheng2026_fine_loci("3RR")
    cd = read_mina_mat(RR3, loci, cell_prefix="0hr_", replicates_by_fov_order=True)
    want = _expected_cells(("3RR",))
    assert cd.traces["cell_id"].tolist() == [c for c, *_ in want]
    assert len(cd.traces) == 16 and len(cd.cells) == 15                              # elements 1029, 1030: one cell
    assert cd.cells.loc["0hr_r2_0_180", "n_traces"] == 2
    assert cd.cells["replicate"].tolist() == [1] * 8 + [2] * 7
    assert cd.bins["start"].tolist() == [105_556_000, 105_566_000, 105_576_000, 105_586_000,
                                         105_676_000, 105_686_000, 105_696_000, 105_706_000]
    assert (cd.traces["chrom"] == "chr14").all()
    s = _spots(cd)
    assert len(s) == sum(r[4] for r in PER_TRACE["3RR"]) == 103
    for k, (_, _, _, n_loci, n_det, first, xyz) in enumerate(PER_TRACE["3RR"]):
        tr = s[s["trace_id"] == f"0hr_t{k}"]
        assert len(tr) == n_det and n_loci == 8
        hit = tr[tr["start"] == loci.loc[first, "start"]]
        assert tuple(hit[["x", "y", "z"]].to_numpy()[0]) == xyz
    rg, assign, values, center = TRACE_FIELDS[("3RR", 1016)]
    assert cd.traces.loc["0hr_t0", "rg"] == pytest.approx(rg, rel=1e-7)
    assert (cd.traces.loc["0hr_t0", "center_x"], cd.traces.loc["0hr_t0", "center_y"]) == center


def test_per_trace_without_replicates():
    cd = read_mina_mat(RR3, _cheng2026_fine_loci("3RR"), cell_prefix="0hr_")
    assert "replicate" not in cd.cells.columns
    assert cd.traces["cell_id"].tolist() == [f"0hr_{fov}_{cid}" for _, fov, cid, *_ in PER_TRACE["3RR"]]


def test_per_trace_wrong_loci():
    with pytest.raises(ValueError, match=r"element 0: 48 loci in the trace, 25 in the locus table"):
        read_mina_mat(IGH, _cheng2026_fine_loci("IGL"))
    with pytest.raises(ValueError, match="1 locus tables for 2 files"):
        read_mina_mat([IGH, IGL], [_cheng2026_fine_loci("IGH")])
