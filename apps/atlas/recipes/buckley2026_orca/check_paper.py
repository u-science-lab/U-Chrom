"""Check the Buckley et al. 2026 atlas stores against the paper (Supplementary Table 4 and the Source Data), with the
authors' figure code transcribed (Code/*_analysis.m of the Dryad deposit):

* every experiment: traces passing QC (25-86 of 90 barcodes) and the median barcode detection (Table 4);
* Expt3: detection efficiency per barcode (Extended Data Fig. 2g, Source Data MOESM10 PanelG);
* Expt1: the mOSN contact-frequency map (Extended Data Fig. 2b, MOESM10 PanelB_ORCA): gaps of <= 3 barcodes and
  barcode 85 interpolated, contact = closer than the mean adjacent-barcode distance of the gamma cluster; the same for
  the whole-OE replicates Expt2 / Expt3 (Extended Data Fig. 2e, PanelE_rep1 / PanelE_rep2);
* Expt4: heterochromatin-domain Rg per trace of the five stages (Fig. 1i, MOESM4 PanelJ_Het_Rg);
* Expt1 / 7 / 8: heterochromatin / euchromatin separation and heterochromatin Rg / total Rg per trace (Fig. 5d,e,
  MOESM8 PanelD / PanelE).

    python apps/atlas/recipes/buckley2026_orca/check_paper.py [--root $UCHROM_DATA] [--out checks.json]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

HET = np.r_[2:15, 29:68] - 1                      # the authors' het = [2:14 29:67], 0-based
EUCH = np.r_[15:29, 68:91] - 1                    # euch = [15:28 68:90]
#: Table 4: (post-QC traces, median barcode detection of 90, contact threshold nm)
TABLE4 = {1: (4464, 48, 170), 2: (43993, 58, 191), 3: (8598, 51, 217), 4: (163506, 59, 175), 5: (19485, 42, None),
          6: (54893, 45, 200), 7: (6868, 45, 170), 8: (10951, 50, 170)}
STORES = {4: "buckley2026_oe_development", 5: "buckley2026_oe_storm", 6: "buckley2026_oe_pcdh_rna",
          1: "buckley2026_mosn_genotypes", 7: "buckley2026_mosn_genotypes", 8: "buckley2026_mosn_genotypes",
          2: "buckley2026_oe_dna", 3: "buckley2026_oe_dna"}


def polymers(cd, traces: pd.DataFrame) -> np.ndarray:
    """traces x 90 x 3 in the order of ``traces`` (the authors' stack order); strays NaN for the experiments read with
    CombineFOVdataFromFolder (its ``polymerFilt``)."""
    pos = pd.Index(traces.index).get_indexer(cd.spots["trace_id"].astype(str))
    counted_out = traces["experiment"].isin(["Expt1", "Expt2", "Expt3", "Expt7", "Expt8"]).to_numpy()
    stray = cd.spot_tracks["stray"].to_numpy(bool) & np.r_[counted_out, False][pos]
    ok = (pos >= 0) & ~stray
    out = np.full((len(traces), len(cd.bins), 3), np.nan)
    out[pos[ok], cd.spots["bin_id"].to_numpy()[ok]] = np.asarray(cd.coords)[ok]
    return out


def interpolate_selected(p: np.ndarray, barcodes) -> np.ndarray:
    """``interpolateSelectedBarcodes``: each barcode replaced by the midpoint of its neighbours, NaN when one is
    missing."""
    out = p.copy()
    for b in sorted(set(barcodes)):
        if 1 < b < p.shape[1]:
            mid = (p[:, b - 2] + p[:, b]) / 2
            out[:, b - 1] = np.where(np.isfinite(mid).all(1)[:, None], mid, np.nan)
    return out


def interpolate_all(p: np.ndarray, max_gap: int = 3, always=()) -> np.ndarray:
    """``interpolateAllPols``: internal gaps of <= max_gap barcodes linearly interpolated (per dimension), then the
    ``always`` barcodes replaced by their neighbours' midpoint."""
    out = p.copy()
    n = p.shape[1]
    for i in range(p.shape[0]):
        for d in range(3):
            v = p[i, :, d]
            miss = np.isnan(v)
            if not miss.any() or (~miss).sum() < 2:
                continue
            edges = np.diff(np.r_[0, miss.astype(int), 0])
            for a, b in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1) - 1):
                if b - a + 1 <= max_gap and a >= 1 and b + 1 < n:
                    out[i, a:b + 1, d] = np.interp(np.arange(a, b + 1), [a - 1, b + 1], [v[a - 1], v[b + 1]])
    for b in sorted(set(always)):
        if 1 < b < n:
            mid = (out[:, b - 2] + out[:, b]) / 2
            out[:, b - 1] = np.where(np.isfinite(mid).all(1)[:, None], mid, np.nan)
    return out


