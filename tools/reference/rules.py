"""What an equivalence comparison may ignore, and what each run must produce.

Every ignored column or path is run-dependent output: it differs between two
runs of the same code. Each carries its reason. Nothing may be added here to
make a comparison of the old code with the new code pass.
"""

from dataclasses import replace
from pathlib import Path

from geotech_extract.pipeline import Layout
from geotech_extract.workspace import Workspace
from tools.reference.compare import Rules

RULES = Rules(
    ignored_columns={
        # Wall-clock times and the run's own database path. The recorded code
        # version is compared: every snapshot is outside git, so it must read
        # "unknown" on both sides.
        "dedup_run": frozenset({"started_at", "finished_at", "source_db_path"}),
        # Wall-clock times.
        "dedup_audit": frozenset({"merged_at"}),
        "quality_reject": frozenset({"rejected_at"}),
        "quality_reject_record": frozenset({"deleted_at"}),
    },
    ignored_tables=frozenset(),
    # Step logs, timings and the configuration written for the run.
    ignored_paths=("logs/*",),
    require_non_empty=(),
    # Wall-clock times in the dedup reports. Each was seen to differ between
    # two runs of the old code and is the only column that did.
    ignored_csv_columns={
        "dedup_report.csv": frozenset({"merged_at"}),
        "quality_filter_report.csv": frozenset({"rejected_at"}),
        "quality_reject_record_report.csv": frozenset({"deleted_at"}),
        "supplemental_consolidation_report.csv": frozenset({"consolidated_at"}),
    },
)

# The fewest merges of each kind the sample's dedup run must make across
# records, so that those passes are exercised and not merely run.
MINIMUM_MERGES = {
    ("CPT", "hash"): 50,
    ("CPT", "fuzzy"): 10,
    ("BH", "hash"): 20,
    ("BH", "fuzzy"): 5,
}

_REQUIRED = {
    "index": ("index.csv.gz", "location_sidecar.csv.gz"),
    "sample": (
        "cpt_trace",
        "failed_cpt_trace",
        "supplemental_values",
        "main.db:cptreport",
        "main.db:cptmeasurements",
        "main.db:sptreport",
        "main.db:sptmeasurements",
        "main.db:nzgdrecord",
        "main_deduped.db:dedup_audit",
        "temp_spt_ags.db:sptreport",
        "temp_spt_pdf.db:sptreport",
    ),
    "full": ("cpt_trace", "failed_cpt_trace"),
}


# The one intended difference between the old code and the ported code: the
# package was renamed, and a dedup run records the dotted path of the function
# it used to pick a canonical report. Not applied when comparing two runs of
# the old code.
_RENAME = {
    "dedup_run.config_snapshot_json": (("nzgd.dedup.", "geotech_extract.dedup."),)
}


def _layout_renames() -> dict[str, str]:
    """Map each place in a workspace to the old run's name for the same output."""
    layout = Layout(Workspace(Path()))
    old_names = {
        layout.record_index: "index.csv.gz",
        layout.location_assignments: "location_sidecar.csv.gz",
        layout.cpt_trace_dir: "cpt_trace",
        layout.failed_cpt_trace_dir: "failed_cpt_trace",
        layout.supplemental_values.parent: "supplemental_values",
        layout.spt_ags_db: "temp_spt_ags.db",
        layout.spt_pdf_db: "temp_spt_pdf.db",
        layout.spt_ags_log: "spt_ags_log.csv",
        layout.spt_ags_warnings_dir: "spt_ags_warnings",
        layout.main_db: "main.db",
        layout.deduped_db: "main_deduped.db",
        # The old code named its summary after the database it summarised.
        layout.metadata_summary: "uc_nzgd_metadata_summary_main_deduped.csv",
        # The old code wrote its dedup reports beside the database.
        layout.workspace.reports_dir: ".",
    }
    return {path.as_posix(): name for path, name in old_names.items()}


# A workspace's own files, which an old run has no counterpart for.
_WORKSPACE_FILES = ("config.toml", ".lock")


def rules_for(mode: str, renamed: bool = False) -> Rules:
    """Return the comparison rules for one run mode.

    Pass ``renamed=True`` when the second side is the ported code: its
    package has another name and it keeps its outputs in a workspace.
    """
    if not renamed:
        return replace(RULES, require_non_empty=_REQUIRED[mode])
    return replace(
        RULES,
        require_non_empty=_REQUIRED[mode],
        declared_replacements=_RENAME,
        renamed_paths=_layout_renames(),
        ignored_paths=(*RULES.ignored_paths, *_WORKSPACE_FILES),
    )
