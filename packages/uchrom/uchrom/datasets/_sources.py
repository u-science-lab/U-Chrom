"""Where each dataset comes from: the original sources (4DN, GEO, Zenodo, GitHub, UCSC, ...).

Paths are relative to the data directory (:func:`uchrom.datasets.data_dir`).  An entry has either
``filename`` + ``url`` (one file) or ``files``: ``(relative path, url)`` pairs (or a function returning
them); optional ``md5`` (relative path -> md5), ``extract`` ((destination, archive URL, member suffix):
one member streamed out of a .tar.gz), ``extract_many`` ((destination dir, archive URL, member regex)),
``parallel`` (concurrent downloads), ``manual`` (relative path -> note: a file its source refuses to scripts,
downloaded by hand from its URL, the dataset page, and put at the path; ``fetch`` then checks it instead of
downloading), ``size_mb``, ``description``, ``default`` (an input of the tutorials: fetched by
``python -m uchrom.datasets fetch --default``; False unless set), ``fig3`` (an input of the paper's
Fig. 3), ``build`` (made by a function of ``_builders`` instead of downloaded).
"""

from __future__ import annotations

import urllib.request
from pathlib import Path

from ._paths import data_dir


_GSE305439 = "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE305nnn/GSE305439/suppl"
_GEMFISH = ("https://raw.githubusercontent.com/ahmedabbas81/GEM-FISH/"
            "e83fdb46183586bcaecd6f13927283efb02dd646")
_BINTU = "https://raw.githubusercontent.com/BogdanBintu/ChromatinImaging/master/Data"
_IGS = ("https://raw.githubusercontent.com/zchiang/in_situ_genome_sequencing_analysis/"
        "e1279b04440a36d410cca5fd71d7a018825a58bd")
_SU2020 = "https://zenodo.org/records/3928890/files"
# Stevens et al. 2017 (GEO GSE80280): Cell 1-8 = GSM2219497-GSM2219504
_STEVENS = [(n, f"GSM{2219496 + n}") for n in range(1, 9)]

_GEO_SAMPLE = "https://ftp.ncbi.nlm.nih.gov/geo/samples"
_BUCKLEY2026_ESM = "https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-026-11311-y/MediaObjects"


def _gsm(name: str) -> str:
    """GEO per-sample supplementary URL of a file named 'GSM<id>_…'."""
    gsm = name.split("_", 1)[0]
    return f"{_GEO_SAMPLE}/{gsm[:-3]}nnn/{gsm}/suppl/{name}"


def _geo_filelist(gse: str, pattern: str = "", cache: Path | None = None) -> list:
    """Names of a GEO series' supplementary files (its ``filelist.txt``, fetched once and cached), GSM files
    included."""
    import re
    cache = cache or data_dir() / ".geo_filelists"
    path = cache / f"{gse}_filelist.txt"
    if not path.is_file():
        url = f"https://ftp.ncbi.nlm.nih.gov/geo/series/{gse[:-3]}nnn/{gse}/suppl/filelist.txt"
        req = urllib.request.Request(url, headers={"User-Agent": "u-chrom datasets"})
        with urllib.request.urlopen(req, timeout=120) as r:
            text = r.read().decode()
        cache.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    rows = [line.split("\t") for line in path.read_text().splitlines()[1:]]
    return [row[1] for row in rows if len(row) > 1 and row[1].startswith("GSM") and re.search(pattern, row[1])]


def _nemo_bag_files(bag: str, pattern: str = "", cache: Path | None = None) -> list:
    """(name, URL) of the remote files of a NeMO BDBag (its ``fetch.txt``; the bag ``.tgz`` fetched once and the
    listing cached), those whose name matches ``pattern``."""
    import re
    import tarfile
    cache = cache or data_dir() / ".nemo_bags"
    path = cache / (Path(bag).name.removesuffix(".tgz") + "_fetch.txt")
    if not path.is_file():
        req = urllib.request.Request(bag, headers={"User-Agent": "u-chrom datasets"})
        with urllib.request.urlopen(req, timeout=600) as r, tarfile.open(fileobj=r, mode="r|gz") as t:
            for mem in t:
                if mem.isfile() and Path(mem.name).name == "fetch.txt":
                    text = t.extractfile(mem).read().decode()
                    break
        cache.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    rows = [line.split("\t") for line in path.read_text().splitlines()]
    return [(Path(row[0]).name, row[0]) for row in rows if len(row) == 3 and re.search(pattern, row[0])]


def _gse(gse: str, name: str) -> str:
    return f"https://ftp.ncbi.nlm.nih.gov/geo/series/{gse[:-3]}nnn/{gse}/suppl/{name}"


def _gse_matrix(gse: str, name: str) -> str:
    """URL of a GEO series matrix (sample titles and characteristics)."""
    return f"https://ftp.ncbi.nlm.nih.gov/geo/series/{gse[:-3]}nnn/{gse}/matrix/{name}"


# Single-cell Hi-C / multi-omics cited by Guo et al. 2026 (Cell) -- the atlas' single-cell studies.
# HiRES (Liu et al. 2023, Science, doi:10.1126/science.adg3797), GEO GSE223917: 7,895 cells (mouse embryo
# E7.0-E9.5 + brain), per cell .pairs.gz and the authors' 20 kb diploid structure (.3dg), RNA UMI counts.
_HIRES_META = ["GSE223917_HiRES_emb_metadata.xlsx", "GSE223917_HiRES_brain_metadata.xlsx",
               "GSE223917_HiRES_emb.rna.umicount.tsv.gz", "GSE223917_HiRES_brain.rna.umicount.tsv.gz"]
# dscHi-C (Wu et al. 2025, Cell Discov., doi:10.1038/s41421-025-00770-8), GEO GSE285812 (super-series).
_DSCHIC_AGING = [f"{gsm}_b{m}-month-BC-dscHiC.{part}"
                 for gsm, m in (("GSM8709626", 3), ("GSM8698919", 12), ("GSM8709603", 23))
                 for part in ("contacts.pairs.gz", "metadata.txt.gz")]
# GAGE-seq (Zhou et al. 2024, Nat. Genet., doi:10.1038/s41588-024-01745-3), GEO GSE238001: mouse cortex (mBC)
# and human bone marrow CD34+ (CD) libraries, contacts + RNA per library.
_GAGESEQ = [f"{gsm}_{kind}_{lib}" for gsm, kind, lib in (
    ("GSM7657697", "RNA", "mBC-RNA-0716-1.tsv.gz"), ("GSM7657698", "contact", "mBC-HiC-0716-1.pairs.gz"),
    ("GSM7657699", "RNA", "mBC-RNA-0716-2.tsv.gz"), ("GSM7657700", "contact", "mBC-HiC-0716-2.pairs.gz"),
    ("GSM7657701", "RNA", "mBC-RNA-0814-1.tsv.gz"), ("GSM7657702", "contact", "mBC-HiC-0814-1.pairs.gz"),
    ("GSM7657703", "RNA", "CD-RNA-0722-1.tsv.gz"), ("GSM7657704", "contact", "CD-HiC-0722-1.pairs.gz"),
    ("GSM7657705", "RNA", "CD-RNA-0722-2.tsv.gz"), ("GSM7657706", "contact", "CD-HiC-0722-2.pairs.gz"),
    ("GSM7657707", "RNA", "CD-RNA-0722-4.tsv.gz"), ("GSM7657708", "contact", "CD-HiC-0722-4.pairs.gz"))]
# Droplet Hi-C (Chang et al. 2025, Nat. Biotechnol., doi:10.1038/s41587-024-02447-1), GEO GSE253407: mouse cortex
# Droplet Hi-C (LC462, LC716) and Paired Hi-C (Hi-C LC464 / LC465 / LC608 + RNA LC466 / LC467 / LC613).
_DROPLET_META = ["GSE253407_Droplet_Hi-C_mouse_ctx_metadata.xls.gz", "GSE253407_Paired_Hi-C_mouse_ctx_metadata.xls.gz"]
_DROPLET = [f"{gsm}_{name}" for gsm, name in (
    ("GSM8020244", "LC462_mm10.sc.pairs.gz"), ("GSM8020244", "LC462_valid_bc.txt.gz"),
    ("GSM8020245", "LC716_mm10.sc.pairs.gz"), ("GSM8020245", "LC716_valid_bc.txt.gz"),
    ("GSM8020251", "LC464_merged_mm10.sc.pairs.gz"), ("GSM8020251", "LC464_valid_bc.txt.gz"),
    ("GSM8020252", "LC466_raw_feature_bc_matrix.h5"), ("GSM8020252", "LC466_valid_bc.txt.gz"),
    ("GSM8020253", "LC465_mm10.sc.pairs.gz"), ("GSM8020253", "LC465_valid_bc.txt.gz"),
    ("GSM8020254", "LC467_raw_feature_bc_matrix.h5"), ("GSM8020254", "LC467_valid_bc.txt.gz"),
    ("GSM8020255", "LC608_mm10.sc.pairs.gz"), ("GSM8020255", "LC608_valid_bc.txt.gz"),
    ("GSM8020256", "LC613_raw_feature_bc_matrix.h5"), ("GSM8020256", "LC613_valid_bc.txt.gz"))]


# Spatial ATAC-Hi-C, mouse brain (Nat Methods 2026, doi:10.1038/s41592-026-03217-4), GEO GSE307620.
_SPATIAL_ATAC_HIC = [
    f"{gsm}_{part}"
    for gsm, tag, merged in (("GSM9228169", "MouseBrainR6", "MBR6merge"), ("GSM9228170", "MouseBrainR8", "MBR8merge"))
    for part in (f"{merged}.fragments.tsv.gz", f"{merged}.fragments.tsv.gz.tbi.gz",
                 f"{merged}.hic.fragments.sorted.header.tsv.gz", f"{merged}.hic.fragments.sorted.header.tsv.gz.tbi.gz",
                 f"{tag}_metadata.json.gz", f"{tag}_scalefactors_json.json.gz", f"{tag}_tissue_hires_image.png.gz",
                 f"{tag}_tissue_lowres_image.png.gz", f"{tag}_tissue_positions_list.csv.gz")
]

# Spatial Hi-C-RNA (Guo et al. 2026, Cell, doi:10.1016/j.cell.2026.07.039), GEO GSE311199 — processed files
# only; the per-sample .pairs (6.6–159 GB each, ~680 GB) are not fetched.
# Spatial Hi-C, mouse embryo / brain (Chen, Guo et al. 2026, Nat Methods, doi:10.1038/s41592-026-03218-3).
# Processed data: Zenodo 17961135 (CC-BY-4.0): one per-read cis BEDPE (E13.5 embryo) and Seurat objects (.qs)
# of the spatial Hi-C (ssA/B scores) and spatial RNA; raw reads are in GSA CRA016676 (not fetched).
# The authors' code (Zenodo 22144954, MIT) holds the spot barcode tables used to place spots.
_ZENODO_CHEN2026 = "https://zenodo.org/records/17961135/files"
_SPATIAL_HIC_CHEN2026 = {  # file -> md5
    "cis.E13all.R1_hicup_dedup.sort.bedpe.gz": "55599bdd125b3bfeced8fd12fbb4b5f1",
    "seurat_Cere_hic_adult_final_20um.qs": "1834c5d50219f5309f1e2f3391d1fcec",
    "seurat_Cere_rna_adult_final_20um.qs": "1514a14101c11d44e39a838ca818eb2f",
    "seurat_E13_hic_embyro_final_50um.qs": "8d47fd98cab885abac9fc1ffa41da0b6",
    "seurat_E13_rna_embyro_final_50um.qs": "7e1304bf60cf83999ff67f361945b9ff",
    "seurat_brain_hic_cortex_final_10um.qs": "72299bf9f7e70640e4b09c5efabf84af",
    "seurat_brain_hic_embyro_final_10um.qs": "8715a7429a7fb5564fa0f2d47e55528d",
    "seurat_brain_hic_embyro_final_20um.qs": "da104d556cc13b56fca612a6dce6cbf2",
    "seurat_brain_hic_hippo_final_10um.qs": "3b10fd9655ffa36b0ab2d0883edb4078",
    "seurat_brain_rna_cortex_final_10um.qs": "fd04a9e6fbb95c7a4ab98cdbc5dab8b4",
    "seurat_brain_rna_embyro_final_10um.qs": "cb18bb1b342d25c553cb8eebb66cb28d",
    "seurat_brain_rna_empyro_final_20um.qs": "93aeee208ebadc52a9f6976510d40dcb",
    "seurat_brain_rna_hippo_final_10um.qs": "6d1d25f9955bebfe8349c61f8c42feaa",
}
_CHEN2026_CODE = ("spatial_hic_chen2026/raw/code/Spatial-Hi-C-v1.0.0.zip",
                  "https://zenodo.org/records/22144954/files/Monie820/Spatial-Hi-C-v1.0.0.zip",
                  "17ddcfbb9636dda9fb2dedb0fa8edc1f")

_SPATIAL_HICRNA = [
    "GSM9320916_mouse_brain_r1_HIC_RNA.h5ad.gz", "GSM9320917_mouse_brain_r1_Image.tar.gz",
    "GSM9320917_mouse_brain_r1_RNA.tar.gz", "GSM9320919_mouse_brain_r2_Image.tar.gz",
    "GSM9320919_mouse_brain_r2_RNA.tar.gz", "GSM9320920_mouse_embryo_E11.5_HIC_RNA.h5ad.gz",
    "GSM9320921_mouse_embryo_E11.5_Image.tar.gz", "GSM9320921_mouse_embryo_E11.5_RNA.tar.gz",
    "GSM9320922_Human_melanoma_HIC_RNA.h5ad.gz", "GSM9320923_Human_melanoma_Image.tar.gz",
    "GSM9320923_Human_melanoma_RNA.tar.gz", "GSM9320924_Human_melanoma_ATAC_Image.tar.gz",
    "GSM9738330_Human_melanoma_RNA_r2.tar.gz", "GSM9738330_Human_melanoma_r2_Image.tar.gz",
    "GSM9738332_mouse_embryo_E13.5_RNA_r1.tar.gz", "GSM9738332_mouse_embryo_E13.5_r1_Image.tar.gz",
    "GSM9738334_mouse_embryo_E13.5_RNA_r2.tar.gz", "GSM9738334_mouse_embryo_E13.5_r2_Image.tar.gz",
]

_BIL_MERFISH_MOP = (
    "https://download.brainimagelibrary.org/cf/1c/cf1c1a431ef8d021/processed_data"
)

# ---- matched-modality comparison (an unpublished benchmark) ----
# Nagano et al. 2017 (Nature 547:61) haploid mESC single-cell Hi-C: the authors' per-cell fend-pair
# tables (schic2 S3 bucket, linked from github.com/tanaylab/schic2); fend coordinates (mm9) only ship
# inside the 5 GB misha database archive, so GATC.fends is streamed out of it (nothing else is kept).
_SCHIC2 = "https://schic2.s3.eu-west-1.amazonaws.com"
_GSE94489 = "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE94nnn/GSE94489/suppl"
# Tan et al. 2021 (Cell 184:741) Dip-C, adult cortex (P56 / P309 / P347, >= 100 k contacts): 510 cells
# listed in tan2021_adult_cortex_cells.tsv next to this module (a copy of an unpublished benchmark...);
# per-GSM files of GSE146397.
_TAN_CELLS = Path(__file__).resolve().parent / "tan2021_adult_cortex_cells.tsv"
_TAN_SUFFIXES = ("contacts.pairs", "impute.pairs", "20k.1.clean.3dg", "20k.2.clean.3dg", "20k.3.clean.3dg",
                 "20k.4.clean.3dg", "20k.5.clean.3dg")


# Chromatin tracing deposited in the 4DN Data Portal as FISH-Omics Format tables (FOF-CT, 4DN open data on S3):
# per experiment set a core table (spots: x, y, z, locus, trace, cell) and its companions (spot quality, trace
# data, cell data, RNA spots / counts), one row per file in fourdn_tracing.tsv next to this module (dataset, set,
# file accession, uuid, md5, bytes, kind, biosample, the set's description; from the portal's metadata,
# 2026-10-27).  Files go to <dataset>/<set>/<accession>.csv.
_FOURDN_TRACING = Path(__file__).resolve().parent / "fourdn_tracing.tsv"
_FOURDN_OPEN = "https://4dn-open-data-public.s3.amazonaws.com/fourfront-webprod/wfoutput"


def fourdn_tracing_files(dataset: str) -> list[dict]:
    """The rows of fourdn_tracing.tsv of one dataset (dicts; ``path`` = the file's path in the data directory)."""
    lines = [line.rstrip("\n").split("\t") for line in _FOURDN_TRACING.open()]
    rows = [dict(zip(lines[0], v)) for v in lines[1:]]
    return [{**r, "path": f"{dataset}/{r['set']}/{r['file']}.csv"} for r in rows if r["dataset"] == dataset]


def _fourdn_tracing(dataset: str, description: str) -> dict:
    rows = fourdn_tracing_files(dataset)
    return {
        "files": [(r["path"], f"{_FOURDN_OPEN}/{r['uuid']}/{r['file']}.csv") for r in rows],
        "md5": {r["path"]: r["md5"] for r in rows},
        "parallel": 4,
        "size_mb": round(sum(int(r["bytes"]) for r in rows) / 1e6),
        "default": False,
        "description": description,
    }


