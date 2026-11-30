"""uchrom.datasets: the registry of original sources, the data directory, fetch with md5 checks (offline:
file:// URLs)."""

import hashlib
import io
import tarfile

import numpy as np
import pandas as pd
import pytest

import uchrom.datasets as ds
from uchrom.datasets import _sources


def test_every_source_names_its_files_and_urls(monkeypatch):
    import re

    def fake_geo_filelist(gse, pattern="", cache=None):
        assert gse.startswith("GSE"), gse
        re.compile(pattern)
        return ["GSM0000001_mock"]

    def fake_nemo_bag_files(bag, pattern="", cache=None):
        assert bag.startswith(("https://", "http://")), bag
        re.compile(pattern)
        return [("mock.tar", "https://data.nemoarchive.org/mock.tar")]

    monkeypatch.setattr(_sources, "_geo_filelist", fake_geo_filelist)
    monkeypatch.setattr(_sources, "_nemo_bag_files", fake_nemo_bag_files)
    for name, entry in _sources.DATASETS.items():
        if name == "tan2021_cortex" and not _sources._TAN_CELLS.exists():     # unpublished cell table
            continue
        paths = ds.files(name)
        assert paths, name
        for rel, url in ds._files(entry):
            assert url.startswith(("https://", "http://")), (name, url)
            assert not rel.startswith("/"), (name, rel)
        assert entry.get("description"), name


def test_data_dir_follows_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("UCHROM_DATA", str(tmp_path))
    assert ds.data_dir() == tmp_path
    assert ds.path("takei") == tmp_path / "4DNFIHF3JCBY.csv"
    monkeypatch.delenv("UCHROM_DATA")
    assert ds.data_dir().name == "uchrom"


def test_fetch_downloads_once_and_checks_md5(monkeypatch, tmp_path):
    src = tmp_path / "src.txt"
    src.write_text("chr1\t0\t100\n")
    good = hashlib.md5(src.read_bytes()).hexdigest()
    monkeypatch.setitem(_sources.DATASETS, "toy", {"files": [("toy/a.txt", src.as_uri())], "md5": {"toy/a.txt": good},
                                                   "size_mb": 0, "description": "toy"})
    root = tmp_path / "data"
    assert ds.fetch("toy", root=root, verbose=False) == root / "toy" / "a.txt"
    src.write_text("changed")                                  # already there: not fetched again
    assert (root / "toy" / "a.txt").read_text() == "chr1\t0\t100\n"
    monkeypatch.setitem(_sources.DATASETS, "bad", {"files": [("bad/a.txt", src.as_uri())], "md5": {"bad/a.txt": good},
                                                   "size_mb": 0, "description": "bad"})
    with pytest.raises(IOError, match="md5"):
        ds.fetch("bad", root=root, verbose=False)


def test_an_empty_or_short_body_is_not_kept(tmp_path):
    from uchrom.datasets._fetch import download
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")                                     # a server answering 200 with no body
    dest = tmp_path / "got" / "a.txt"
    with pytest.raises(ConnectionError, match="0 bytes"):
        download(empty.as_uri(), dest, tries=1, verbose=False)
    assert not dest.exists() and not list(dest.parent.glob("*.part*"))
    dest.write_bytes(b"")                                      # an empty file of an earlier run is fetched again
    full = tmp_path / "full.txt"
    full.write_text("chr1\t0\t100\n")
    assert download(full.as_uri(), dest, verbose=False).read_text() == "chr1\t0\t100\n"


def test_unknown_dataset_names_the_known_ones():
    with pytest.raises(KeyError, match="takei"):
        ds.files("no_such_dataset")


def test_fetch_builds_the_head_of_a_field_of_view(monkeypatch, tmp_path):
    rows = "cellID,x\n" + "".join(f"{c},{k}\n" for c in (1, 1, 2, 2, 3) for k in range(1))
    tar = tmp_path / "fovs.tar.gz"
    with tarfile.open(tar, "w:gz") as tf:
        data = rows.encode()
        info = tarfile.TarInfo("rep1/pos0.csv")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    side = tmp_path / "loci.csv"
    side.write_text("locus\n")
    files = [("fov/cells.csv", tar.as_uri()), ("fov/loci.csv", side.as_uri())]
    monkeypatch.setitem(_sources.DATASETS, "toy_fov", {
        "build": ("seqfish_fov_head", {"tarball": tar.as_uri(), "member": "rep1/pos0.csv", "rows": 4,
                                       "sidecars": [("loci.csv", side.as_uri())]}),
        "files": files, "size_mb": 0, "description": "toy"})
    root = tmp_path / "data"
    assert ds.fetch("toy_fov", root=root, verbose=False) == root / "fov"
    cells = pd.read_csv(root / "fov" / "cells.csv")
    assert cells["cellID"].tolist() == [1, 1]              # 4 rows read; cell 2 may be cut off: dropped
    assert (root / "fov" / "loci.csv").read_text() == "locus\n"