def contact_frequency(p: np.ndarray, threshold: float) -> np.ndarray:
    """``computeContactFrequency``: per barcode pair, the fraction of traces with both detected closer than
    ``threshold``."""
    ok = np.isfinite(p).all(2)
    cf = np.full((p.shape[1],) * 2, np.nan)
    for i in range(p.shape[1]):
        d = np.linalg.norm(p[:, i:i + 1] - p, axis=2)
        both = ok[:, i:i + 1] & ok
        with np.errstate(invalid="ignore"):
            cf[i] = np.where(both.any(0), ((d < threshold) & both).sum(0) / both.sum(0), np.nan)
    return cf


def rg_median_center(points: np.ndarray) -> float:
    q = points[np.isfinite(points).all(1)]
    if not len(q):
        return np.nan
    return float(np.sqrt(np.mean(((q - np.median(q, 0)) ** 2).sum(1))))


def separation(p: np.ndarray) -> np.ndarray:
    """``getSeparationScores``: median het-euch distance / median het-het distance."""
    out = np.full(len(p), np.nan)
    iu = np.triu_indices(len(HET), 1)
    for t, c in enumerate(p):
        h, e = c[HET], c[EUCH]
        daa = np.linalg.norm(h[:, None] - h[None], axis=2)[iu]
        dab = np.linalg.norm(h[:, None] - e[None], axis=2).ravel()
        with np.errstate(all="ignore"):
            out[t] = np.nanmedian(dab) / np.nanmedian(daa)
    return out


def normalized_het_rg(p: np.ndarray) -> np.ndarray:
    """``getNormalizedRogs``: heterochromatin Rg / whole-trace Rg (median centres)."""
    out = np.full(len(p), np.nan)
    for t, c in enumerate(p):
        a, h = c[np.isfinite(c).all(1)], c[HET][np.isfinite(c[HET]).all(1)]
        if len(a) < 2 or len(h) < 2:
            continue
        rall = np.sqrt(np.mean(((a - np.median(a, 0)) ** 2).sum(1)))
        if rall > 0:
            out[t] = np.sqrt(np.mean(((h - np.median(h, 0)) ** 2).sum(1))) / rall
    return out


def compare(ours, theirs) -> dict:
    ours, theirs = np.asarray(ours, float), np.asarray(theirs, float)
    res = {"n_ours": int(len(ours)), "n_paper": int(len(theirs))}
    if len(ours) == len(theirs):
        res["max_abs_diff"] = float(np.nanmax(np.abs(ours - theirs)))
        res["identical_1e-6"] = bool(np.allclose(ours, theirs, atol=1e-6, equal_nan=True))
    res["median_ours"], res["median_paper"] = float(np.nanmedian(ours)), float(np.nanmedian(theirs))
    return res


def stack(cd, expt: int) -> pd.DataFrame:
    t = cd.traces[(cd.traces["experiment"] == f"Expt{expt}") & cd.traces["in_stack"]]
    return t.sort_values("stack_index")