def _tan2021_files() -> list[tuple[str, str]]:
    if not _TAN_CELLS.exists():
        return []
    rows = [line.rstrip("\n").split("\t") for line in _TAN_CELLS.open()][1:]
    return [(f"tan2021_cortex/cells/{name}/{name}.{suf}.txt.gz", _gsm(f"{gsm}_{name}.{suf}.txt.gz"))
            for gsm, name, *_ in rows for suf in _TAN_SUFFIXES]


_TAKEI_BRAIN = "https://zenodo.org/records/4708112/files"

# Tan et al. 2018 (Science 361:924) Dip-C, GM12878 (GEO GSE117876): 17 cells.  Per cell the hickit
# re-processing (GSM3314359 + k - 1: tarball with the imputed phased pairs and hickit's 3dg) and the
# published Dip-C structures (impute3.round4.clean.3dg of the "Cell k" / "Cell k-1" GSM, plus its rep1 /
# rep2 replicate runs).  Cells 10-17 were sequenced in two libraries; the files sit on the "-1" GSM.
_TAN18_DIPC_GSM = [3271347 + k for k in range(9)] + [3271356 + 2 * k for k in range(8)]


# Wu et al. 2025 (Nat Genet, doi:10.1038/s41588-025-02247-6) scMicro-C, GM12878 (GEO GSE281150 SuperSeries,
# scMicro-C SubSeries GSE192759, 355 cells, hg38).  The 12 cells with the largest hickit phased-pairs files
# (GEO filelist.txt, 2026-10-04; contacts counted after download) -- the deepest public diploid single-cell
# data with phase columns.  Per cell: ``GSM<id>_cell_<nnn>.impute.pairs.gz`` (hickit pairs, phase0 / phase1
# + phase_prob00..11).  The authors' hickit structures (5 / 10 / 20 kb .3dg) exist only inside the 102 GB
# series tarball; it is streamed once and only these cells' members are kept.
_GSE192759 = "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE192nnn/GSE192759/suppl"
_WU25_CELLS = [("GSM5764669", 35), ("GSM5764658", 24), ("GSM5764954", 320), ("GSM5764660", 26),
               ("GSM5764662", 28), ("GSM5764651", 17), ("GSM5764681", 47), ("GSM5764683", 49),
               ("GSM5764666", 32), ("GSM5764661", 27), ("GSM5764648", 14), ("GSM5764685", 51)]
_WU25_3DG_RE = r"cell_(" + "|".join(f"{n:03d}" for _, n in _WU25_CELLS) + r")(?![0-9])"


def _tan2018_files() -> list[tuple[str, str]]:
    # GEO has no hickit re-processing for cells 4, 8 and 16, and no Dip-C structure for cell 8
    out = []
    for k in range(1, 18):
        cell = f"gm12878_{k:02d}"
        if k not in (4, 8, 16):
            hick = f"GSM{3314358 + k}_{cell}.tar.gz"
            out.append((f"tan2018_gm12878/{hick}", _gsm(hick)))
        if k == 8:
            continue
        g = f"GSM{_TAN18_DIPC_GSM[k - 1]}"
        for pre in ("", "rep1_", "rep2_"):
            name = f"{g}_{pre}{cell}.impute3.round4.clean.3dg.txt.gz"
            out.append((f"tan2018_gm12878/{name}", _gsm(name)))
        # Dip-C's contacts after its 3-D phase imputation (4 rounds): phases inferred from the structure
        name = f"{g}_{cell}.impute3.round4.con.txt.gz"
        out.append((f"tan2018_gm12878/{name}", _gsm(name)))
    return out



def _spacea_library(library: str, sections: str, runs: list) -> dict:
    """Registry entry of a SpaceA library (GSA CRA038845): runs = [(run, r1 md5, r2 md5, size MB)]."""
    files, md5 = [], {}
    for run, m1, m2, _ in runs:
        for r, m in (("r1", m1), ("r2", m2)):
            local = f"spacea_ma2026/raw/{run}/{run}_{r}.fastq.gz"
            files.append((local, f"https://download.cncb.ac.cn/gsa6/CRA038845/{run}/{run}_{r}.fastq.gz"))
            md5[local] = m
    return {"files": files, "md5": md5, "size_mb": sum(x[3] for x in runs), "default": False,
            "description": f"Ma 2026 SpaceA mouse embryo, library {library} ({sections}): fastq of runs "
                           f"{', '.join(x[0] for x in runs)} (GSA CRA038845)"}

