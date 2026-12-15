# Trace a value

- **What this page is for:** it leads you from a value in a database to
  where it came from: a file, a sheet and a cell, a row of a report, or the
  function of the package that decided it.
- **When you need it:** when a value looks wrong, or when you must say
  where it came from.
- **Before you start:** the databases of a build (`curated.db`, and
  `as_extracted.db` and `site_context.db` beside it), NZGD's id of the
  record, and the Python of the environment where the package is
  installed. For the files themselves you need the workspace of the build,
  or a mirror of NZGD. If a column is not clear to you, read the tables
  `data_dictionary` (a sentence and the unit of every column) and
  `vocabulary` (the meaning of each word of a column that holds a fixed
  set of words): every database has them.

**Where you work.** Work in a folder of your own, outside the folder of
the repository, so that nothing you make on this page lands in the
repository. The commands `gex` and python on this page are those of the
environment where the package is installed. If you work from a clone of
the repository, activate its environment in each new terminal:

```bash
source /path/to/the/clone/.venv/bin/activate
```

In most shells your prompt then begins with (geotech-extract). Then `gex`
and python are found in any folder, and `gex --version` prints the version
of the package.

In each script, change the lines that begin with a name in capitals (such
as `DATABASE`) to your workspace and your ids. The scripts open the
databases read-only, and change nothing.

