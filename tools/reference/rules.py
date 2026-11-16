"""What an equivalence comparison may ignore, and what each run must produce.

Every ignored column or path is run-dependent output: it differs between two
runs of the same code. Each carries its reason. Nothing may be added here to
make a comparison of the old code with the new code pass.
"""

from dataclasses import replace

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


def rules_for(mode: str, renamed: bool = False) -> Rules:
    """Return the comparison rules for one run mode.

    Pass ``renamed=True`` when the second side is the ported code.
    """
    return replace(
        RULES,
        require_non_empty=_REQUIRED[mode],
        declared_replacements=_RENAME if renamed else {},
    )
