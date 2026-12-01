"""Cut the test fixture of ``uchrom.io.read_orca_fits`` out of the Buckley et al. 2026 deposit (Dryad
doi:10.5061/dryad.cfxpnvxpn, CC0): the rows, as deposited, of a few traces of one field of view of Expt1 (read with
CombineFOVdataFromFolder: strays, a trace failing QC, barcodes 91-93) and of Expt4 (read with TableToPolymer: a
trace of one row, a trace whose only rows are barcode 91, a trace failing QC).

    python apps/atlas/recipes/buckley2026_orca/trim_fixture.py $UCHROM_DATA/buckley2026_orca/ORCA/MANUSCRIPT_CODE_AND_DATA/Data
"""

import sys
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parents[4] / "packages" / "uchrom" / "tests" / "fixtures" / "orca_fits"
#: (experiment, file)
SLICES = (("Expt1", "052_ORCA_Fits.csv"), ("Expt4", "fov001_ORCA_Fits.csv"))


def pick(table: pd.DataFrame, expt: str) -> list:
    """Fiducials of the slice: the first two, then one per quirk the tests cover."""
    rows = table.groupby("s")["readout"].agg(["size", "max", "min"])
    keep = list(rows.index[:2])
    if expt == "Expt1":
        keep += [53, 150, 370, 388]                 # strays (14 / 10 points), 5 and 24 barcodes detected (QC fails)
    else:
        keep.append(int(rows.index[rows["min"] > 90][0]))       # only barcode 91 (one row): a trace without locus
        keep.append(int(rows.index[(rows["size"] < 25) & (rows["size"] > 5)][0]))  # QC fails
    return sorted(set(keep))


def main(data: Path):
    OUT.mkdir(parents=True, exist_ok=True)
    for expt, name in SLICES:
        src = data / expt / "ORCA_Fits" / name
        table = pd.read_csv(src)
        s = pick(table, expt)
        dest = OUT / expt.lower() / name
        dest.parent.mkdir(exist_ok=True)
        with open(src) as fh:                       # rows as deposited (text, not re-formatted)
            lines = fh.read().splitlines()
        body = [line for line, keep in zip(lines[1:], table["s"].isin(s)) if keep]
        dest.write_text("\n".join([lines[0]] + body) + "\n")
        print(dest, len(body), "rows, s =", s)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