DATASETS = {
    "takei": {
        "filename": "4DNFIHF3JCBY.csv",
        "url": (
            "https://4dn-open-data-public.s3.amazonaws.com/"
            "fourfront-webprod/wfoutput/"
            "e699334e-fb34-4a0e-8ef6-670b2099831a/4DNFIHF3JCBY.csv"
        ),
        "md5": {
                "4DNFIHF3JCBY.csv": "c2f5a8db66bfc5ba9cbe6870b415aaa1"},
        "default": True,
        "size_mb": 22,
        "description": "Takei 2021 mESC FOF-CT chromatin tracing",
    },
    # Takei 2021 mESC DNA seqFISH+ at 1 Mb (2,460 loci genome-wide), replicate 1;
    # both homologs per (cell, chromosome) trace.  Single-cell Hi-C simulation truth
    # (an unpublished benchmark).
    "takei2021_1mb": {
        "filename": "4DNFIFLJGGNR.csv",
        "url": (
            "https://4dn-open-data-public.s3.amazonaws.com/"
            "fourfront-webprod/wfoutput/"
            "8189709b-f1e7-4f0b-bf68-89eb9fd0afcf/4DNFIFLJGGNR.csv"
        ),
        "md5": {"4DNFIFLJGGNR.csv": "da9826551f13f944815fe35a33a8e9c1"},
        "size_mb": 47,
        "default": False,
        "description": "Takei 2021 mESC FOF-CT 1 Mb genome-wide tracing (4DN 4DNFIFLJGGNR)",
    },
    # Takei 2021 mESC DNA seqFISH+ (1,200 loci at 25 kb in 20 regions), replicate 2: with "takei" (replicate 1)
    # the input of ArcFISH's loop / domain tutorial (uchrom-reproducibility/supp_table3/arcfish_parity).
    "takei_rep2": {
        "filename": "4DNFIQXONUUH.csv",
        "url": (
            "https://4dn-open-data-public.s3.amazonaws.com/"
            "fourfront-webprod/wfoutput/"
            "780f3c41-a267-4f30-949a-ef653b29ef90/4DNFIQXONUUH.csv"
        ),
        "md5": {"4DNFIQXONUUH.csv": "659a89aa5b20397a029722bedd5a2765"},
        "default": False,
        "size_mb": 34,
        "description": "Takei 2021 mESC FOF-CT chromatin tracing, replicate 2 (4DN 4DNFIQXONUUH)",
    },
    "seqfish": {
        "filename": "DNAseqFISH+.zip",
        "url": (
            "https://zenodo.org/records/3735329/files/"
            "DNAseqFISH%2B.zip?download=1"
        ),
        "md5": {
                "DNAseqFISH+.zip": "c4e7b23df669bbc7ef9b1436712b4a2c"},
        "default": True,
        "size_mb": 144,
        "description": "Takei 2021 raw seqFISH+ spot detections",
    },
    # Payne et al. 2021 (Science 371:eaay3446), in situ genome sequencing: the authors' read tables (MIT licence)
    "payne2021_igs": {
        "files": [
            (f"payne2021_igs/raw/{name}", f"{_IGS}/data/{name}")
            for name in ("Table_S1_pgp1_data_table.csv", "Table_S2_embryo_data_table.csv",
                         "Table_S3_description_of_data.xlsx")
        ],
        "md5": {
            "payne2021_igs/raw/Table_S1_pgp1_data_table.csv": "37b11a887b9f7f66bb4c6256d55f9805",
            "payne2021_igs/raw/Table_S2_embryo_data_table.csv": "d4e7833bc308b8c4f1c5483c295032d0",
            "payne2021_igs/raw/Table_S3_description_of_data.xlsx": "f0114d1389f1b8897b26d6094d4d0894",
        },
        "size_mb": 79,
        "description": "Payne 2021 IGS: in situ sequenced reads of PGP1 fibroblasts (hg38) and mouse embryos (mm10)",
    },
    # Beckwith et al. 2025 (Ellenberg lab), LoopTrace: nanoscale DNA tracing, figshare (CC BY 4.0).
    "beckwith2025_mitosis": {
        "files": [("beckwith2025/raw/mitofold1_data_code.zip", "https://ndownloader.figshare.com/files/49146478")],
        "md5": {"beckwith2025/raw/mitofold1_data_code.zip": "db43decb193533bb7bd65cb6bad3cc4d"},
        "size_mb": 165,
        "description": "Beckwith 2025 (Cell) mitotic chromosome tracing, HeLa Kyoto WT / SMC4-depleted / TSA "
                       "(figshare 27003022: traces, code)",
    },
    "beckwith2025_looptrace": {
        "files": [("beckwith2025/raw/looptrace_experimental_data.zip", "https://ndownloader.figshare.com/files/50221866")],
        "md5": {"beckwith2025/raw/looptrace_experimental_data.zip": "1ecbb593a878c345fd6489b0435f7449"},
        "size_mb": 279,
        "description": "Beckwith 2025 (Nat Commun) LoopTrace: RPE-1 / HeLa Kyoto with RAD21, CTCF or WAPL depleted, "
                       "and denaturing vs non-denaturing FISH (figshare 27613239)",
    },
    # Cheng et al. 2026 (Science 393:eadw4243, doi:10.1126/science.adw4243), Zenodo 19959235 (CC BY 4.0): the
    # analysed imaging data (MATLAB v7.3 structs: genome-wide DNA-MERFISH traces of five tonsil sections with the
    # cells' RNA MERFISH counts, of Ramos and TMD8 cells; 10-kb tracing of IGH, IGL and the IGH 3'RRs in RAD21-degron
    # Ramos cells); the record's Hi-C, bigWig and code archives are not fetched.  The supplement (Data S1-S7: probe
    # sequences, fine-scale probe coordinates, donors) gives the locus coordinates: science.org refuses scripted
    # downloads, so download it in a browser from the URL below and put it at the path listed (md5 checked)
    "cheng2026_mina": {
        "files": [("cheng2026_mina/raw/Imaging_analyzed_data.zip",
                   "https://zenodo.org/records/19959235/files/Imaging_analyzed_data.zip"),
                  ("cheng2026_mina/raw/science.adw4243_data_s1_to_s7.zip",
                   "https://www.science.org/doi/suppl/10.1126/science.adw4243/suppl_file/"
                   "science.adw4243_data_s1_to_s7.zip")],
        "md5": {"cheng2026_mina/raw/Imaging_analyzed_data.zip": "abc999e01d060241a63b794a8809e998",
                "cheng2026_mina/raw/science.adw4243_data_s1_to_s7.zip": "284575adfbe53377d777452469e242a1"},
        "size_mb": 2650,
        "default": False,
        "description": "Cheng 2026 MINA / DNA-MERFISH of human tonsil and B-cell lymphoma lines, 10-kb IGH / IGL / 3'RR "
                       "tracing in RAD21-degron Ramos cells (Zenodo 19959235 imaging data; the Science supplement "
                       "Data S1-S7, downloaded by hand)",
    },
    # Buckley et al. 2026 (Nature, doi:10.1038/s41586-026-11311-y): ORCA of the clustered protocadherin locus in mouse
    # olfactory epithelium.  Dryad doi:10.5061/dryad.cfxpnvxpn (CC0): ORCA.7z, the per-FOV ChromTracer tables of eight
    # experiments, the authors' processed tables and code.  Dryad's API needs a token and its download links answer
    # scripts with 403 behind a bot check, so ORCA.7z is downloaded by hand (``manual``).  The Nature supplement
    # (Supplementary Information with Tables 4 and 5; Source Data of Figs. 1, 5 and Extended Data Fig. 2, the papers'
    # numbers the atlas stores are checked against) comes from the publisher's static server.
    "buckley2026_orca": {
        "files": [(f"buckley2026_orca/raw/supp/{name}", f"{_BUCKLEY2026_ESM}/41586_2026_11311_{name.split('.')[0]}_ESM."
                   f"{name.split('.')[1]}") for name in ("MOESM1.pdf", "MOESM4.xlsx", "MOESM8.xlsx", "MOESM10.xlsx")]
                 + [("buckley2026_orca/raw/ORCA.7z", "https://datadryad.org/dataset/doi:10.5061/dryad.cfxpnvxpn")],
        "md5": {"buckley2026_orca/raw/ORCA.7z": "90255a31d90fbcc9da853e7839bfc4e5",
                "buckley2026_orca/raw/supp/MOESM1.pdf": "109090b691ecabfae582302bb1c29293",
                "buckley2026_orca/raw/supp/MOESM4.xlsx": "2b02e2354fa55b1d648ddecde87c4932",
                "buckley2026_orca/raw/supp/MOESM8.xlsx": "76393da86e3abb085c1ffaf57d8940a2",
                "buckley2026_orca/raw/supp/MOESM10.xlsx": "b834355f0b95dd7158727c6de6f28b6b"},
        "manual": {"buckley2026_orca/raw/ORCA.7z": "Dryad's 'Download dataset' or the ORCA.7z file link; 19,122,843,396 "
                                                  "bytes"},
        "size_mb": 19126,
        "default": False,
        "description": "Buckley 2026 ORCA of the Pcdh cluster in mouse olfactory epithelium, eight experiments (Dryad "
                       "ORCA.7z, downloaded by hand; the Nature Supplementary Information and Source Data of Figs. 1, 5, "
                       "Extended Data Fig. 2)",
    },
    "bintu_imr90": {
        "filename": "IMR90_chr21-18-20Mb.csv",
        "url": (
            "https://raw.githubusercontent.com/BogdanBintu/"
            "ChromatinImaging/master/Data/IMR90_chr21-18-20Mb.csv"
        ),
        "md5": {
                "IMR90_chr21-18-20Mb.csv": "9ccf988c6e0c90967d152b88741b0598"},
        "default": True,
        "size_mb": 2,
        "description": "Bintu 2018 IMR90 chr21 chromatin tracing",
    },
    # scHiCAR mouse brain (Wei et al. 2026, Nat Biotechnol), GEO GSE305439.
    "schicar_rna": {
        "files": [
            (f"schicar_mop/raw/GSE305439/{name}", f"{_GSE305439}/{name}")
            for name in (
                "GSE305439_RNA.matrix.mtx.gz",
                "GSE305439_RNA.barcodes.tsv.gz",
                "GSE305439_RNA.features.tsv.gz",
                "GSE305439_mouse_brain_scHiCAR_1_RNA_metadata.txt.gz",
            )
        ],
        "size_mb": 61,
        "description": "scHiCAR mouse brain RNA matrix + cell metadata (GSE305439)",
    },
    "schicar_dna": {
        "files": [
            (f"schicar_mop/raw/GSE305439/{name}", f"{_GSE305439}/{name}")
            for name in ("GSE305439_DNA.dedup.pairs.gz",)
        ],
        "size_mb": 1470,
        "default": False,
        "description": "scHiCAR mouse brain contact pairs (GSE305439)",
    },
    # ATAC fragments + UCSC mm10 refGene (gene windows for ATAC gene activity)
    "schicar_atac": {
        "files": [
            ("schicar_mop/raw/GSE305439/GSE305439_DNA.ATAC.tsv.gz",
             f"{_GSE305439}/GSE305439_DNA.ATAC.tsv.gz"),
            ("schicar_mop/raw/mm10.refGene.gtf.gz",
             "https://hgdownload.soe.ucsc.edu/goldenPath/mm10/bigZips/genes/mm10.refGene.gtf.gz"),
        ],
        "size_mb": 1366,
        "default": False,
        "description": "scHiCAR mouse brain ATAC fragments (GSE305439) + UCSC mm10 refGene GTF",
    },
    # Takei et al. 2025 (Nature) cerebellum DNA seqFISH+, rep 1, all FOVs
    # (Zenodo 7693825, CC-BY-4.0).  Consumed by build_takei2025_cerebellum.py
    # and uchrom-reproducibility/extended_data_fig1.  The locus map + clustering CSVs come from the
    # CaiGroup GitHub repo (same URLs as build_takei2025_fov0.py).
    "takei2025_cerebellum": {
        "files": [
            ("takei2025_cerebellum/cerebellum_rep1.tar.gz",
             "https://zenodo.org/records/7693825/files/cerebellum_rep1.tar.gz"),
            ("takei2025_cerebellum/LC1-100k-09022022-mm10-25kb-meta.csv",
             "https://media.githubusercontent.com/media/CaiGroup/"
             "dna-seqfish-plus-multi-omics/main/data/annotation/"
             "LC1-100k-09022022-mm10-25kb-meta.csv"),
            ("takei2025_cerebellum/cerebellum_mRNA_cluster_nuc_vol_filtered.csv",
             "https://media.githubusercontent.com/media/CaiGroup/"
             "dna-seqfish-plus-multi-omics/main/data/cerebellum/clustering/"
             "100k-002-001-cerebellum_mRNA_cluster_nuc_vol_filtered.csv"),
        ],
        "md5": {"takei2025_cerebellum/cerebellum_rep1.tar.gz":
                "758ebb152de837493a9c4d84471d62b4"},
        "size_mb": 2854,
        "default": False,
        "description": "Takei 2025 cerebellum DNA seqFISH+ rep 1, all FOVs (Zenodo 7693825)",
    },
    "takei2025_cerebellum_rep2": {
        "files": [
            ("takei2025_cerebellum/cerebellum_rep2.tar.gz",
             "https://zenodo.org/records/7693825/files/cerebellum_rep2.tar.gz"),
            ("takei2025_cerebellum/LC1-100k-09022022-mm10-25kb-meta.csv",
             "https://media.githubusercontent.com/media/CaiGroup/"
             "dna-seqfish-plus-multi-omics/main/data/annotation/"
             "LC1-100k-09022022-mm10-25kb-meta.csv"),
            ("takei2025_cerebellum/cerebellum_mRNA_cluster_nuc_vol_filtered.csv",
             "https://media.githubusercontent.com/media/CaiGroup/"
             "dna-seqfish-plus-multi-omics/main/data/cerebellum/clustering/"
             "100k-002-001-cerebellum_mRNA_cluster_nuc_vol_filtered.csv"),
        ],
        "md5": {"takei2025_cerebellum/cerebellum_rep2.tar.gz":
                "411edf7e4ebcfaf6e6619c5c8d30c415"},
        "size_mb": 5290,
        "default": False,
        "description": "Takei 2025 cerebellum DNA seqFISH+ rep 2, all FOVs (Zenodo 7693825)",
    },
    # the cell lines of the same deposit (mESC E14 replicate 1, NMuMG), same format, no clustering table
    "takei2025_e14": {
        "files": [("takei2025_e14/E14_rep1.tar.gz", "https://zenodo.org/records/7693825/files/E14_rep1.tar.gz"),
                  ("takei2025_e14/LC1-100k-09022022-mm10-25kb-meta.csv",
                   "https://media.githubusercontent.com/media/CaiGroup/dna-seqfish-plus-multi-omics/main/data/"
                   "annotation/LC1-100k-09022022-mm10-25kb-meta.csv")],
        "md5": {"takei2025_e14/E14_rep1.tar.gz": "69ce24a7bc234f6e48b1f47fe7be4257"},
        "size_mb": 11100,
        "default": False,
        "description": "Takei 2025 mESC E14 DNA seqFISH+ rep 1, all FOVs (Zenodo 7693825)",
    },
    "takei2025_nmumg": {
        "files": [("takei2025_nmumg/NMuMG.tar.gz", "https://zenodo.org/records/7693825/files/NMuMG.tar.gz"),
                  ("takei2025_nmumg/LC1-100k-09022022-mm10-25kb-meta.csv",
                   "https://media.githubusercontent.com/media/CaiGroup/dna-seqfish-plus-multi-omics/main/data/"
                   "annotation/LC1-100k-09022022-mm10-25kb-meta.csv")],
        "md5": {"takei2025_nmumg/NMuMG.tar.gz": "5ce7d58b9b691c45b4154c6aaef8b0f4"},
        "size_mb": 4160,
        "default": False,
        "description": "Takei 2025 NMuMG DNA seqFISH+, all FOVs (Zenodo 7693825)",
    },
    # the RNA seqFISH spot tables of every Takei 2025 sample (aggregated into the linked AnnData of
    # uchrom.io.load_takei2025_cerebellum)
    "takei2025_rna": {
        "files": [("takei2025_cerebellum/transcriptomic-data.zip",
                   "https://zenodo.org/records/7693825/files/transcriptomic-data.zip")],
        "md5": {"takei2025_cerebellum/transcriptomic-data.zip": "c29594d9ed0f4dfea67c0140c56050a1"},
        "size_mb": 462,
        "default": False,
        "description": "Takei 2025 RNA seqFISH spot tables, all samples (Zenodo 7693825)",
    },
    # Liu et al. 2025 (Sci Adv) DNA-MERFISH of 2,000 loci in mouse MOp, WT,
    # 4DN experiment 4DNEXBUVZYLI (set 4DNESMTNNB3N): the largest released
    # wild-type FOF-CT core table on the 4DN portal + its cell table.
    "liu2025_mop": {
        "files": [
            ("liu2025_mop/4DNFID46OABK.csv",
             "https://4dn-open-data-public.s3.amazonaws.com/fourfront-webprod/"
             "wfoutput/7c153998-3e92-4dbe-8e35-7a09570e6ed3/4DNFID46OABK.csv"),
            ("liu2025_mop/4DNFICX8IVEK.csv",
             "https://4dn-open-data-public.s3.amazonaws.com/fourfront-webprod/"
             "wfoutput/ad72715d-57cc-4d68-8ddb-536b94ed9bb0/4DNFICX8IVEK.csv"),
        ],
        "md5": {"liu2025_mop/4DNFID46OABK.csv": "e2234c8d77d933a1b737c2fec75a4abb",
                "liu2025_mop/4DNFICX8IVEK.csv": "f66afc5a37f24a876ccf26701728e5e5"},
        "size_mb": 1701,
        "default": False,
        "description": "Liu 2025 mouse MOp DNA-MERFISH FOF-CT core + cell table (4DN)",
    },
    # ---- Fig. 3 (an unpublished design note): bridges between contacts and geometry ----
    # Stevens et al. 2017 (Nature 544:59) haploid mESC single-cell Hi-C, GEO
    # GSE80280: per-cell contact pairs + the paper's own 10-model 100 kb
    # structures (.pdb) -- the NucDynamics reference.  GEO gives no md5.
    "stevens2017": {
        "files": [
            (f"stevens2017_mesc/{gsm}_Cell_{n}_{kind}",
             f"https://ftp.ncbi.nlm.nih.gov/geo/samples/{gsm[:7]}nnn/{gsm}/suppl/{gsm}_Cell_{n}_{kind}")
            for n, gsm in _STEVENS
            for kind in ("contact_pairs.txt.gz", "genome_structure_model.pdb.gz")
        ],
        "md5": {
                "stevens2017_mesc/GSM2219497_Cell_1_contact_pairs.txt.gz": "5d8bbde8f8d89f4d3e88fdb627f1d451",
                "stevens2017_mesc/GSM2219497_Cell_1_genome_structure_model.pdb.gz": "b12b1a0073be5658087125907926ff7d",
                "stevens2017_mesc/GSM2219498_Cell_2_contact_pairs.txt.gz": "de5abfd3c4f63bcf7fd764ac316548c4",
                "stevens2017_mesc/GSM2219498_Cell_2_genome_structure_model.pdb.gz": "61dd368a724ed12ff9857ae440c38e5e",
                "stevens2017_mesc/GSM2219499_Cell_3_contact_pairs.txt.gz": "46f6719d5bcbe116eda7ad3d2bdd13b5",
                "stevens2017_mesc/GSM2219499_Cell_3_genome_structure_model.pdb.gz": "e8dc8a5c34e251fda4e1257556a851ec",
                "stevens2017_mesc/GSM2219500_Cell_4_contact_pairs.txt.gz": "65833188550102409dc38c938ac508de",
                "stevens2017_mesc/GSM2219500_Cell_4_genome_structure_model.pdb.gz": "06532a28bbb9f7b6ec37e283e9be8528",
                "stevens2017_mesc/GSM2219501_Cell_5_contact_pairs.txt.gz": "43f156069bebda79b50c453de8421814",
                "stevens2017_mesc/GSM2219501_Cell_5_genome_structure_model.pdb.gz": "872fa2034be918a7e222755b9386dcd0",
                "stevens2017_mesc/GSM2219502_Cell_6_contact_pairs.txt.gz": "524f40396e5a36801e0ad79592e2afb8",
                "stevens2017_mesc/GSM2219502_Cell_6_genome_structure_model.pdb.gz": "eb0fe6c6f9ef75609c4a28a9e051fac3",
                "stevens2017_mesc/GSM2219503_Cell_7_contact_pairs.txt.gz": "87043180bb03d79b8534378a0be57689",
                "stevens2017_mesc/GSM2219503_Cell_7_genome_structure_model.pdb.gz": "bdfea7c0f62c9a16e4d952aaaa8a63eb",
                "stevens2017_mesc/GSM2219504_Cell_8_contact_pairs.txt.gz": "8c7aa644db31f89f2c8c753be451d949",
                "stevens2017_mesc/GSM2219504_Cell_8_genome_structure_model.pdb.gz": "64ef4fa840883265f0fe2d7267507a36"},
        "size_mb": 43,
        "default": True,
        "fig3": True,
        "description": "Stevens 2017 mESC scHi-C contacts + published structures, 8 cells (GEO GSE80280)",
    },
    # Bintu et al. 2018 (Science 362:eaau1783) chr21:28-30 Mb tracing in IMR90
    # and K562 (the 18.6-20.6 Mb IMR90 file is the "bintu_imr90" entry above).
    "bintu2018": {
        "files": [
            (f"bintu2018/{name}", f"{_BINTU}/{name}")
            for name in ("IMR90_chr21-28-30Mb.csv", "K562_chr21-28-30Mb.csv")
        ],
        "size_mb": 28,
        "default": False,
        "fig3": True,
        "description": "Bintu 2018 chr21:28-30 Mb tracing, IMR90 + K562 (GitHub)",
    },
    # Su et al. 2020 (Cell 182:1641) IMR90 whole-chr21 tracing (651 x 50 kb)
    # + the authors' Rao 2014 Hi-C summed into the imaged bins (Zenodo 3928890).
    "su2020_chr21": {
        "files": [
            ("su2020_imr90/chromosome21.tsv", f"{_SU2020}/chromosome21.tsv?download=1"),
            ("su2020_imr90/Hi-C_contacts_chromosome21.tsv",
             f"{_SU2020}/Hi-C_contacts_chromosome21.tsv?download=1"),
            ("su2020_imr90/README_August_2020.txt", f"{_SU2020}/README_August%202020.txt?download=1"),
        ],
        "md5": {"su2020_imr90/chromosome21.tsv": "170d9d8b081edaa5f4ccaad8aad25eff",
                "su2020_imr90/Hi-C_contacts_chromosome21.tsv": "7842ef3149e139fe08c6de7df13b3084",
                "su2020_imr90/README_August_2020.txt": "a93629f38fcc11acdb46ced5fc74bee1"},
        "size_mb": 262,
        "default": True,
        "fig3": True,
        "description": "Su 2020 IMR90 chr21 chromatin tracing + binned Hi-C (Zenodo 3928890)",
    },
    # Su et al. 2020 IMR90 chromosome 2 p-arm tracing, replicate (Zenodo 3928890): the input of ArcFISH's
    # compartment tutorial (uchrom-reproducibility/supp_table3/arcfish_parity).
    "su2020_chr2_parm": {
        "files": [
            ("su2020_imr90/chromosome2_p-arm_replicate.tsv",
             f"{_SU2020}/chromosome2_p-arm_replicate.tsv?download=1"),
        ],
        "md5": {"su2020_imr90/chromosome2_p-arm_replicate.tsv": "ead30c6797b86db559bcb1cd60b20540"},
        "size_mb": 78,
        "default": False,
        "description": "Su 2020 IMR90 chromosome 2 p-arm chromatin tracing, replicate (Zenodo 3928890)",
    },
    # Su et al. 2020 genome-scale DNA-MERFISH (Zenodo 3928890, CC-BY-4.0): 1,041 loci x 1,787 IMR90
    # cells, both homologs resolved, distance to lamina; + the authors' Rao 2014 Hi-C summed into
    # 500 kb bins centred on the loci (2.8 MB, also checked in).  Bulk deconvolution benchmark truth.
    "su2020_genome": {
        "files": [
            ("su2020_imr90/genomic-scale.tsv", f"{_SU2020}/genomic-scale.tsv?download=1"),
            ("su2020_imr90/Hi-C_contacts_genome-scale.tsv",
             f"{_SU2020}/Hi-C_contacts_genome-scale.tsv?download=1"),
            ("su2020_imr90/README_August_2020.txt", f"{_SU2020}/README_August%202020.txt?download=1"),
        ],
        "md5": {"su2020_imr90/genomic-scale.tsv": "a1d79c2ba047c20411547431a728b621",
                "su2020_imr90/Hi-C_contacts_genome-scale.tsv": "13e3607efab2d889e82b10f36e71ce5a",
                "su2020_imr90/README_August_2020.txt": "a93629f38fcc11acdb46ced5fc74bee1"},
        "size_mb": 203,
        "default": False,
        "description": "Su 2020 IMR90 genome-scale DNA-MERFISH (1,041 loci, homologs) + binned Hi-C (Zenodo 3928890)",
    },
    # Su et al. 2020, the other tables of Zenodo 3928890 (CC-BY-4.0): the whole chromosome 2 with
    # the authors' Rao 2014 Hi-C in the same loci, chr21 with the cell-cycle state of each copy, and the genome-scale
    # DNA-MERFISH after alpha-amanitin / with nascent transcription and distances to nuclear bodies.
    "su2020_chr2": {
        "files": [("su2020_imr90/chromosome2.tsv", f"{_SU2020}/chromosome2.tsv?download=1"),
                  ("su2020_imr90/Hi-C_contacts_chromosome2.tsv", f"{_SU2020}/Hi-C_contacts_chromosome2.tsv?download=1"),
                  ("su2020_imr90/README_August_2020.txt", f"{_SU2020}/README_August%202020.txt?download=1")],
        "md5": {"su2020_imr90/chromosome2.tsv": "4ac51195ddd67992d64037460a6849f7",
                "su2020_imr90/Hi-C_contacts_chromosome2.tsv": "be53b23e6d201eaa291530a5e6971bba",
                "su2020_imr90/README_August_2020.txt": "a93629f38fcc11acdb46ced5fc74bee1"},
        "size_mb": 132,
        "default": False,
        "description": "Su 2020 IMR90 chromosome 2 chromatin tracing + binned Hi-C (Zenodo 3928890)",
    },
    "su2020_chr21_cell_cycle": {
        "files": [("su2020_imr90/chromosome21-cell_cycle.tsv", f"{_SU2020}/chromosome21-cell_cycle.tsv?download=1")],
        "md5": {"su2020_imr90/chromosome21-cell_cycle.tsv": "d8dc951c966ae0961e9c48bedcbaea54"},
        "size_mb": 166,
        "default": False,
        "description": "Su 2020 IMR90 chr21 chromatin tracing with the cell-cycle state of each copy (Zenodo 3928890)",
    },
    "su2020_genome_amanitin": {
        "files": [("su2020_imr90/genomic-scale-amanitin.tsv", f"{_SU2020}/genomic-scale-amanitin.tsv?download=1")],
        "md5": {"su2020_imr90/genomic-scale-amanitin.tsv": "cac8fa1d25b93ff393ff0886ca499838"},
        "size_mb": 537,
        "default": False,
        "description": "Su 2020 IMR90 genome-scale DNA-MERFISH after alpha-amanitin (Zenodo 3928890)",
    },
    "su2020_genome_transcription": {
        "files": [("su2020_imr90/genomic-scale-with_transcription_and_nuclear_bodies.tsv",
                   f"{_SU2020}/genomic-scale-with%20transcription%20and%20nuclear%20bodies.tsv?download=1")],
        "md5": {"su2020_imr90/genomic-scale-with_transcription_and_nuclear_bodies.tsv": "172bda3fdc5bf3fecb86cd426383b287"},
        "size_mb": 655,
        "default": False,
        "description": "Su 2020 IMR90 genome-scale DNA-MERFISH with nascent transcription and distances to lamina, "
                       "nucleoli and speckles (Zenodo 3928890)",
    },
    # 4DN FOF-CT chromatin tracing (fourdn_tracing.tsv): Bintu et al. 2018 (Science 362:eaau1783; 10 sets: chr21
    # 28-30 Mb in IMR90 / K562 / A549 / HCT116 RAD21-AID +- auxin, 34.6-37.1 Mb in HCT116, 18.6-20.6 Mb in IMR90,
    # the IMR90 cell cycle), and the Boettiger lab's ORCA: Mateo et al. 2019 (Nature 568:49; Drosophila embryos,
    # bithorax complex at 2-10 kb, with 29 RNAs in the same cells), Hafner et al. 2023 (Mol Cell 83:1377; mESC,
    # chr3 / chr6 at 150 Mb and 3 Mb, CTCF-AID / RAD21-AID +- auxin), Murphy & Boettiger 2024 (Nat Genet 56:493;
    # HoxA in mESC with Polycomb degrons, neural progenitors, E10.5 brain).
    "bintu2018_4dn": _fourdn_tracing("bintu2018_4dn", "Bintu 2018 chromatin tracing, 10 sets (4DN FOF-CT)"),
    "mateo2019_orca": _fourdn_tracing("mateo2019_orca", "Mateo 2019 ORCA of the Drosophila bithorax complex, 7 sets "
                                      "(4DN FOF-CT)"),
    "hafner2023_orca": _fourdn_tracing("hafner2023_orca", "Hafner 2023 ORCA of mESC chr3 / chr6, CTCF / RAD21 "
                                       "degrons, 40 sets (4DN FOF-CT)"),
    "murphy2024_orca": _fourdn_tracing("murphy2024_orca", "Murphy & Boettiger 2024 ORCA of HoxA, 5 sets (4DN FOF-CT)"),
    # More 4DN FOF-CT tracing: Takei et al. 2021 (Science 374:586; mouse cortex DNA seqFISH+, 1 Mb + 25 kb loci, RNA
    # spots and cell types), Liu et al. 2020 (Nat Commun 11:2907; MINA of fetal mouse liver: chr19 tracing with RNA
    # MERFISH and nucleoli in the same cells), Hung et al. 2024 (Nat Genet 56:306; ORCA of Pitx1 in mouse limb buds) and Huang et al.
    # 2021 (Nat Genet 53:1064; Sox2 locus in mESC, with RNA FISH of the same cells).
    "takei2021_brain_4dn": _fourdn_tracing("takei2021_brain_4dn", "Takei 2021 mouse cortex DNA seqFISH+, 3 experiments "
                                           "(4DN FOF-CT)"),
    "liu2020_mina": _fourdn_tracing("liu2020_mina", "Liu 2020 MINA of fetal mouse liver, 4 experiments (4DN FOF-CT)"),
    "hung2024_orca": _fourdn_tracing("hung2024_orca", "Hung 2024 ORCA of Pitx1 in mouse limb buds (4DN FOF-CT)"),
    "huang2021_4dn": _fourdn_tracing("huang2021_4dn", "Huang 2021 Sox2 locus tracing in mESC, 5 sets (4DN FOF-CT)"),
    # Third batch of 4DN FOF-CT tracing (metadata 2026-10-28): Liu et al. 2025 (Nat Genet 57:3075; genome-wide and
    # 5-kb tracing of Kras-driven mouse lung and pancreatic cancers), Cheng et al. 2025 (Nat Methods 22:950;
    # Perturb-tracing: pooled CRISPR screens read out by chr22 / chr21 tracing), Chen et al. 2023 (Mol Cell 83:1446;
    # ORCA of the SOX9 4-Mb region in hESC and cranial neural crest, CTCF-site deletions), Patterson et al. 2023
    # (Sci Adv 9:eadf2245; chrX in naive / primed human PSCs), Sawh et al. 2020 (Mol Cell 78:96) and Gutnik et al.
    # 2024 (Genome Biol 25:71; chrI / chrV tracing in C. elegans embryos), Messina et al. 2023 (Nat Commun 14:6678;
    # Hi-M of Drosophila embryos).
    "liu2025_kras": _fourdn_tracing("liu2025_kras", "Liu 2025 tracing of Kras-driven mouse cancers, 22 sets "
                                    "(4DN FOF-CT)"),
    "cheng2025_perturb": _fourdn_tracing("cheng2025_perturb", "Cheng 2025 Perturb-tracing, 15 sets (4DN FOF-CT)"),
    "chen2023_sox9": _fourdn_tracing("chen2023_sox9", "Chen 2023 ORCA of SOX9 in hESC / neural crest, 5 sets "
                                     "(4DN FOF-CT)"),
    "patterson2023_chrx": _fourdn_tracing("patterson2023_chrx", "Patterson 2023 chrX tracing in human PSCs, 21 sets "
                                          "(4DN FOF-CT)"),
    "sawh2020_celegans": _fourdn_tracing("sawh2020_celegans", "Sawh 2020 chromosome tracing in C. elegans embryos, "
                                         "7 sets (4DN FOF-CT)"),
    "gutnik2024_celegans": _fourdn_tracing("gutnik2024_celegans", "Gutnik 2024 maternal / paternal chromosome tracing "
                                           "in C. elegans embryos, 6 sets (4DN FOF-CT)"),
    "messina2023_him": _fourdn_tracing("messina2023_him", "Messina 2023 Hi-M of Drosophila embryos, 2 sets "
                                       "(4DN FOF-CT)"),
    # Preprints and a later paper of 4DN chromatin tracing: Le et al. 2024 (bioRxiv 10.1101/2024.05.08.593251; ORCA of
    # 376 super-enhancers in mESC, nascent RNA of 44), Fujimori et al. 2026 (Sci Adv 12:eaeb0060; ORCA of a silenced
    # reporter in HEK293T on the authors' hg38 + reporter build — fujimori2026_hek293t —, MYC in K562 —
    # fujimori2026_k562 — and NANOG in differentiating mESC — fujimori2026_mesc),
    # Tastemel et al. 2025 (bioRxiv 10.1101/2025.02.21.639596; the Sox2 locus with a CTCF-site insertion, the sequel of
    # Huang 2021 on other lines), Jay et al. 2025 (bioRxiv 10.1101/2025.05.30.656885; Ets1-Fli1 in thymocytes).
    "le2024_se": _fourdn_tracing("le2024_se", "Le 2024 ORCA of 376 super-enhancers in mESC, 2 sets (4DN FOF-CT)"),
    "fujimori2026_hek293t": _fourdn_tracing("fujimori2026_hek293t", "Fujimori 2026 ORCA of a silenced reporter in "
                                            "HEK293T, 16 sets (4DN FOF-CT)"),
    "fujimori2026_k562": _fourdn_tracing("fujimori2026_k562", "Fujimori 2026 ORCA of MYC in K562, 2 sets (4DN FOF-CT)"),
    "fujimori2026_mesc": _fourdn_tracing("fujimori2026_mesc", "Fujimori 2026 ORCA of NANOG in differentiating mESC, "
                                         "4 sets (4DN FOF-CT)"),
    "tastemel2025_sox2": _fourdn_tracing("tastemel2025_sox2", "Tastemel 2025 tracing of the Sox2 locus with a CTCF-site "
                                         "insertion, 11 sets (4DN FOF-CT)"),
    "jay2025_thymocytes": _fourdn_tracing("jay2025_thymocytes", "Jay 2025 ORCA of Ets1-Fli1 in thymocytes, 1 set "
                                          "(4DN FOF-CT)"),
    # Jensen et al. 2025 (Mol Cell 85:347; Prdm8-Fgf5 with dCas9-VPR recruited by CARGO), Llimos et al. 2022 (Nat
    # Commun 13:2042; the AXIN2 locus in lymphoblastoid lines with / without a leukemia-protective indel), and the
    # whole 4DN sets of two studies of which single files are registered above: Takei et al. 2021 mESC (both
    # replicates, 1 Mb and 25 kb: takei2021_mesc_4dn) and Liu et al. 2025 (Sci Adv 11:eadv2067; the four MOp
    # experiments with RNA: liu2025_mop_4dn; the Mecp2 knock-out MOp and V1 sets: liu2025_mecp2; their spot
    # demultiplexing and RNA-spot tables, 60 GB, not registered).
    "jensen2025_cargo": _fourdn_tracing("jensen2025_cargo", "Jensen 2025 ORCA of Prdm8-Fgf5 with CARGO-VPR, 3 sets "
                                        "(4DN FOF-CT)"),
    "llimos2022_axin2": _fourdn_tracing("llimos2022_axin2", "Llimos 2022 tracing of AXIN2 in lymphoblastoid lines, "
                                        "2 sets (4DN FOF-CT)"),
    "takei2021_mesc_4dn": _fourdn_tracing("takei2021_mesc_4dn", "Takei 2021 DNA seqFISH+ of mESC, both replicates, "
                                          "1 Mb and 25 kb (4DN FOF-CT)"),
    "liu2025_mop_4dn": _fourdn_tracing("liu2025_mop_4dn", "Liu 2025 DNA-MERFISH of mouse MOp, 4 experiments with "
                                       "cell tables, 6.2 GB (4DN FOF-CT)"),
    "liu2025_mecp2": _fourdn_tracing("liu2025_mecp2", "Liu 2025 DNA-MERFISH of Mecp2 heterozygous MOp and V1, "
                                     "6 experiments with cell tables, 10.2 GB (4DN FOF-CT)"),
    # Rao et al. 2014 IMR90 in situ Hi-C reprocessed by 4DN on GRCh38 (set 4DNES1ZEJNRU): the
    # whole-genome input of the bulk deconvolution benchmark (20 kb built from the 10 kb level).
    "rao2014_imr90_4dn": {
        "files": [("rao2014_imr90/4DNFIR1JDZH7.mcool",
                   "https://4dn-open-data-public.s3.amazonaws.com/fourfront-webprod/wfoutput/"
                   "d10655ab-5bdf-4449-ab5a-82188af29868/4DNFIR1JDZH7.mcool")],
        "md5": {"rao2014_imr90/4DNFIR1JDZH7.mcool": "f91b77fa61acdc58360911c80b007646"},
        "size_mb": 4640,
        "default": False,
        "description": "Rao 2014 IMR90 in situ Hi-C, 4DN GRCh38 mcool (4DNFIR1JDZH7; cluster only)",
    },
    # Bonev et al. 2017 mESC Hi-C (G1-sorted ES), 4DN GRCm38 mcool (set 4DNESDXUWBD9) - Takei 2021's
    # comparison Hi-C; whole-genome input of the mESC deconvolution benchmark.
    "bonev2017_mesc_4dn": {
        "files": [("bonev2017_mesc/4DNFIC21MG3U.mcool",
                   "https://4dn-open-data-public.s3.amazonaws.com/fourfront-webprod/wfoutput/"
                   "2b448d99-d3fb-4bb9-a126-386ccb99a6fd/4DNFIC21MG3U.mcool")],
        "md5": {"bonev2017_mesc/4DNFIC21MG3U.mcool": "dda4ed67a1179f917721fb81b1adebe0"},
        "size_mb": 12551,
        "default": False,
        "description": "Bonev 2017 mESC Hi-C, 4DN mm10 mcool (4DNFIC21MG3U; cluster only)",
    },
    # GEM-FISH (Abbas et al. 2019, Nat Commun 10:2049) repo data, MIT licence,
    # pinned commit: Wang et al. 2016 FISH of chr20/21/22 TADs in IMR90, the
    # hg19 TAD windows, Rao 2014 IMR90 chr20 / per-TAD 5 kb Hi-C, and the
    # paper's final 5 kb models (reference structures).
    "abbas2019_gemfish": {
        "files": [
            (f"abbas2019_gemfish/{name}", f"{_GEMFISH}/{name}")
            for name in ("complete_example.zip", "GEM-FISH_TAD-level-resolution.zip",
                         "GEM-FISH_TAD-conformations.zip", "validation_tests_final_models.zip")
        ],
        "md5": {"abbas2019_gemfish/complete_example.zip": "6af7dd785744d594ac8a925ffaaabb3b",
                "abbas2019_gemfish/GEM-FISH_TAD-level-resolution.zip": "0cad10dd88d378ea15be2583873bdac4",
                "abbas2019_gemfish/GEM-FISH_TAD-conformations.zip": "7a9c04dd4e911057c0caec235444f919",
                "abbas2019_gemfish/validation_tests_final_models.zip": "31d5e7164675680b0dcfbf3183a02fad"},
        "size_mb": 40,
        "default": False,
        "fig3": True,
        "description": "GEM-FISH repo data: Wang 2016 FISH, TADs, Hi-C, final models (GitHub, MIT)",
    },
    # 4DN 4DNFI4QQPDMR: K562 in situ Hi-C (Ray et al. 2019, set 4DNESU95RUNO).
    # K562_chr21_30kb.cool was cut from this file -- it is K562, not IMR90.
    "ray2019_k562": {
        "files": [("ray2019_k562/4DNFI4QQPDMR.mcool",
                   "https://4dn-open-data-public.s3.amazonaws.com/fourfront-webprod/wfoutput/"
                   "1c856462-1e76-4850-bfa6-defcf1524d42/4DNFI4QQPDMR.mcool")],
        "md5": {"ray2019_k562/4DNFI4QQPDMR.mcool": "84f4e708e2e7b55078b670ed4b8db709"},
        "size_mb": 849,
        "default": False,
        "description": "K562 in situ Hi-C mcool (4DN 4DNFI4QQPDMR; source of K562_chr21_30kb.cool)",
    },
    # BICCN MERFISH mouse MOp atlas (Zhang et al. 2021, Nature), BIL doi:10.35077/g.21.
    "merfish_mop": {
        "files": [
            (f"schicar_mop/raw/merfish_mop/{name}", f"{_BIL_MERFISH_MOP}/{name}")
            for name in ("counts.h5ad", "cell_labels.csv")
        ],
        "size_mb": 332,
        "description": "MERFISH mouse MOp cell x gene counts + cell labels (BIL g.21)",
    },
    "spatial_atac_hic": {
        "files": [(f"spatial_atac_hic/raw/GSE307620/{n}", _gsm(n)) for n in _SPATIAL_ATAC_HIC],
        "size_mb": 9500,
        "default": False,
        "description": "Spatial ATAC-Hi-C mouse brain, 2 sections: ATAC + Hi-C fragments, spots, images (GSE307620)",
    },
    # Nagano 2017 diploid serum mESC: the single cells SnapHiC called loops from (Yu et al. 2021); the GATC fends
    # and the mm9 -> mm10 chain go where nagano2017_hap puts them (shared, fetched once)
    "nagano2017_dip_serum": {
        "files": [
            ("nagano2017_dip/schic_hyb_1CDS1_adj_files.tar.gz", f"{_SCHIC2}/schic_hyb_1CDS1_adj_files.tar.gz"),
            ("nagano2017_dip/schic_hyb_1CDS2_adj_files.tar.gz", f"{_SCHIC2}/schic_hyb_1CDS2_adj_files.tar.gz"),
            ("nagano2017_dip/GSE94489_serum_diploids_features_table.txt.gz",
             f"{_GSE94489}/GSE94489_serum_diploids_features_table.txt.gz"),
            ("nagano2017_hap/mm9ToMm10.over.chain.gz",
             "https://hgdownload.soe.ucsc.edu/goldenPath/mm9/liftOver/mm9ToMm10.over.chain.gz"),
        ],
        "md5": {"nagano2017_dip/schic_hyb_1CDS1_adj_files.tar.gz": "fa1f498f25c3ee19788583b4bc2975ea",
                "nagano2017_dip/schic_hyb_1CDS2_adj_files.tar.gz": "fa594c9750f16da95e13d97edf6b6c15",
                "nagano2017_dip/GSE94489_serum_diploids_features_table.txt.gz": "f0b506709c078f5ce5252ae4ed17a27a"},
        "extract": [("nagano2017_hap/GATC.fends", f"{_SCHIC2}/schic2_mm9_db.tar.gz", "seq/redb/GATC.fends")],
        "size_mb": 1965,
        "default": False,
        "description": "Nagano 2017 diploid serum mESC scHi-C fend pairs (SnapHiC's cells) + mm9 GATC fends + mm9->mm10 chain",
    },
    # SnapHiC (Yu et al. 2021, Nat Methods 18:1056): the paper's source data — its loops by number of cells
    # (MOESM4) and the mESC reference loop lists (MOESM6) — and the regions SnapHiC excludes (GitHub, GPL-3.0)
    "yu2021_snaphic": {
        "files": [(f"yu2021_snaphic/41592_2021_1231_MOESM{k}_ESM.xlsx",
                   "https://static-content.springer.com/esm/art%3A10.1038%2Fs41592-021-01231-2/MediaObjects/"
                   f"41592_2021_1231_MOESM{k}_ESM.xlsx") for k in (4, 6)],
        "md5": {"yu2021_snaphic/41592_2021_1231_MOESM4_ESM.xlsx": "9e7359602088134e7dc72b17b865ec03",
                "yu2021_snaphic/41592_2021_1231_MOESM6_ESM.xlsx": "bf83659f56dda7c78be08c8a634bea50"},
        "size_mb": 34,
        "default": False,
        "description": "SnapHiC paper source data: loops from 10-742 mES cells, mESC reference loop lists (xlsx)",
    },
    "snaphic_filter_regions": {
        "files": [(f"snaphic/{g}_filter_regions.txt",
                   "https://raw.githubusercontent.com/HuMingLab/SnapHiC/782dc2bc7e5a9e3c376bac4a61666a1a02d061b8/"
                   f"ext/{g}_filter_regions.txt") for g in ("mm10", "hg19")],
        "md5": {"snaphic/mm10_filter_regions.txt": "2a951b44284a6edcfaee9d44e0e1d3a7",
                "snaphic/hg19_filter_regions.txt": "af7bec820c35f8fb773175ca255a1ada"},
        "size_mb": 4,
        "default": False,
        "description": "SnapHiC's excluded 10-kb bins (low mappability, blacklist), mm10 + hg19",
    },
    "nagano2017_hap": {
        "files": [
            ("nagano2017_hap/schic_hap_serum_adj_files.tar.gz", f"{_SCHIC2}/schic_hap_serum_adj_files.tar.gz"),
            ("nagano2017_hap/schic_hap_2i_adj_files.tar.gz", f"{_SCHIC2}/schic_hap_2i_adj_files.tar.gz"),
            ("nagano2017_hap/GSE94489_haploids_features_table.txt.gz",
             f"{_GSE94489}/GSE94489_haploids_features_table.txt.gz"),
            ("nagano2017_hap/GSE94489_README.txt", f"{_GSE94489}/GSE94489_README.txt"),
            ("nagano2017_hap/mm9ToMm10.over.chain.gz",
             "https://hgdownload.soe.ucsc.edu/goldenPath/mm9/liftOver/mm9ToMm10.over.chain.gz"),
        ],
        # (destination, archive URL, member path suffix): streamed, only the member is written
        "extract": [("nagano2017_hap/GATC.fends", f"{_SCHIC2}/schic2_mm9_db.tar.gz", "seq/redb/GATC.fends")],
        "size_mb": 1386,
        "default": False,
        "description": "Nagano 2017 haploid mESC scHi-C fend pairs (2i + serum) + mm9 GATC fends + mm9->mm10 chain",
    },
    "takei2021_brain": {
        "files": [(f"takei2021_brain/{n}", f"{_TAKEI_BRAIN}/{n}?download=1") for n in (
            "TableS5_brain_RNA_profiles_2762cells.csv",
            "TableS7_brain_DNAseqFISH_1Mb_voxel_coordinates_2762cells.csv",
            "TableS8_brain_DNAseqFISH_25kb_voxel_coordinates_2762cells.csv",
            "TableS10-median-radial-score-per-celltype-1Mb-resolution.csv")],
        "size_mb": 597,
        "default": False,
        "description": "Takei 2021 Science mouse cortex DNA seqFISH+ 1 Mb / 25 kb spots, RNA, radial scores (Zenodo 4708112)",
    },
    # Quinodoz et al. 2018 (Cell 174:744, doi:10.1016/j.cell.2018.05.024) SPRITE, mouse ES cells (GEO GSE114242):
    # the clusters of the authors' pipeline, one per line (barcode, then chrom:pos per read; members
    # mouse.mapq-ge10.clusters.gz 3.8 GB and mouse.mapq-ge30.clusters.gz 2.7 GB).  Multi-way contacts of the store
    # (ChromData.clusters, format 2.4): uchrom-reproducibility extended_data_fig1/g_clusters_sprite.py (cluster).
    "quinodoz2018_sprite": {
        "files": [("quinodoz2018_sprite/GSE114242_mouse_combined_clusters.tar.gz",
                   _gse("GSE114242", "GSE114242_mouse_combined_clusters.tar.gz"))],
        "md5": {"quinodoz2018_sprite/GSE114242_mouse_combined_clusters.tar.gz": "30f9c1e0a64c7dd011a8876319626e94"},
        "size_mb": 6229,
        "default": False,
        "description": "Quinodoz 2018 SPRITE mouse ES cells: the authors' clusters, MAPQ >= 10 and >= 30 (GEO GSE114242)",
    },
    # Ma et al. 2026 (Dev Cell, doi:10.1016/j.devcel.2026.09.004) SpaceA, spatial SPRITE of mouse embryo sections (GSA
    # CRA038845, academic use): the fastq of every run, one entry per library (a library holds one section or two told
    # apart by their DPM tag; its runs are sequencing runs of it), reprocessed as Slurm jobs with the authors' pipeline
    # into SPRITE clusters per spot (apps/atlas/recipes/spacea_ma2026/slurm/; runs.tsv, samples.tsv).  GSA closes long
    # transfers: the recipe's fetch.sbatch resumes them (wget -c).
    "ma2026_spacea_c6": _spacea_library('C6', 'E13.5 section C6', [
        ('CRR2725644', 'a2290c3529708085737d98769b944001', '964eb350ef56d13920c3244ae7d6fe09', 11506),
        ('CRR2725645', '4175a102fe40b98caebe01604bd87cd7', 'ae14b4ad993ffcfa5b990a32ff8d2cff', 77054),
        ('CRR2725646', 'd91a37809bf9e66dc986be065e7fa218', '786a772132a204530298af2c6237bed8', 289131),
    ]),
    "ma2026_spacea_l1l2": _spacea_library('L1L2', 'E11.5 sections L1 + L2', [
        ('CRR2725632', 'da487d3e64ae63696947d9e92d5d982b', '5952d41fcf83d3bb3afdaf2fcce37711', 18815),
        ('CRR2725633', '59153e285f80c8f76f4d68e79da77bb1', 'd00c896640d9e14eb04ab7c52c191600', 217341),
        ('CRR2725634', '36287716318500fef10dc796fcffd609', 'd4714126a8149a2bf8938b3247e3e369', 287454),
    ]),
    "ma2026_spacea_l5l6": _spacea_library('L5L6', 'E12.5 sections L5 + L6', [
        ('CRR2725635', '29203675a51f046c20a1c077dafeaad2', '214d33573360cc92a6305ed5ec84075c', 15866),
        ('CRR2725636', '1a383c0e716aedd1c2183b7651b91296', 'c01e01c04fba441f3dab85bdaa1a284e', 70930),
        ('CRR2725637', '192d8656af26f953f87e48fe4b2d1cfb', '27c1840d4152910dfcc8be33030721f8', 286388),
    ]),
    "ma2026_spacea_c1c4": _spacea_library('C1C4', 'E13.5 sections C1 + C4', [
        ('CRR2725638', '7a2b675294cdf2ec2d4c762555339590', 'f9f5e9023d9bc83a90a0a03e420da92d', 8450),
        ('CRR2725639', '12d593f43837a9fa1fc90fb79b4492cc', 'c270fcdd5899bcb211202144b3ee6d36', 84097),
        ('CRR2725640', '9d2f518ef79dd50ad84a407f9591c69f', '56e107b6f132bc604a0f2025e70784e9', 11097),
        ('CRR2725641', 'f2c7ea3a2da497c9229af0a7eea89408', 'c9e075106cf7ab118df73c9e8b71188f', 95094),
        ('CRR2725642', 'bdadfe1f07f92cae9aa640c06bcf1cb1', 'b41a06a242afe93d4a90e4d8efac761e', 412790),
        ('CRR2725643', 'b42948360ec84764374ff019e60604df', '14e87b234ea53ff75e3932f467c4187e', 346384),
    ]),
    "ma2026_spacea_f5f6": _spacea_library('F5F6', 'E14.5 sections F5 + F6', [
        ('CRR2725647', '0b017e165de9e9f0768bcfc007a8550e', '58dacd42ad6925a043cc5edcb7e6ce90', 34214),
        ('CRR2725648', 'a6eba729987edb4499cb9c6c28f7c866', '2d3fd466bf1edfeda07c0b02aed47013', 417786),
    ]),
    "tan2018_gm12878": {
        "files": _tan2018_files,
        "size_mb": 700,
        "default": False,
        "description": "Tan 2018 Dip-C GM12878, 17 cells: hickit imputed phased pairs + 3dg, Dip-C clean 3dg x 3 (GEO GSE117876)",
    },
    "wu2025_scmicroc": {
        "files": [(f"wu2025_scmicroc/{g}_cell_{n:03d}.impute.pairs.gz", _gsm(f"{g}_cell_{n:03d}.impute.pairs.gz"))
                  for g, n in _WU25_CELLS],
        # (destination dir, archive URL, member-name regex): one streamed pass, matching members kept
        "extract_many": [("wu2025_scmicroc/3dg", f"{_GSE192759}/GSE192759_5kb_10kb_20kb_3dg_files.tar.gz",
                          _WU25_3DG_RE)],
        "size_mb": 3100,
        "default": False,
        "description": "Wu 2025 scMicro-C GM12878, 12 deepest cells: hickit phased pairs + 5/10/20 kb 3dg (GSE192759)",
    },
    "tan2021_cortex": {
        "files": _tan2021_files,
        "size_mb": 13000,
        "default": False,
        "description": "Tan 2021 Dip-C adult cortex, 510 cells: contacts / impute pairs + 5 clean 3dg (GEO GSE146397)",
    },
    "spatial_hicrna": {
        "files": [(f"spatial_hicrna/raw/GSE311199/{n}", _gsm(n)) for n in _SPATIAL_HICRNA],
        "size_mb": 2300,
        "default": False,
        "description": "Spatial Hi-C-RNA brain / embryo / melanoma: processed h5ad, RNA, images (GSE311199)",
    },
    "spatial_hic_chen2026": {
        "files": [(f"spatial_hic_chen2026/raw/zenodo17961135/{n}", f"{_ZENODO_CHEN2026}/{n}")
                  for n in _SPATIAL_HIC_CHEN2026] + [_CHEN2026_CODE[:2]],
        "md5": {**{f"spatial_hic_chen2026/raw/zenodo17961135/{n}": m for n, m in _SPATIAL_HIC_CHEN2026.items()},
                _CHEN2026_CODE[0]: _CHEN2026_CODE[2]},
        "size_mb": 15920,
        "default": False,
        "description": "Spatial Hi-C mouse embryo / brain (Chen et al. 2026): E13.5 cis BEDPE, Seurat .qs, code (Zenodo)",
    },
    "hires2023_meta": {
        "files": [(f"hires2023/raw/GSE223917/{n}", _gse("GSE223917", n)) for n in _HIRES_META],
        "size_mb": 70,
        "default": False,
        "description": "HiRES cell metadata + RNA UMI counts, embryo and brain (GSE223917)",
    },
    "hires2023": {
        "files": lambda: [(f"hires2023/raw/GSE223917/cells/{n}", _gsm(n))
                          for n in _geo_filelist("GSE223917", r"\.(pairs\.gz|20k(\.0\.clean)?\.3dg\.txt\.gz)$")],
        "size_mb": 76000,
        "default": False,
        "parallel": 2,
        "description": "HiRES per-cell contact pairs + 20 kb structures, 7,895 cells (GSE223917)",
    },
    # the adult brain cells of hires2023 only (names ValaB8w* / ValbB8w*: 426 cells on GEO, of which the 399 of
    # GSE223917_HiRES_brain_metadata passed the authors' QC), at the same paths
    "hires2023_brain": {
        "files": lambda: [(f"hires2023/raw/GSE223917/cells/{n}", _gsm(n))
                          for n in _geo_filelist("GSE223917", r"^GSM\d+_Val[ab]B8w\d+\.(pairs\.gz|20k\.3dg\.txt\.gz)$")],
        "size_mb": 4500,
        "default": False,
        "parallel": 2,
        "description": "HiRES adult brain: per-cell contact pairs + 20 kb diploid structures, 426 cells (GSE223917)",
    },
    # Single-cell Hi-C with the authors' 3-D structure of every cell (hickit / Dip-C .3dg, 20 kb particles), the
    # atlas' third batch (GEO file lists of 2026-10-28; per-cell files, built by
    # apps/atlas/recipes/build_dipc_structures.py):
    # Tan et al. 2019 (Nat Struct Mol Biol 26:297; Dip-C of mouse retina and main olfactory epithelium, 409 cells,
    # three runs per cell), Xu et al. 2025 (Nat Commun 16:3805; haploid human and mouse sperm, mESC controls),
    # Wu et al. 2024 (Nat Methods 21:974; LiMCA: 3-D genome + RNA of the same mouse olfactory cells) and
    # Liu et al. 2026 (Genomics Proteomics Bioinformatics, doi:10.1093/gpbjnl/qzag002; HiRES of female hybrid mESC
    # through the first days of random X inactivation, with RNA).
    "tan2019_dipc": {
        "files": lambda: ([(f"tan2019_dipc/raw/GSE121791/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE121791", r"_cell_\d+\.(impute\.pairs\.txt\.gz|20k\.[12]\.clean\.3dg\.txt\.gz)$")]
            + [(f"tan2019_dipc/raw/GSE121791/{n}", _gse_matrix("GSE121791", n))
               for n in ("GSE121791-GPL17021_series_matrix.txt.gz", "GSE121791-GPL21103_series_matrix.txt.gz")]),
        "size_mb": 4400,
        "default": False,
        "parallel": 4,
        "description": "Tan 2019 Dip-C mouse retina + olfactory epithelium, 409 cells: imputed pairs + two 20 kb "
                       "clean 3dg runs per cell (GSE121791)",
    },
    "xu2025_sperm": {
        "files": lambda: [(f"xu2025_sperm/raw/GSE276999/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE276999", r"_(HS|BJ|ESCO)\d+\.(pairs\.gz|3dg\.txt\.gz)$")],
        "size_mb": 10800,
        "default": False,
        "parallel": 4,
        "description": "Xu 2025 scHi-C of human and mouse sperm + mESC: pairs and 20 kb haploid 3dg per cell "
                       "(GSE276999)",
    },
    "wu2024_limca": {
        "files": lambda: ([(f"wu2024_limca/raw/GSE239969/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE239969", r"_p\d+-(bdf1|bc)_\d+(\.impute\.pairs\.gz|_20kb_[12]\.clean\.3dg\.txt\.gz)$")]
            + [(f"wu2024_limca/raw/GSE239969/{n}", _gse("GSE239969", n))
               for n in ("GSE239969_LiMCA_olfactory_rna_gene_counts.tsv.gz",)]
            + [(f"wu2024_limca/raw/GSE239969/{n}", _gse_matrix("GSE239969", n))
               for n in ("GSE239969_series_matrix.txt.gz",)]),
        "size_mb": 6800,
        "default": False,
        "parallel": 4,
        "description": "Wu 2024 LiMCA mouse olfactory epithelium, 411 cells: imputed pairs, two 20 kb clean 3dg "
                       "runs, RNA counts (GSE239969)",
    },
    # the human half of LiMCA (GSE240114): GM12878 cells with imputed pairs and three 20 kb structure runs (no RNA
    # counts deposited for the cell lines)
    "wu2024_limca_human": {
        "files": lambda: ([(f"wu2024_limca_human/raw/GSE240114/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE240114", r"_GM12878_cell_\d+(\.impute\.pairs\.gz|_20Kb_[12]\.clean\.3dg\.txt\.gz)$")]
            + [(f"wu2024_limca_human/raw/GSE240114/{n}", _gse_matrix("GSE240114", n))
               for n in ("GSE240114_series_matrix.txt.gz",)]),
        "size_mb": 5100,
        "default": False,
        "parallel": 4,
        "description": "Wu 2024 LiMCA, human GM12878, 221 cells: imputed pairs and two 20 kb clean 3dg runs "
                       "(GSE240114)",
    },
    # scSPRITE (Arrastia et al. 2022, Nat Biotechnol 40:64), GEO GSE154353: the cluster files of 1,000 filtered mESC
    # (one per cell, mm9); built by apps/atlas/recipes/build_scsprite2021.py
    "arrastia2021_scsprite": {
        "files": [(f"arrastia2021_scsprite/raw/{n}", _gse("GSE154353", n))
                  for n in ("GSE154353_filtered_1000_cells_single_cell_cluster_files.zip.gz",)],
        "md5": {"arrastia2021_scsprite/raw/GSE154353_filtered_1000_cells_single_cell_cluster_files.zip.gz":
                "34c7e17ad7d916e4407da02011600625"},
        "size_mb": 697,
        "default": False,
        "description": "Arrastia 2022 scSPRITE: multi-way contact clusters of 1,000 single mouse ES cells (mm9)",
    },
    # Single-cell Hi-C without structures, read by apps/atlas/recipes/build_schic_pairs.py: Flyamer et al. 2017 (Nature
    # 544:110; snHi-C of mouse oocytes and zygote pronuclei, mm9, and K562 cells, hg19), Collombet et al. 2020 (Nature
    # 580:142; snHi-C of mouse oocytes and embryos to the 64-cell stage, mm10, HiC-Pro allele-specific valid pairs),
    # Zhou et al. 2024 (Nat Commun 15:8310; MCF7 and two drug-tolerant derivatives, hg19, HiC-Pro valid pairs),
    # Ulianov et al. 2021 (Nat Commun 12:41; 20 Drosophila BG3 nuclei as 10 kb .cool, dm3)
    "flyamer2017_snhic": {
        "files": lambda: ([(f"flyamer2017_snhic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE80006", r"^GSM\d+_\d+_[^/]*-reads\.csv\.gz$")]
            + [(f"flyamer2017_snhic/raw/{n}", _gse_matrix("GSE80006", n))
               for n in ("GSE80006-GPL13112_series_matrix.txt.gz", "GSE80006-GPL16791_series_matrix.txt.gz",
                         "GSE80006-GPL17021_series_matrix.txt.gz")]),
        "size_mb": 495,
        "default": False,
        "parallel": 4,
        "description": "Flyamer 2017 snHi-C: contacts of single mouse oocytes and zygote pronuclei (mm9) and K562 "
                       "cells (hg19), GSE80006",
    },
    "collombet2020_snhic": {
        "files": lambda: ([(f"collombet2020_snhic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE129029", r"\.allValidPairs\.txt\.gz$")]
            + [(f"collombet2020_snhic/raw/{n}", _gse_matrix("GSE129029", n))
               for n in ("GSE129029_series_matrix.txt.gz",)]),
        "size_mb": 8120,
        "default": False,
        "parallel": 4,
        "description": "Collombet 2020 snHi-C of mouse oocytes and early embryos (1- to 64-cell), HiC-Pro valid "
                       "pairs, mm10, GSE129029",
    },
    "zhou2024_mcf7": {
        "files": lambda: ([(f"zhou2024_mcf7/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE194308", r"\.allValidPairs\.txt\.gz$")]
            + [(f"zhou2024_mcf7/raw/{n}", _gse_matrix("GSE194308", n)) for n in ("GSE194308_series_matrix.txt.gz",)]),
        "size_mb": 2390,
        "default": False,
        "parallel": 4,
        "description": "Zhou 2024 scHi-C of MCF7 and drug-tolerant MCF7 cells, HiC-Pro valid pairs, hg19, GSE194308",
    },
    "ulianov2021_snhic": {
        "files": lambda: ([(f"ulianov2021_snhic/raw/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE131811", r"\.10000\.cool\.gz$")]
            + [(f"ulianov2021_snhic/raw/{n}", _gse_matrix("GSE131811", n)) for n in ("GSE131811_series_matrix.txt.gz",)]),
        "size_mb": 8,
        "default": False,
        "description": "Ulianov 2021 snHi-C of 20 Drosophila BG3 nuclei and the population, 10 kb .cool, dm3, "
                       "GSE131811",
    },
    "gassler2017_snhic": {
        "files": lambda: ([(f"gassler2017_snhic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE100569", r"\.10000\.cool\.gz$")]
            + [(f"gassler2017_snhic/raw/{n}", _gse_matrix("GSE100569", n))
               for n in ("GSE100569-GPL17021_series_matrix.txt.gz", "GSE100569-GPL21626_series_matrix.txt.gz")]),
        "size_mb": 345,
        "default": False,
        "parallel": 4,
        "description": "Gassler 2017 snHi-C of zygote pronuclei (Scc1 / Wapl knockouts, controls, wild-type G2), "
                       "the authors' 10 kb .cool per pronucleus, mm9, GSE100569",
    },
    "nagano2013_th1": {
        "files": lambda: [(f"nagano2013_th1/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE48262", r"_cell-\d+\.txt\.gz$")],
        "size_mb": 2,
        "default": False,
        "description": "Nagano 2013 single-cell Hi-C of 10 mouse Th1 cells: unique fragment-end pairs, mm9, GSE48262",
    },
    # Lu et al. 2025 (Nat Struct Mol Biol 32:2112), GEO GSE269496: scNanoHi-C2 of mouse embryonic germ cells, E11.5 to
    # E18.5; one tarball of per-cell .mcool per library, the authors' cell table and their 50 kb / 1 Mb diploid
    # structures; read by apps/atlas/recipes/build_schic_pairs.py and build_dipc_structures.py.  The per-read parquet
    # files of the same libraries (88 GB) are not fetched.
    "lu2025_scnanohic2": {
        "files": lambda: ([(f"lu2025_scnanohic2/raw/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE269496", r"^GSM\d+_FGC_.*\.mcool\.tar\.gz$")]
            + [(f"lu2025_scnanohic2/raw/{n}", _gse("GSE269496", n)) for n in (
                "GSE269496_scNano-HiC2_EGC_allcells_metadata.xlsx", "GSE269496_FGC_models_50k.tar.gz")]),
        "size_mb": 21400,
        "default": False,
        "parallel": 4,
        "description": "Lu 2025 scNanoHi-C2 of mouse embryonic germ cells (E11.5-E18.5): per-cell .mcool per library, "
                       "cell table, 50 kb diploid structures (GSE269496)",
    },
    # snm3C-seq (contacts and DNA methylation of the same nucleus; only the contacts are fetched).  Lee et al. 2019
    # (Nat Methods 16:999), GEO GSE130711: 4,238 cells of human prefrontal cortex; the deposit has no cell types, the
    # 14 types per cell are BandNorm's table of this dataset (Zheng et al. 2022, Genome Biol 23:222).
    "lee2019_snm3c": {
        "files": lambda: ([(f"lee2019_snm3c/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE130711", r"_indexed_contacts\.txt\.gz$")]
            + [("lee2019_snm3c/raw/Lee2019_Summary.txt",
                "https://pages.stat.wisc.edu/~sshen82/bandnorm/Summary/Lee2019_Summary.txt")]),
        "size_mb": 46400,
        "default": False,
        "parallel": 4,
        "description": "Lee 2019 snm3C-seq of human prefrontal cortex: contacts of 4,238 cells (hg19, GSE130711) and "
                       "their cell types (BandNorm's table)",
    },
    # Tian et al. 2023 (Science 382:eadf5357), the snm3C-seq half of the human brain atlas (GEO GSE215353, 54
    # sub-series; NeMO dat-jx4eu3g): one .tar per nucleus holding its contacts (.3C.contact.tsv.gz, juicer short,
    # hg38), 145,070 nuclei, 556 GB, listed by the NeMO bag of the publication; the authors' cell table (S5: region,
    # donor, sub-type of the 143,760 cells that passed their QC), taxonomy (S4) and donors (S3) from their portal
    "tian2023_snm3c": {
        "files": lambda: ([(f"tian2023_snm3c/raw/cells/{n}", u) for n, u in _nemo_bag_files(
            "https://data.nemoarchive.org/publication_release/Ecker_Human_Methylome_2023-bag-2025-03-12/"
            "Analysis_bag_2_Ecker_Human_Methylome_2023_Analysis_Counts.tgz", r"\.3C\.contact\.tsv\.tar$")]
            + [(f"tian2023_snm3c/raw/{n}", f"http://neomorph.salk.edu/hba/tables/{n}") for n in (
                "table-S5-cell-meta.csv.gz", "table-S4-cell-type-taxonomy.tsv.gz", "table-S3-donor-info.xlsx")]),
        "size_mb": 556000,
        "default": False,
        "parallel": 12,
        "description": "Tian 2023 snm3C-seq of the adult human brain: contacts of 145,070 nuclei (hg38, NeMO) and the "
                       "authors' cell table, taxonomy and donors",
    },
    # Liu H. et al. 2023 (Nature 624:366), the snm3C-seq half of the adult mouse brain atlas (NeMO dat-sig83t9; GEO
    # GSE213262 holds the methylation only): one .tar per nucleus holding its contacts (.3C.contact.tsv.gz, juicer
    # short, mm10), 171,418 nuclei, 457 GB, listed by the NeMO bag of the publication (its methylation, allc, and the
    # cell-group maps are not fetched); the authors' cell table with the subclass of each nucleus (Supplementary
    # Table 3) and the Allen whole-brain taxonomy (subclass -> class, release 20231215)
    "liu2023_snm3c": {
        "files": lambda: ([(f"liu2023_snm3c/raw/cells/{n}", u) for n, u in _nemo_bag_files(
            "https://data.nemoarchive.org/publication_release/ecker_sn_mCseq_2023/"
            "Analysis_bag_1_ecker_sn_mCseq_2023_analysis.tgz", r"\.3C\.contact\.tsv\.tar$")]
            + [("liu2023_snm3c/raw/41586_2023_6805_MOESM6_ESM.csv",
                "https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-023-06805-y/MediaObjects/"
                "41586_2023_6805_MOESM6_ESM.csv"),
               ("liu2023_snm3c/raw/cluster_to_cluster_annotation_membership_pivoted.csv",
                "https://allen-brain-cell-atlas.s3.us-west-2.amazonaws.com/metadata/WMB-taxonomy/20231215/views/"
                "cluster_to_cluster_annotation_membership_pivoted.csv")]),
        "md5": {"liu2023_snm3c/raw/41586_2023_6805_MOESM6_ESM.csv": "094cb38ea2392fc80fd6d87c77c5950f",
                "liu2023_snm3c/raw/cluster_to_cluster_annotation_membership_pivoted.csv":
                    "06a0f8cd2b2181fed0fc6e3597af5c20"},
        "size_mb": 457500,
        "default": False,
        "parallel": 24,
        "description": "Liu 2023 snm3C-seq of the whole adult mouse brain: contacts of 171,418 nuclei (mm10, NeMO), the "
                       "authors' cell table (Supplementary Table 3) and the Allen whole-brain taxonomy",
    },
    # Zeng et al. 2026 (Cell 189:2148), the snm3C-seq of the aging mouse brain atlas, GEO GSE292803 (female mice, 2, 9
    # and 18 months, eight regions): one tarball per cell type and age (108) holding the contacts of every nucleus of
    # that group (.3C.contact.tsv.gz, juicer short, mm10), 274 GB; the methylation (allc) files of the same samples
    # and the male series GSE313770 (allc only) are not fetched.  The authors' snm3C cell table (Table S4, 72,666
    # nuclei: age, region, replicate, cell types) from the publisher.
    "zeng2026_snm3c": {
        "files": lambda: ([(f"zeng2026_snm3c/raw/tars/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE292803", r"\.contact\.tsv\.gz\.tar\.gz$")]
            + [("zeng2026_snm3c/raw/1-s2.0-S0092867426002229-mmc4.xlsx",
                "https://ars.els-cdn.com/content/image/1-s2.0-S0092867426002229-mmc4.xlsx")]),
        "md5": {"zeng2026_snm3c/raw/1-s2.0-S0092867426002229-mmc4.xlsx": "903d9b12a24301a9b0287e2e671bdfad"},
        "size_mb": 274200,
        "default": False,
        "parallel": 6,
        "description": "Zeng 2026 snm3C-seq of the aging mouse brain (female, 2 / 9 / 18 months, eight regions): "
                       "contacts per cell type and age (108 tarballs, mm10, GSE292803) and the authors' cell table",
    },
    # Yuan et al. 2026 (Sci Adv 12:eadv9162), GEO GSE277361: snm3C-seq of human macula, peripheral retina and RPE from four
    # donors; every well of the 36 plates is deposited (13,824; no per-cell cell types)
    "yuan2026_retina": {
        "files": lambda: [(f"yuan2026_retina/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE277361", r"\.3C\.contact\.tsv\.gz$")],
        "size_mb": 11300,
        "default": False,
        "parallel": 4,
        "description": "Yuan 2026 snm3C-seq of human macula, peripheral retina and RPE: contacts of every well "
                       "(13,824; hg38, GSE277361)",
    },
    # Lee et al. 2019 (Nat Methods 16:999), the cell-line series of the snm3C-seq paper, GEO GSE124391: 619 snm3C
    # cells of one experiment (144 GM12878, hg38; 351 E14 mESC and 96 NMuMG, mm10; 28 E14-GM12878 multiplets, mm10),
    # per-cell contacts (indexed_contacts: chrom1 pos1 chrom2 pos2); the bulk 3C / Hi-C / m3C of mESC and the
    # methylation (allc) files are not fetched.  Cell lines from the three series matrices (one per platform)
    "lee2019_snm3c_lines": {
        "files": lambda: ([(f"lee2019_snm3c_lines/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE124391", r"_snm3C_.*_indexed_contacts\.txt\.gz$")]
            + [(f"lee2019_snm3c_lines/raw/{n}", _gse_matrix("GSE124391", n)) for n in (
                "GSE124391-GPL20301_series_matrix.txt.gz", "GSE124391-GPL21103_series_matrix.txt.gz",
                "GSE124391-GPL25431_series_matrix.txt.gz")]),
        "size_mb": 1450,
        "default": False,
        "parallel": 4,
        "description": "Lee 2019 snm3C-seq of cell lines: contacts of 619 cells (GM12878 hg38; E14 mESC, NMuMG and "
                       "multiplets mm10; GSE124391)",
    },
    # Chen Z.J. et al. 2025 (Nat Genet, doi:10.1038/s41588-025-02300-4), GEO GSE297262: snm3C-seq3 of human
    # subcutaneous adipose tissue of five donors (hg38); one tarball of every nucleus' contacts (.contact.rmbkl.tsv.gz:
    # chrom1 pos1 chrom2 pos2 strand1 strand2, blacklist removed) and the authors' cell table (annotations, contact
    # counts).  The methylation tables of the series are not fetched
    "chen2025_snm3c": {
        "files": [(f"chen2025_snm3c/raw/{n}", _gse("GSE297262", n)) for n in (
            "GSE297262_README.txt", "GSE297262_snm3C_metadata.tsv.gz", "GSE297262_contacts.tar.gz")],
        "size_mb": 16200,
        "default": False,
        "description": "Chen 2025 snm3C-seq3 of human subcutaneous adipose tissue (5 donors): every nucleus' contacts "
                       "(hg38) and the authors' cell table (GSE297262)",
    },
    # Zemke et al. 2026 (Science 393:eadt8307, doi:10.1126/science.adt8307; preprint bioRxiv 10.1101/2024.10.14.618338),
    # GEO GSE299139: snm3C-seq of the human hippocampus of 40 donors aged 20-95 (hg38); the contacts of each donor
    # library pooled in one table (juicer short + the nucleus' well in column 9) and the authors' cell table of the
    # 22,240 nuclei (sub-type, class, doublet call, donor, age, sex, contact counts).  The per-cell-type methylation
    # (allc) files of the series are not fetched
    "zemke2026_snm3c": {
        "files": lambda: ([(f"zemke2026_snm3c/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE299139", r"\.3C\.contact\.tsv\.gz$")]
            + [(f"zemke2026_snm3c/raw/{n}", _gse("GSE299139", n)) for n in ("GSE299139_human_aging_snm3C_metadata.csv.gz",)]),
        "size_mb": 34150,
        "default": False,
        "parallel": 4,
        "description": "Zemke 2026 snm3C-seq of the human hippocampus (40 donors aged 20-95): contacts pooled per donor "
                       "(hg38) and the authors' cell table of 22,240 nuclei (GSE299139)",
    },
    # Heffel et al. 2024 (Nature 635:481, doi:10.1038/s41586-024-08030-7), GEO GSE213950: snm3C-seq3 of the developing
    # human prefrontal cortex and hippocampus (hg38); one tarball per sample of per-cell contact tables (35 samples,
    # chrom1 pos1 chrom2 pos2 strand1 strand2, plain text) and the paper's specimen (S1) and cell annotation (S3)
    # tables.  The methylation (allc, 2.5 TB) and gene-score files of the series are not fetched
    "heffel2024_snm3c": {
        "files": lambda: ([(f"heffel2024_snm3c/raw/contacts/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE213950", r"_contacts\.tar\.gz$")]
            + [(f"heffel2024_snm3c/raw/{n}", "https://static-content.springer.com/esm/"
                f"art%3A10.1038%2Fs41586-024-08030-7/MediaObjects/{n}") for n in (
                "41586_2024_8030_MOESM3_ESM.xlsx", "41586_2024_8030_MOESM5_ESM.xlsx")]),
        "size_mb": 133400,
        "default": False,
        "parallel": 6,
        "description": "Heffel 2024 snm3C-seq3 of the developing human prefrontal cortex and hippocampus: per-cell "
                       "contacts of 35 samples (hg38, GSE213950) and the authors' specimen and cell-type tables",
    },
    # Zhou J. et al. 2026 (Science, doi:10.1126/science.adx0673), GEO GSE326618: snm3C-seq of 16 adult human tissues,
    # two donors each (hg38); one tarball per plate of per-cell contact tables (256 plates, .3C.contact.rmbkl.tsv.gz,
    # juicer short, blacklisted regions removed).  GEO has no cell types: the authors' cell table (86,689 nuclei:
    # tissue, donor, major type, sub-type) and the names of the types are their Hugging Face dataset (MIT licence),
    # pinned to a revision.  The methylation (allc) files of the series are not fetched
    "zhou2026_snm3c": {
        "files": lambda: ([(f"zhou2026_snm3c/raw/contacts/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE326618", r"\.contact\.rmbkl\.tar\.gz$")]
            + [(f"zhou2026_snm3c/raw/{n}", "https://huggingface.co/datasets/zhoujt1994/HumanCellEpigenomeAtlas_metadata/"
                f"resolve/83d5e38e64612c26df9347a4826ee44177e6bb20/{n}") for n in (
                "5kCG100k3C_summary.csv.gz", "L1color.tsv", "subtype_meta.tsv")]),
        "size_mb": 317100,
        "default": False,
        "parallel": 8,
        "description": "Zhou 2026 snm3C-seq of 16 human tissues: per-cell contacts of 256 plates (hg38, GSE326618) and "
                       "the authors' cell table (86,689 nuclei, Hugging Face)",
    },
    # Lee L. et al. 2023 (Brief Bioinform 24:bbad315, doi:10.1093/bib/bbad315; SnapHiC-D), GEO GSE210585: single-nucleus Hi-C of 94 mouse ESC
    # and 188 neural progenitor cells (129/Sv x CAST, mm10), the valid pairs of each cell (hotspots removed; juicer
    # medium: readID str1 chr1 pos1 frag1 str2 chr2 pos2 frag2 mapq1 mapq2); cell types from the series matrix
    "lee2023_snhic": {
        "files": lambda: ([(f"lee2023_snhic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE210585", r"\.valid_pairs\.rm_hotspot\.sorted\.txt\.gz$")]
            + [(f"lee2023_snhic/raw/{n}", _gse_matrix("GSE210585", n)) for n in ("GSE210585_series_matrix.txt.gz",)]),
        "size_mb": 10300,
        "default": False,
        "parallel": 4,
        "description": "Lee 2023 snHi-C of 94 mouse ESC and 188 neural progenitor cells: valid pairs per cell (mm10, "
                       "GSE210585)",
    },
    # Lin et al. 2022 (Nat Commun 13:5857, doi:10.1038/s41467-022-33558-5), GEO GSE208045: sciDLO Hi-C of THP-1
    # monocytes, THP-1-derived macrophages and M. tuberculosis-infected macrophages (hg19); one tarball per condition
    # holding a 4DN .pairs file per cell barcode
    "lin2022_scidlo": {
        "files": [(f"lin2022_scidlo/raw/{n}", _gse("GSE208045", n)) for n in (
            "GSE208045_sci_thp_pairs.tar.gz", "GSE208045_sci_thpp_pairs.tar.gz", "GSE208045_sci_ra_pairs.tar.gz")]
            + [(f"lin2022_scidlo/raw/{n}", _gse_matrix("GSE208045", n)) for n in ("GSE208045_series_matrix.txt.gz",)],
        "size_mb": 1150,
        "default": False,
        "description": "Lin 2022 sciDLO Hi-C of THP-1 monocytes, macrophages and M. tuberculosis-infected macrophages: "
                       ".pairs per cell (hg19, GSE208045)",
    },
    # Wu et al. 2025 (Nat Genet 57:1777, doi:10.1038/s41588-025-02247-6), GEO GSE281150 (SuperSeries): scMicro-C of
    # GM12878 (hg38).  For the atlas every cell with a contact table: the 355 cells of GSE192759, the 96 cells of the
    # 1000 U MNase titration (GSE278191) and the 71 cells of the SDS test (GSE280482), each a hickit .pairs file named
    # allValidPairs; the authors' 20 kb clean structures (runs 1 and 2) of the 1000 U and SDS cells, which GEO holds
    # per sample (those of the 355 cells only inside a 102 GB tarball, not fetched; nor the 200 / 600 / 800 U cells,
    # deposited only as 1-2 GB processed tarballs each).  Read by apps/atlas/recipes/build_schic_pairs.py and
    # build_dipc_structures.py.  ``wu2025_scmicroc`` above (12 deepest cells) is the benchmark's input, kept apart.
    "wu2025_scmicroc_gm12878": {
        "files": lambda: ([(f"wu2025_scmicroc_gm12878/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE281150", r"_(cell_\d+|GM-1000U_\d+|w?o?SDS-GM_\d+)\.allValidPairs\.txt\.gz$|"
                         r"_(GM-1000U|SDS-GM)_\d+_20kb_[12]\.clean\.3dg(\.txt)?\.gz$")]),
        "size_mb": 5300,
        "default": False,
        "parallel": 4,
        "description": "Wu 2025 scMicro-C of GM12878: contact pairs of 522 cells (355 + 1000 U titration + SDS "
                       "test) and the 20 kb clean structures of the titration / SDS cells (hg38, GSE281150)",
    },
    # Qu et al. 2023 (Nat Struct Mol Biol 30:1393, doi:10.1038/s41594-023-01066-9), GEO GSE211395: scCARE-seq, Hi-C and
    # RNA of the same cell, 129X1 x 129S1 mESC in serum or 2i (192 cells each); HiC-Pro valid pairs of each cell
    # (2i_H_<n> / serum_H_<n>) and one RNA count table (2i_R_<n> / serum_R_<n>), mm10
    "qu2023_sccareseq": {
        "files": lambda: ([(f"qu2023_sccareseq/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE211395", r"_(2i|serum)_H_\d+\.allValidPairs\.txt\.gz$")]
            + [(f"qu2023_sccareseq/raw/{n}", _gse("GSE211395", n))
               for n in ("GSE211395_scCARE-seq_RNA_raw_gene_counts.txt.gz",)]
            + [("qu2023_sccareseq/raw/GSE211395_series_matrix.txt.gz",
                _gse_matrix("GSE211395", "GSE211395_series_matrix.txt.gz"))]),
        "size_mb": 1290,
        "default": False,
        "parallel": 4,
        "description": "Qu 2023 scCARE-seq of mESC in serum and 2i: HiC-Pro valid pairs of 384 cells and their RNA "
                       "counts (mm10, GSE211395)",
    },
    # Lagunov et al. 2026 (Nucleic Acids Res 54:gkag316, doi:10.1093/nar/gkag316), GEO GSE288409: single-nucleus Hi-C
    # of chicken oocytes at the lampbrush and post-lampbrush stages, one .mcool per oocyte (1 kb to 4 Mb, MAPQ >= 30) on a chicken
    # telomere-to-telomere assembly (chr1-38, Z, W)
    "lagunov2026_lampbrush": {
        "files": lambda: ([(f"lagunov2026_lampbrush/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE288409", r"_q30\.mcool$")]
            + [("lagunov2026_lampbrush/raw/GSE288409_series_matrix.txt.gz",
                _gse_matrix("GSE288409", "GSE288409_series_matrix.txt.gz"))]),
        "size_mb": 430,
        "default": False,
        "parallel": 4,
        "description": "Lagunov 2026 single-oocyte Hi-C of chicken lampbrush chromosomes: per-oocyte .mcool of 25 "
                       "oocytes (chicken T2T assembly, GSE288409)",
    },
    # Small single-nucleus Hi-C sets of oocytes, zygotes and tumour cells, read by build_schic_pairs.py: Du et al. 2020
    # (Mol Cell 77:825; Scc1 conditional knockout and control full-grown oocytes, NSN / SN, .pairs, mm9), Dequeker et
    # al. 2022 (Nature 606:197; zygote pronuclei with and without MCM loading, Wapl knockouts, the authors' 10 kb .cool,
    # mm9), Silva et al. 2020 (J Cell Biol 219:e201906100; Scc1 / Wapl knockout oocytes and controls, 10 kb .cool, mm9),
    # Pang et al. 2022 (Genome Biol 23:121; single ovarian cancer cells, NucProcess .ncc, hg38)
    "du2020_snhic": {
        "files": lambda: ([(f"du2020_snhic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE136093", r"_FGO\.pairs\.gz$")]
            + [("du2020_snhic/raw/GSE136093_series_matrix.txt.gz",
                _gse_matrix("GSE136093", "GSE136093_series_matrix.txt.gz"))]),
        "size_mb": 610,
        "default": False,
        "parallel": 4,
        "description": "Du 2020 single-oocyte Hi-C of Scc1 knockout and control full-grown oocytes (NSN, SN), "
                       ".pairs, mm9, GSE136093",
    },
    "dequeker2022_snhic": {
        "files": lambda: ([(f"dequeker2022_snhic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE196300", r"\.10000\.cool\.gz$")]
            + [("dequeker2022_snhic/raw/GSE196300_series_matrix.txt.gz",
                _gse_matrix("GSE196300", "GSE196300_series_matrix.txt.gz"))]),
        "size_mb": 82,
        "default": False,
        "parallel": 4,
        "description": "Dequeker 2022 snHi-C of zygote pronuclei (MCM, Wapl), the authors' 10 kb .cool, mm9, GSE196300",
    },
    "silva2020_snhic": {
        "files": lambda: ([(f"silva2020_snhic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE132264", r"\.10000\.cool\.gz$")]
            + [("silva2020_snhic/raw/GSE132264_series_matrix.txt.gz",
                _gse_matrix("GSE132264", "GSE132264_series_matrix.txt.gz"))]),
        "size_mb": 235,
        "default": False,
        "parallel": 4,
        "description": "Silva 2020 snHi-C of Scc1 / Wapl knockout oocytes and controls, the authors' 10 kb .cool, mm9, "
                       "GSE132264",
    },
    "pang2022_schic": {
        "files": lambda: ([(f"pang2022_schic/raw/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE201919", r"_Cell_ID_\d+\.ncc\.gz$")]
            + [(f"pang2022_schic/raw/{n}", _gse_matrix("GSE201919", n))
               for n in ("GSE201919-GPL18573_series_matrix.txt.gz", "GSE201919-GPL20301_series_matrix.txt.gz")]),
        "size_mb": 84,
        "default": False,
        "parallel": 4,
        "description": "Pang 2022 single-cell Hi-C of ovarian cancer cells (PEO1 / HEYA8, OVCA429 shGRHL2), NucProcess "
                       ".ncc, hg38, GSE201919",
    },
    # Tan et al. 2023 (Science 381:1112), GEO GSE246785: Dip-C of the mouse cerebellum from birth to old age (6,432
    # cells; per-cell files in tarballs), the authors' 20 kb structures of the F1-hybrid and Purkinje-enriched cells,
    # read by apps/atlas/recipes/build_schic_pairs.py (all cells) and build_dipc_structures.py (structures)
    "tan2023_cerebellum": {
        "files": [(f"tan2023_cerebellum/raw/{n}", _gse("GSE246785", n)) for n in (
            "GSE246785_README_sample_annotations.txt", "GSE246785_mouse.contacts_unisex.info.tar.gz",
            "GSE246785_mouse.x2a.txt.tar.gz", "GSE246785_mouse.contacts_unisex.pairs.gz.tar.gz")],
        "size_mb": 27700,
        "default": False,
        "description": "Tan 2023 Dip-C of the mouse cerebellum, P0 to P637: per-cell contact pairs (unisex), "
                       "contact stats and X-to-autosome ratios, sample annotations (GSE246785)",
    },
    "tan2023_cerebellum_3d": {
        "files": [(f"tan2023_cerebellum/raw/{n}", _gse("GSE246785", n)) for n in (
            "GSE246785_mouse.x2a.txt.tar.gz",
            "GSE246785_mouse.contacts_female_with_imputed_haplotypes.pairs.gz.tar.gz",
            "GSE246785_mouse.contacts_male_with_imputed_haplotypes.pairs.gz.tar.gz",
            "GSE246785_mouse.3d_model_female_clean.20k.tar.gz", "GSE246785_mouse.3d_model_male_clean.20k.tar.gz",
            "GSE246785_mouse.3d_model_female_clean.20k.rmsd.info.tar.gz",
            "GSE246785_mouse.3d_model_male_clean.20k.rmsd.info.tar.gz")],
        "size_mb": 13300,
        "default": False,
        "description": "Tan 2023 Dip-C of the mouse cerebellum: imputed haplotype pairs and the authors' 20 kb clean "
                       "structures (female and male models) of the F1-hybrid and Purkinje-enriched cells (GSE246785)",
    },
    # scNanoHi-C (Li et al. 2023, Nat Methods 20:1493), GEO GSE217189: the clean contact tables of the GM12878 high-depth
    # cells (one parquet per cell, GRCh38); built by apps/atlas/recipes/build_scnanohic2023.py
    "li2023_scnanohic": {
        "files": [(f"li2023_scnanohic/raw/{n}", _gsm(n)) for n in ("GSM6706395_GM12878_high_clean_parquet.tar.gz",)],
        "md5": {"li2023_scnanohic/raw/GSM6706395_GM12878_high_clean_parquet.tar.gz": "e28d6b3d6d93085662757deb8ec421cf"},
        "size_mb": 818,
        "default": False,
        "description": "Li 2023 scNanoHi-C: concatemer contacts of 24 high-depth GM12878 cells (hg38), GSE217189",
    },
    "liu2026_hires_xci": {
        "files": lambda: ([(f"liu2026_hires_xci/raw/GSE278310/cells/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE278310", r"_d\d+[A-D]\d+\.(pairs\.gz|clean\.20k\.0\.3dg\.txt\.gz)$")]
            + [(f"liu2026_hires_xci/raw/GSE310759/cells/{n}", _gsm(n)) for n in _geo_filelist(
                "GSE310759", r"_d\d+[A-D]\d+\.(pairs\.gz|clean\.20k\.0\.3dg\.gz)$")]
            + [(f"liu2026_hires_xci/raw/GSE278310/{n}", _gse("GSE278310", n))
               for n in ("GSE278310_ESC_metadata.csv.gz", "GSE278310_ESC_qc_total_umi.csv.gz")]
            + [(f"liu2026_hires_xci/raw/GSE310759/{n}", _gse("GSE310759", n))
               for n in ("GSE310759_ESC_metadata_update.csv.gz", "GSE310759_ESC_qc_total_umi_update.csv.gz")]),
        "size_mb": 16700,
        "default": False,
        "parallel": 4,
        "description": "Liu 2026 HiRES of female hybrid mESC through random X inactivation: pairs, 20 kb diploid "
                       "3dg, metadata and RNA UMI counts (GSE278310 + GSE310759)",
    },
    # Chen et al. 2026 (Nature 653:942), GEO GSE303006: CHARM-seq, chromatin contacts, RNA, accessibility and one
    # histone mark of the same single cells, C57BL/6J x CAST/EiJ mESC (805 cells, H3K27me3) and mouse cortex (4,265
    # cells, H3K27ac; files named 'brain').  Fetched: the authors' cell table, the phased per-cell pairs and the 20 kb
    # structures (one tarball each per system) and the total RNA counts; read by apps/atlas/recipes/build_schic_pairs.py
    # and build_dipc_structures.py.  Not fetched: the 5 kb structures (145 GB), the allele-split RNA tables; the
    # accessibility / histone fragment files are the separate source chen2026_charm_fragments.
    "chen2026_charm": {
        "files": [(f"chen2026_charm/raw/{n}", _gsm(n) if n.startswith("GSM") else _gse("GSE303006", n)) for n in (
            "GSE303006_charm_metadata_qcpass.tsv.gz", "GSE303006_file_format_README.txt",
            "GSM9115533_mesc.RNAcounts.gene.total.format.tsv.gz", "GSE303006_brain.RNAcounts.gene.total.format.tsv.gz",
            "GSM9115541_mesc.pairs.tar.gz", "GSM9115541_mesc.20k.tdg.tar.gz", "GSE303006_brain.pairs.tar.gz",
            "GSE303006_brain.20k.tdg.tar.gz")],
        "size_mb": 75500,
        "default": False,
        "description": "Chen 2026 CHARM-seq of hybrid mESC and mouse cortex: cell table, phased per-cell pairs, 20 kb "
                       "diploid 3dg, total RNA counts (GSE303006)",
    },
    "chen2026_charm_fragments": {
        "files": [(f"chen2026_charm/raw/{n}", _gsm(n) if n.startswith("GSM") else _gse("GSE303006", n)) for n in (
            "GSM9115537_mesc.atac.fragment.tsv.gz", "GSM9115545_mesc.h3k27me3.fragment.tsv.gz",
            "GSE303006_brain.atac.fragment.tsv.gz", "GSE303006_brain.h3k27ac.fragment.tsv.gz")],
        "size_mb": 3300,
        "default": False,
        "description": "Chen 2026 CHARM-seq: accessibility and histone-mark (mESC H3K27me3, cortex H3K27ac) fragments "
                       "of every cell (GSE303006)",
    },
    # NucDynamics structures (Laue lab format; apps/atlas/recipes/build_nuc_structures.py): Lando et al. 2024 (Mol
    # Cell 84:1406; haploid mESC leaving naive pluripotency, .ncc contacts + 100 kb .n3d with 10 models) and Zhou et
    # al. 2019 (Nat Plants 5:795; rice egg, sperm, zygote and shoot cells, .ncc + 5 kb PDB).
    "lando2024_mesc": {
        "files": lambda: ([(f"lando2024_mesc/raw/GSE214264/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE214264", r"_P\d+[A-H]\d+(\.ncc\.gz|_ambig_10x_100kb\.n3d\.txt\.gz)$")]
            + [("lando2024_mesc/raw/GSE214264/GSE214264-GPL21103_series_matrix.txt.gz",
                _gse_matrix("GSE214264", "GSE214264-GPL21103_series_matrix.txt.gz"))]),
        "size_mb": 400,
        "default": False,
        "description": "Lando 2024 single-nucleus Hi-C of haploid mESC: .ncc contacts + 100 kb NucDynamics "
                       "structures, 10 models (GSE214264)",
    },
    "zhou2019_rice": {
        "files": lambda: ([(f"zhou2019_rice/raw/GSE123109/{n}", _gsm(n)) for n in _geo_filelist(
            "GSE123109", r"\.(ncc\.txt|pdb)\.gz$")]
            + [("zhou2019_rice/raw/GSE123109/GSE123109_chromosome_chain_annotation.txt.gz",
                _gse("GSE123109", "GSE123109_chromosome_chain_annotation.txt.gz"))]),
        "size_mb": 27,
        "default": False,
        "description": "Zhou 2019 single-cell Hi-C of rice egg / sperm / zygote / shoot cells: .ncc + 5 kb "
                       "NucDynamics PDB (GSE123109)",
    },
    "dschic2025_aging": {
        "files": [(f"dschic2025/raw/GSE285812/{n}", _gsm(n)) for n in _DSCHIC_AGING],
        "size_mb": 44000,
        "default": False,
        "description": "dscHi-C mouse cortex at 3 / 12 / 23 months: contacts + metadata (GSE285812)",
    },
    "gageseq2024": {
        "files": [(f"gageseq2024/raw/GSE238001/{n}", _gsm(n)) for n in _GAGESEQ] + [
            # the authors' cell-type annotation (GitHub ma-compbio/GAGE-seq, MIT), pinned commit
            (f"gageseq2024/raw/github/{n}", f"https://raw.githubusercontent.com/ma-compbio/GAGE-seq/"
                                            f"360cea7a17d232f0ea24b3a86cf1337e4d7d3740/meta_info/cell_type_annotation/{n}")
            for n in ("meta-Seurat_mBC_complete_mm10_filtered.csv", "meta-python_CD_complete_hg38_filtered.csv")] + [
            # gene symbols of the Ensembl ids of the RNA (Ensembl 98 = the 10x 2020-A references)
            (f"gageseq2024/raw/ensembl98/{n}", f"https://ftp.ensembl.org/pub/release-98/gtf/{sp}/{n}")
            for sp, n in (("mus_musculus", "Mus_musculus.GRCm38.98.gtf.gz"),
                          ("homo_sapiens", "Homo_sapiens.GRCh38.98.gtf.gz"))],
        "size_mb": 38000,
        "default": False,
        "parallel": 2,
        "description": "GAGE-seq mouse cortex + human bone marrow CD34+: contacts + RNA (GSE238001)",
    },
    "unic2025": {
        # Uni-C (Gao et al. 2025, Nat. Commun., doi:10.1038/s41467-025-62215-w), GEO GSE267873: deeply sequenced
        # single cells (GM12878, COLO320DM, PDX and KPC circulating tumour cells, MC38) and bulk libraries,
        # deduplicated contact pairs (GRCh37 / GRCm38); the per-cell VCFs are not fetched
        "files": lambda: [(f"unic2025/raw/GSE267873/{n}", _gsm(n)) for n in _geo_filelist("GSE267873", r"\.pairs\.gz$")],
        "size_mb": 110000,
        "default": False,
        "parallel": 3,
        "description": "Uni-C single-cell and bulk contact pairs, human and mouse (GSE267873)",
    },
    "droplet_hic2024_meta": {
        "files": [(f"droplet_hic2024/raw/GSE253407/{n}", _gse("GSE253407", n)) for n in _DROPLET_META],
        "size_mb": 4,
        "default": False,
        "description": "Droplet Hi-C / Paired Hi-C mouse cortex cell metadata (GSE253407)",
    },
    "droplet_hic2024": {
        "files": [(f"droplet_hic2024/raw/GSE253407/{n}", _gsm(n)) for n in _DROPLET],
        "size_mb": 72000,
        "default": False,
        "parallel": 2,
        "description": "Droplet Hi-C + Paired Hi-C mouse cortex: contacts, barcodes, RNA (GSE253407)",
    },
}


