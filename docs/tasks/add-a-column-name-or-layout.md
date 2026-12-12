# Add a column name or a layout

- **What this page is for:** it teaches the package a name of a column of
  a CPT table that it does not know, so that a sheet that gave no trace
  gives one. It also says how to teach it a new label of a supplemental
  value. Then it shows how to prove that the right columns were read, and
  that nothing else changed.
- **When you need it:** a sheet of a CPT record gave no trace, and its
  row in `results/cpt_sheets.csv` says that the header names no column it
  knows; or a label that should be read is listed in
  `results/supplemental_values/supplemental_unread.csv`.
- **Before you start:** a workspace that was built at least once (it has
  `results/`, `databases/` and its registry of ids), room on the disk for
  a copy of its `results/`, `databases/` and `reports/`, and the Python of
  the environment where the package is installed.

**In short.**

- Keep a copy of the workspace's results, databases and reports (step 3).
- Put the four names of the header as a combination in the workspace's
  `config.toml` for a trial or for one workspace; put them in the
  package's list, `geotech_extract/resources/defaults.toml`, once you know
  that the names are right in NZGD's files (step 4).
- Run `gex extract my-workspace --only cpt`, then `gex build-db my-workspace`
  and `gex curate my-workspace` (steps 5 to 7).
- Show what changed with `gex compare`, the copy first (step 8).

**Where you work.** Work in a folder of your own, outside the folder of
the repository, so that nothing you make on this page lands in the
repository. A step that must run in the folder of the repository says so.
The commands `gex` and python on this page are those of the environment
where the package is installed. If you work from a clone of the
repository, activate its environment in each new terminal:

```bash
source /path/to/the/clone/.venv/bin/activate
```

In most shells your prompt then begins with (geotech-extract). Then `gex`
and python are found in any folder, and `gex --version` prints the version
of the package.

