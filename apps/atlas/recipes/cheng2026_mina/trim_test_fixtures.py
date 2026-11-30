"""Test fixtures of ``uchrom.io.read_mina_mat``: a few elements of four of Cheng et al. 2026's MATLAB trace files.

Each fixture is a MATLAB v7.3 file with the original's layout: the 512-byte MATLAB header (copied), the top-level
struct (``ChrFOVNew`` / ``ChrAll``) whose fields are reference datasets cut to the chosen elements, and a ``#refs#``
group holding everything those references reach, copied object by object with their attributes (``MATLAB_class``,
``MATLAB_fields``, ``MATLAB_empty``, ``H5PATH``) and their names; references inside copied objects (cell arrays,
struct arrays) are rewritten to the copies (objects in subgroups of ``#refs#``, such as ``#refs#/#a/...``, keep
their paths).  Values are not changed.

* ``ChrFOV_withAnnotation_58_cells.mat``: elements (cells) 0-9, 12 and 39 of
  ``Tonsil_DNAMER/Rep4/ChrList/ChrFOV_withAnnotation_58.mat`` (97 cells; per-cell layout, genome-wide DNA-MERFISH);
  12 and 39 have several copies of a chromosome (struct arrays), 2, 5, 8 and 39 a chromosome X trace;
* ``ChrAll_<lib>_0hr_traces.mat`` (lib = IGH, IGL, 3RR): ``K`` elements (traces) on each side of the boundary between
  the two replicates the lab's file merges (the last ``K`` of replicate 1, the first ``K`` of replicate 2: the field
  numbering ``FOV`` restarts there) of ``Ramos_IgG_10kb/<lib>/ChrAll_0hr.mat`` / ``Ramos_3PRR_10kb/ChrAll_0hr.mat``
  (per-trace layout).

Source: Cheng et al. 2026, *Science* 393:eadw4243 (doi:10.1126/science.adw4243), Zenodo 19959235 (CC BY 4.0),
``Imaging_analyzed_data.zip`` (``python -m uchrom.datasets fetch cheng2026_mina``, then unzip).

Usage::

    python apps/atlas/recipes/cheng2026_mina/trim_test_fixtures.py RAW_DIR [OUT_DIR]

``RAW_DIR`` holds ``Imaging_analyzed_data/``; ``OUT_DIR`` defaults to ``packages/uchrom/tests/fixtures/cheng2026_mina``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import h5py
import numpy as np

#: per-cell file -> element indices (0-based, MATLAB order)
CELLS = {"Tonsil_DNAMER/Rep4/ChrList/ChrFOV_withAnnotation_58.mat":
         ("ChrFOV_withAnnotation_58_cells.mat", [*range(10), 12, 39])}
#: per-trace files -> fixture name, traces per replicate
TRACES = {"Ramos_IgG_10kb/IGH/ChrAll_0hr.mat": ("ChrAll_IGH_0hr_traces.mat", 10),
          "Ramos_IgG_10kb/IGL/ChrAll_0hr.mat": ("ChrAll_IGL_0hr_traces.mat", 10),
          "Ramos_3PRR_10kb/ChrAll_0hr.mat": ("ChrAll_3RR_0hr_traces.mat", 8)}


def _copy_attrs(src, dst):
    for k in src.attrs:
        dst.attrs.create(k, src.attrs[k], dtype=src.attrs.get_id(k).dtype)


class _Copier:
    def __init__(self, src: h5py.File, dst: h5py.File):
        self.src, self.dst = src, dst
        self.refs = dst.require_group("#refs#")
        _copy_attrs(src["#refs#"], self.refs)

    def ref(self, r):
        """The copy of the object a reference of the source points at (copied on first use)."""
        target = self.src[r]
        path = target.name
        if path not in self.dst:
            parent, name = path.rsplit("/", 1)
            if not parent.startswith("/#refs#"):
                raise ValueError(f"reference to {path}: expected an object in #refs#")
            self.node(target, self.group(parent), name)
        return self.dst[path].ref

    def group(self, path):
        """The copy of a group of the source (its attributes, not its members), made with its parents if new."""
        if path not in self.dst:
            parent, name = path.rsplit("/", 1)
            g = self.group(parent or "/").create_group(name)
            _copy_attrs(self.src[path], g)
        return self.dst[path]

    def refs_dataset(self, parent, name, src_ds, data):
        out = np.empty(data.shape, dtype=h5py.ref_dtype)
        for idx in np.ndindex(data.shape):
            out[idx] = self.ref(data[idx])
        ds = parent.create_dataset(name, data=out, dtype=h5py.ref_dtype)
        _copy_attrs(src_ds, ds)
        return ds

    def node(self, src, parent, name):
        if isinstance(src, h5py.Group):
            g = parent.create_group(name)
            _copy_attrs(src, g)
            for k in src:
                self.node(src[k], g, k)
        elif src.dtype == h5py.ref_dtype:
            self.refs_dataset(parent, name, src, src[()])
        else:
            parent.copy(src, parent, name=name)


def trim(src_path: Path, dst_path: Path, keep) -> None:
    """Write the elements ``keep`` of the struct array of a MATLAB v7.3 file to a new file of the same layout."""
    keep = np.asarray(keep)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(src_path, "r") as src:
        names = [k for k in src if not k.startswith("#")]
        if len(names) != 1:
            raise ValueError(f"{src_path}: expected one struct, found {names}")
        top = src[names[0]]
        with h5py.File(dst_path, "w", userblock_size=src.userblock_size, libver="earliest") as dst:
            c = _Copier(src, dst)
            g = dst.create_group(names[0])
            _copy_attrs(top, g)
            for k in top:
                d = top[k]
                data = d[()]
                if data.shape[1] == 1:                   # (n, 1): MATLAB column of elements
                    sub = data[keep, :]
                else:                                    # (1, n)
                    sub = data[:, keep]
                c.refs_dataset(g, k, d, sub)
    with open(src_path, "rb") as f:                      # the MATLAB header
        header = f.read(512)
    with open(dst_path, "r+b") as f:
        f.write(header)


def per_trace_elements(path: Path, k: int):
    """The last ``k`` elements of the file's first replicate and the first ``k`` of the second (where the FOV
    numbering first restarts)."""
    with h5py.File(path, "r") as f:
        g = f["ChrAll"]
        fov = np.array([f[r][()].ravel()[0] for r in g["FOV"][()].ravel(order="F")])
    start2 = int(np.flatnonzero(np.diff(fov) < 0)[0]) + 1
    return [*range(start2 - k, start2 + k)]


def main(raw: Path, out: Path) -> None:
    raw = raw / "Imaging_analyzed_data"
    for rel, (name, keep) in CELLS.items():
        trim(raw / rel, out / name, keep)
        print(name, keep, (out / name).stat().st_size)
    for rel, (name, k) in TRACES.items():
        keep = per_trace_elements(raw / rel, k)
        trim(raw / rel, out / name, keep)
        print(name, keep, (out / name).stat().st_size)


if __name__ == "__main__":
    here = Path(__file__).resolve().parents[4]
    main(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2
         else here / "packages" / "uchrom" / "tests" / "fixtures" / "cheng2026_mina")