The examples use a copy of the practice workspace, built, named
`my-workspace`. Its records are made up. Your ids and values will differ.
To try them, make the practice workspace and build it, as sections 2 and
3 of [Getting started](../getting-started.md#2-make-the-practice-workspace)
show. Then go into its folder, copy its workspace there, and run the
scripts of this page in that folder:

```bash
cd ~/gex-practice
cp -r workspace my-workspace
```

If a folder `my-workspace` is there from an earlier try, or from another
page, delete it first: in `~/gex-practice` it is only your own copy of the
practice workspace, nothing else.

## What kind of value is it?

Find the table of your value, and read its section:

| The value is in | Section |
| --- | --- |
| a column such as `measured_gwl_m` or `predrill_depth_m` of a test | [1](#1-a-supplemental-value) |
| `cpt_reading`: a row of a trace | [2](#2-a-row-of-a-trace) |
| `min_depth_m`, `max_depth_m` or `reading_count` of `cpt` | [2](#2-a-row-of-a-trace) |
| `borehole` (its diameters) or `spt_test` | [3](#3-a-borehole-and-its-spt-tests) |
| `soil_layer`, `soil_layer_type` or `density_layer` | [4](#4-soil-layers-and-density-terms) |
| `velocity_profile` or `velocity_reading` | [5](#5-a-velocity-reading) |
| `dilatometer` or `dilatometer_reading` | [6](#6-a-dilatometer-reading) |
| `record`: a place, a date, a status | [7](#7-a-value-of-the-record) |
| `record_place_name`, `record_model_value` (site context) | [8](#8-a-place-name-or-a-model-value) |
| a test merged, rejected or retired; a value chosen by curation | [9](#9-a-decision-of-curation) |
| `vs30_estimate` of `vs30_estimates.db` | [10](#10-a-vs30-estimate) |
| a column of `reports/record_summary.csv` | [11](#11-a-value-of-the-summary) |

Each section ends at something you can open: a file, a sheet and a cell,
a row of a report, or a function. To open the file itself, read
[Find the file](#find-the-file) after it.

## Find the test

Most queries on this page start from the id of a test. A researcher
often knows NZGD's id of the record instead. This query gives the
soundings of the record whose NZGD id is 1:

```sql
SELECT r.record_id, r.source_record_id, c.cpt_id
FROM record AS r
JOIN cpt AS c ON c.record_id = COALESCE(r.merged_into_record_id, r.record_id)
WHERE r.source_record_id = '1';
```

NZGD's id is text in the table `record`, so write it in quotes. For a
borehole, write `borehole` and `borehole_id` in place of `cpt` and
`cpt_id`; for a velocity profile, `velocity_profile` and
`velocity_profile_id`; for a dilatometer test, `dilatometer` and
`dilatometer_id`. `COALESCE` follows a record that curation merged into
another; the query then lists that other record's own soundings too. To
learn what became of one test, use `geotech_extract/read.py::resolve`,
and of a record, `geotech_extract/read.py::resolve_record` (see
section 9).

To run a query, save this script as `run_query.py` in the folder that
holds your workspace. Put the query between the two lines of `"""`:

```python
import pandas as pd

from geotech_extract import read

DATABASE = "my-workspace/databases/curated.db"
SITE_CONTEXT = "my-workspace/databases/site_context.db"

QUERY = """
SELECT r.record_id, r.source_record_id, c.cpt_id
FROM record AS r
JOIN cpt AS c ON c.record_id = COALESCE(r.merged_into_record_id, r.record_id)
WHERE r.source_record_id = '1'
"""

# Open the database read-only, with the site context beside it.
con = read.open_database(DATABASE, SITE_CONTEXT)
found = pd.read_sql_query(QUERY, con)
con.close()

# Print each row as a block of lines: the name of a column, then its value.
for row in found.to_dict("records"):
    for name, value in row.items():
        print(f"{name:24} {value}")
    print()
```

```bash
python run_query.py
```

For the practice workspace you see:

```text
record_id                10000001
source_record_id         1
cpt_id                   20000001
```

`nan` and `None` mean an empty cell of the database.

If you have one combined file (`combined.db`, or `combined_with_vs30.db`),
name it in `DATABASE`, and write `SITE_CONTEXT = None`: it holds the site
context itself.

## 1. A supplemental value

A [supplemental value](../glossary.md#supplemental-value) is a value that
a file states beside the readings of a test: a groundwater level, an
assumed groundwater level, a collapse depth, a predrill depth, a cone area
ratio, a termination reason, or the hammer efficiency of a borehole. It is
a column of `cpt`, `borehole` or `dilatometer`. Each comes from a
[finding](../glossary.md#finding), and the table `value_source` says
which:

```text
the row of the test (cpt, borehole or dilatometer)
   -> value_source   (test_kind and test_id name the test)
   -> finding        (the file, the sheet, the cell, the note)
   -> record         (record_id of the finding: the folder of the file)
```

This table gives, for each column, the `quantity` of `value_source` and
the `kind` of the finding that gave it:

| Column of the test | `quantity` | `kind` of the finding |
| --- | --- | --- |
| `measured_gwl_m` | `groundwater level` | `measured`, `derived` or `stated` |
| `assumed_gwl_m` | `groundwater level` | `estimated` or `assumed` |
| `collapse_depth_m` | `collapse depth` | `stated` |
| `predrill_depth_m` | `predrill depth` | `stated` |
| `cone_area_ratio` | `cone area ratio` | `stated` |
| `termination_class`, `termination_as_written` | `termination reason` | the class |
| `hammer_efficiency_percent` of `borehole` | `hammer efficiency` | `stated` |

The groundwater level and the assumed groundwater level have the same
quantity. The kind tells them apart, and the row of the test gives it
too, in `measured_gwl_kind` and `assumed_gwl_kind`. In `value_source`, a
test is named by `test_kind` (`cpt`, `borehole` or `dilatometer`) and
`test_id` (its `cpt_id`, `borehole_id` or `dilatometer_id`).

The worked example below is the practice workspace's own sounding,
20000001 of record 1: the blocks shown are what the practice workspace
gives. For your own value, run each query on your databases, then open
the file at the cell that the query names and look at the cell yourself.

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

Run it with `run_query.py`. The first block is:

```text
quantity                 groundwater level
kind                     stated
value                    1.5
source_record_id         1
source_file              CPT_1_Raw01.xlsx
source_sheet             Data
label_row                1
label_column             0
label_as_written         Water level (m)
value_as_written         1.5
note                     was written positive under a label of levels: taken as a depth below the ground
```

A second block has the kind `assumed` and the value 2.0: it gave
`assumed_gwl_m`. A third gives the termination reason.

**The file** is `source_file`, in the folder of the record whose NZGD id
is `source_record_id`. Use the record of the finding, as the query does,
and not the record of the test: after curation, a value can come from a
copy of the test in another record.

**The sheet** is `source_sheet`. For a sounding, a hyphen in the name of
a sheet is stored as an underscore, and a text file is read as one sheet,
named `0`. For a dilatometer test, the sheet is named as the file names
it.

**The cell.** `label_row` and `label_column` count from 0. They name the
cell of the LABEL, not the cell of the value. Add 1 to each to get the row
and the column that a spreadsheet shows. Column 1 is A, 2 is B, 3 is C,
and so on. In the example, `label_row` 1 and `label_column` 0 are row 2,
column A: cell A2 holds `Water level (m)`. In a text file, `label_row` is
the line, from 0, and `label_column` the cell of that line, from 0.

**The value** stands near the label: in the next filled cell to the right
of it (at most three columns to the right), in the cell under it, or in
the same cell after the label (`Predrill: 1.2 m`). Look there for
`value_as_written`. In the example, cell B2 holds `1.5`.

**A labelled number.** A number beside its label, as in the example, is
read by `geotech_extract/cpt/supplemental.py::_Reader._read_label`, which
finds the cells where the value may stand. `_Reader._read_value` reads the
cell as a number, and `_Reader._add_level` keeps a groundwater level as a
finding, with its kind and its note.

**A value read from words.** Under a label of free text, such as
`Remarks` or `Notes`, the value was read from the words of a text: a
termination reason, a groundwater level, or a predrill depth written in a
sentence. `value_as_written` is that text, with each run of spaces made
one. The text stands where a value stands (above). In a log whose lines
are the entries of the pushes, `label_row` and `label_column` name the
cell of the entry itself. The reader is
`geotech_extract/cpt/supplemental.py::_Reader._read_remarks`. The
wordings it looks for are in `geotech_extract/cpt/supplemental_labels.py`,
such as `REASONS`, `LEVEL_IN_WORDS` and `PREDRILL_IN_WORDS`.

**A value of a borehole.** A finding of a borehole has no sheet, no row
and no column.

- Its groundwater level comes from the levels of water that its AGS file
  records. `label_as_written` is the heading of the AGS file, most often
  `WSTG_DPTH` or `PTIM_WAT` (`ISPT_WAT` in the practice workspace).
  `results/spt/ags_groundwater_readings.csv` lists each of
  them, and says which one was used (`adopted`) and why
  (`adoption_basis`). A PDF log gives no groundwater level.
- Its hammer efficiency has no label and no value as written in its
  finding. In an AGS file it is the first number other than 0 in
  `ISPT_ERAT`, in the SPT rows of the hole that was read
  (`geotech_extract/borehole/ags_miner.py`). In a PDF file it is read
  from the text of the log, where the text says that the figure is the
  hammer's (`geotech_extract/borehole/miner.py`).

**The rule that took the value.**

- **The choice.** A sheet can give more than one finding of one
  quantity. For a CPT file,
  `geotech_extract/cpt/supplemental_choice.py::choose` takes one of them
  when `gex extract my-workspace` reads the sheet: one of the best rank
  (a groundwater level by its kind, below; a predrill depth that is not 0
  before a 0), and of those, the first in the sheet. Its docstring gives
  the whole rule. The value chosen for each sheet is written to
  `results/supplemental_values/cpt_supplemental_values.csv`.
  `gex build-db` puts it in the row of `cpt`
  (`geotech_extract/db/soundings.py::load`), and links it to its finding
  in `value_source` (`geotech_extract/db/findings.py::load_cpt`).
  Curation can change the choice: see section 9.
- **The kind** says which column the value can go to. The groundwater
  level is chosen only among `measured`, `derived` and `stated` findings,
  in that order. An `estimated` or `assumed` finding never becomes the
  groundwater level: it goes to the assumed groundwater level. The
  [glossary](../glossary.md#kind-of-a-value) gives every kind.
- **The note** says what the package did to the value as written. In the
  example, `1.5` was written positive under a label of levels, and the
  package took it as a depth of 1.5 m below the ground. To find the code
  that wrote a note, search the package for a short piece of it (a long
  note can be split over two lines in the code):

  ```bash
  grep -rn "written positive" geotech_extract/
  ```

- **The label** of a CPT file or a dilatometer file must be listed. Write
  `label_as_written` in lower case, without a closing colon
  (`water level (m)`), and search for it in
  `geotech_extract/cpt/supplemental_labels.py::LABELS`. A unit in brackets
  after the label is part of it: `water level (m)` is listed apart from
  `water level`. Its entry says
  where the value may stand, the kind of the label, and its unit. The
  class `geotech_extract/cpt/supplemental_labels.py::Label` explains each
  part of an entry.
- **The rules in words** are in the README, section
  [Usage](../../README.md#usage): read the paragraphs that begin "Beside
  its trace, a CPT file states the groundwater level".

For a CPT record, the same findings are in
`results/supplemental_values/supplemental_findings.csv` of the workspace,
under other names: `quantity` is written with an underscore
(`groundwater_level`), `label` is `label_as_written`, `written` is
`value_as_written`, and `row` and `column` count from 0, as `label_row`
and `label_column` do.

A `finding_id` is a number within one build: the next build can give the
same finding another number. Write down the file, the sheet and the cell.

The query gives no block for the quantity you look for:

- The column is empty for this test. An empty value has no row in
  `value_source`. To see the findings that were not chosen too, use
  `geotech_extract/read.py::findings` (see
  [Reading the databases](../../README.md#reading-the-databases)). For a
  sounding or a borehole, it gives every finding of that kind of test in
  the record that holds the test, and in the records merged into that
  record: also the findings of the record's other tests. Its column
  is_chosen is 1 for the findings that gave a value of your test.
- The id is not a test of this database: see section 9.

## 2. A row of a trace

A reading of a trace (`cpt_reading`: depth, cone resistance, sleeve
friction, pore pressure) has no finding. The row of the sounding names the
file, and `cpt_trace_source` gives, for each column of the trace, the
header as the file writes it, the unit the header states, and the factor
applied:

```sql
SELECT r.source_record_id, c.source_file, c.source_sheet, c.source_location,
       c.trace_origin, s.*
FROM cpt AS c
JOIN record AS r ON r.record_id = c.record_id
JOIN cpt_trace_source AS s ON s.cpt_id = c.cpt_id
WHERE c.cpt_id = 20000001;
```

For the practice workspace, the first lines are:

```text
source_record_id         1
source_file              CPT_1_Raw01.xlsx
source_sheet             Data
source_location          None
trace_origin             file of the investigation
cpt_id                   20000001
depth_header_as_written  Depth (m)
depth_unit_stated        m
depth_factor             1.0
qc_header_as_written     qc (MPa)
```

- `source_location` names the location within a file that holds the
  traces of several locations, such as an AGS file.
- `trace_origin` says what kind of file the trace was read from. A trace
  read from an AGS file that the source digitised is not the
  investigators' own data: the README says when such a file is read, in
  the paragraph that begins "A CPT trace is read from every sheet".
- `min_depth_m`, `max_depth_m` and `reading_count` of `cpt` are not read
  from the file. `gex build-db my-workspace` works them out from the
  readings of the trace: the shallowest and the deepest depth, and how
  many readings there are.

To find the rows of the trace in its sheet, find the row of the sheet in
`results/cpt_sheets.csv` of the workspace. It gives the header rows
(`header_rows`) and the first row of data (`first_data_row`). These two
count from 1, as a spreadsheet shows them, and not from 0 as
`label_row` does. The README explains this file in its section
[Usage](../../README.md#usage), in the paragraph that begins
"`results/cpt_sheets.csv` has a row for every sheet read".

## 3. A borehole and its SPT tests

An SPT test (`spt_test`) has no finding. The row of its borehole names
the file, and the test keeps what the file wrote:

```sql
SELECT r.source_record_id, b.spt_source_file, b.borehole_diameter_mm,
       b.casing_diameter_mm, t.test_number, t.depth_m, t.n_value,
       t.nval_as_written, t.main_as_written, t.reported_as_written,
       t.hammer_efficiency_percent
FROM spt_test AS t
JOIN borehole AS b ON b.borehole_id = t.borehole_id
JOIN record AS r ON r.record_id = b.record_id
WHERE t.borehole_id = 30000001
ORDER BY t.test_number;
```

For the borehole 30000001 of the practice workspace, the first block is:

```text
source_record_id         3
spt_source_file          Borehole_3.ags
borehole_diameter_mm     100.0
casing_diameter_mm       125.0
test_number              1
depth_m                  1.5
n_value                  12
nval_as_written          12
main_as_written          12
reported_as_written      2,3/3,3,3,3
hammer_efficiency_percent 72.0
```

- **The hole of an AGS file.** One AGS file can log several holes. The
  database names only the file. `results/spt/ags_log.csv` gives the hole
  that was read, in `matched_LOCA_ID`, and every hole of the file in
  `all_LOCA_ID`. In the practice workspace, `Borehole_3.ags` logs `BH01`
  and `BH02`, and `BH01` was read.
- **The cells of an AGS test.** `nval_as_written` is `ISPT_NVAL`,
  `main_as_written` is `ISPT_MAIN`, and `reported_as_written` is
  `ISPT_REP`, of the row of the test in the `ISPT` group.
  `hammer_efficiency_percent` of the test is its `ISPT_ERAT`.
  `results/spt/ags_spt_increments.csv` lists each test whose count was
  read from its increments, and why.
- **A PDF log.** `results/spt/pdf_pages.csv` lists each page that was
  read, and what it gave. `main_as_written` is the count read from the
  page.
- **The diameters** of a borehole are the first number other than 0 in
  `HDIA_DIAM` (the hole) and in `CDIA_DIAM` (the casing), in the rows of
  the hole that was read
  (`geotech_extract/borehole/ags_miner.py::_first_diameter`). A PDF log
  gives no diameter.
- **The hammer efficiency of the borehole** is a supplemental value: see
  section 1.

The README explains these files in its section
[Usage](../../README.md#usage), in the paragraphs that begin
"`results/spt/ags_spt_increments.csv` lists each such" and
"`results/spt/pdf_pages.csv` has a row for each page".

## 4. Soil layers and density terms

A soil layer (`soil_layer`), its soil types (`soil_layer_type`) and a
density term (`density_layer`) have no finding. The row of the borehole
names the file in `soil_source_file`:

```sql
SELECT r.source_record_id, b.soil_source_file, l.layer_number,
       l.top_depth_m, l.bottom_depth_m, t.soil_type
FROM soil_layer AS l
JOIN borehole AS b ON b.borehole_id = l.borehole_id
JOIN record AS r ON r.record_id = b.record_id
LEFT JOIN soil_layer_type AS t
  ON t.borehole_id = l.borehole_id AND t.layer_number = l.layer_number
WHERE l.borehole_id = 30000001
ORDER BY l.layer_number;
```

```sql
SELECT layer_number, top_depth_m, bottom_depth_m, density_term
FROM density_layer
WHERE borehole_id = 30000001
ORDER BY layer_number;
```

For the borehole 30000001 of the practice workspace, layer 1 is from
0.0 m to 2.0 m, of the soil type `sand`, with the density term `loose`.

- **A soil type** is a class that the package makes from the words of the
  description of the layer. It reads the names of soils that a log
  writes in capitals: `Silty SAND` gives the soil type `sand`. The
  description is not stored. The rules are in the docstring of
  `geotech_extract/borehole/text.py::extract_soil_report`.
- **In an AGS file**, the layers are the rows of the `GEOL` group of the
  hole that was read (see section 3), and the description is their
  `GEOL_DESC`. A density term is a term of that description that is
  listed in `density_related_keywords` under `[parameters.borehole]`
  (`geotech_extract/borehole/ags_miner.py::_density_layers`).
- **In a PDF file**, `results/spt/pdf_pages.csv` gives each page that was
  read, its log, and how many descriptions it gave.

## 5. A velocity reading

A velocity reading (`velocity_reading`) has no finding. The row of its
profile names the file, the sheet and the column:

```sql
SELECT r.source_record_id, p.source_file, p.source_sheet, p.source_column,
       p.source_location, p.source_kind, v.reading_number, v.depth_m,
       v.velocity_m_per_s, v.lower_bound_m_per_s, v.upper_bound_m_per_s
FROM velocity_reading AS v
JOIN velocity_profile AS p ON p.velocity_profile_id = v.velocity_profile_id
JOIN record AS r ON r.record_id = p.record_id
WHERE v.velocity_profile_id = 40000001
ORDER BY v.reading_number;
```

For the profile 40000001 of the practice workspace, the first block is:

```text
source_record_id         1
source_file              SCPT_1_Raw02.xlsx
source_sheet             Seismic Data
source_column            Vs (m/s)
source_location          None
source_kind              file of the investigation
reading_number           1
depth_m                  1.0
velocity_m_per_s         150.0
lower_bound_m_per_s      None
upper_bound_m_per_s      None
```

- `source_column` is the header of the column of velocities, as the file
  writes it. `source_location` names the location and the test within an
  AGS file.
- `lower_bound_m_per_s` and `upper_bound_m_per_s` are the bounds that the
  file gives for the velocity, if it gives any.
- `results/velocity/velocity_columns.csv` lists every column of
  velocities that was found, and why each was taken or not. The README
  explains it in the paragraph that begins
  "`results/velocity/velocity_columns.csv` lists every velocity column".

## 6. A dilatometer reading

A dilatometer reading (`dilatometer_reading`) has no finding. The row of
its test names the file and the sheet:

```sql
SELECT r.source_record_id, d.source_file, d.source_sheet, d.test_name,
       d.push, d.source_kind, m.reading_number, m.depth_m, m.a_kpa, m.b_kpa
FROM dilatometer_reading AS m
JOIN dilatometer AS d ON d.dilatometer_id = m.dilatometer_id
JOIN record AS r ON r.record_id = d.record_id
WHERE m.dilatometer_id = 50000001
ORDER BY m.reading_number;
```

For the dilatometer test 50000001 of the practice workspace, the first
block is:

```text
source_record_id         7
source_file              SDMT_7_Raw01.xlsx
source_sheet             DMT Data
test_name                SDMT-01
push                     1
source_kind              file of the investigation
reading_number           1
depth_m                  0.2
a_kpa                    100.0
b_kpa                    300.0
```

- `test_name` is the name the file gives the test, as written; for an
  AGS file, the location. `push` says which push of the test the readings
  are of, where the file numbers them.
- `membrane_calibration_a_kpa` and `membrane_calibration_b_kpa` are the
  calibrations ΔA and ΔB that the file gives with the test (in an AGS
  file, `DMTG_BCVA` and `DMTG_BCVB`). They are stored in kPa, and only
  where the readings bear them out
  (`geotech_extract/dilatometer/setup.py::calibrations_borne_out`);
  `reader_marks` says what was done to them. `test_comment` is the
  comment that the file gives about its test, word for word.
  `results/dilatometer/dilatometer_tests.csv` has a row for each test,
  with these columns and its `notes`.
- `results/dilatometer/dilatometer_sheets.csv` lists every sheet that was
  looked at, and why each was read or not.
- A groundwater level, a collapse depth or a predrill depth of a
  dilatometer test is a supplemental value: see section 1, with
  `test_kind` `dilatometer`.

## 7. A value of the record

The place, the dates and the status of a record (`latitude`, `longitude`,
`position_origin`, `position_discrepancy_m`, `investigation_date`,
`source_created_at`, `source_modified_at`, `source_status`) come from no
file. They come from the [catalog](../glossary.md#catalog) of the source,
through the record index that `gex index my-workspace` makes from it:

```sql
SELECT record_id, source_record_id, latitude, longitude, position_origin,
       position_discrepancy_m, investigation_date, source_created_at,
       source_modified_at, source_status
FROM record
WHERE source_record_id = '1';
```

To see the row of the record index, save this script as
`record_index_row.py` and run it with `python record_index_row.py`:

```python
import pandas as pd

WORKSPACE = "my-workspace"
NZGD_ID = 1

# The row of the record in the record index, which gex index made from the catalog.
index = pd.read_csv(f"{WORKSPACE}/results/record_index.csv.gz")
row = index[index["nzgd_id"] == NZGD_ID]
columns = ["Latitude", "Longitude", "Northings", "Eastings", "position_origin"]
columns += ["EndDate", "CreatedOn", "LastModifiedOn"]
print(row[columns].T.to_string(header=False))
```

For the practice workspace you see:

```text
Latitude                                 -43.5
Longitude                                172.5
Northings                                  NaN
Eastings                                   NaN
position_origin  listed latitude and longitude
EndDate                                    NaN
CreatedOn                                  NaN
LastModifiedOn                             NaN
```

- `latitude` and `longitude` are `Latitude` and `Longitude` of the index.
  `position_origin` says which place of the source they were taken from.
  Where the source lists both a latitude and longitude and a northing and
  easting, `position_discrepancy_m` says how far apart the two places
  are (`geotech_extract/db/records.py::_place`).
- `investigation_date` is the day of `EndDate`; it is empty where
  `EndDate` is empty or not a date in the form the package reads
  (`geotech_extract/db/records.py::day`). `source_created_at` and
  `source_modified_at` are `CreatedOn` and `LastModifiedOn`, in UTC
  (`geotech_extract/db/records.py::utc`).
- The catalog is the file that `investigation_catalog` under `[source]`
  names. Where that is not set, and `root` under `[source]` is, it is the
  sync's catalog, `<root>/nzgd/state/investigation_catalog.csv.gz`.

## 8. A place name or a model value

The site context (`site_context.db`) holds no value read from a file of
the record. `gex index my-workspace` worked out its values from the place
of the record (section 7), and `gex build-db my-workspace` wrote them to
the file:

```sql
SELECT record_id, region, district, city, suburb
FROM record_place_name
WHERE record_id = 10000001;
```

```sql
SELECT v.model, v.value, m.quantity, m.unit, m.raster_file, m.citation
FROM record_model_value AS v
JOIN model AS m ON m.model = v.model
WHERE v.record_id = 10000001;
```

Run them with `run_query.py`: it opens the site context beside the
curated database.

- **A place name** is the name of the area, of the boundary files named
  in `config.toml`, that holds the place of the record.
  `gex index my-workspace` keeps the names it gave in
  `location_assignments.csv.gz` of the workspace,
  and a record keeps them from one build to the next
  (`geotech_extract/context/location.py::classify_locations`).
- **A model value** is the value of a published model at the place of
  the record, read from the raster file that `raster_file` names
  (`geotech_extract/context/rasters.py::sample_model_columns`). The
  record index holds the same values, in its columns that begin with
  `model_`.

## 9. A decision of curation

Curation decides which tests stand, and which values they keep.
`geotech_extract/cpt/supplemental_choice.py::choose` chooses every value of
a sounding at extraction (section 1); curation may then change it, by the
routes below. A value that curation did not change has the same value in
`as_extracted.db`, and no row for its sounding and column in
`reports/curation/value_conflicts.csv`. `curated.db` keeps each
decision. `as_extracted.db` holds the tests as the files gave them,
before curation: a test that stands has the same id in both.

**What became of an id.** In `run_query.py`, after the line with
`read.open_database`, add these lines:

```python
print(read.resolve(con, "cpt", 20000002))
print(read.resolve_record(con, "2"))
```

For the practice workspace, the first line is:

```text
{'status': 'merged', 'kind': 'cpt', 'id': 20000002, 'record_id': 10000001, 'into_id': 20000001, 'rule': 'same test in a merged record', 'reason': None}
```

`status` is one of these:

- `row`: the test stands under this id.
- `merged`: it is a copy of the test `into_id`, by the `rule`. The table
  `merged_test` (and `merged_record` for a record) keeps the `evidence`
  that the rule compared.
- `rejected`: it was left out, for the `reason`. The table
  `rejected_test` keeps the `detail` of what was found. The table
  `rejected_record` names a record that then had no test.
- `retired`: an earlier build held it, and this one does not, for the
  `reason` (table `retired_id`).
- `unknown`: no build gave this id.

**A value that copies state differently.**
`reports/curation/value_conflicts.csv` of the workspace has a row where
sheets that curation weighs together state a value differently (the
copies of a sounding, the sheets of a record, as below), and where the
trace changed the predrill depth of one sheet that states more than one
(see **A predrill depth judged by the trace**, below). A row gives the
record, the `column`, the `values`, the sounding (`cpt_id`; empty in a
row of `record_wide`, below), the `sheets` that state them, the value
`kept` (empty where none was given), and `why`. Three functions choose,
in this order:

- `geotech_extract/curate/values.py::of_the_cluster` chooses among the
  sheets of one sounding in one record: the sheet of its trace, the
  sheets of values tied to it, and the copies folded into it. It takes
  the value as the reader ranks the values (such as a measured level
  before a stated one; a predrill depth by the trace, as in the paragraph
  below), then the value of the sheet of the trace, then the value most
  sheets state, then the value of the first sheet in the order of the
  source. `why` names the first step of this order that sets the kept
  value apart from the others. This choice can fill a value that the
  sounding's own sheet does not state, or replace what it states.
- `geotech_extract/curate/values.py::fill_from` takes a value from a copy
  of the sounding in another record, when a merge folds the copy. There a
  sounding keeps the value it holds, its own or one that an earlier step
  gave it, and takes one from the copy only where it holds none.
- `geotech_extract/curate/values.py::record_wide`, last, gives a sounding
  a value that it still lacks, and only where the sheets it weighs agree.
  In a record that holds one sounding after the folds, it weighs all the
  sheets of the record, also those of the records merged into it. In a
  record of several soundings, it weighs only the copies of a sounding
  that stand beside it, never a sheet of values: there, a sheet of values
  that is weighed with no sounding gives no row.
  Where the sheets disagree, it gives no value, and its row has an empty
  `cpt_id` and an empty `kept`: the sounding keeps what it held, its own
  value or one that an earlier step gave it.

The practice workspace has no such row.

**A value that curation filled in.** A value can be empty in
`as_extracted.db` and filled in `curated.db`. Where the sheets that state
it agree, `value_conflicts.csv` has no row for it: the report lists only
values that are stated differently. To find where such a value came
from, run the query of section 1 on `curated.db`. Its block names the
record, the file and the sheet of the finding that gave the value. Then
look for that file and sheet in the table `cpt` of `as_extracted.db`:

- If a sounding there has that file and sheet, and the table
  `merged_test` of `curated.db` has a row for its `cpt_id` (in
  `merged_test_id`), that sounding is a copy that was folded into the
  sounding named in `into_test_id`. The `rule` of the row names the code
  that took the value from the copy: `same sounding in one record` is
  `geotech_extract/curate/values.py::of_the_cluster`, and
  `same test in a merged record` is
  `geotech_extract/curate/values.py::fill_from`. A value can pass through
  more than one copy: read the rows of each sounding folded into yours.
  If `into_test_id` names another sounding of your record, `record_wide`
  gave the value from it to yours. A row whose `rule` is
  `same sounding in one record`, but whose `into_test_id` is a sounding
  of another record than the copy's: the copy was folded into a sounding
  of its own record, and a merge then folded that sounding into yours.
- Otherwise, the sheet is a sheet of values (it gave no trace), or a
  sounding that stands beside yours. `of_the_cluster` or `record_wide`
  gave the value: to your sounding, or first to a copy that was then
  folded into it. The finding always names the sheet that states the
  value, not a copy that passed it on.

**A predrill depth judged by the trace.** Where one sheet, or the sheets
of one sounding, state more than one predrill depth, curation chooses
among them by the trace: first
a depth that the trace does not contradict, then a 0, last a depth that
it contradicts. The trace contradicts a depth where it ends above it, or
reads firm ground above it
(`geotech_extract/curate/predrill.py::contradiction`). Where this changes
the depth, `value_conflicts.csv` has a row for the column
`predrill_depth_m`
(`geotech_extract/curate/values.py::predrill_by_the_trace` for one sheet,
`geotech_extract/curate/values.py::of_the_cluster` for the sheets of a
sounding).

**An emptied channel.** Where the pore pressure of a sounding has one
value in every reading, it was not measured: curation stores it empty, and
keeps the sounding. The table `emptied_channel` keeps the channel and the
value it had:

```sql
SELECT cpt_id, channel, constant_value_mpa, reading_count
FROM emptied_channel
WHERE cpt_id = 20000001;
```

The practice workspace has no emptied channel, so this query gives no
row there.

To see a value before curation, run the queries of sections 1 to 6 on
`as_extracted.db`.

## 10. A Vs30 estimate

`gex vs30 my-workspace` writes its estimates to a file of their own,
`databases/vs30_estimates.db`. Each row of `vs30_estimate` names the
correlation (`vs_method`) and the way of making Vs30 (`vs30_method`), and
gives the estimate, or the `reason` there is none. `vs30_input` gives
what was assumed for the test, each with where it came from, and
`vs30_run` gives the settings of the run. Save this script as
`vs30_trace.py`:

```python
import sqlite3

DATABASE = "my-workspace/databases/vs30_estimates.db"
TEST_KIND = "borehole"  # "cpt" or "borehole"
TEST_ID = 30000001

con = sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)

# The estimates of the test: one row for each correlation and way of making Vs30.
for row in con.execute(
    "SELECT vs_method, vs30_method, outcome, reason, vs30_m_per_s"
    " FROM vs30_estimate WHERE test_kind = ? AND test_id = ?",
    (TEST_KIND, TEST_ID),
):
    print(row)

# What was assumed for the test, and where each value came from.
cursor = con.execute(
    "SELECT * FROM vs30_input WHERE test_kind = ? AND test_id = ?",
    (TEST_KIND, TEST_ID),
)
names = [column[0] for column in cursor.description]
row = cursor.fetchone()
if row is None:
    print("The file has no row of vs30_input for this test: check TEST_ID.")
else:
    for name, value in zip(names, row):
        print(f"{name:36} {value}")

# The settings of the run that made the file.
print(con.execute("SELECT settings FROM vs30_run").fetchone()[0])
con.close()
```

```bash
python vs30_trace.py
```

In the practice workspace, the boreholes are too shallow: each row of
`vs30_estimate` has the outcome `not eligible`, and a `reason` such as
`the profile does not reach 30 m`. The table `vs30_method` describes
each method, with its citation. The README explains the file in its
section [Vs30 estimates (optional)](../../README.md#vs30-estimates-optional).
In a combined file with the estimates, `combined_with_vs30.db`, the same
script runs: name that file in `DATABASE`.

## 11. A value of the summary

`gex summary my-workspace` writes `reports/record_summary.csv`, one row
for each record of the record index. It reads the curated database and
the site context, and takes most columns from them:

- The columns of the record, such as `latitude` and `investigation_date`:
  section 7. For a record that the database does not hold, they come from
  the record index. The columns of the catalog that the summary carries
  as they are, such as `GroundLevel`, come from the record index too.
- `min_depth_m` and `max_depth_m`: the shallowest and the deepest depth of
  the record's soundings in `cpt` (section 2). The counts count the tests
  that the record holds now.
- The columns of a borehole, such as `borehole_diameter_mm`: those of the
  record's first borehole (section 3).
- The place names and the model values: section 8.

**The values beside a sounding** (`measured_gwl_m`, `predrill_depth_m`, and
the others of section 1) are chosen again, once for each record.
`geotech_extract/summary.py::_chosen` chooses each value among the
record's own sheets:

- its soundings, with their values in `cpt` as curation left them: a
  value there can come from another sheet, also from a copy that a merge
  folded (section 9);
- its sheets of values;
- the sheets of the copies folded within the record (rule
  `same sounding in one record`). A folded copy has no row in `cpt`, so
  its sheet comes in as a sheet with no trace.

The summary weighs no sheet of a record merged into this one: not its
sheets of values, nor the sheet of any of its soundings or copies,
whatever their rule in `merged_test`, though `read.findings` lists them,
under that record's `record_id`. The value of a copy that a merge folded
can still reach the summary, through a sounding's value in `cpt`. The
summary uses `geotech_extract/curate/values.py::among`, with
the order of section 9: the rank, then the sheet of the trace, then the
value most sheets state, then the first sheet. Two things differ. It
gives `among` no labels, so a value ranks by its kind alone (a measured
level before a stated one). It gives `among` no trace, so a predrill
depth that is not 0 comes before a 0, as at extraction.

So the summary's value can differ from the value in `cpt`, also in a
record of one sounding: curation chooses by its own rules, which section 9
gives. To trace a value of the summary, list every finding of the record
with `geotech_extract/read.py::findings` (give it `source_record_id`): the
value is one of them.

A record that was merged into another has `merged` in `availability`, and
none of the values beside a sounding: look for them under the record
named in `merged_into_source_record_id`. `source_files` names the files
of the record's tests and sheets, each once.

## Find the file

The files of a record are in a folder named by NZGD's id of the record
(`source_record_id`), not by the package's `record_id`. The workspace
reads them from the first of these that it has:

1. `<NZGD id>/` in the folder that `files_dir` under `[source]` names;
2. else `<root>/nzgd/mirror/<NZGD id>/`, the sync's mirror, where `root`
   under `[source]` is set;
3. else `files/<NZGD id>/` in the workspace.

The result files of a record are named by the same id, such as
`results/cpt_trace/<NZGD id>.parquet`.

**The file may be newer than the build.** The mirror holds NZGD's newest
copy of each file. When NZGD changes a file, a sync takes the old copy
to `<root>/nzgd/archive/<run>/`, in a folder of the record, and
`manifest.tsv` there lists each file it took. A run is named by the time
it began, in UTC, such as `20261201T102030Z-3`. `started_at` in
`results/statements/<stage>.json` of the workspace (`cpt.json`,
`spt.json`, `velocity.json` or `dilatometer.json`) gives the time the
stage began to read the files, in UTC. Do not use `built_at` of
`build_info`: it is the time of `gex build-db my-workspace`, after the
reading, and a sync between the two can take away the copy that was read.
Look in the first run after `started_at` that took the file: its copy
is the one the build read.

**You have only the databases.** Then you have no mirror. Get the files
of the record from NZGD, by NZGD's id. They can be newer than the files
that the build read, if NZGD changed them after `built_at`.

## If it refuses

`read.open_database` refuses a file that is not a database of a build.
The last line of the error says why.

### There is no file

You see:

```text
geotech_extract.read.ReadError: there is no file my-workspace/databases/curated.db
```

The path is wrong. A short path starts at the folder where you run the
script. Run the script from the folder that holds the workspace, or give
the full path.

### The site context, or the Vs30 file, given first

You see one of these:

```text
... ReadError: ... is the site context of a build: give the curated database first ...
... ReadError: ... is the file of the Vs30 estimates of a build ...
```

`DATABASE` names `site_context.db` or `vs30_estimates.db`. Name
`curated.db` or `as_extracted.db`. Open the Vs30 file as in section 10.

### The old single database

You see `... ReadError: ... is a database without build_info ...`. The
file is the old single database (the releases up to v0.9.0). Its tables
are not the tables of this page. Read
[Moving from the old database](../migrating-from-the-old-shape.md).

### Another version of the package

You see `... ReadError: ... was made with schema version ...`. Another
version of the package made the database. Open it without the check: in
the script, write `con = sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)`
in place of the line with `read.open_database`, and add `import sqlite3`
at the top. If the query then fails, use the version of the package that
made the database (`git_commit` in its table `build_info`). For a database built
by an installed release, `git_commit` is `v` and its version, such as v1.0.0: the name of the
release's tag. Install that release, or check out that tag.

## How to check the result

- Open the file, go to the cell, and read the label and the value
  yourself. They must match `label_as_written` and `value_as_written`.
- Check that the stored value is the value of the finding after its note
  (here 1.5 m), and that its kind fits the column (section 1).
- Check that the file is the one the build read (see
  [Find the file](#find-the-file)).
- To check a decision of curation, run the same query on
  `as_extracted.db`.

## Where the code is

- `geotech_extract/cpt/supplemental.py::read_sheet`: reads the
  supplemental values of one sheet.
- `geotech_extract/cpt/supplemental.py::_Reader._read_value`: reads the
  cell beside a label as a number.
- `geotech_extract/cpt/supplemental.py::_Reader._add_level`: keeps a
  groundwater level with its kind and its note.
- `geotech_extract/cpt/supplemental_labels.py::LABELS`: lists the labels,
  with where each value stands.
- `geotech_extract/cpt/supplemental_record.py::read_record`: reads every
  sheet of a record, then chooses.
- `geotech_extract/cpt/supplemental_choice.py::choose`: chooses one value
  of each quantity among the findings.
- `geotech_extract/db/findings.py::load_cpt`: links a sounding to the
  findings that gave its values.
- `geotech_extract/borehole/groundwater.py::groundwater_level`: chooses
  the groundwater level of a borehole from its AGS file.
- `geotech_extract/dilatometer/setup.py`: reads the values beside a
  dilatometer test.
- `geotech_extract/cpt/tables.py::find_table`: finds the table of a trace
  and the header of each column.
- `geotech_extract/cpt/trace.py::read_trace`: reads a trace and brings it
  to metres and MPa.
- `geotech_extract/borehole/increments.py::read_drive`: reads an SPT test
  given by its increments.
- `geotech_extract/velocity/run.py::record_profiles`: finds the velocity
  profiles of a record.
- `geotech_extract/curate/values.py::of_the_cluster`: chooses each value
  among the sheets of one sounding in one record.
- `geotech_extract/curate/values.py::fill_from` and
  `geotech_extract/curate/values.py::record_wide`: give a sounding a value
  that its copies state.
- `geotech_extract/curate/predrill.py::contradiction`: says whether a
  trace contradicts a predrill depth.
- `geotech_extract/read.py::resolve`: says what became of the id of a
  test.
- `geotech_extract/db/records.py::described`: makes the values of a
  record from its row of the record index.
- `geotech_extract/summary.py::write_summary`: writes
  `reports/record_summary.csv`, one row for each record of the record
  index.

Each section above names the code of its own route too.
