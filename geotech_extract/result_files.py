"""What the stages write in their files of results, where the build reads it.

A stage writes these words and these columns, and the build of the databases
reads them: both sides import them from here, so that each is stated once.
The module imports nothing, so that the loaders of the databases need not
load a stage to read what it wrote.
"""

TRACE = "trace"
"""The outcome, in the CPT stage's report of sheets, of a sheet that gave a
trace."""
NO_TRACE = "no trace"
"""The outcome of a sheet that gave no trace."""
NOT_USED = "not used"
"""The outcome of an AGS file that was not read, because another file of the
record gave a trace."""

ACCEPTED = "accepted"
"""The decision, in the velocity stage's report of columns, on a velocity
column that is a profile of the record."""
REJECTED = "rejected"
"""The decision on one that is not."""

FINDING_COLUMNS = (
    "nzgd_id",
    "file_name",
    "sheet_name",
    "quantity",
    "value",
    "kind",
    "label",
    "written",
    "row",
    "column",
    "note",
)
"""The columns of the CPT stage's report of every finding of the
supplemental values, in order."""

CHOSEN_RECORDS = "chosen_records.json"
"""The file, in a folder of results, that says it holds the results of chosen
records only, and which records. It holds the keys
``records`` (NZGD's ids, sorted), ``kinds``, ``workspace``,
``record_index_sha256``, ``package_version``, ``git_commit``, ``started_at``
and ``ended_at`` (null until the extraction ended). ``gex compare`` reads
it."""

DILATOMETER_FINDING_COLUMNS = (
    *FINDING_COLUMNS,
    "test_sheet_name",
    "test_name",
    "push",
)
"""The columns of the dilatometer stage's file of findings, in order: those of
the findings beside a CPT trace, and the sheet, name and push of the test a
finding is of, which are empty where the file does not say whose it is."""