A table of a sounding is read only if its header names a listed
[column name combination](../glossary.md#column-name-combination): the
names of the depth, the cone resistance, the sleeve friction and the pore
pressure that are known to stand together in one header. (This holds
while `take_unlisted_column_name_combinations` is false, as the package
sets it.) A name is never looked for inside other words, and no column is
chosen by its values. So a new way to write a header needs a new
combination in the list. On this page, a "layout" is such a set of names
in a header. Other layouts, such as a table in another place or in another
form, need a change of the code: see
[Where this page ends](#where-this-page-ends).

The example on this page is record 9 of the practice workspace, a made-up
CPT record (see [Getting started](../getting-started.md#5-what-each-record-is)).
The header of its workbook is:

```text
Practice depth (m) | Practice cone resistance (MPa) | Practice sleeve friction (MPa) | Pore pressure u2 (MPa)
```

The first three names are made up, and no combination lists the four
together, so the sheet gives no trace. The outputs on this page come from
a copy of the practice workspace, built, named `my-workspace`. To try the
steps on it, make the practice workspace and build it as
[Getting started](../getting-started.md) shows. Then go into its folder,
copy its workspace there, and run every step of this page in that
folder:

```bash
cd ~/gex-practice
cp -r workspace my-workspace
```

The folders `my-workspace` and `my-workspace-before` (step 3) must not be
there before you copy. If they are there from an earlier try, delete them
first: in `~/gex-practice` they are only your own copies of the practice
workspace, nothing else.

On your own workspace, your records and numbers will differ.

**Where you check.** Do the steps of this page on the practice workspace
first. On the real data, do them only with the word of the person
responsible for the databases, in a workspace whose `id_registry` names a
copy of the registry of ids, as
[A workspace of your own on the shared data](a-workspace-of-your-own.md)
shows. There, `gex extract` reads files that hold personal data, and
while it runs, for hours, a `gex sync run` is refused (rule 8 of
[AGENTS.md](../../AGENTS.md)). The databases you build there are for this
check: never hand them over. A build that numbers with the shared registry
gives its ids for good.

## Steps

### 1. Find the sheet and the names in its header

Save this script as `sheets_without_a_trace.py` in the folder that holds
your workspace, and change `WORKSPACE` if your workspace has another name:

```python
import pandas as pd

WORKSPACE = "my-workspace"

# Read the report of the sheets, and keep the sheets that gave no trace.
sheets = pd.read_csv(f"{WORKSPACE}/results/cpt_sheets.csv")
no_trace = sheets[sheets["outcome"] == "no trace"]

# Print three lines for each such sheet: where it is, why, and its header.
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
9 CPT_9_Raw01.xlsx Data
   reason: no row names two of the depth, the cone resistance and the sleeve friction
   header: Practice depth (m) | Practice cone resistance (MPa) | Practice sleeve friction (MPa) | Pore pressure u2 (MPa)
```

In the practice workspace, the other sheets of the list are the sheets of
velocities of records 1, 2 and 6. They hold no CPT table, and that is
right.

`header` holds the cells of the row that came nearest to a header, joined
by ` | `. It is empty (`nan`) when no cell of the sheet names a quantity:
then open the file to read its header. Keep the list: you compare with it
in step 5. This page is for three reasons:

- `no row names two of the depth, the cone resistance and the sleeve friction`
- "the header names no cone resistance" (or no depth, or no sleeve
  friction)
- `the names '...', '...', '...' have not been seen together in a header`:
  each name is known, but not in this combination. The reason gives the
  names as the package compares them.

For any other reason, see [Where this page ends](#where-this-page-ends).

### 2. Write the four names as the package compares them

The package reads each cell of the header so:

- in lower case;
- without its unit: `(m)`, `[MPa]`, `in kPa`, or a unit as the last word;
- without a column number in brackets, such as `(1)`;
- without a symbol in brackets, such as `(qc)`, but only if that symbol is
  itself a listed name of the same quantity;
- with each underscore, and each run of spaces, as one space.

A cell is read as a name only if each thing in its brackets is a known
unit of the right kind, a column number, or a listed name of the same
quantity. Else the cell names nothing, even with your combination listed.
These three cells name nothing:

- `Cone tip resistance (qt) (MPa)`: "qt" is not a listed name of the cone
  resistance. Do not list it as one: "qt" is the corrected cone
  resistance, another quantity.
- `Depth (mtrs)`: "mtrs" is not a known unit.
- `Penetration (MPa)`: a depth cannot be in MPa.

Such a header cannot be fixed on this page: see
[Where this page ends](#where-this-page-ends).

Put the names in this order: depth, cone resistance, sleeve friction,
pore pressure. The place of a name in the combination says its quantity.
**A name in the wrong place is usually not refused: the package then reads
the wrong column. When it is refused, the reason does not speak of the
order.** Step 8 shows how to see it. For a table without a pore
pressure, give `""` as the fourth name. Give only the pore pressure at the
shoulder of the cone (u2): the package stores no other. The example gives:

```text
["practice depth", "practice cone resistance", "practice sleeve friction", "pore pressure u2"]
```

A name can stand for one quantity only. Search
`geotech_extract/resources/defaults.toml`, in the folder of the
repository, and the `config.toml` of your workspace for each of your
names, with its quotes (`"practice depth"`). If a name is listed there in
another place of a combination, it stands for another quantity: do not
use it. If you do, step 5 stops with a line that begins with `Error:` and
gives the two names as they are written, each with its quantity (see
[A name listed for two quantities](#a-name-listed-for-two-quantities)). In the example, only
`"pore pressure u2"` is listed already. It is listed in the fourth place,
as in yours. That is right.

### 3. Keep a copy of the results, the databases and the reports

You compare with this copy in step 8. Make it before you change
anything:

```bash
mkdir my-workspace-before
cp -r my-workspace/results my-workspace/databases my-workspace/reports my-workspace-before/
```

The copy of a build of all of NZGD's data is large. See the size first
with `du -sh my-workspace/results my-workspace/databases my-workspace/reports`,
and the free room with `df -h .`.

### 4. Add the combination: in the workspace, or in the package

Choose one of the two places. The package reads both: the combinations of
the workspace come after those of the package.

- **The workspace's `config.toml`.** Only this workspace reads it. Use it
  to try a name, or for files that only this workspace reads.
- **The package's list, `geotech_extract/resources/defaults.toml`.**
  Every workspace reads it, and git keeps it. Use it for a name seen in
  NZGD's files, once you know that it is right: open the workbook, and
  check that the column under each name holds the quantity of its place
  in your combination (step 2). A wrong combination there is read wrongly
  in every later build of every workspace.

For the practice workspace, use its `config.toml`: the names of the
example are made up, and must never go into the package's list.

**In the workspace.** Add these lines at the end of
`my-workspace/config.toml`:

```toml
[parameters.cpt]
column_name_combinations = [
  ["practice depth", "practice cone resistance", "practice sleeve friction", "pore pressure u2"],
]
```

If `config.toml` already has a line `[parameters.cpt]`, put only the
line `column_name_combinations = [...]` under it. A TOML file cannot name
one table twice. If it already has a `column_name_combinations` list, add
your combination as the last line of that list.

**In the package.** Open `geotech_extract/resources/defaults.toml` in the
repository. Find `column_name_combinations = [` under
`[parameters.cpt]`. Add your combination as the last line of the list,
just before the `]` that closes it, with a comment above it that says
where it was seen:

```text
  # Seen in a workbook of record <NZGD id>.
  ["<depth>", "<cone resistance>", "<sleeve friction>", "<pore pressure>"],
```

The record's [NZGD's id](../glossary.md#nzgds-id) is enough. Do not
write a file name or a person's name in the comment: they can hold
personal data. Put the combination last. If a header fits two
combinations, the package takes the one higher in the list. At the end,
yours is used only when no other fits. Then run the tests of the CPT
stage and of the settings, in the folder of the repository:

```bash
uv run pytest tests/cpt tests/test_parameters.py tests/test_config.py
```

They must all pass.

### 5. Extract the CPT records again

**First the record of your sheet, alone.** Extract it into a folder of
its own, and compare it with the workspace's results, which are still
those from before your change. On the real data this takes minutes,
where the whole extraction takes about 2 hours. The folder must not be
there yet, or be one that this command made: everything in
`my-record-9/results` is removed first.

```bash
gex extract my-workspace --only cpt --record 9 --to my-record-9
```

You see a bar of progress, then:

```text
extracted the chosen records 9 (cpt) into my-record-9/results; gex compare my-workspace my-record-9 compares them with the workspace's results
```

Then compare. Give the workspace first (A), then the folder (B):

```bash
gex compare my-workspace my-record-9
```

For the example, it prints these lines. Two long lines are cut short here
at `...`:

```text
A (before): my-workspace/results
B (after): my-record-9/results
B holds the chosen records 9 of the kind cpt: only their files and their rows are compared
left out (not one record's, or counted over all records of a run): record_index.csv.gz, statements/cpt.json, ..., supplemental_values/supplemental_unread.csv
cpt: 4 files in both: 3 equal, 1 differs; 1 only in A; 1 only in B
  records whose results differ: 9
  files only in A: failed_cpt_trace/9.parquet
  files only in B: cpt_trace/9.parquet
  cpt_sheets.csv: 1 row in A, 1 in B; record 9, row 0, outcome: 'no trace' -> 'trace'; ...
Different: 1 file differs, 1 only in A, 1 only in B (of 6 files).
```

Only the files and the rows of record 9 are compared; the line that
begins `left out` names the files that are not one record's, or that
count over all the records of a run. One of these is
`supplemental_values/supplemental_unread.csv`, the cells that may hold a
value and were not understood: it counts over all the records of a run,
so for record 9 read the folder's own copy,
`my-record-9/results/supplemental_values/supplemental_unread.csv`. Record
9 now has a trace, in
`cpt_trace/`, and no longer a file in
`failed_cpt_trace/`, which said why it had none. Its row of
`cpt_sheets.csv` now says `trace`. If the line `files only in B:` does not
name its trace, the sheet still gives none: read its row in
`my-record-9/results/cpt_sheets.csv`, fix the combination (step 4), and
extract the record alone again. Its results there are those that the
whole extraction will give it. Step 8 checks its columns.

**Then every CPT record.**

```bash
gex extract my-workspace --only cpt
```

You see a bar of progress, and no line that begins with `Error:`. Only
the stage `cpt` reads the combinations, so you do not run
`gex index my-workspace` again, nor the other stages. If a line begins
with `Error:`, find it under [If it refuses](#if-it-refuses).

The command ends without an error even when every sheet failed. So run
the script of step 1 again now, and compare with the list of step 1:

- Your sheet is no longer in the list.
- No other sheet is new in the list.

### 6. Make the as-extracted database again

```bash
gex build-db my-workspace
```

`gex build-db my-workspace` reads the registry of ids of the builds before it, so
every test keeps its id and only the new sounding gets a new one. The
option that begins a new registry, `--first-build`, gives every test a
new id. Give it only where no registry was ever made for these data: the
practice workspace, a new set of data, or the first build of part of
NZGD with a new registry of its own, set under `id_registry` before it
(never a copy of the shared registry). This workspace has a
registry already, so do not add `--first-build` here. Never give it only
because a build said that no registry is there: the registry may be
lost, or the configuration may name the wrong place. (On the real data,
in a workspace of your own, the registry is a copy: see [A workspace of
your own on the shared data](a-workspace-of-your-own.md).) You see three
lines, such as:

```text
as_extracted.db: Summary(records=8, soundings=3, boreholes=2, profiles=5, dilatometers=2, findings=14, retired=0, tests_without_a_depth=0, layers_without_a_top=0)
site_context.db: {'record_place_name': 7, 'model': 5, 'record_model_value': 40}
.../state/id_registry.db: the registry of ids that this build numbered with, which holds 20 ids after this build
```

`retired` must be 0. `soundings` counts the soundings of
`as_extracted.db`; step 8 shows which are new.

### 7. Curate again, and run again the optional commands you use

```bash
gex curate my-workspace
```

The last line it prints begins with `curated.db:` and counts the records
and the soundings. If the workspace had them, run again
`gex summary my-workspace`, `gex vs30 my-workspace` and
`gex combine my-workspace`. Before you combine, move the old
`databases/combined.db` away: the command never writes over a file. If
you made the combined file with the Vs30 estimates, move
`databases/combined_with_vs30.db` away, and run
`gex combine my-workspace --with-vs30` again.

### 8. Check the sheet, its columns, and that nothing else changed

**The sheet.** Run the script of step 1 again. Your sheet is not in the
list. Its row in `results/cpt_sheets.csv` now has `outcome` `trace`, your
four names in `combination`, `True` in `combination_listed`, and the
number of readings in `rows`.

**The columns.** Check that each name was read for the right quantity.
Save this script as `check_columns.py`. Set `NZGD_ID` to NZGD's id of the
record of your sheet:

```python
from pathlib import Path

import pandas as pd

WORKSPACE = "my-workspace"
NZGD_ID = 9  # NZGD's id of the record of your sheet

# The header that the package took for each quantity, from the report of the sheets,
# and what it judged and noted of the sheet.
sheets = pd.read_csv(f"{WORKSPACE}/results/cpt_sheets.csv")
for sheet in sheets[sheets["nzgd_id"] == NZGD_ID].to_dict("records"):
    print(sheet["file_name"], sheet["sheet_name"], sheet["outcome"])
    for quantity in ["depth", "qc", "fs", "u"]:
        print(f"   {quantity:6} {sheet[quantity + '_header']}")
    print("   judged:", sheet["judged_conversions"], "| notes:", sheet["notes"])

# The middle value of each column of each sheet's trace, in metres and MPa.
path = Path(f"{WORKSPACE}/results/cpt_trace/{NZGD_ID}.parquet")
if not path.exists():
    raise SystemExit("The record gives no trace: run the script of step 1 to see why.")
trace = pd.read_parquet(path)
columns = ["Depth", "qc", "fs", "u"]
print(trace.groupby(["file_name", "sheet_name"])[columns].median().round(4).to_string())
```

```bash
python check_columns.py
```

`qc` is the cone resistance, `fs` the sleeve friction and `u` the pore
pressure. `nan` means an empty cell. For the example, with the right
combination:

```text
CPT_9_Raw01.xlsx Data trace
   depth  Practice depth (m)
   qc     Practice cone resistance (MPa)
   fs     Practice sleeve friction (MPa)
   u      Pore pressure u2 (MPa)
   judged: nan | notes: nan
                             Depth     qc      fs       u
file_name        sheet_name
CPT_9_Raw01.xlsx Data         0.41  13.95  0.2085  0.0198
```

With `"practice sleeve friction"` in the second place and
`"practice cone resistance"` in the third, the sheet also gives a trace,
and nothing refuses it. But the columns are exchanged:

```text
CPT_9_Raw01.xlsx Data trace
   depth  Practice depth (m)
   qc     Practice sleeve friction (MPa)
   fs     Practice cone resistance (MPa)
   u      Pore pressure u2 (MPa)
   judged: fs was converted from kPa to MPa | notes: the header gives the sleeve friction in mpa, but its values are a thousand times too large for that
                             Depth      qc     fs       u
file_name        sheet_name
CPT_9_Raw01.xlsx Data         0.41  0.2085  0.014  0.0198
```

The headers are the check: each must be the column of its quantity in the
sheet. Do not judge by the sizes alone. Here the package took the cone
resistance for a sleeve friction in kPa, and divided it by 1000. The
exchanged pair then looks right: a cone resistance 15 times the sleeve
friction.

If `judged_conversions` or `notes` say a value is a thousand times too
large, that a unit is in doubt, or that the rows were not in order of
depth, look again at the order of your names. If the headers are not in
their places, put the names in the right order, and run steps 5 to 8
again.

**The results and the reports.** Compare the results with the copy. Give
`gex compare` the copy first (A), then the workspace (B):

```bash
gex compare my-workspace-before my-workspace
```

For the example, it prints these lines. Two long lines are cut short here
at `...`:

```text
A (before): my-workspace-before/results
B (after): my-workspace/results
cpt: 10 files in both: 9 equal, 1 differs; 1 only in A; 1 only in B
  records whose results differ: 9
  files only in A: failed_cpt_trace/9.parquet
  files only in B: cpt_trace/9.parquet
  cpt_sheets.csv: 6 rows in A, 6 in B; record 9, row 0, outcome: 'no trace' -> 'trace'; ...
spt: 8 files in both: 8 equal, 0 differ; 0 only in A; 0 only in B
velocity: 2 files in both: 2 equal, 0 differ; 0 only in A; 0 only in B
dilatometer: 5 files in both: 5 equal, 0 differ; 0 only in A; 0 only in B
statements: 5 files in both: 4 equal, 1 differs; 0 only in A; 0 only in B (times, commit and version left out)
  statements/cpt.json: /parameters/cpt/column_name_combinations/... (only in B): "practice depth"; ...
index: 1 file in both: 1 equal, 0 differ; 0 only in A; 0 only in B
Different: 2 files differ, 1 only in A, 1 only in B (of 33 files).
```

What the lines say:

- `A (before):` and `B (after):` name the two folders of results that
  were compared.
- The line `cpt:` and the lines under it: of the CPT results, only those of
  record 9 changed. Its file in `failed_cpt_trace/`, which said why no
  trace was taken, is gone, and its trace is new in `cpt_trace/`. Its row
  of the report of the sheets changed: its outcome is now `trace`, and the
  next cells name your combination. A row is counted from 0 among the rows
  of its record, as
  [the README](../../README.md#comparing-two-extractions-gex-compare)
  says.
- The line `statements:` and the line under it: the statement of the stage
  `cpt` names one more combination in its settings, yours. The times, the
  commit and the version of a statement differ in every run, and are not
  compared.
- The lines `spt:`, `velocity:`, `dilatometer:` and `index:`: nothing
  differs in these results.
- The last line counts the files that differ, and those on one side only.
  The command then ends with the exit status 1, so a script can tell the
  same from the status alone: it is 0 when the two are equal, and 2 when
  they cannot be compared.

The files of `supplemental_values/` can differ too, but only in the rows of
the same record. Any other record or file in the list is a change to look
at. Before you paste these lines into a message, an issue or a chat with an
assistant, run the command again with `--no-values`: it prints the same
lines without the values taken from the files, which can hold names of
people. A coding assistant gives `--no-values` to every `gex compare` it
runs, as rule 7 of [AGENTS.md](../../AGENTS.md) says.

The reports are not results. Compare them with diff:

```bash
diff -rq my-workspace-before/reports my-workspace/reports
```

For the example, it prints nothing. A report of curation can differ where
the new sounding takes part in a decision.

**The databases.** Compare each database with the copy, in the same way,
the copy first (A):

```bash
gex compare my-workspace-before/databases/curated.db my-workspace/databases/curated.db
```

For the example, it prints these lines. Two long lines are cut short
here at `...`:

```text
A (before): my-workspace-before/databases/curated.db
B (after): my-workspace/databases/curated.db
schema: equal
tables: 26 in both; only in A: none; only in B: none
  build_info: 1 row in A, 1 in B; rows paired in their stored order (its key build_id is left out): ...; columns changed: settings (in 1 row)
  cpt: 1 row in A, 2 in B; rows paired by their key (cpt_id): 0 only in A, 1 only in B, 0 changed; keys only in B: 20000003
  cpt_reading: 40 rows in A, 80 in B; rows paired by their key (cpt_id, reading_number): 0 only in A, 40 only in B, 0 changed; keys only in B: (20000003, 1), (20000003, 2), (20000003, 3), (20000003, 4), (20000003, 5) and 35 more
  cpt_trace_source: 1 row in A, 2 in B; rows paired by their key (cpt_id): 0 only in A, 1 only in B, 0 changed; keys only in B: 20000003
  id_registry: 18 rows in A, 20 in B; rows paired by their key (kind, id): 0 only in A, 2 only in B, 0 changed; keys only in B: ('cpt', 20000003), ('record', 10000008)
  record: 7 rows in A, 8 in B; rows paired by their key (record_id): 0 only in A, 1 only in B, 0 changed; keys only in B: 10000008
columns not compared (they change in every build): build_info build_id, package_version, git_commit, built_at; curation_run ...
ids of A that B does not keep: 0 of 18
Different: 6 tables of 26 differ.
```

What the lines say:

- `schema: equal` and `tables:`: the two databases have the same tables,
  with the same columns.
- A line for each table that differs. The rows of a table are paired by
  their key, such as `cpt_id`: the keys only in A, the keys only in B, and
  the keys whose row changed, with the first keys of each: 20 of a key of
  one column, 5 of a key of several columns. The values of the cells are
  not printed.
- `build_info`: the settings of the build now hold your combination. Its
  other columns say when and by which code the build was made, and are
  left out: the line `columns not compared` names them.
- `cpt`, `cpt_reading` and `cpt_trace_source`: the new sounding, its 40
  readings, and where its trace came from.
- `record` and `id_registry`: record 9 had no test before, so the
  databases did not hold it. Now they hold it, with a new `record_id`, and
  the registry of ids holds the ids of the record and of its sounding.
- `ids of A that B does not keep: 0 of 18`: each test and record of the
  copy keeps its id.

A sheet that now gives a trace can also give its supplemental values to
the new sounding: then `finding` and `value_source` differ too. Run the
command again with `as_extracted.db` in place of `curated.db` in its two
paths. It names the same six tables. Its tables of soundings have more
rows, because it holds every reading before curation.

Any other table in the list is a change to look at, and so are a key only
in A (a test that is gone) and a changed key of another test (a value
that changed). Look at each such line before you use the databases. To
see the values of a row, query the two databases by its key. A value that
stays the same but now comes from another finding shows in
`value_source`: its key names the finding. To see the findings of one test, use [Trace a
value](trace-a-value.md). Before you paste these lines anywhere, run the
command again with `--no-values`: it then prints no key that holds
anything but whole numbers, such as those of `id_registry`.

A combination in the package's list changes what every later build
stores. That is rule 8 of [AGENTS.md](../../AGENTS.md): a decision of a
person, an entry in [CHANGELOG.md](../../CHANGELOG.md), and a proof, this
comparison. Read [A change that is meant to change what is
stored](../changing-the-code.md#a-change-that-is-meant-to-change-what-is-stored).

## Before you hand the databases over

The databases of a build say which commit of the package made them, in
the column `git_commit` of the table `build_info`. After a change of the
package, steps 5 to 7 alone give a build of mixed commits: the other
stages' results were made by the commit before. On the real data, hand
over only databases built with the shared registry, as Part 2 of [Run a
sync and a build](run-a-sync-and-a-build.md#part-2-build-the-databases)
does; never those of a workspace of your own: their new ids are
provisional. Elsewhere, do this in the same workspace, whose registry of
ids numbered its builds:

1. Commit the change, with a message that says what was added and why.
2. Run every command from `gex index my-workspace` to
   `gex curate my-workspace`:

   ```bash
   gex index my-workspace
   gex extract my-workspace
   gex build-db my-workspace
   gex curate my-workspace
   ```

   Then run `gex vs30 my-workspace` and `gex combine my-workspace` again
   if you hand over their files.
3. Read `git_commit`. Save these lines as `which_commit.py` and run
   `python which_commit.py`:

   ```python
   import sqlite3

   DATABASE = "my-workspace/databases/curated.db"

   con = sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)
   print(con.execute("SELECT git_commit FROM build_info").fetchone()[0])
   con.close()
   ```

   It must print a commit with nothing in brackets after it, such as
   `12a5e6e9b5760205bd97755e6b364d363b02e9a6`. After steps 5 to 7 alone, the
   same commit was followed by `(results not made by this commit)`. Before
   the commit, it was `(uncommitted changes; results not made by this commit)`.
4. Check that each file you hand over is sound, with SQLite's own check,
   `PRAGMA quick_check`, as check 5 of [How to check the
   result](run-a-sync-and-a-build.md#how-to-check-the-result) shows. Put
   the path of `my-workspace/databases` in its script. `gex compare` does
   not check that a file is sound: a damaged file can still give `Equal.`.

## A new label of a supplemental value

A [supplemental value](../glossary.md#supplemental-value) of a CPT or
dilatometer file (a groundwater level, a predrill depth, ...) is read only
beside a label that is listed
for its quantity. The labels are not a setting: they are the table
`LABELS` in the code, `geotech_extract/cpt/supplemental_labels.py`.

1. Find the label in `results/supplemental_values/supplemental_unread.csv`.
   Each row is a kind of cell that was not understood: `text` is the cell
   in lower case, with each number written as `#`; `records` counts the
   records that hold it; `examples` names a few of them, as
   `<NZGD id>:<file>[<sheet>]`. In the practice workspace, the file holds
   one row, the label of record 9:

   ```text
   records,cells,under_label,text,examples
   1,1,,groundwater at:,9:CPT_9_Raw01.xlsx[Data]
   ```
2. On the practice workspace, start again from a new copy, without the
   combination: delete `my-workspace` and `my-workspace-before`, and copy
   the workspace again, as at the top of this page. Then keep a copy of
   the results, the databases and the reports (step 3 above).
3. In the folder of the repository, add an entry to `LABELS`: the label
   in lower case, without a closing colon, and the entry of a label of the
   same kind. Copy an entry near it in the table. The class
   `geotech_extract/cpt/supplemental_labels.py::Label` explains each part
   of an entry. Write a comment that says where it was seen, as in step 4.
   For the label cell `Groundwater at:` of record 9 of the practice
   workspace, with `7` in the cell to its right, the two lines are:

   ```text
       # Seen in a workbook of record 9.
       "groundwater at": _groundwater(),
   ```

4. Run the tests of the CPT stage, in the folder of the repository:
   `uv run pytest tests/cpt`. A test may expect that label to be not
   understood: read it, and change it only if the label is right. For
   `groundwater at`, four of the repository's tests expect it to be not
   understood, so four tests fail.
5. Run steps 5 to 8 above. Run step 5 yourself: `gex build-db my-workspace` does not
   ask for it, because a change of the code is not a change of the
   settings. In the first part of step 5, record 9 alone, `gex compare`
   leaves out `supplemental_unread.csv`: read the folder's own copy, which
   no longer lists the label. No sheet gets a trace by a label: the list
   of step 1 stays as it was, and step 8 has no new sheet and no columns
   to check. In
   step 8, `gex compare` names record 9 and four files of
   `supplemental_values/`. The statements are equal: the settings did not
   change. Its lines of `cpt` and of `statements`, on the practice
   workspace:

   ```bash
   gex compare my-workspace-before my-workspace
   ```

   ```text
   cpt: 11 files in both: 7 equal, 4 differ; 0 only in A; 0 only in B
     records whose results differ: 9
     supplemental_values/cpt_supplemental_values.csv: 2 rows in A, 3 in B; record 9: 0 rows in A, 1 in B
     supplemental_values/supplemental_findings.csv: 6 rows in A, 7 in B; record 9: 0 rows in A, 1 in B
     supplemental_values/supplemental_unread.csv: 1 row in A, 0 in B
     supplemental_values/supplemental_values.csv: 4 rows in A, 4 in B; record 9, row 0, groundwater_level: '' -> '7.0'; ...
   statements: 5 in both, equal (times, commit and version left out)
   ```

   The label of record 9 is now read: the record has a groundwater level,
   and a row in each of the first two files, and the label is no longer in
   `supplemental_unread.csv`.
   On the practice workspace, `gex compare` of the two `curated.db` names
   four tables. `finding` has one more row in B. A `finding_id` is a
   number within one build, so the findings after the new one take the
   next numbers: they are counted as changed, and the last number is only
   in B. So `value_source`, which names the findings by their numbers,
   differs too. In `record` and `id_registry`, record 9 is new: it had
   nothing in the databases before.
   No table of a test differs, as record 9 has no sounding to take the
   value. On your own workspace, the tables of the tests whose value was
   chosen differ too. When you have tried it there, take the two
   lines out of `LABELS` again, and undo any change you made to the tests
   (git diff, in the folder of the repository, shows them).

## If it refuses

### A combination that is not four names

You see:

```text
Error: parameters.cpt.column_name_combinations: [...] is not four names (depth, cone resistance, sleeve friction, and a pore pressure or an empty text)
```

The cause: a combination has fewer than four names, or no name for the
depth, the cone resistance or the sleeve friction.

What to do: give four names. Give `""` as the fourth for a table without
a pore pressure.

### A table named twice in config.toml

You see:

```text
Error: my-workspace/config.toml is not valid TOML: Cannot declare ('parameters', 'cpt') twice ...
```

The cause: `config.toml` names `[parameters.cpt]` twice.

What to do: put `column_name_combinations` under the `[parameters.cpt]`
that was there.

### A setting that is not known

You see:

```text
Error: my-workspace/config.toml: parameters.cpt.column_name_combination is not a known parameter
```

The cause: a typing mistake in the name of the setting.

What to do: write `column_name_combinations`, with the `s`.

### A name listed for two quantities

You see, at step 5:

```text
Error: parameters.cpt.column_name_combinations: "depth" is listed for the depth and "Depth" for the pore pressure, and the package compares both as 'depth'; list the name for one quantity only
```

The cause: a name of your combination is listed already in another place,
for another quantity. The line gives the two names as they are written,
each with its quantity, and then the one name that the package compares
(step 2 says how). `gex extract` then reads no record, and the results stay
as they were. It refuses so for every stage, also with `--only spt`.

What to do: search `geotech_extract/resources/defaults.toml` and the
`config.toml` of your workspace for each of the two names, with its quotes.
At least one of them is yours. If you wrote a name in single quotes, search
for it in single quotes. Use another name for your column. Run step 5 again
before anything else.

### The stage was run with other settings

You see:

```text
Error: the stage cpt was run with other settings than those of the configuration now (parameters.cpt.column_name_combinations): extract it again with these, or set them back
run `gex extract <workspace> --only cpt`
```

The cause: you changed the list and did not extract again.

What to do: run step 5, then step 6.

### gex build-db would retire many ids

You see:

```text
Error: this build would retire 2 of the 2 ids of kind cpt that the last build held, more than 5%: the results of a stage are not whole, or what a reading is known by has changed. If the readings are truly gone, build again and allow it: `gex build-db <workspace> --allow-mass-retirement`.
```

The cause: the extraction lost tests.

What to do: do NOT give the option that the message names. That option
lets `gex build-db my-workspace` go on: the tests that it does not find
leave its databases, and their ids are listed as retired. It is right
only when those tests have truly left the source, and after a change on
this page that is never so. Instead, run the script of step 1, read the
reasons, fix the list, and run step 5 again. Then run step 6.

### The first build is not this one

You see:

```text
Error: a registry of ids is at my-workspace/state/id_registry.db: this is not the first build.
```

The cause: you gave `--first-build`.

What to do: run `gex build-db my-workspace` without it.

### The registry of ids is missing

You see:

```text
Error: a database is at my-workspace/databases/as_extracted.db and no registry of ids at ...
```

The cause: the registry was moved or deleted.

What to do: put it back if you can. Else run
`gex restore-registry my-workspace`, as the words of the refusal say. An
option that begins a new registry exists, but it would give every test a
new id. It is right only where no registry was ever made for these data,
never here: a registry was made here, and is lost. Do not give
`--first-build`. Never give it only because a build said that no
registry is there: the registry may be lost, or the configuration may
name the wrong place. Read
[first build](../glossary.md#first-build) first.

### The databases are of two builds

You see:

```text
Error: ... is of the build ... and ... of the build ...: only the databases of one build hold the same records
```

The cause: you made the summary, the Vs30 estimates or the combined file
after step 6, and did not curate between them.

What to do: run `gex curate my-workspace`, then the command again.

### The combined file is already there

You see:

```text
Error: my-workspace/databases/combined.db is already there; a combined file is made new, so move that one away or give another name
```

The cause: the combined database of the last build is there.

What to do: move it away, then run `gex combine my-workspace` again.

### The names are known, but not together

You see: the sheet still gives no trace, with the reason
`the names '...' have not been seen together in a header`.

The cause: each name is known, but your combination does not hold these
names: a name is written in another way in your combination.

What to do: write your combination with the names that this reason gives.

Two more rules give this reason, even when your combination holds the
names of the header. Both are in
`geotech_extract/cpt/tables.py::_listed_columns`:

- A combination whose fourth name is `""` fits only a table with no column
  of a pore pressure. If the table has one, give its name as the fourth.
- The depth taken is the column of a depth nearest the cone resistance.
  Your name for the depth must be the name of that column.

A combination with the right names in the wrong order is usually NOT
refused: the sheet gives a trace with the wrong columns. Only the check
"The columns" of step 8 shows it. When it is refused, the reason does not
speak of the order, such as
`no row names two of the depth, the cone resistance and the sleeve friction`.

## Where this page ends

This page fixes a header whose names are not listed. It cannot fix:

- a cell with a unit that the package does not know (`Depth (mtrs)`), or
  with another word or symbol in brackets. The known units are in
  `geotech_extract/cpt/names.py::_UNITS`;
- a sheet that gave no trace for any other reason, such as a file that
  cannot be opened, two sheets whose names are one once a hyphen is an
  underscore, all data in the first column, or too few numbers;
- a table whose header names a listed combination, but which the package
  still does not read.

Some of these reasons are right: a record that holds only reports as PDF
files has no table to read. The others need a change of the code.

Many reasons hold a number or a name, so a search of the code for the
whole reason finds nothing. Search for these words instead. Each line
gives words of a reason, as the code writes them, and a function that
gives it. Two reasons are given by two functions, and have a line for each.
The table holds every reason that the code writes out:

| Words of the reason | The function that gives it |
| --- | --- |
| `no row names two of the depth` | `geotech_extract/cpt/tables.py::_no_names` |
| `the header names no` | `geotech_extract/cpt/tables.py::_table_under` |
| `no rows of numbers under the header` | `geotech_extract/cpt/tables.py::_table_under` |
| `two rows of names over the table give the` | `geotech_extract/cpt/tables.py::other_columns` |
| `two rows of names over the table give the` | `geotech_extract/cpt/grids.py::in_the_units_its_values_bear_out` |
| `the column of the` | `geotech_extract/cpt/tables.py::_chosen_columns` |
| `the depths do not change from row to row` | `geotech_extract/cpt/tables.py::_chosen_columns` |
| `the depths do not change from row to row` | `geotech_extract/cpt/trace.py::_too_little` |
| `have not been seen together in a header` | `geotech_extract/cpt/tables.py::_chosen_columns` |
| `no row holds a cone resistance or a sleeve friction` | `geotech_extract/cpt/trace.py::read_trace` |
| `the depths start again and again` | `geotech_extract/cpt/trace.py::_one_sounding_in_order` |
| `the table holds only` | `geotech_extract/cpt/trace.py::_too_little` |
| `the depths repeat` | `geotech_extract/cpt/trace.py::_too_little` |
| `holds too few numbers once the placeholders are taken out` | `geotech_extract/cpt/trace.py::_too_little` |
| `have one name once hyphens are underscores` | `geotech_extract/cpt/grids.py::_one_name` |
| `own header gives the sleeve friction` | `geotech_extract/cpt/grids.py::_why_neither_unit` |
| `AGS file contains duplicate headers` | `geotech_extract/cpt/grids.py::_ags_grid` |
| `no data tables found in the AGS file` | `geotech_extract/cpt/grids.py::_ags_grid` |
| `AGS file is missing the required SCPT table` | `geotech_extract/cpt/grids.py::_ags_grid` |
| `AGS file is missing` | `geotech_extract/cpt/grids.py::_ags_grid` |
| `the SCPT table of the AGS file has no rows` | `geotech_extract/cpt/grids.py::_ags_grid` |
| `the SCPT table holds the rows of` | `geotech_extract/cpt/grids.py::_ags_grid` |
| `no files in the record directory` | `geotech_extract/cpt/record.py::read_record` |
| `no data files` | `geotech_extract/cpt/record.py::read_record` |
| `another file of the record gives a trace` | `geotech_extract/cpt/record.py::read_record` |

The last is not a failure: the report gives it to an AGS file that was not
read, with the outcome `not used`. A record listed under
`known_special_cases` in `geotech_extract/resources/defaults.toml` gives
the category and the words listed there.

A file that cannot be read gives the words of its error, with a category
such as `unreadable_file`: see `geotech_extract/cpt/grids.py::read_sheets`.
An error that the code did not expect gives its name and its words, with
the category `error`: see `geotech_extract/cpt/record.py::process_one_record`.
[Changing the code](../changing-the-code.md) says how to make one safely.
The rules that the code follows are in the README, section
[Usage](../../README.md#usage), in the paragraphs on the CPT traces.

## How to check the result

- The sheet gives a trace, and its columns are the right ones: step 8,
  "The sheet" and "The columns".
- Nothing else changed: step 8, "The results and the reports" and "The
  databases".
- In the package's list, the tests of step 4 pass.
- Before a hand-over, `git_commit` has nothing in brackets: see
  [Before you hand the databases over](#before-you-hand-the-databases-over).

## Where the code is

- `geotech_extract/cpt/record.py::_read_sheet`: takes one sheet through
  the files grids.py, then tables.py, then trace.py, all in
  `geotech_extract/cpt/`, and makes its row of the report of the sheets.
- `geotech_extract/cpt/tables.py::find_table`: finds the table of a
  sounding in a sheet, and gives the reason when there is none.
- `geotech_extract/cpt/tables.py::_listed_columns`: chooses the columns of
  the first listed combination that the table holds, by the rules of
  [The names are known, but not together](#the-names-are-known-but-not-together).
- `geotech_extract/cpt/trace.py::_in_megapascals`: brings the pressures
  that are in kilopascals to megapascals, and notes a unit in doubt.
- `geotech_extract/cpt/record.py::process_one_record`: reads every file of
  a record, and writes its traces and what gave no trace.
- `geotech_extract/cpt/names.py::read_cell`: reads what one cell of a
  header names, the name and the unit.
- `geotech_extract/cpt/names.py::lexicon`: makes the list of names from
  the combinations, and refuses a name of two quantities.
- `geotech_extract/parameters.py::cpt_parameters`: checks the
  combinations of the settings, and refuses a name of two quantities
  before any record is read.
- `geotech_extract/config.py::LISTS_ADDED_TO`: names the lists of the
  package that a workspace adds to.
- `geotech_extract/config.py::deep_merge`: adds the lists of a workspace
  to the lists of the package.
- `geotech_extract/cpt/supplemental_labels.py::LABELS`: lists the labels
  of the supplemental values.

The same two places hold `known_missing_value_placeholders` under
`[parameters.cpt]`, which grows with what is seen in source files (run the
stage `cpt` again). The README explains it in its section
[Usage](../../README.md#usage). For a borehole whose tests, layers or water
readings were not read, see [Add an AGS heading, a PDF form or a record
type](add-an-ags-heading-or-a-pdf-form.md).
