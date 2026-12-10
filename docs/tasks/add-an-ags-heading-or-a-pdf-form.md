# Add an AGS heading, a PDF form or a record type

- **What this page is for:** it teaches the borehole stage, `spt`, a
  heading of an [AGS file](../glossary.md#ags-file), a
  [form](../glossary.md#pdf-log) of a PDF log or a
  [type](../glossary.md#type) of record that it does not read. It shows how
  to see what was not read, and how to prove that your change read it and
  changed nothing else.
- **When you need it:** the files of a borehole hold SPT tests, soil
  layers, terms of density or water readings that the databases lack.
- **Before you start:** a workspace that was built at least once; room on
  the disk for a copy of its `results/`, `databases/` and `reports/`; a
  clone of the repository with its environment, made as
  [Set up](../changing-the-code.md#1-set-up) says.

Work in a folder of your own, outside the folder of the repository, with
the environment of the package active, as the top of
[Add a column name or a layout](add-a-column-name-or-layout.md) shows. A
step that runs in the folder of the repository says so.

**The package is often silent here.** It does not tell you what it did not
read. These cases were tried on the practice workspace:

- An `ISPT` group that writes its counts under other headings: its tests
  are kept without a count, and nothing is printed.
- A `GEOL` group without `GEOL_DESC`: nothing of the file is kept, and one
  line among the lines of the progress bars says so.
- A PDF log that writes its counts in another form: its page gives soil
  layers and no SPT test, and nothing is printed.
- A record whose type `record_types` does not list: the stage does not
  read the record, and nothing is printed.

So you must look, as each part below shows. The outputs on this page come
from a copy of the practice workspace, built, named `my-workspace`. Its
record 3 is a borehole with an AGS file, its record 4 a borehole with a
PDF log. Make and build the practice workspace as
[Getting started](../getting-started.md) shows, then copy it:

```bash
cd ~/gex-practice
cp -r workspace my-workspace
```

## See what a borehole gave

Save this script as `what_a_borehole_gave.py` in the folder that holds
your workspace. Set `NZGD_ID` to NZGD's id of the record of the borehole:

```python
from pathlib import Path

import pandas as pd

from geotech_extract.borehole import results

WORKSPACE = "my-workspace"
NZGD_ID = 3  # NZGD's id of the record of the borehole

spt = Path(WORKSPACE, "results", "spt")

# The AGS file that the stage read: 1 where it gave that thing, 0 where not.
status = pd.read_csv(spt / "ags_warnings" / "all_spt_ags_extraction_status.csv")
for row in status[status["nzgd_id"] == NZGD_ID].to_dict("records"):
    print("AGS file:", row["file_name"])
    for column, value in row.items():
        if column.startswith("extracted_"):
            print(f"   {column}: {value}")

# What the result of each kind of file holds.
for kind in results.KINDS:
    for result in results.read(spt / "records", kind):
        if result.record == NZGD_ID:
            tests = result.tests
            no_count = tests["main"].isna() & tests["nval"].isna()
            print(
                f"{kind} result: {len(tests)} tests, {no_count.sum()} without a count,"
            )
            print(
                f"   {len(result.soil_layers)} soil layers, {len(result.density_layers)}"
                f" density layers, groundwater depth {result.measured_gwl_m}"
            )

# The rows of the record's PDF files in the report of their pages.
pages = pd.read_csv(spt / "pdf_pages.csv")
for page in pages[pages["nzgd_id"] == NZGD_ID].to_dict("records"):
    print(
        f"PDF page {page['page']}: {page['spt_results']} SPT results,"
        f" {page['soil_descriptions']} soil descriptions, note: {page['note']}"
    )
```

Run it with python what_a_borehole_gave.py. On the practice workspace, as
it was built, you see:

```text
AGS file: Borehole_3.ags
   extracted_spt_measurements: 1
   extracted_soil_measurements: 1
   extracted_density_measurements: 1
   extracted_efficiency: 1
   extracted_diameter: 1
   extracted_casing_diameter: 1
AGS result: 2 tests, 0 without a count,
   2 soil layers, 2 density layers, groundwater depth 2.5
```

The lines under `AGS file:` are its row of
`results/spt/ags_warnings/all_spt_ags_extraction_status.csv`. A 0 is often
right (many files hold no casing), but six zeros say that nothing of the
file was kept. A test without a count has neither the total of its main
drive nor its N value. A PDF file that gave nothing has one `PDF page`
line, with no page, and a note that says why. If the script prints
nothing, the record has no file, or the stage did not read it: see
[A type or a density word that is not listed](#a-type-or-a-density-word-that-is-not-listed).
Do not paste what the scripts of this page print into a message or a chat:
the names of files can hold names of people.

## Keep a copy

Step 3 of each part asks you to keep a copy before you change anything.
The folder must not be there before:

```bash
mkdir my-workspace-before
cp -r my-workspace/results my-workspace/databases my-workspace/reports my-workspace-before/
```

## An AGS heading that is not read

### 1. See which heading was not read

To try this on the practice workspace, make two headings unknown. Open
`my-workspace/files/3/Borehole_3.ags` in a text editor. On its second
line, change `"ISPT_NVAL"` to `"ISPT_N"` and `"ISPT_MAIN"` to
`"ISPT_BLOWS"`, and save it. Change a file by hand in a practice workspace
only, never in the mirror. Then build again:

```bash
gex extract my-workspace --only spt
gex build-db my-workspace
gex curate my-workspace
```

No line says that a heading was not read. `what_a_borehole_gave.py` still
gives 1 for the SPT tests, but:

```text
AGS result: 2 tests, 2 without a count,
```

The tests are kept with their reported result (`ISPT_REP`) and no count,
and in the databases their `n_value` is empty. Now list the groups and
headings of the record's AGS files. Save this script as
`headings_of_an_ags_file.py`, and set `FILES` to the folder of the files
of the records ([Find the file](trace-a-value.md#find-the-file) says
which):

```python
from pathlib import Path

from geotech_extract.files.ags_parser import load_ags_tables

FILES = "my-workspace/files"
NZGD_ID = 3

# Each AGS file of the record, then each of its groups with its headings.
for path in sorted(Path(FILES, str(NZGD_ID)).iterdir()):
    if path.suffix.lower() == ".ags":
        print(path.name)
        for group, rows in load_ags_tables(path).items():
            headings = [str(name) for name in rows.columns if name != "HEADING"]
            print(f"   {group}: {', '.join(headings)}")
```

```text
Borehole_3.ags
   ISPT: LOCA_ID, ISPT_TOP, ISPT_N, ISPT_REP, ISPT_BLOWS, ISPT_ERAT, ISPT_WAT
   GEOL: LOCA_ID, GEOL_TOP, GEOL_BASE, GEOL_DESC
   HDIA: LOCA_ID, HDIA_DPTH, HDIA_DIAM
   CDIA: LOCA_ID, CDIA_DPTH, CDIA_DIAM
```

`ISPT_N` and `ISPT_BLOWS` are not in the map of step 2. Open the file, and
check what stands under each: here, the N value and the blows of the main
drive.

**A heading that drops the whole file.** A `GEOL` group without
`GEOL_TOP`, `GEOL_BASE` or `GEOL_DESC` makes the stage keep nothing of the
file. With `GEOL_DESC` written `GEOL_DESCRIPTION`, the script gives six
zeros and no `AGS result:` line. Among the lines of its progress bars,
`gex extract` printed one line that ends:

```text
UserWarning: Record 3: its AGS file could not be mined (KeyError: "['GEOL_DESC'] not in index"). Nothing of it is kept: ...
```

On the real data, search the log of `gex extract` (step 10 of
[Run a sync and a build](run-a-sync-and-a-build.md#part-2-build-the-databases))
for the words could not be mined, and no SPT test is kept.

**The record's own hole is not found.** The stage finds the record's own
hole among those of the file by its investigation name. Where it finds
none, a warning says so, and the record's row of `results/spt/ags_log.csv`
has `False` under `found_LOCA_ID_match`. Keep the order of the ways it
tries. The last way, a map of words of a place, is code in
`geotech_extract/borehole/ags_miner.py::_try_context_based_match`: add a
word only as the comment above it says, with a case in
`tests/borehole/test_ags_miner_alternative_matching.py`.

### 2. Find where the heading is named

The text at the top of `geotech_extract/borehole/ags_miner.py` is the map:
where each group and heading that the stage reads is named. No list holds
other names of a heading. So:

- Another name of a heading of the map, as `ISPT_N` of `ISPT_NVAL`: give
  it the name of the map as the file is read (step 3).
- A heading of a water reading: an entry of
  `geotech_extract/borehole/groundwater.py::_SOURCES`.
- A heading of the hole: `geotech_extract/files/ags.py::_LOCATION_HEADINGS`,
  which other stages read too: see
  [A change in the reader of AGS files](#a-change-in-the-reader-of-ags-files).
- A value that the databases do not hold needs a new column: see
  [Where to change what](../changing-the-code.md#6-where-to-change-what).

### 3. Write the test first, then teach the heading

[Keep a copy](#keep-a-copy) now. Then, in the folder of the repository,
add this test at the end of `tests/borehole/test_ags_miner.py`, which
imports what it needs:

```python
def test_the_counts_under_other_headings_are_read(
    tmp_path: Path, default_parameters: BoreholeParameters
) -> None:
    # A file that writes ISPT_N for ISPT_NVAL and ISPT_BLOWS for ISPT_MAIN.
    ags_file = synthetic.write_two_borehole_ags(tmp_path / "Borehole_7.ags")
    text = ags_file.read_text().replace('"ISPT_NVAL"', '"ISPT_N"')
    ags_file.write_text(text.replace('"ISPT_MAIN"', '"ISPT_BLOWS"'))

    result = ags_miner.process_borehole(
        7, ags_file, "Site A [BH01]", default_parameters
    )

    counts = [(test.nval, test.main) for test in result.report.tests]
    assert counts == [("12", "12"), ("25", "25")]
```

`tests/borehole/synthetic.py::write_two_borehole_ags` writes the made-up
AGS file of record 3, whose hole `BH01` has two tests. pytest gives the
test `default_parameters`, the settings of the package (see
[pytest fixtures](../changing-the-code.md#pytest-fixtures-and-parametrize)).
Run it with `uv run pytest tests/borehole/test_ags_miner.py`, and see it
fail. Then, under the line of
`geotech_extract/borehole/ags_miner.py::process_borehole` that reads the
groups of the file,

```py
    tables = _readable_groups(report, data)
```

add these lines. The comment names the record by NZGD's id, never by a
file name:

```text
    # Other names of headings, by group. Seen in the AGS file of record 3.
    other_names = {"ISPT": {"ISPT_N": "ISPT_NVAL", "ISPT_BLOWS": "ISPT_MAIN"}}
    for group, names in other_names.items():
        for other, standard in names.items():
            if group in tables and standard not in tables[group].columns:
                tables[group] = tables[group].rename(columns={other: standard})
```

A group that has the heading of the map keeps it, and does not read the
other name. Run the test again: it passes. Then run
`uv run pytest tests/borehole tests/files`: all must pass.

### 4. Check the heading

Do [How to check the result](#how-to-check-the-result). For the example,
`gex compare my-workspace-before my-workspace` names record 3 alone, and
every other kind of result is equal:

```text
cpt: 11 files in both: 11 equal, 0 differ; 0 only in A; 0 only in B
spt: 8 files in both: 7 equal, 1 differs; 0 only in A; 0 only in B
  records whose results differ: 3
  spt/records/ags/3.json: /tests/0/main: null -> "12"; /tests/0/main_as_written: null -> "12"; /tests/0/nval: null -> "12"; and 5 more values
velocity: 2 files in both: 2 equal, 0 differ; 0 only in A; 0 only in B
dilatometer: 5 files in both: 5 equal, 0 differ; 0 only in A; 0 only in B
statements: 5 in both, equal (times, commit and version left out)
index: 1 file in both: 1 equal, 0 differ; 0 only in A; 0 only in B
Different: 1 file differs, 0 only in A, 0 only in B (of 32 files).
```

In the databases, only the two tests of record 3 in `spt_test` differ:
their `n_value` was empty, and is now 12 and 25. On the practice
workspace, take your lines and your test out again at the end.

## A form of a PDF log that is not read

### 1. See which form was not read

Run `what_a_borehole_gave.py` with the id of the record. A made-up log of
record 4 that writes its counts `N: 12` and `N: 25` gives:

```text
PDF result: 0 tests, 0 without a count,
   2 soil layers, 0 density layers, groundwater depth None
PDF page 1: 0 SPT results, 2 soil descriptions, note: nan
```

The page and its soil descriptions were read, and no count. Nothing was
printed. Other such pages are the rows of `results/spt/pdf_pages.csv`
with `soil_descriptions` above 0 and `spt_results` 0, but some logs truly
have no SPT test. Open the PDF file at the page, copy one count as it is
written, and ask the package whether it reads it: in Python,
`pdf_log.blow_count("N: 12")` gives None, where
`pdf_log.blow_count("N = 12")` gives 12 (import it with
`from geotech_extract.borehole import pdf_log`).

### 2. Find where the form is named

The text at the top of `geotech_extract/borehole/pdf_log.py` is the map:
the pattern of each form of a count, a refusal, a depth, a depth label and
the end of the borehole. The soil types of a description are read by
`geotech_extract/borehole/text.py::extract_soil_report`.

### 3. Write the test first, then teach the form

[Keep a copy](#keep-a-copy) now. Then, in the folder of the repository,
add your text and its count to the list above
`tests/borehole/test_pdf_log.py::test_the_forms_of_a_blow_count`, such as
`("N: 12", 12),`, and see the test fail for your case alone. For a form
that needs a page, such as a depth label, make a page of made-up lines
with the helpers `labels` and `text_at` of that file, as
`tests/borehole/test_pdf_log.py::test_a_soil_layer_stands_at_the_top_of_its_description`
does.

Then change the pattern. In the example, a colon is added to the signs of
`geotech_extract/borehole/pdf_log.py::_COUNT`: `(?P<sign>>=|=>|=|>)`
becomes `(?P<sign>>=|=>|=|>|:)`. The same signs stand again in
`geotech_extract/borehole/pdf_log.py::_SIGN_OF_A_COUNT`, which finds the
line of the next test: there `(?:>=|=>|=|>)` becomes `(?:>=|=>|=|>|:)`.
Run the test again, then `uv run pytest tests/borehole`. A pattern decides
for every line of every log: with the colon, a line `S: 3`, the third
sample, is read as a count too. Read "Be careful" at the top of the file
before you change it.

### 4. Check the form

Do [How to check the result](#how-to-check-the-result). For the example,
`gex compare` names record 4 alone:

```text
  records whose results differ: 4
  spt/pdf_pages.csv: 1 row in A, 1 in B; record 4, row 0, spt_results: '0' -> '2'; ...
```

## A type or a density word that is not listed

### 1. See which type was not read

The stage reads a record only if its `TypeDisplay` in the record index is
listed in `record_types`. Save this script as `record_types_not_read.py`:

```python
import json

import pandas as pd

WORKSPACE = "my-workspace"

# The record types that the stage read, as its statement gives them.
with open(f"{WORKSPACE}/results/statements/spt.json") as file:
    record_types = json.load(file)["parameters"]["borehole"]["record_types"]

# The records of the index of any other type, counted by type.
index = pd.read_csv(f"{WORKSPACE}/results/record_index.csv.gz")
not_read = index[~index["TypeDisplay"].isin(record_types)]
print(not_read.groupby(["Type", "TypeDisplay"]).size().to_string())
```

On the practice workspace it gives the CPT and dilatometer records, which
is right. Look for a type of borehole among your own lines:

```text
Type  TypeDisplay
DMT   Flat Plate Dilatometer (Includes SDMT)    2
SCP   Cone Penetration Test                     5
```

**A density word.** The stage reads the terms of density, such as dense
or very loose, in the soil descriptions of AGS files only. A description
whose word is not listed gives no density layer, so
`what_a_borehole_gave.py` counts fewer density layers than you expect.

### 2. Find where it is listed

`record_types` and `density_related_keywords` are settings under
`[parameters.borehole]`. A list in the `config.toml` of a workspace adds
to the list of `geotech_extract/resources/defaults.toml`, which every
workspace reads and git keeps. Try a type in your workspace first; put it
in the package's list once you know that NZGD uses it for boreholes. The
stage chooses its records by type in
`geotech_extract/borehole/run.py::mine_boreholes`.

The words that may stand before a density word, such as `very` and
`medium`, are not a setting: they are code,
`geotech_extract/borehole/ags_miner.py::DENSITY_MODIFIERS`. Their order
decides between two terms, so a change there can change many records.

### 3. Write the test first, then list it

[Keep a copy](#keep-a-copy) now. A list of your workspace has no test:
the statement of the stage keeps it. On the practice workspace, add these
lines at the end of `my-workspace/config.toml`:

```toml
[parameters.borehole]
record_types = ["Practice boring"]
```

For the package's list, in the folder of the repository, add a line to
`tests/test_parameters.py::test_borehole_parameters_come_from_the_packaged_defaults`,
`assert "<your type>" in borehole.record_types`, and see it fail. Then add
the type to the list. The test counts the types (5) and the words (38), so
change the count. For a density word, add a description and its terms to
the list above
`tests/borehole/test_density_words.py::test_the_density_words_of_a_soil_description_are_found`.
Then run `uv run pytest tests/borehole tests/test_parameters.py tests/test_config.py`.

### 4. Check the type

Do [How to check the result](#how-to-check-the-result). A setting changed,
so `gex build-db` refuses until you extract again. On your workspace,
`gex compare` names the records of the new type. On the practice
workspace, which has none, it names only the setting, in the statement of
the stage:

```text
  statements/spt.json: /parameters/borehole/record_types/5 (only in B): "Practice boring"
```

## A change in the reader of AGS files

`geotech_extract/files/ags_parser.py` reads an AGS file into its groups
for the stages `spt`, `dilatometer` and `velocity`;
`geotech_extract/files/ags.py` reads the groups it gives for those and for
`cpt`. Neither knows a heading. Change them only when a whole file, a
group, a row or a cell is read wrongly. Then run the tests of
`tests/files`, `tests/borehole`, `tests/cpt`, `tests/dilatometer` and
`tests/velocity`, extract every stage (`gex extract my-workspace`, without
`--only`), and compare all the results.

## How to check the result

1. Extract the stage again: `gex extract my-workspace --only spt`. After a
   change of the code, nothing asks you to: do it yourself.
2. Compare the results with the copy, the copy first:
   `gex compare my-workspace-before my-workspace`. The README says what
   each line means, in
   [Comparing two extractions](../../README.md#comparing-two-extractions-gex-compare).
3. Build again: `gex build-db my-workspace`, then `gex curate my-workspace`.
   In the line `as_extracted.db: Summary(...)`, `retired` must be 0.
4. Compare `curated.db`, then `as_extracted.db`, with the copy, with the
   script compare_databases.py of [step 8 of the column
   recipe](add-a-column-name-or-layout.md#8-check-the-sheet-its-columns-and-that-nothing-else-changed);
   and the reports with diff -rq.

**What must not change:** every record that you did not mean to change:
its result file, its rows of the reports of `results/spt/`, and its rows
in the databases. If another record is named, find out why before you go
on.

A change of what is stored is rule 8 of [AGENTS.md](../../AGENTS.md): a
decision of a person, an entry in [CHANGELOG.md](../../CHANGELOG.md), and
a proof, this comparison. Read [A change that is meant to change what is
stored](../changing-the-code.md#a-change-that-is-meant-to-change-what-is-stored)
and, before a hand-over, [Before you hand the databases
over](add-a-column-name-or-layout.md#before-you-hand-the-databases-over).

## If it refuses or goes wrong

### The stage was run with other settings

You see, at `gex build-db` after a change of a list in `config.toml`:

```text
Error: the stage spt was run with other settings than those of the configuration now (parameters.borehole.record_types): run `gex extract --only spt` to extract with these, or set them back
```

The cause: you did not extract again. What to do: run
`gex extract my-workspace --only spt`, then `gex build-db my-workspace`.

### A setting that is not known

You see:

```text
Error: my-workspace/config.toml: parameters.borehole.record_type is not a known parameter
```

The cause: a typing mistake. What to do: write the name as
`geotech_extract/resources/defaults.toml` writes it, here `record_types`.

### Other records changed, or tests were lost

Your heading, form or word is found where you did not mean it, or your
change lost tests. If `gex build-db` would retire ids, do not give the
option that its message names: read
[gex build-db would retire many ids](add-a-column-name-or-layout.md#gex-build-db-would-retire-many-ids).
Read the records that `gex compare` names, make your change narrower, add
a test case for what must not be read, and run the steps again.