# ---- inputs of the tutorials (besides the entries above) ----
_TAKEI_4DN = "https://4dn-open-data-public.s3.amazonaws.com/fourfront-webprod/wfoutput"
DATASETS.update({
    # Takei et al. 2021 (Nature 590:344) mESC, 4DN set 4DNESL2AY9CM: the cell table and the nascent RNA
    # spots that accompany the core table "takei" (4DNFIHF3JCBY; same 201 cells)
    "takei_tables": {
        "files": [("4DNFIFINA2U9.csv", f"{_TAKEI_4DN}/c5bafa92-d08b-4e20-84de-6e75103c016d/4DNFIFINA2U9.csv"),
                  ("4DNFIJ52NVDV.csv", f"{_TAKEI_4DN}/4b66ffc5-50e0-4832-99c2-0020c934ff24/4DNFIJ52NVDV.csv")],
        "md5": {
                "4DNFIFINA2U9.csv": "799c25d9bf53ab0104911b47946d9920",
                "4DNFIJ52NVDV.csv": "ef8022344853a82c93b1f59e0129e2e4"},
        "default": True,
        "size_mb": 1,
        "description": "Takei 2021 mESC FOF-CT cell table + RNA spot table (4DN 4DNFIFINA2U9, 4DNFIJ52NVDV)",
    },
    # Kim et al. 2020 (Nat Commun 11:6386) sci-Hi-C, H1 ES + HFF cells at 500 kb (topic-model benchmark)
    "kim2020_scihic": {
        "files": [("kim2020_scihic/H1Esc-HFF.R1.tar.gz",
                   "https://noble.gs.washington.edu/proj/schic-topic-model/data/matrix_files/H1Esc-HFF.R1.tar.gz"),
                  ("kim2020_scihic/H1Esc-HFF.R1.labeled",
                   "https://noble.gs.washington.edu/proj/schic-topic-model/data/matrix_labels/H1Esc-HFF.R1.labeled")],
        "md5": {
                "kim2020_scihic/H1Esc-HFF.R1.tar.gz": "42afd5847a05fc9d00105f3dbdeabdf3",
                "kim2020_scihic/H1Esc-HFF.R1.labeled": "fa4e17e0edb1a8d892b46338217a1c5f"},
        "size_mb": 128,
        "default": True,
        "description": "Kim 2020 sci-Hi-C, H1 ES + HFF (Noble lab)",
    },
    # Huang et al. 2021 (Nat Genet) mESC Sox2 locus ORCA-style tracing at 5 kb with missing loci, as shipped
    # with SnapFISH-IMPUTE (github.com/hyuyu104/SnapFISH-IMPUTE, MIT; pinned commit): coordinates + locus table
    "huang2021_sox2": {
        "files": [(f"huang2021_sox2/{n}", f"https://raw.githubusercontent.com/hyuyu104/SnapFISH-IMPUTE/"
                                          f"7f7f1a703aaf6db98147183588a9da6ee1d1c7be/data/{n}")
                  for n in ("mESC_Sox2_coor_wnan.txt", "mESC_Sox2_ann.txt")],
        "md5": {"huang2021_sox2/mESC_Sox2_coor_wnan.txt": "ab391637b75e412eec39d4082e6e3f8d",
                "huang2021_sox2/mESC_Sox2_ann.txt": "c28b7b7e0f590a424f255388997f54bc"},
        "default": True,
        "size_mb": 7,
        "description": "Huang 2021 mESC Sox2 tracing with missing loci (SnapFISH-IMPUTE data, GitHub)",
    },
    # UCSC mm10: chromosome 19 sequence and the refGene annotation (features tutorial)
    "mm10_chr19": {
        "files": [("genomes/mm10/chr19.fa.gz", "https://hgdownload.soe.ucsc.edu/goldenPath/mm10/chromosomes/chr19.fa.gz")],
        "md5": {"genomes/mm10/chr19.fa.gz": "4394207eabb880eeff44535321d6dd33"},
        "size_mb": 19,
        "default": True,
        "description": "UCSC mm10 chromosome 19 sequence",
    },
    # UCSC hg19 chromosome sequences: GC content to orient Hi-C compartments (A = GC-rich)
    "hg19_chr21": {
        "files": [("genomes/hg19/chr21.fa.gz", "https://hgdownload.soe.ucsc.edu/goldenPath/hg19/chromosomes/chr21.fa.gz")],
        "md5": {"genomes/hg19/chr21.fa.gz": "26cdd5a3a539b63930752604feb2912b"},
        "size_mb": 12,
        "default": False,
        "description": "UCSC hg19 chromosome 21 sequence",
    },
    "hg19_chr1": {
        "files": [("genomes/hg19/chr1.fa.gz", "https://hgdownload.soe.ucsc.edu/goldenPath/hg19/chromosomes/chr1.fa.gz")],
        "md5": {"genomes/hg19/chr1.fa.gz": "e103808b81f7d0a52353dee92d2ff164"},
        "size_mb": 74,
        "default": False,
        "description": "UCSC hg19 chromosome 1 sequence",
    },
    # UCSC whole-genome sequences (bigZips, soft-masked; md5 from the folder's md5sum.txt): the CpG frequency of
    # every bin, the reference of single-cell compartment values (uchrom.strc.comp.single_cell_compartments)
    "mm10_genome": {
        "files": [("genomes/mm10/mm10.fa.gz", "https://hgdownload.soe.ucsc.edu/goldenPath/mm10/bigZips/mm10.fa.gz")],
        "md5": {"genomes/mm10/mm10.fa.gz": "db005b65828db31735f384e4c5787be5"},
        "size_mb": 830,
        "default": False,
        "description": "UCSC mm10 whole-genome sequence (bigZips mm10.fa.gz)",
    },
    "hg19_genome": {
        "files": [("genomes/hg19/hg19.fa.gz", "https://hgdownload.soe.ucsc.edu/goldenPath/hg19/bigZips/hg19.fa.gz")],
        "md5": {"genomes/hg19/hg19.fa.gz": "806c02398f5ac5da8ffd6da2d1d5d1a9"},
        "size_mb": 905,
        "default": False,
        "description": "UCSC hg19 whole-genome sequence (bigZips hg19.fa.gz)",
    },
    "hg38_genome": {
        "files": [("genomes/hg38/hg38.fa.gz", "https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips/hg38.fa.gz")],
        "md5": {"genomes/hg38/hg38.fa.gz": "1c9dcaddfa41027f17cd8f7a82c7293b"},
        "size_mb": 938,
        "default": False,
        "description": "UCSC hg38 whole-genome sequence (bigZips hg38.fa.gz)",
    },
    # UCSC liftOver chain hg38 -> hg19: hg38 single-cell maps next to the hg19 Rao 2014 maps
    "hg38_to_hg19_chain": {
        "files": [("genomes/liftover/hg38ToHg19.over.chain.gz",
                   "https://hgdownload.soe.ucsc.edu/goldenPath/hg38/liftOver/hg38ToHg19.over.chain.gz")],
        "md5": {"genomes/liftover/hg38ToHg19.over.chain.gz": "ff3031d93792f4cbb86af44055efd903"},
        "size_mb": 1.2,
        "default": False,
        "description": "UCSC liftOver chain hg38 -> hg19",
    },
    "mm10_refgene": {
        "files": [("genomes/mm10/mm10.refGene.gtf.gz",
                   "https://hgdownload.soe.ucsc.edu/goldenPath/mm10/bigZips/genes/mm10.refGene.gtf.gz")],
        "md5": {
                "genomes/mm10/mm10.refGene.gtf.gz": "954bb1999f12d10ba61917ecfa430068"},
        "size_mb": 13,
        "default": True,
        "description": "UCSC mm10 refGene gene annotation (GTF)",
    },
    "hg38_refgene": {
        "files": [("genomes/hg38/hg38.refGene.gtf.gz",
                   "https://hgdownload.soe.ucsc.edu/goldenPath/hg38/bigZips/genes/hg38.refGene.gtf.gz")],
        "md5": {"genomes/hg38/hg38.refGene.gtf.gz": "a35c6a276a5cf1d9f200266a82176897"},
        "size_mb": 24,
        "default": False,
        "description": "UCSC hg38 refGene gene annotation (GTF)",
    },
    # Cell-cycle genes of Tirosh et al. 2016 (Science 352:189), S phase (43) and G2/M (54), with the 2019 HGNC
    # symbols, as Seurat ships them (satijalab/seurat, data/cc.genes.updated.2019.rda, at a fixed commit; an R
    # list of two character vectors): uchrom-reproducibility/extended_data_fig2 (stage cellcycle)
    "seurat_cc_genes_2019": {
        "files": [("reference/seurat/cc.genes.updated.2019.rda",
                   "https://raw.githubusercontent.com/satijalab/seurat/d28233a843ede385acdee1cae7e9fb9d70e76078/"
                   "data/cc.genes.updated.2019.rda")],
        "md5": {"reference/seurat/cc.genes.updated.2019.rda": "55d7e35793436d5e91646d774d9f86c4"},
        "size_mb": 0.001,
        "default": False,
        "description": "Tirosh et al. 2016 cell-cycle genes (S, G2/M), 2019 symbols, from Seurat (.rda)",
    },
})