def main():
    from chromdata import ChromData
    from uchrom.datasets import data_dir

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    root = Path(args.root) if args.root else data_dir()
    base = root / "buckley2026_orca"
    supp = base / "raw" / "supp"
    data = base / "ORCA" / "MANUSCRIPT_CODE_AND_DATA" / "Data"
    stores = {name: ChromData.read(base / f"{name}.chromdata.zarr") for name in sorted(set(STORES.values()))}
    res = {"table4": {}}

    for e in range(1, 9):
        cd = stores[STORES[e]]
        t = stack(cd, e)
        good = t[t["qc_pass"]]
        p = polymers(cd, good)
        eff = np.isfinite(p).all(2).mean(0)
        n_paper, det_paper, _ = TABLE4[e]
        res["table4"][f"Expt{e}"] = {
            "traces": int((cd.traces["experiment"] == f"Expt{e}").sum()), "qc_pass": int(len(good)),
            "qc_paper": n_paper,
            "qc_window_all_fovs": int(cd.traces.loc[cd.traces["experiment"] == f"Expt{e}", "n_detected"]
                                      .between(25, 86).sum()),
            "median_detected_per_trace": float(good["n_detected"].median()),
            "median_detection_per_barcode_x90": round(float(np.median(eff) * 90), 2), "median_paper": det_paper}
        print(f"Expt{e}", res["table4"][f"Expt{e}"], flush=True)
        if e in (2, 3):                                            # Extended Data Fig. 2e: the two replicates' maps
            adj = [np.nanmean(np.linalg.norm(p[:, i] - p[:, i + 1], axis=1)) for i in range(54, 81)]
            thr = float(np.nanmean(adj))
            cf = contact_frequency(interpolate_all(p, 3, always=[54] if e == 3 else []), thr)
            sheet = "PanelE_rep1" if e == 2 else "PanelE_rep2"
            ref = pd.read_excel(supp / "MOESM10.xlsx", sheet_name=sheet, header=None).iloc[1:, 1:].to_numpy(float)
            iu = np.triu_indices(90, 1)
            res[f"ed2e_contact_map_expt{e}"] = {"threshold_nm": thr, "threshold_paper_nm": TABLE4[e][2],
                                                **compare(cf[iu], ref[iu])}
            print("ED2e", e, res[f"ed2e_contact_map_expt{e}"], flush=True)
        if e == 3:                                                 # Extended Data Fig. 2g
            g = pd.read_excel(supp / "MOESM10.xlsx", sheet_name="PanelG")["Detection efficiency (%)"].to_numpy()
            res["ed2g_detection_per_barcode"] = compare(eff * 100, g)
            print("ED2g", res["ed2g_detection_per_barcode"], flush=True)
        if e == 1:                                                 # Extended Data Fig. 2b: contact map
            adj = [np.nanmean(np.linalg.norm(p[:, i] - p[:, i + 1], axis=1)) for i in range(54, 81)]
            thr = float(np.nanmean(adj))
            cf = contact_frequency(interpolate_all(p, 3, always=[85]), thr)
            orca = pd.read_excel(supp / "MOESM10.xlsx", sheet_name="PanelB_ORCA", header=None).iloc[1:, 1:]
            orca = orca.to_numpy(float)
            iu = np.triu_indices(90, 1)
            res["ed2b_contact_map"] = {"threshold_nm": thr, "threshold_paper_nm": 170,
                                       **compare(cf[iu], orca[iu]),
                                       "pearson_r": float(np.corrcoef(cf[iu], orca[iu])[0, 1])}
            print("ED2b", res["ed2b_contact_map"], flush=True)

    # Fig. 1i: heterochromatin Rg of the traces of the five stages (top-K cells by confidence, K = HBC cells)
    cd = stores["buckley2026_oe_development"]
    cells = pd.read_csv(data / "Expt4" / "Other" / "cellData.csv", dtype={"fiducials": str})
    t = stack(cd, 4)
    good = set(t.loc[t["qc_pass"], "stack_index"].astype(int))
    by_stack = pd.Series(t.index, index=t["stack_index"].astype(int).to_numpy())
    k = int((cells["Stage_soft"] == "HBC").sum())
    paper = pd.read_excel(supp / "MOESM4.xlsx", sheet_name="PanelJ_Het_Rg")
    res["fig1i_het_rg"] = {}
    in_buckets = set()
    for stage in ("HBC", "GBC", "INP", "iOSN", "mOSN"):
        rows = cells[cells["Stage_soft"] == stage]
        rows = rows.iloc[np.argsort(-rows["Stage_conf"].to_numpy(), kind="stable")[:k]]
        fids = [int(float(f)) for s in rows["fiducials"].dropna() for f in s.split()]
        fids = [f for f in fids if f in good]
        ids = by_stack.reindex(fids).to_numpy()
        in_buckets |= set(ids)
        p = interpolate_selected(polymers(cd, t.loc[ids]), [40, 73, 81, 84, 88])
        rg = np.array([rg_median_center(c[HET]) for c in p])
        theirs = paper.loc[paper["Cell type"] == stage, "Heterochromatin domain Rg (nm)"].to_numpy()
        res["fig1i_het_rg"][stage] = compare(rg[np.isfinite(rg)], theirs)
        print("Fig1i", stage, res["fig1i_het_rg"][stage], flush=True)
    flagged = set(cd.traces.index[cd.traces["in_paper_analysis"]])
    res["fig1i_het_rg"]["in_paper_analysis_equals_buckets"] = flagged == in_buckets

    # Fig. 5d,e: separation score and normalised heterochromatin Rg per genotype
    cd = stores["buckley2026_mosn_genotypes"]
    interp = {7: [2, 81, 84, 88], 1: [2, 81, 84, 88], 8: [40, 55, 73, 81, 85]}
    names = {7: "Rad21cKO", 1: "WT", 8: "Setdb1cKO"}
    d_paper = pd.read_excel(supp / "MOESM8.xlsx", sheet_name="PanelD", header=1)
    e_paper = pd.read_excel(supp / "MOESM8.xlsx", sheet_name="PanelE", header=1)
    res["fig5d_separation"], res["fig5e_het_rg_ratio"] = {}, {}
    for e in (7, 1, 8):
        t = stack(cd, e)
        p = interpolate_selected(polymers(cd, t[t["qc_pass"]]), interp[e])
        sep = separation(p)
        sep = sep[np.isfinite(sep) & (sep <= 4)]
        ratio = normalized_het_rg(p)
        ratio = ratio[np.isfinite(ratio)]
        res["fig5d_separation"][names[e]] = compare(sep, d_paper[names[e]].dropna())
        res["fig5e_het_rg_ratio"][names[e]] = compare(ratio, e_paper[names[e]].dropna())
        print("Fig5", names[e], res["fig5d_separation"][names[e]], res["fig5e_het_rg_ratio"][names[e]], flush=True)

    if args.out:
        Path(args.out).write_text(json.dumps(res, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()
