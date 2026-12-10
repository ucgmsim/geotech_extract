# Add a column name or a layout

- **What this page is for:** it teaches the package a name of a column of
  a CPT table that it does not know, so that a sheet that gave no trace
  gives one. It also says how to teach it a new label of a supplemental
  value. Then it shows how to prove that nothing else changed.
- **When you need it:** a sheet of a CPT record gave no trace, and its
  row in `results/cpt_sheets.csv` says that the header names no column it
  knows; or a label that should be read is listed in
  `results/supplemental_values/supplemental_unread.csv`.
- **Before you start:** a workspace that was built at least once (it has
  `results/`, `databases/` and its registry of ids), room on the disk for
  a copy of its `results/` and `databases/`, and the Python of the
  environment where the package is installed.

A table of a sounding is read only if its header names a listed
[column name combination](../glossary.md#column-name-combination): the
names of the depth, the cone resistance, the sleeve friction and the pore
pressure that are known to stand together in one header. A name is never
looked for inside other words, and no column is chosen by its values. So
a new way to write a header needs a new combination in the list.

The example on this page is a made-up workbook whose header is
`Penetration (m) | Cone tip resistance (MPa) | Sleeve resistance (MPa) | Pore pressure u2 (MPa)`.
None of these four names is a listed name of its quantity, so the sheet
gives no trace.

## Steps

### 1. Find the sheet and the names in its header

Save this script as `sheets_without_a_trace.py` in the folder that holds
your workspace, and change `WORKSPACE` if your workspace has another name:

```python
import pandas as pd

WORKSPACE = "my-workspace"

sheets = pd.read_csv(f"{WORKSPACE}/results/cpt_sheets.csv")
no_trace = sheets[sheets["outcome"] == "no trace"]
for sheet in no_trace.to_dict("records"):
    print(sheet["nzgd_id"], sheet["file_name"], sheet["sheet_name"])
    print("   reason:", sheet["reason"])
    print("   header:", sheet["header"])
```

Run it:

```bash
python sheets_without_a_trace.py
```

You see three lines for each sheet that gave no trace. Among them are the
lines of the sheet of the example:

```text
40 CPT_40_Raw01.xlsx CPT Results
   reason: no row names two of the depth, the cone resistance and the sleeve friction
   header: Penetration (m) | Cone tip resistance (MPa) | Sleeve resistance (MPa) | Pore pressure u2 (MPa)
```

`header` holds the cells of the row that came nearest to a header,
joined by ` | `. This page is for three reasons:

- `no row names two of the depth, the cone resistance and the sleeve friction`
- `the header names no cone resistance` (or no depth, or no sleeve
  friction)
- `the names '...', '...', '...' have not been seen together in a header`:
  each name is known, but not in this combination. The reason gives the
  names as the package compares them.

Other reasons (a file that cannot be opened, too few numbers, depths
that do not change) are not about names: a new combination does not help.

### 2. Write the four names as the package compares them

Write each cell of the header so:

- in lower case;
- without its unit: `(m)`, `[MPa]`, `in kPa`, or a unit as the last word;
- without a column number or a symbol in brackets, such as `(qc)`;
- with each underscore, and each run of spaces, as one space.

Put the names in this order: depth, cone resistance, sleeve friction,
pore pressure. The place of a name in the combination says its quantity.
For a table without a pore pressure, give `""` as the fourth name. Give
only the pore pressure at the shoulder of the cone (u2): the package
stores no other. The example gives:

```text
["penetration", "cone tip resistance", "sleeve resistance", "pore pressure u2"]
```

A name can stand for one quantity only. Search
`geotech_extract/resources/defaults.toml` for each of your names, with
its quotes (`"penetration"`). If a name is listed there in another place
of a combination, it stands for another quantity: do not use it (see
[If it refuses](#if-it-refuses)). In the example, only
`"pore pressure u2"` is listed already, and in the fourth place, as in
yours: that is right.

### 3. Keep a copy of the results and the databases

You compare with this copy in step 8. Make it before you change
anything:

```bash
mkdir my-workspace-before
cp -r my-workspace/results my-workspace/databases my-workspace-before/
```

The copy of a build of all of NZGD's data is large. See the size first
with `du -sh my-workspace/results my-workspace/databases`, and the free
room with `df -h .`.

### 4. Add the combination: in the workspace, or in the package

Choose one of the two places. The package reads both: the combinations of
the workspace come after those of the package.

- **The workspace's `config.toml`.** Only this workspace reads it. Use it
  to try a name, or for files that only this workspace reads.
- **The package's list, `geotech_extract/resources/defaults.toml`.**
  Every workspace reads it, and git keeps it. Use it for a name seen in
  NZGD's files, once you know that it is right.

**In the workspace.** Add these lines at the end of
`my-workspace/config.toml`:

```toml
[parameters.cpt]
column_name_combinations = [
  ["penetration", "cone tip resistance", "sleeve resistance", "pore pressure u2"],
]
```

If `config.toml` already has a line `[parameters.cpt]`, put only the
line `column_name_combinations = [...]` under it. A TOML file cannot name
one table twice.

**In the package.** Open `geotech_extract/resources/defaults.toml` in the
repository. Find `column_name_combinations = [` under
`[parameters.cpt]`. Add your combination as the last line of the list,
just before the `]` that closes it, with a comment above it that says
where it was seen:

```text
  # Seen in a workbook of record <NZGD id>.
  ["penetration", "cone tip resistance", "sleeve resistance", "pore pressure u2"],
```

The record's [NZGD's id](../glossary.md#nzgds-id) is enough. Do not
write a file name or a person's name in the comment: they can hold
personal data. Put the
combination last because, when one header holds two combinations, the one
listed first is taken: at the end, yours is taken only where no other
fits. Then run the tests of the CPT stage and of the settings, in the
repository:

```bash
uv run pytest tests/cpt tests/test_parameters.py tests/test_config.py
```

They must all pass.

### 5. Extract the CPT records again

```bash
gex extract my-workspace --only cpt
```

You see a bar of progress, and no line that begins with `Error:`. Only
the stage `cpt` reads the combinations, so you do not run
`gex index my-workspace` again, nor the other stages.

### 6. Build the databases again

```bash
gex build-db my-workspace
```

This build reads the registry of ids of the builds before it, so every
test keeps its id and only the new sounding gets a new one. The option
that begins a new registry gives every test a new id: it is given once,
for the very first build, and never again. So do not add
`--first-build` here. You see two lines, such as:

```text
as_extracted.db: Summary(records=15, soundings=14, boreholes=0, profiles=0, dilatometers=0, findings=21, retired=0, tests_without_a_depth=0, layers_without_a_top=0)
site_context.db: {'record_place_name': 15, 'model': 5, 'record_model_value': 75}
```

`soundings` is one more than before for each sheet that now gives a
trace, and `retired` is 0.

### 7. Curate again, and run again the optional steps you use

```bash
gex curate my-workspace
```

The last line it prints begins with `curated.db:` and counts the records
and the soundings. If the workspace had them, run again
`gex summary my-workspace`, `gex vs30 my-workspace` and
`gex combine my-workspace`. Before you combine, move the old
`databases/combined.db` away: the command never writes over a file.

### 8. Show that the sheet gives a trace, and that nothing else changed

**The sheet.** Run the script of step 1 again. Your sheet is no longer
in the list. Its row in `results/cpt_sheets.csv` now has `outcome`
`trace`, your four names in `combination`, `True` in
`combination_listed`, and the number of readings in `rows`.

**The results.** Compare the two folders:

```bash
diff -rq my-workspace-before/results my-workspace/results
```

For the example, you see four lines:

```text
Files my-workspace-before/results/cpt_sheets.csv and my-workspace/results/cpt_sheets.csv differ
Only in my-workspace/results/cpt_trace: 40.parquet
Only in my-workspace-before/results/failed_cpt_trace: 40.parquet
Files my-workspace-before/results/statements/cpt.json and my-workspace/results/statements/cpt.json differ
```

These are the report of the sheets, the new trace of the record (it was
in `failed_cpt_trace/` before), and the statement of the stage. The files
of `supplemental_values/` can differ too, but only in the rows of the same
record. Any other file in the list is a change to look at. To see the
rows of the report that changed:

```bash
diff my-workspace-before/results/cpt_sheets.csv my-workspace/results/cpt_sheets.csv
```

Only the row of your sheet should be there.

**The databases.** Save this script as `compare_databases.py` beside the
first one:

```python
import sqlite3

BEFORE = "my-workspace-before/databases/curated.db"
AFTER = "my-workspace/databases/curated.db"
EVERY_BUILD = {"build_info", "curation_run"}  # every build changes these

con = sqlite3.connect(f"file:{AFTER}?mode=ro", uri=True)
con.execute("ATTACH DATABASE ? AS earlier", (f"file:{BEFORE}?mode=ro",))
tables = con.execute(
    "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
).fetchall()
for (table,) in tables:
    if table in EVERY_BUILD:
        continue
    # Every build writes its own id in last_build_id, and numbers its
    # findings anew in finding_id: leave these two columns out.
    names = [row[1] for row in con.execute(f"PRAGMA table_info({table})")]
    left_out = ("last_build_id", "finding_id")
    columns = ", ".join(name for name in names if name not in left_out)
    before = f"SELECT {columns} FROM earlier.{table}"
    after = f"SELECT {columns} FROM main.{table}"
    gone = con.execute(f"{before} EXCEPT {after}").fetchall()
    new = con.execute(f"{after} EXCEPT {before}").fetchall()
    if gone or new:
        print(f"{table}: {len(gone)} rows only before, {len(new)} rows only after")
        for row in gone[:3]:
            print("   before:", row)
        for row in new[:3]:
            print("   after: ", row)
con.close()
```

Run it, then change `curated.db` to `as_extracted.db` in its two paths
and run it again:

```bash
python compare_databases.py
```

For the example, both databases show only the new sounding:

```text
cpt: 0 rows only before, 1 rows only after
cpt_reading: 0 rows only before, 40 rows only after
cpt_trace_source: 0 rows only before, 1 rows only after
id_registry: 0 rows only before, 1 rows only after
value_source: 0 rows only before, 1 rows only after
```

Under each line, up to three of the rows are printed: they all have the
new `cpt_id`. A row "only before" means that a value of another test
changed, or that a test is gone. Look at each such row before you use the
databases.

## If it refuses

| What you see | The usual cause | What to do |
| --- | --- | --- |
| `Error: parameters.cpt.column_name_combinations: [...] is not four names (depth, cone resistance, sleeve friction, and a pore pressure or an empty text)` | A combination has fewer than four names, or no name for the depth, the cone resistance or the sleeve friction. | Give four names. Give `""` as the fourth for a table without a pore pressure. |
| `Error: my-workspace/config.toml is not valid TOML: Cannot declare ('parameters', 'cpt') twice ...` | `config.toml` names `[parameters.cpt]` twice. | Put `column_name_combinations` under the `[parameters.cpt]` that was there. |
| `Error: my-workspace/config.toml: parameters.cpt.column_name_combination is not a known parameter` | A typing mistake in the name of the setting. | Write `column_name_combinations`, with the `s`. |
| Step 5 ends with no error, but every sheet has a reason such as `ValueError: 'depth' is listed for depth and for u` | A name of your combination is listed already for another quantity. Then no sheet gives a trace. | Use another name for that column. Run step 5 again before anything else. |
| ``Error: the stage cpt was run with other settings than those of the configuration now (parameters.cpt.column_name_combinations): run `gex extract --only cpt` to extract with these, or set them back`` | You changed the list and did not extract again. | Run step 5, then step 6. |
| `Error: a registry of ids is at my-workspace/state/id_registry.db: this is not the first build.` | You gave `--first-build`. | Run `gex build-db my-workspace` without it. |
| `Error: ... is of the build ... and ... of the build ...: only the databases of one build hold the same records` | You made the summary, the Vs30 estimates or the combined file after step 6, and did not curate between them. | Run `gex curate my-workspace`, then the step again. |
| `Error: my-workspace/databases/combined.db is already there; a combined file is made new, so move that one away or give another name` | The combined database of the last build is there. | Move it away, then run `gex combine my-workspace` again. |
| The sheet still gives no trace, with the reason `the names '...' have not been seen together in a header` | The names are known, but they do not fit your combination: a name is written in another way, or the order is not depth, cone resistance, sleeve friction, pore pressure. | Write your combination with the names this reason gives, in that order. |

**A build that would retire many ids.** Step 6 is refused when it would
retire more than one in twenty of the ids of a kind. A retired id is
never given again. The option that lets such a build through retires the
ids of every test that the build does not find, for good. It is right
only when those tests have truly left the source. After a change on this
page, that is never so: the extraction lost the tests. Do not give the
option. The refusal reads:

```text
Error: this build would retire 14 of the 14 ids of kind cpt that the last build held, more than 5%: the results of a stage are not whole, or what a reading is known by has changed. If the readings are truly gone, build again and allow it: `gex build-db --allow-mass-retirement`.
```

Run the script of step 1. If many sheets lost their trace, read their
reasons (often the `ValueError` above), mend the list, and run step 5
again.

**A missing registry of ids.** Step 6 refuses with
`Error: a database is at my-workspace/databases/as_extracted.db and no registry of ids at ...`
when the registry was moved or deleted. Put it back if you can. Else run
`gex restore-registry my-workspace`, as the words of the refusal say. An
option that begins a new registry exists, but it would give every test a
new id. It is right only for the very first build of a set of data, never
here: do not give `--first-build`. Read
[first build](../glossary.md#first-build) first.

## A new label of a supplemental value

A [supplemental value](../glossary.md#supplemental-value) (a groundwater
level, a predrill depth, ...) is read only beside a label that is listed
for its quantity. The labels are not a setting: they are the table
`LABELS` in the code, `geotech_extract/cpt/supplemental_labels.py`.

1. Find the label in `results/supplemental_values/supplemental_unread.csv`.
   Each row is a kind of cell that was not understood: `text` is the cell
   in lower case, with each number written as `#`; `records` counts the
   records that hold it; `examples` names a few of them, as
   `<NZGD id>:<file>[<sheet>]`.
2. Keep a copy of the results and the databases (step 3 above).
3. Add an entry to `LABELS`: the label in lower case, without a closing
   colon, and the entry of a label of the same kind. Copy an entry near
   it in the table. The class
   `geotech_extract/cpt/supplemental_labels.py::Label` explains each part
   of an entry. Write a comment that says where it was seen, as in step 4.
   For a cell `Groundwater at: 7` of the record 1 of the practice
   workspace, the two lines are:

   ```text
       # Seen in a text file of record 1.
       "groundwater at": _groundwater(),
   ```

4. Run the tests: `uv run pytest tests/cpt`. A test may expect that
   label to be not understood: read it, and change it only if the label
   is right. In the practice workspace, four tests expect
   `groundwater at:` to be not understood, so four tests fail.
5. Run steps 5 to 8 above. Run step 5 yourself: step 6 does not ask for
   it, because a change of the code is not a change of the settings.
   In step 8, `diff -rq` lists `statements/cpt.json` and the files of
   `supplemental_values/`. `compare_databases.py` lists the new rows of
   `finding`. It lists rows of `value_source` and of the table of the
   test only where the new value was chosen.

## How to check the result

- The sheet gives a trace: step 8, "The sheet".
- Nothing else changed: step 8, "The results" and "The databases".
- In the package's list, the tests of step 4 pass. Commit the change,
  with a message that says what was added and why.
- Before you hand over databases made with a change of the package,
  commit it, then run every step again. A build from results made by
  another commit says so in `build_info.git_commit`: see
  [Run a sync and a build](run-a-sync-and-a-build.md).

## Where the code is

| What it does | Code |
| --- | --- |
| Finds the table of a sounding in a sheet, and gives the reason when there is none | `geotech_extract/cpt/tables.py::find_table` |
| Reads what one cell of a header names: the name and the unit | `geotech_extract/cpt/names.py::read_cell` |
| Makes the list of names from the combinations, and refuses a name of two quantities | `geotech_extract/cpt/names.py::lexicon` |
| Checks the combinations of the settings | `geotech_extract/parameters.py::cpt_parameters` |
| Adds the lists of a workspace to the lists of the package | `geotech_extract/config.py::LISTS_ADDED_TO` |
| Lists the labels of the supplemental values | `geotech_extract/cpt/supplemental_labels.py::LABELS` |

The same two places hold three other lists that grow with what is seen in
source files: `known_missing_value_placeholders` under `[parameters.cpt]`
(run the stage `cpt` again), and `record_types` and
`density_related_keywords` under `[parameters.borehole]` (run
`gex extract my-workspace --only spt` again). The README explains the
lists in its section [Usage](../../README.md#usage).