# ---- built from their sources (hicstraw over HTTP; see _builders.slice_hic) ----
DATASETS.update({
    # Takei et al. 2025 (Nature) cerebellum rep 1, field of view 0: the first 400,000 rows (47 whole cells)
    # streamed out of the Zenodo tarball, + the locus map and the cell clustering (import tutorial)
    "takei2025_fov0": {
        "build": ("seqfish_fov_head", {
            "tarball": "https://zenodo.org/records/7693825/files/cerebellum_rep1.tar.gz",
            "member": "cerebellum_rep1/cerebellum_rep1_pos0.csv", "rows": 400_000,
            "sidecars": [
                ("LC1-100k-09022022-mm10-25kb-meta.csv",
                 "https://media.githubusercontent.com/media/CaiGroup/dna-seqfish-plus-multi-omics/main/"
                 "data/annotation/LC1-100k-09022022-mm10-25kb-meta.csv"),
                ("cerebellum_mRNA_cluster_nuc_vol_filtered.csv",
                 "https://media.githubusercontent.com/media/CaiGroup/dna-seqfish-plus-multi-omics/main/"
                 "data/cerebellum/clustering/100k-002-001-cerebellum_mRNA_cluster_nuc_vol_filtered.csv")]}),
        "files": [("takei2025_fov0/cerebellum_rep1_pos0_cells.csv",
                   "https://zenodo.org/records/7693825/files/cerebellum_rep1.tar.gz"),
                  ("takei2025_fov0/LC1-100k-09022022-mm10-25kb-meta.csv",
                   "https://media.githubusercontent.com/media/CaiGroup/dna-seqfish-plus-multi-omics/main/"
                   "data/annotation/LC1-100k-09022022-mm10-25kb-meta.csv"),
                  ("takei2025_fov0/cerebellum_mRNA_cluster_nuc_vol_filtered.csv",
                   "https://media.githubusercontent.com/media/CaiGroup/dna-seqfish-plus-multi-omics/main/"
                   "data/cerebellum/clustering/100k-002-001-cerebellum_mRNA_cluster_nuc_vol_filtered.csv")],
        "md5": {"takei2025_fov0/cerebellum_rep1_pos0_cells.csv": "def6f22123b6fa7461320f819765770b"},
        "size_mb": 280,
        "default": True,
        "description": "Takei 2025 cerebellum rep 1, FOV 0: first 47 cells streamed from Zenodo 7693825 (built)",
    },
    # Rao et al. 2014 (Cell 159:1665) IMR90 in situ Hi-C, chr21 at 5 kb, hg19 (GEO GSE63525, combined map):
    # GEM-FISH and bulk reconstruction tutorials, Fig. 3
    "rao2014_imr90_chr21": {
        "build": ("slice_hic", {"cell": "IMR90", "chroms": ["21"], "res": 5000}),
        "files": [("rao2014_imr90/IMR90_chr21_5kb_hg19.cool", "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE63nnn/GSE63525/suppl/GSE63525_IMR90_combined.hic")],
        "size_mb": 4,
        "default": True,
        "fig3": True,
        "description": "Rao 2014 IMR90 Hi-C chr21 at 5 kb, sliced over HTTP from the GEO .hic (built)",
    },
    "rao2014_imr90_chr1": {
        "build": ("slice_hic", {"cell": "IMR90", "chroms": ["1"], "res": 5000}),
        "files": [("rao2014_imr90/IMR90_chr1_5kb_hg19.cool", "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE63nnn/GSE63525/suppl/GSE63525_IMR90_combined.hic")],
        "size_mb": 40,
        "default": False,
        "description": "Rao 2014 IMR90 Hi-C chr1 at 5 kb (the largest chromosome: performance checks), sliced over HTTP (built)",
    },
    "rao2014_gm12878_chr21": {
        "build": ("slice_hic", {"cell": "GM12878", "chroms": ["21"], "res": 5000}),
        "files": [("rao2014_gm12878/GM12878_chr21_5kb_hg19.cool",
                   "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE63nnn/GSE63525/suppl/GSE63525_GM12878_insitu_primary+replicate_combined.hic")],
        "size_mb": 6,
        "default": False,
        "description": "Rao 2014 GM12878 Hi-C chr21 at 5 kb, sliced over HTTP from the GEO .hic (built)",
    },
    # the authors' loop (HiCCUPS) and domain (Arrowhead) calls of Rao et al. 2014, the reference the Hi-C
    # structure callers are validated against
    "rao2014_annotations": {
        "files": [(f"rao2014_annotations/{n}", f"https://ftp.ncbi.nlm.nih.gov/geo/series/GSE63nnn/GSE63525/suppl/{n}") for n in (
            "GSE63525_IMR90_HiCCUPS_looplist.txt.gz", "GSE63525_IMR90_Arrowhead_domainlist.txt.gz",
            "GSE63525_GM12878_primary+replicate_HiCCUPS_looplist.txt.gz",
            "GSE63525_GM12878_primary+replicate_Arrowhead_domainlist.txt.gz")],
        "md5": {"rao2014_annotations/GSE63525_IMR90_HiCCUPS_looplist.txt.gz": "326c6dbafcb860ad1e726c544f71a5a6",
                "rao2014_annotations/GSE63525_IMR90_Arrowhead_domainlist.txt.gz": "6129d35df3b6726ddab38056170e3482",
                "rao2014_annotations/GSE63525_GM12878_primary+replicate_HiCCUPS_looplist.txt.gz":
                    "2195f24061059dca3cb190b73af3bd6e",
                "rao2014_annotations/GSE63525_GM12878_primary+replicate_Arrowhead_domainlist.txt.gz":
                    "42a23da326be4379b042ae9658ed6a0b"},
        "size_mb": 2,
        "default": False,
        "description": "Rao 2014 HiCCUPS loop and Arrowhead domain lists, IMR90 and GM12878 (GEO GSE63525)",
    },
    "rao2014_k562_chr21": {
        "build": ("slice_hic", {"cell": "K562", "chroms": ["21"], "res": 5000}),
        "files": [("rao2014_k562/K562_chr21_5kb_hg19.cool", "https://ftp.ncbi.nlm.nih.gov/geo/series/GSE63nnn/GSE63525/suppl/GSE63525_K562_combined.hic")],
        "size_mb": 4,
        "default": False,
        "fig3": True,
        "description": "Rao 2014 K562 Hi-C chr21 at 5 kb, sliced over HTTP from the GEO .hic (built)",
    },
})
