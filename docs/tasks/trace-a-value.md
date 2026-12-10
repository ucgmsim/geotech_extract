# Trace a value

- **What this page is for:** it leads you from a value in a database to
  the cell of the file it was read from, to the rule that read it, and to
  the functions of the package that decided it.
- **When you need it:** when a groundwater level, a predrill depth, a
  termination reason or another
  [supplemental value](../glossary.md#supplemental-value) of a test looks
  wrong, or when you must say where it came from.
- **Before you start:** a built workspace (it has
  `databases/curated.db`), the id of the test, and the Python of the
  environment where the package is installed (the one that runs `gex`).

The examples on this page use the practice workspace of the tests
(`tests/synthetic_workspace.py`). Its records are made up. In it, the
sounding 20000001 has a groundwater level of 1.5 m. Your ids and values
will differ.

## The path from a value to its file

Every supplemental value of a test comes from a
[finding](../glossary.md#finding): a value that the package found in a
file, with the place where it found it. The table `value_source` says
which finding gave each value. So the path is:

```text
the row of the test (cpt, borehole or dilatometer)
   -> value_source   (test_kind and test_id name the test)
   -> finding        (finding_id: the file, the sheet, the cell, the note)
   -> record         (record_id of the finding: the folder of the file)
```

The key of a test in `value_source` is two columns: `test_kind` (`cpt`,
`borehole` or `dilatometer`) and `test_id` (the `cpt_id`, `borehole_id`
or `dilatometer_id`). There is no column `cpt_id` in `value_source`.

## Steps

### 1. Find the test and the column of the value

A sounding is a row of the table `cpt`, a borehole a row of `borehole`,
and a dilatometer test a row of `dilatometer`. Note the id of the test and
the column that holds the value. This table gives, for each column, the
`quantity` of `value_source` and the `kind` of the finding that gave it:

| Column of the test | `quantity` in `value_source` | `kind` of the finding |
| --- | --- | --- |
| `measured_gwl_m` | `groundwater level` | `measured`, `derived` or `stated` |
| `assumed_gwl_m` | `groundwater level` | `estimated` or `assumed` |
| `collapse_depth_m` | `collapse depth` | `stated` |
| `predrill_depth_m` | `predrill depth` | `stated` |
| `cone_area_ratio` | `cone area ratio` | `stated` |
| `termination_class`, `termination_as_written` | `termination reason` | the class, such as `target depth` |
| `hammer_efficiency_percent` (borehole) | `hammer efficiency` | `stated` |

The groundwater level and the assumed groundwater level have the same
quantity. The kind of the finding tells them apart.

### 2. Run the query

This query gives every finding that gave a value to the sounding
20000001:

```sql
SELECT v.quantity, f.kind, f.value, r.source_record_id,
       f.source_file, f.source_sheet, f.label_row, f.label_column,
       f.label_as_written, f.value_as_written, f.note
FROM value_source AS v
JOIN finding AS f ON f.finding_id = v.finding_id
JOIN record AS r ON r.record_id = f.record_id
WHERE v.test_kind = 'cpt' AND v.test_id = 20000001
ORDER BY v.quantity, f.finding_id;
```

Your machine may have no `sqlite3` command, so run the query from
Python. Save this script as `trace_value.py` in the folder that holds
your workspace. Change the three lines in capitals at the top: the path
of your database, the kind of the test and its id.

```python
import pandas as pd

from geotech_extract import read

DATABASE = "my-workspace/databases/curated.db"
TEST_KIND = "cpt"  # "cpt", "borehole" or "dilatometer"
TEST_ID = 20000001  # its cpt_id, borehole_id or dilatometer_id

QUERY = """
SELECT v.quantity, f.kind, f.value, r.source_record_id,
       f.source_file, f.source_sheet, f.label_row, f.label_column,
       f.label_as_written, f.value_as_written, f.note
FROM value_source AS v
JOIN finding AS f ON f.finding_id = v.finding_id
JOIN record AS r ON r.record_id = f.record_id
WHERE v.test_kind = ? AND v.test_id = ?
ORDER BY v.quantity, f.finding_id
"""

con = read.open_database(DATABASE)
found = pd.read_sql_query(QUERY, con, params=(TEST_KIND, TEST_ID))
con.close()
for finding in found.to_dict("records"):
    for name, value in finding.items():
        print(f"{name:18} {value}")
    print()
```

`read.open_database` opens the database so that nothing can write to it.
Run the script with the Python of the package, from the same folder:

```bash
python trace_value.py
```

You will see one block for each finding. For the sounding 20000001 of
the practice workspace, the first block is:

```text
quantity           groundwater level
kind               stated
value              1.5
source_record_id   1
source_file        CPT_1_Raw01.xlsx
source_sheet       Data
label_row          1
label_column       0
label_as_written   Water level (m)
value_as_written   1.5
note               was written positive under a label of levels: taken as a depth below the ground
```

A second block has the kind `assumed` and the value 2.0: it gave
`assumed_gwl_m`. A third gives the termination reason. `nan` and `None`
mean an empty cell of the database.

### 3. Find the file, the sheet and the cell

- **The file** is `source_file`, in the folder of the record whose
  [NZGD's id](../glossary.md#nzgds-id) is `source_record_id`. That folder
  is `<root>/nzgd/mirror/<id>/` for the sync's mirror, or `<id>/` in the
  folder that `files_dir` names, or else `files/<id>/` in the workspace.
  Use the record of the finding, as the query does, and not the record of
  the test: after curation, a value can come from a copy of the test in
  another record.
- **The sheet** is `source_sheet`. A hyphen in the name of a sheet is
  stored as an underscore. A text file is read as one sheet, named `0`.
- **The cell.** `label_row` and `label_column` count from 0. They name
  the cell of the LABEL, not the cell of the value. Add 1 to each to get
  the row and the column that a spreadsheet shows. Column 1 is A, 2 is B,
  3 is C, and so on. In the example, `label_row` 1 and `label_column` 0
  are row 2, column A: cell A2 holds `Water level (m)`. In a text file,
  `label_row` is the line, from 0, and `label_column` the cell of that
  line, from 0.
- **The value** stands near the label: in the next filled cell to the
  right of it (at most three columns on), in the cell under it, or in
  the same cell after the label (`Predrill: 1.2 m`). Look there for
  `value_as_written`. In the example, cell B2 holds `1.5`.

A finding of a borehole, and a finding of an AGS file, has no sheet row
and no column. Its `label_as_written` is the heading of the AGS file,
such as `ISPT_WAT`.

### 4. Read the rule that took the value

- **The kind** says which column the value can go to. The groundwater
  level is chosen only among `measured`, `derived` and `stated` findings,
  in that order. An `estimated` or `assumed` finding never becomes the
  groundwater level: it goes to the assumed groundwater level. The
  [glossary](../glossary.md#kind-of-a-value) gives every kind.
- **The note** says what the package did to the value as written. In the
  example, `1.5` was written positive under a label of levels, and the
  package took it as a depth of 1.5 m below the ground.
- **The label** must be listed. Write `label_as_written` in lower case,
  without a closing colon (`water level (m)`), and search for it in
  `LABELS`, in `geotech_extract/cpt/supplemental_labels.py`. Its entry
  says where the value may stand, the kind of the label, and its unit.
  The class `geotech_extract/cpt/supplemental_labels.py::Label` explains
  each part of an entry.
- **The rules in words** are in the README, section
  [Usage](../../README.md#usage): read the paragraphs that begin "Beside its
  trace, a CPT file states the groundwater level".

To find the code that wrote a note, search the package for a few of its
words. A long note can be split over two lines in the code, so search
for a short piece:

```bash
grep -rn "written positive" geotech_extract/
```

## If it refuses

`read.open_database` refuses a file that is not a database of a build.
The last line of the error says why.

| The last line you see | The usual cause | What to do |
| --- | --- | --- |
| `geotech_extract.read.ReadError: there is no file my-workspace/databases/curated.db` | The path is wrong. A relative path starts at the folder where you run the script. | Run the script from the folder that holds the workspace, or give the full path. |
| `... ReadError: ... is the site context of a build: give the curated database first ...` | `DATABASE` names `site_context.db`. | Name `curated.db` or `as_extracted.db`. |
| `... ReadError: ... is the file of the Vs30 estimates of a build ...` | `DATABASE` names `vs30_estimates.db`. | Name `curated.db`. |
| `... ReadError: ... is a database without build_info ...` | The file is the old single database (the releases up to v0.9.0). | Its tables are not the tables of this page. Read [Moving from the old database](../migrating-from-the-old-shape.md). |
| `... ReadError: ... was made with schema version ...` | Another version of the package made the database. | Open it without the check: in the script, write `con = sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)` in place of the line with `read.open_database`, and add `import sqlite3` at the top. If the query then fails, use the version of the package that made the database (`git_commit` in its table `build_info`). |

The script runs, and no block has the quantity you look for:

- The id is not a test of this database. Curation may have merged it into
  another test. In the script, after the line with `read.open_database`,
  add `print(read.resolve(con, TEST_KIND, TEST_ID))`. It says what became
  of the id, and `into_id` names the test that stands.
- The column is empty for this test. An empty value has no row in
  `value_source`. To see every finding of the test, the ones not chosen
  too, use `read.findings` (see
  [Reading the databases](../../README.md#reading-the-databases)).
- The value is a reading of a trace (depth, cone resistance, sleeve
  friction, pore pressure). Such a value has no finding: see the next
  section.

## A reading of a trace

A trace has no findings. The table `cpt_trace_source` gives, for each
column of the trace, the header as the file writes it, the unit the
header states, and the factor applied. The row of the sounding gives the
file and the sheet:

```sql
SELECT r.source_record_id, c.source_file, c.source_sheet, s.*
FROM cpt AS c
JOIN record AS r ON r.record_id = c.record_id
JOIN cpt_trace_source AS s ON s.cpt_id = c.cpt_id
WHERE c.cpt_id = 20000001;
```

Run it with the script of step 2: put it in `QUERY`, and give
`params=()` to `pd.read_sql_query`. Then find the sheet's row in
`results/cpt_sheets.csv` of the workspace. It gives the header rows
(`header_rows`) and the first row of data (`first_data_row`). These two
count from 1, as a spreadsheet shows them, and not from 0 as `label_row`
does. The README explains this file in its section
[Usage](../../README.md#usage).

## How to check the result

- Open the file, go to the cell, and read the label and the value
  yourself. They must match `label_as_written` and `value_as_written`.
- Check that the stored value is the value of the finding after its note
  (here 1.5 m), and that its kind fits the column (step 1).
- For a value of a CPT record, the same findings are in
  `results/supplemental_values/supplemental_findings.csv` of the
  workspace. Its columns `row` and `column` count from 0, as `label_row`
  and `label_column` do.
- To check a decision of curation, run the same script on
  `as_extracted.db`. It holds every reading of every file before
  curation, under the same ids.

## Where the code is

| What it does | Code |
| --- | --- |
| Reads the supplemental values of one sheet | `geotech_extract/cpt/supplemental.py::read_sheet` |
| Reads the cell beside a label as a number | `geotech_extract/cpt/supplemental.py::_Reader._read_value` |
| Keeps a groundwater level with its kind and its note | `geotech_extract/cpt/supplemental.py::_Reader._add_level` |
| Lists the labels, with where each value stands | `geotech_extract/cpt/supplemental_labels.py::LABELS` |
| Reads every sheet of a record, then chooses | `geotech_extract/cpt/supplemental_record.py::read_record` |
| Chooses one value of each quantity among the findings | `geotech_extract/cpt/supplemental_choice.py::choose` |
| Links a sounding to the findings that gave its values | `geotech_extract/db/findings.py::load_cpt` |
| Chooses again in curation, among the copies of a sounding | `geotech_extract/curate/values.py::fill_from` |
| Chooses the groundwater level of a borehole from its AGS file | `geotech_extract/borehole/groundwater.py::groundwater_level` |
| Reads the values beside a dilatometer test | `geotech_extract/dilatometer/setup.py` |

For a borehole, `results/spt/ags_groundwater_readings.csv` lists every
water reading of its AGS file, and why each was used or not.
