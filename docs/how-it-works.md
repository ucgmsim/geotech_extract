# How the package works

- **What this page is for:** it follows the data from NZGD to the
  databases, one step at a time. For each step it gives the command, what
  the step reads, what it writes and where, and the file of the package
  where the work starts.
- **When you need it:** when you want to know which step made a file,
  where a thing is kept, or which file of the package to open.
- **Before you start:** nothing. The [glossary](glossary.md) explains the
  words.

A pointer such as `geotech_extract/pipeline.py::build_index` names a file
of the package and a function (or class, or constant) in it. Open the file
and search for the name.

## The path of the data

```text
NZGD: its API (the list of records) and its file store (the files)
   |
   |  gex sync run
   v
<root>/nzgd/            mirror/ (the files), state/investigation_catalog.csv.gz (the catalog)
   |
   |  gex index
   v
<workspace>/results/    record_index.csv.gz (one row for each record)
   |
   |  gex extract
   v
<workspace>/results/    traces, values, boreholes, profiles, dilatometer tests; statements/
   |
   |  gex build-db
   v
<workspace>/databases/  as_extracted.db and site_context.db
                        (and new ids in the registry of ids, in state/ of the
                        workspace, or in <root>/nzgd/state/)
   |
   |  gex curate
   v
<workspace>/databases/  curated.db                     <workspace>/reports/curation/
   |
   |  gex combine, gex summary, gex vs30 (each optional)
   v
<workspace>/databases/  combined.db, vs30_estimates.db  <workspace>/reports/record_summary.csv
```

The data live in two places:

- **The sync's folder**, `<root>/nzgd/`. There is one such folder for
  NZGD, and every build of NZGD's data reads it. `root` is set under
  `[source]` in `config.toml`.
- **A workspace**, a folder you choose. It holds the configuration, the
  results, the databases and the reports of a build. When you run a step
  again, it replaces what it wrote before in that workspace. Not so for
  three things. `gex combine` refuses to write over a combined file: move
  the old one away first. `location_assignments.csv.gz` and the registry
  of ids are kept, and only added to.

A workspace does not need the sync. The practice workspace has no sync:
its `[source]` names a catalog file (`investigation_catalog`), and its
files are in the workspace's own `files/` folder, one folder for each
record. The command
`uv run python -m tests.synthetic_workspace <folder>`, in the folder of
the repository, makes it (see [Getting started](getting-started.md)). Its
nine made-up records hold files of every kind that the package reads: two
CPT records with the same sounding, a borehole with an AGS file and one
with a PDF log, a seismic CPT with a velocity profile only, two
dilatometer tests, and a CPT record whose sheet gives no trace. One record
has no files. Five records hold a velocity profile.

**The practice data folder.** The sync has a practice folder of its own,
which is not the practice workspace. The command
python -m tests.sync.practice make <folder> --state <state>, in the
folder of the repository, makes a practice sync: a workspace and a data
folder `<root>/nzgd/`, made by real runs of the sync on a made-up NZGD
that is part of the tests (`tests/sync/states.py`). The state says how the
sync stands: done, stopped at its plan, in its fetch or in its apply. The data
folder holds the file practice-folder.txt, beside `state/`. `gex sync run`
and `gex sync verify` never read the API key for such a folder: they are
refused there, before they read it
(`geotech_extract/sync/common.py::read_key`), and
python -m tests.sync.practice run gives their runs against the made-up
NZGD. `gex sync status` and `gex sync run --abandon` work on it as on the
real data. Its files are made-up bytes, which no step of a build can read:
it practises the sync, and the practice workspace practises a build. The
two recipes of the sync begin with how to use it.