def test_load_builds_once_caches_and_rebuilds_on_a_new_loader_version(monkeypatch, tmp_path):
    from chromdata import ChromData
    from uchrom.datasets import _loaders

    calls = []

    def build(root, out):
        calls.append(out)
        spots = pd.DataFrame({"chrom": ["chr1", "chr1"], "start": [0, 100], "end": [100, 200], "trace_id": ["t", "t"]})
        return ChromData(np.arange(6, dtype=float).reshape(2, 3), spots, uns={"genome_assembly": "toy"})

    loader = _loaders.Loader(name="toy_cd", build=build, store="toy/toy.chromdata.zarr", description="toy")
    monkeypatch.setitem(_loaders.LOADERS, "toy_cd", loader)
    cd = ds.load("toy_cd", root=tmp_path)
    assert cd.n_spots == 2 and (tmp_path / "toy" / "toy.chromdata.zarr").exists()
    assert cd.uns["dataset"] == {"name": "toy_cd", "loader_version": 1, "sources": []}
    ds.load("toy_cd", root=tmp_path)
    assert len(calls) == 1                                      # read from the cache
    assert ds.load("toy_cd", root=tmp_path, backed=True).backed
    monkeypatch.setitem(_loaders.LOADERS, "toy_cd", _loaders.Loader(**{**loader.__dict__, "version": 2}))
    ds.load("toy_cd", root=tmp_path)
    assert len(calls) == 2                                      # a new loader version rebuilds
    assert ds.list_datasets().loc["toy_cd", "load"]


def test_load_names_what_it_knows(monkeypatch):
    monkeypatch.setattr(ds, "_catalog", lambda root: {"datasets": []})      # an empty atlas, offline
    with pytest.raises(KeyError, match="kim2020_scihic") as err:            # the loaders ...
        ds.load("no_such_dataset")
    assert "takei" in str(err.value)                                        # ... and the registry
    with pytest.raises(KeyError, match="no_such_dataset"):
        ds.fetch("no_such_dataset")


def test_atlas_list_download_and_local_copy(monkeypatch, tmp_path):
    """An atlas over HTTP (a toy store and its .cdz): list_atlas, fetch -> <data>/atlas/<id>.cdz, load reads it."""
    from chromdata import catalog, testing

    root = testing.example_atlas(tmp_path)
    catalog.pack(root / "toy.chromdata.zarr", root / "toy.cdz")
    data = tmp_path / "data"
    monkeypatch.setenv("UCHROM_DATA", str(data))
    with testing.serve_directory(root) as url:
        monkeypatch.setattr(catalog, "DEFAULT_ATLAS", url)
        table = ds.list_atlas()
        assert list(table.index) == ["toy"] and table.loc["toy", "title"] == "A toy dataset"
        assert {"organism", "n_cells", "size_mb", "download_mb", "downloaded", "url"} <= set(table.columns)
        assert not table.loc["toy", "downloaded"] and table.loc["toy", "url"] == f"{url}/toy.chromdata.zarr"
        remote = ds.load("toy")                                    # over HTTP, backed
        assert ds.path("toy") == data / "atlas" / "toy.cdz"
        got = ds.fetch("toy", verbose=False)
        assert got == data / "atlas" / "toy.cdz" and got.stat().st_size == (root / "toy.cdz").stat().st_size
        assert ds.list_atlas().loc["toy", "downloaded"]
        local = ds.load("toy")                                     # the local copy from now on
        assert str(local._source_path).endswith("toy.cdz")
        assert local.n_cells == remote.n_cells and local.cells.index.tolist() == remote.cells.index.tolist()
        assert str(ds.atlas("toy", local=False)._source_path).startswith("http")
        with pytest.raises(KeyError, match="toy"):
            ds.load("no_such_dataset")
    (data / "atlas" / "toy.cdz").unlink()
    with pytest.raises(FileNotFoundError, match="fetch"):
        ds.atlas("toy", local=True)


def test_a_manual_download_is_checked_not_fetched(monkeypatch, tmp_path):
    """A file its source refuses to scripts (``manual``): fetch names the page and the path, then checks the copy."""
    content = b"downloaded by hand"
    good = hashlib.md5(content).hexdigest()
    monkeypatch.setitem(_sources.DATASETS, "by_hand", {
        "files": [("by_hand/a.bin", "https://example.org/dataset-page")], "md5": {"by_hand/a.bin": good},
        "manual": {"by_hand/a.bin": "the page's download button"}, "size_mb": 0, "description": "by hand"})
    root = tmp_path / "data"
    with pytest.raises(FileNotFoundError, match="example.org/dataset-page"):
        ds.fetch("by_hand", root=root, verbose=False)
    (root / "by_hand").mkdir(parents=True)
    (root / "by_hand" / "a.bin").write_bytes(content)
    assert ds.fetch("by_hand", root=root, verbose=False) == root / "by_hand" / "a.bin"
    (root / "by_hand" / "a.bin").write_bytes(b"truncated")
    with pytest.raises(IOError, match="md5"):
        ds.fetch("by_hand", root=root, verbose=False)
