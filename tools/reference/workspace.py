"""Lay out the reference workspace and write each run's configuration."""

import copy
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

OLD_COMMIT = "b02fd21"
LABELS = ("old-a", "old-b", "new")
MODES = ("index", "sample", "full")
EXTERNAL_DATA_KEYS = (
    "westerhoff_2018_model_path",
    "nlm_gwd_path",
    "nlm_gw_std_path",
    "foster_2019_vs30_model_path",
    "district_shapefile_path",
    "suburbs_shapefile_path",
)


@dataclass(frozen=True)
class RunPaths:
    """Where one run of the pipeline reads its index and writes its outputs."""

    root: Path

    @property
    def cpt_trace(self) -> Path:
        """Folder of extracted CPT traces, one file per record."""
        return self.root / "cpt_trace"

    @property
    def failed_cpt_trace(self) -> Path:
        """Folder describing failed CPT extractions, one file per record."""
        return self.root / "failed_cpt_trace"

    @property
    def supplemental_values(self) -> Path:
        """Folder of CPT supplemental-value files."""
        return self.root / "supplemental_values"

    @property
    def main_db(self) -> Path:
        """The database the extracted data is loaded into."""
        return self.root / "main.db"

    @property
    def temp_spt_ags_db(self) -> Path:
        """Temporary database of SPT data mined from AGS files."""
        return self.root / "temp_spt_ags.db"

    @property
    def temp_spt_pdf_db(self) -> Path:
        """Temporary database of SPT data mined from PDF files."""
        return self.root / "temp_spt_pdf.db"

    @property
    def spt_ags_log(self) -> Path:
        """Log of the AGS mining."""
        return self.root / "spt_ags_log.csv"

    @property
    def spt_ags_warnings(self) -> Path:
        """Folder of AGS mining warnings."""
        return self.root / "spt_ags_warnings"

    @property
    def index(self) -> Path:
        """The record index this run reads (or, in index mode, builds)."""
        return self.root / "index.csv.gz"

    @property
    def location_sidecar(self) -> Path:
        """The location file the index build reads and appends to."""
        return self.root / "location_sidecar.csv.gz"

    @property
    def logs(self) -> Path:
        """Folder of step logs, timings and the configuration used."""
        return self.root / "logs"


def is_new(label: str) -> bool:
    """Say whether a label names a run of the ported code.

    That is ``new``, or ``new-<suffix>`` for a further run kept beside it.
    """
    return label == "new" or (label.startswith("new-") and len(label) > len("new-"))


def run_paths(reference_dir: Path, label: str, mode: str) -> RunPaths:
    """Locate the output folder of one run in the reference workspace."""
    if label not in LABELS and not is_new(label):
        raise ValueError(
            f"unknown label {label!r}; expected one of {LABELS} or new-<suffix>"
        )
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}; expected one of {MODES}")
    return RunPaths(reference_dir / "runs" / label / mode)


def _run_settings(paths: RunPaths, source_dir: Path) -> dict[str, Any]:
    return {
        "base_output_dir": str(paths.root),
        "subdirectories": {
            "cpt_trace": paths.cpt_trace.name,
            "failed_cpt_trace": paths.failed_cpt_trace.name,
            "supplemental_values": paths.supplemental_values.name,
        },
        "output_db_path": str(paths.main_db),
        "temp_spt_ags_db": str(paths.temp_spt_ags_db),
        "temp_spt_pdf_db": str(paths.temp_spt_pdf_db),
        "spt_ags_log_file_path": str(paths.spt_ags_log),
        "spt_ags_extraction_warnings_dir": str(paths.spt_ags_warnings),
        "all_potential_cpt_supplemental_values_filename": (
            "all_potential_cpt_supplemental_values.csv"
        ),
        "cpt_supplemental_values_filename": "cpt_supplemental_values.csv",
        "nzgd_source_data_dir": str(source_dir),
    }


def old_config(
    original: Mapping[str, Any], paths: RunPaths, source_dir: Path
) -> dict[str, Any]:
    """Point the old code's configuration at one run's inputs and outputs.

    Only the run settings are replaced; every algorithm parameter and every
    raster and boundary-file path is kept as it was.
    """
    return {**copy.deepcopy(dict(original)), **_run_settings(paths, source_dir)}


def new_settings(
    original: Mapping[str, Any], paths: RunPaths, source_dir: Path, catalog_path: Path
) -> dict[str, Any]:
    """Write the settings the lifted code reads for one run.

    These are the run settings the old configuration held, the paths the old
    code derived from its own package folder, and the raster and
    boundary-file paths copied from the old configuration.
    """
    return {
        **_run_settings(paths, source_dir),
        "index_file_path": str(paths.index),
        "location_sidecar_path": str(paths.location_sidecar),
        "investigation_catalog_path": str(catalog_path),
        **{key: original[key] for key in EXTERNAL_DATA_KEYS},
    }


def link_sample_mirror(mirror: Path, sample_ids: Iterable[int], out: Path) -> int:
    """Create a mirror that holds only the sampled records, as links."""
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} already holds a sample mirror")
    out.mkdir(parents=True, exist_ok=True)
    count = 0
    for record_id in sample_ids:
        (out / str(record_id)).symlink_to(
            mirror / str(record_id), target_is_directory=True
        )
        count += 1
    return count


def drop_location_rows(sidecar: Path, modulus: int) -> int:
    """Remove a fixed subset of rows from a copy of the location file.

    The index build only classifies records the location file does not hold,
    so with the complete file that code would never run. Dropping every
    record whose ID is a multiple of `modulus` makes both the old and the new
    code classify the same records.
    """
    frame = pd.read_csv(sidecar)
    kept = frame[frame["nzgd_id"] % modulus != 0]
    kept.to_csv(sidecar, index=False)
    return len(frame) - len(kept)


def write_sample_index(index: Path, sample_ids: Collection[int], out: Path) -> int:
    """Write the rows of a record index that belong to the sample."""
    frame = pd.read_csv(index, low_memory=False)
    kept = frame[frame["nzgd_id"].isin(list(sample_ids))]
    out.parent.mkdir(parents=True, exist_ok=True)
    kept.to_csv(out, index=False)
    return len(kept)