The steps from `gex index` to `gex curate` make one
[build](glossary.md#build): the databases of one build share one build id.
`gex combine`, `gex summary` and `gex vs30` are optional steps after a
build. The README lists the commands in order, in its section
[Usage](../README.md#usage).

## 1. The sync copies NZGD: `gex sync run`

- **Reads:** NZGD's API (every record, with its files) and NZGD's file
  store (the files). The API key comes from the environment variable
  `NZGD_API_KEY`. Under `[source]`, the configuration names the source
  `nzgd` and gives `root` and `types`.
- **Writes**, under `<root>/nzgd/`:
  - `mirror/<NZGD id>/`: the files of each record, in a folder named by
    NZGD's id of the record.
  - `archive/<run>/`: the files the run took out of the mirror, and
    `manifest.tsv`.
  - `staging/`: the files fetched, before they join the mirror.
  - `state/sync.sqlite`: the store, which knows each record, file and run.
  - `state/investigation_catalog.csv.gz`: the catalog.
  - `state/runs/<run>/`: the plan (`plan.tsv`), the report
    (`report.txt`) and the log (`run.log`) of each run.
- **Code:** start at `geotech_extract/sync/run.py::run`. The text at the
  top of that file lists the phases in order, with the function of each: the
  listing (`geotech_extract/sync/listing.py::list_all`), the comparison
  (`geotech_extract/sync/compare.py::compare`), the safeguards
  (`geotech_extract/sync/plan.py::findings`), the fetch
  (`geotech_extract/sync/fetch.py::fetch_all`), the apply
  (`geotech_extract/sync/apply_run.py::apply_run`) and the catalog
  (`geotech_extract/sync/catalog.py::write_catalog`).
  NZGD's API is asked by `geotech_extract/sync/client.py::NzgdApi`, and
  one record of its answer is read by
  `geotech_extract/sync/listing.py::parse_record`.

`gex sync verify` checks the files of the mirror against NZGD's file
store. It changes
nothing in the mirror, the archive or `staging/`. Its report and its log
are in `state/runs/<verify>/`. Code:
`geotech_extract/sync/verify.py::verify`.

`gex sync status` says how the sync stands: the newest run, whether it
ended, stopped or was interrupted and why, what the next `gex sync run`
will do with it, and whether a person must look first. It reads the store
and `config.toml`, asks NZGD nothing, needs no key and never changes the
store; with `--json`, it gives the same to a program. Code:
`geotech_extract/sync/status.py::read_status`.

The README explains the sync in its section
[Keeping a mirror of NZGD](../README.md#keeping-a-mirror-of-nzgd).
The page [How the sync works](how-the-sync-works.md) tells each phase, the
store and the safeguards in full, and why they work as they do.

## 2. A workspace: `gex init`

- **Reads:** nothing.
- **Writes:** the workspace folder, with `config.toml` (a starter
  configuration, if there is none) and the folders `files/`, `results/`,
  `databases/`, `reports/` and `logs/`. The commands of this version write
  nothing in `logs/`.
- **Code:** `geotech_extract/cli.py::init` and
  `geotech_extract/workspace.py::Workspace`. Where each later step puts
  its files in a workspace is in `geotech_extract/pipeline.py::Layout`.

## 3. The record index: `gex index`

- **Reads:** the catalog; the boundary files and the four model rasters
  named under `[context]` and `[context.models]`; and
  `location_assignments.csv.gz` in the workspace, if it is there.
- **Writes:** `results/record_index.csv.gz` (one row for each record of
  the catalog, with its place names and model values),
  `results/statements/index.json`, and `location_assignments.csv.gz`.
- **Code:** `geotech_extract/pipeline.py::build_index`, then
  `geotech_extract/context/record_index.py::build_record_index`.

A new workspace has no `location_assignments.csv.gz`, and `gex index`
stops and says so. For the real data, copy the file from the workspace of
the last build. Only for a first build, or for the practice workspace,
give `gex index` the option `--new-location-assignments`: it gives every
record its place names anew, from the boundary files.

`gex index` prints the records that have no place, by NZGD's id. This is
not an error of the run: the catalog gives these records no place. They
stay in the index, with the place names `unclassified`.

## 4. The results: `gex extract`

- **Reads:** the record index, the files of each record (the folder that
  `files_dir` names; else, where `root` is set, the mirror; else the
  workspace's `files/`), and the settings under `[parameters]`.
- **Writes:** the files below under `results/`, and a statement for each
  stage in `results/statements/<stage>.json`.
- **Code:** `geotech_extract/pipeline.py::extract`, which runs the four
  stages in order. `geotech_extract/pipeline.py::_extract_kind` calls
  each stage with the places of its files.

| Stage | Records it reads | What it writes under `results/` | Code: start here |
| --- | --- | --- | --- |
| `cpt` | records of type `SCP`: their workbooks and text files, and their AGS files where no other file gives a trace | `cpt_trace/` (one file of traces for each record), `failed_cpt_trace/`, `cpt_sheets.csv` (each sheet, and what it gave), `supplemental_values/` (four files of the supplemental values) | `geotech_extract/cpt/run.py::extract_cpt_soundings` |
| `spt` | records whose `TypeDisplay` is listed in `record_types` under `[parameters.borehole]`: one AGS file and every PDF log | `spt/records/` (`ags/<NZGD id>.json` and `pdf/<NZGD id>.json`: what the AGS file and the PDF logs of each record give; and the mark `complete`), `spt/ags_groundwater_readings.csv`, `spt/ags_spt_increments.csv`, `spt/pdf_pages.csv`, `spt/ags_log.csv`, `spt/ags_warnings/` | `geotech_extract/borehole/run.py::mine_boreholes` |
| `velocity` | the spreadsheets and text files of every record, and the AGS file of a dilatometer record whose spreadsheets give no profile | `velocity/velocity_columns.csv` (each velocity column, and the decision), `velocity/velocity_measurements.csv` | `geotech_extract/velocity/run.py::extract_velocity_profiles` |
| `dilatometer` | records of type `DMT`: their workbooks, and their AGS file where no workbook gives a test | `dilatometer/` (the tests, their readings, their findings, what the tables report, and each sheet looked at) | `geotech_extract/dilatometer/run.py::extract_dilatometer_tests` |

`gex extract --only spt` runs one stage. The README says how each stage
reads its files, in its section [Usage](../README.md#usage).
`gex extract --record <NZGD id> --to <folder>` extracts only that record,
into a folder of its own and never into the workspace's `results/`: see
[chosen records](glossary.md#chosen-records)
(`geotech_extract/pipeline.py::extract_chosen_records`).

## 5. The databases of a build: `gex build-db`

- **Reads:** the record index, the results and their statements, the
  rasters (to check that they are the files `gex index` read), and the
  registry of ids.
- **Writes:** `databases/as_extracted.db` (every reading of every file),
  `databases/site_context.db` (the place names and model values of each
  record), and the new ids in the registry of ids.
- **Code:** `geotech_extract/pipeline.py::build_databases`, then
  `geotech_extract/db/assemble.py::build` and
  `geotech_extract/db/site_context.py::build`. The registry of ids is
  `geotech_extract/db/registry.py::Registry`, and
  `geotech_extract/source_places.py::id_registry` finds where it is. Every
  table and column of the databases is declared once, in
  `geotech_extract/db/shape.py`; those of the Vs30 estimates are in
  `geotech_extract/vs30/shape.py`.

`gex build-db` is refused if the results do not all come from the same
record index, source files and settings: for example, a stage that stopped
and left no statement. The words of the refusal name the command to run.

The registry of ids is in one of three places: the file that `id_registry`
under `[source]` names; or `<root>/nzgd/state/id_registry.db` when
`[source]` sets `root`; or else `state/id_registry.db` in the workspace.
Every build needs the registry of the build before it. Read
[first build](glossary.md#first-build) before you start a new registry.

## 6. Curation: `gex curate`

- **Reads:** `databases/as_extracted.db`, and the settings under
  `[parameters.curation]`.
- **Writes:** `databases/curated.db` (one row for each physical test), and
  the reports in `reports/curation/`: `value_conflicts.csv`,
  `not_merged.csv`, `borehole_readings_apart.csv` and two files
  `near_identical_calibration_*.csv`.
- **Code:** `geotech_extract/pipeline.py::curate`, then
  `geotech_extract/curate/run.py::curate`. The text at the top of
  `geotech_extract/curate/run.py` lists the passes in order. Which record
  stands is chosen by `geotech_extract/curate/survivor.py::choose`. The
  supplemental values of a sounding are chosen again in
  `geotech_extract/curate/values.py`.

`as_extracted.db` is not changed. The README lists what curation decides,
in its section [What curation decides](../README.md#what-curation-decides).

## 7. The optional steps

| Command | Reads | Writes | Code |
| --- | --- | --- | --- |
| `gex combine` | `curated.db`, `site_context.db` | `databases/combined.db`: the two in one file | `geotech_extract/curate/combine.py::combine` |
| `gex summary` | the record index, `curated.db`, `site_context.db` | `reports/record_summary.csv`: one row for each record of the catalog | `geotech_extract/summary.py::write_summary` |
| `gex vs30` | `curated.db`, `site_context.db` | `databases/vs30_estimates.db`: not part of the published database | `geotech_extract/vs30/run.py::run` |
| `gex combine --with-vs30` | `curated.db`, `site_context.db`, `vs30_estimates.db` | `databases/combined_with_vs30.db` | `geotech_extract/curate/combine.py::combine` |

`gex restore-registry` makes the registry of ids again from the copy in
`databases/as_extracted.db`, when the registry was lost. Run it in the
workspace of the last build, or first copy that build's
`databases/as_extracted.db` into the workspace: the database of an older
build lacks the ids given since. Where that file is lost too, a copy of the
build's `curated.db` under that name serves. Code:
`geotech_extract/pipeline.py::restore_registry`.

To read the databases from Python, use `geotech_extract/read.py`: start
at `geotech_extract/read.py::open_database`. The README shows how, in its
section [Reading the databases](../README.md#reading-the-databases).

## Where each thing is kept

| Thing | Where | Made by | Read by |
| --- | --- | --- | --- |
| The mirror: the files of NZGD | `<root>/nzgd/mirror/<NZGD id>/` | `gex sync run` | `gex extract` |
| The archive | `<root>/nzgd/archive/<run>/` | `gex sync run` | a person |
| Staging | `<root>/nzgd/staging/` | `gex sync run` | `gex sync run` |
| The store of the sync | `<root>/nzgd/state/sync.sqlite` | `gex sync run`, `gex sync verify` | `gex sync run`, `gex sync verify`, `gex sync status`, `gex index`, `gex extract` |
| The plan, report and log of a run | `<root>/nzgd/state/runs/<run>/` | `gex sync run`, `gex sync verify` | a person |
| The catalog | `<root>/nzgd/state/investigation_catalog.csv.gz`, or the file `investigation_catalog` names | `gex sync run` | `gex index` |
| The registry of ids | `<root>/nzgd/state/id_registry.db`, or `state/id_registry.db` in the workspace, or the file `id_registry` names | `gex build-db`, `gex restore-registry` | `gex build-db` |
| The configuration | `config.toml` in the workspace | `gex init`, then you | every command |
| The location assignments | `location_assignments.csv.gz` in the workspace | `gex index` | `gex index` |
| The record index | `results/record_index.csv.gz` | `gex index` | `gex extract`, `gex build-db`, `gex summary` |
| The results | `results/` | `gex extract` | `gex build-db` |
| The statements | `results/statements/` | `gex index`, `gex extract` | `gex extract`, `gex build-db` |
| The as-extracted database | `databases/as_extracted.db` | `gex build-db` | `gex curate`, `gex restore-registry`, a person who checks a decision |
| The site context | `databases/site_context.db` | `gex build-db` | the optional steps, a person |
| The curated database | `databases/curated.db` | `gex curate` | a person, the optional steps |
| The combined database | `databases/combined.db` | `gex combine` | a person |
| The Vs30 estimates | `databases/vs30_estimates.db` | `gex vs30` | `gex combine --with-vs30`, a person |
| The reports of curation | `reports/curation/` | `gex curate` | a person |
| The summary | `reports/record_summary.csv` | `gex summary` | a person |

Which of these to hand to a researcher is in
[Run a sync and a build](tasks/run-a-sync-and-a-build.md).

## The folders of the package

| Folder or file | What it is for |
| --- | --- |
| `geotech_extract/cli.py` | The `gex` command: one function for each command and its options. |
| `geotech_extract/pipeline.py` | The steps of a build, and where each step puts its files. |
| `geotech_extract/sync/` | The sync: `gex sync run`, `gex sync verify` and `gex sync status`. |
| `geotech_extract/context/` | The record index: place names and model values. |
| `geotech_extract/cpt/` | The `cpt` stage: traces and their supplemental values. |
| `geotech_extract/borehole/` | The `spt` stage: boreholes from AGS files and PDF logs. |
| `geotech_extract/velocity/` | The `velocity` stage. |
| `geotech_extract/dilatometer/` | The `dilatometer` stage. |
| `geotech_extract/files/` | Reading the files that several stages read: sheets and AGS files. |
| `geotech_extract/db/` | The tables of the databases, `gex build-db` and the registry of ids. |
| `geotech_extract/curate/` | Curation, and `gex combine`. |
| `geotech_extract/vs30/` | The Vs30 estimates. |
| `geotech_extract/read.py` | Reading the databases from Python. |
| `geotech_extract/statements.py` | The statements of the steps. |
| `geotech_extract/summary.py` | `gex summary`. |
| `geotech_extract/config.py` and `geotech_extract/parameters.py` | Reading `config.toml` and the settings. |
| `geotech_extract/workspace.py` | The folders of a workspace, and its lock. |
| `geotech_extract/source_places.py` | Where a workspace finds its source: its files, its catalog and the registry of ids. |
| `geotech_extract/registry_place.py` | The registry of ids at its place: what may be there, and its lock. |
| `geotech_extract/result_files.py` | What the stages write in their results, where `gex build-db` and `gex compare` read it. |
| `geotech_extract/catalog_columns.py` | The fields of a record that the catalog keeps. |
| `geotech_extract/sounding_names.py` | How the names of soundings and boreholes are compared. |
| `geotech_extract/credentials.py` | Secrets, such as the API key: read from the environment, and kept out of logs. |
| The other files at the top of `geotech_extract/` | Rules that several steps share: cells, errors, what a step refuses of its inputs, writing files, locks, logs, processes, the commit of the package, SQL and times. The first line of each file says what it is for. |
| `geotech_extract/resources/defaults.toml` | The default settings, with a comment on each. |
| `tests/` | The tests. `tests/synthetic_workspace.py::make_practice` makes the practice workspace. |

## To answer a question, open this file

| Question | Open |
| --- | --- |
| Why did a sheet give no trace? | `results/cpt_sheets.csv`, column `reason`. Code: `geotech_extract/cpt/tables.py::find_table`. |
| Which headers of a CPT table are known? | `column_name_combinations` in `geotech_extract/resources/defaults.toml`. |
| Which labels of a supplemental value are known? | `geotech_extract/cpt/supplemental_labels.py::LABELS`. |
| How is a supplemental value of a sounding read? | `geotech_extract/cpt/supplemental.py::read_sheet`. |
| How is one value chosen among the findings of a record? | `geotech_extract/cpt/supplemental_choice.py::choose`. |
| Where did a supplemental value come from (a groundwater level, a predrill depth, a hammer efficiency)? | The tables `value_source` and `finding` of the database. |
| Where did the readings of a trace come from? | `cpt.source_file`, `cpt.source_sheet` and the table `cpt_trace_source`. |
| Where did the SPT tests of a borehole, or a velocity profile, come from? | `borehole.spt_source_file`; `velocity_profile.source_file` and `velocity_profile.source_column`. |
| How is a borehole's groundwater level chosen? | `results/spt/ags_groundwater_readings.csv`. Code: `geotech_extract/borehole/groundwater.py::groundwater_level`. |
| How is an SPT test read from its blows by increment? | `results/spt/ags_spt_increments.csv`. Code: `geotech_extract/borehole/increments.py`. |
| How is a PDF log read? | `results/spt/pdf_pages.csv`. Code: `geotech_extract/borehole/pdf_log.py`. |
| Why were two records merged, or not merged? | The table `merged_record`, and `reports/curation/not_merged.csv`. Code: `geotech_extract/curate/identical.py::merge` and `geotech_extract/curate/near.py::merge`. |
| Which record stands for a test? | `geotech_extract/curate/survivor.py::choose`. |
| What does a column of a database mean? | The table `data_dictionary` of the database. Code: `geotech_extract/db/shape.py`, and `geotech_extract/vs30/shape.py` for the Vs30 estimates. |
| Which ids did a build give, and which did it retire? | The tables `id_registry` and `retired_id`. Code: `geotech_extract/db/registry.py::Registry`. |
| How does the sync read a record of NZGD's API? | `geotech_extract/sync/listing.py::parse_record`, and the fields in `geotech_extract/catalog_columns.py::CATALOG_FIELDS`. |
| Why did a run of the sync stop? | `gex sync status`, its line `Why:`; then `report.txt` in the folder of the run. Code of the safeguards: `geotech_extract/sync/plan.py::findings`. |
| Did my change alter a result? | `gex compare`, given a copy of `results/` kept before the change and the workspace after it: step 8 of [Add a column name or a layout](tasks/add-a-column-name-or-layout.md). Code: `geotech_extract/compare_outputs.py::compare_results`. |
| Did my change alter a database? Did my build keep every id? | `gex compare`, given a database kept before the change and the same database after it; with `--ids-only`, the `as_extracted.db` of the last build and of the new one: step 8 of [Add a column name or a layout](tasks/add-a-column-name-or-layout.md), and check 4 of [Run a sync and a build](tasks/run-a-sync-and-a-build.md#how-to-check-the-result). Code: `geotech_extract/compare_outputs.py::compare_databases`. |
