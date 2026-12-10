# Run a sync and a build

- **What this page is for:** it takes you through one update of the data.
  The sync brings the mirror up to date with NZGD. A build makes the
  databases from the mirror. Then you hand the databases over.
- **When you need it:** when the group needs data newer than the last
  build. You can practise the build first, on made-up records.
- **Before you start:** you need the package installed, as the page
  [Getting started](../getting-started.md) shows. You also need NZGD's API
  key (for the sync only), the workspace of the sync, and the workspace of
  the last build, with its `databases/as_extracted.db`. A build of all of
  NZGD needs about 15 GB of free disk.

Each command begins with `gex`. If your terminal does not find it, put
`uv run` before it, in the folder of the repository. The words of the
package are explained in the [glossary](../glossary.md).

> **Read this before you give any option.**
>
> - A build can begin a new registry of ids. Then every record and test
>   gets a new id, and the ids of every earlier database mean something
>   else. This is right only where no registry exists for the data yet, as
>   in the practice workspace. The real data of NZGD has a registry, at
>   `<root>/nzgd/state/id_registry.db`. If a build says that it is missing,
>   it is lost. Do not begin a new one: make it again from the last build,
>   as the section
>   [The registry of ids is missing](#the-registry-of-ids-is-missing-never-a-first-build-on-the-real-data)
>   shows. A command may answer that you must run `gex build-db` first, and
>   `gex build-db` then names the first build. Do not follow that path: read
>   the section. The option that begins a new registry is `--first-build`.
>   Never give it to a build that uses the registry of NZGD.
> - Every build in a workspace whose `config.toml` sets `root` adds its ids
>   to the one registry of all builds of NZGD. A build of only part of NZGD
>   (some types, some records, a test) must have a registry of its own. Set
>   it under `[source]` in that workspace's `config.toml`, before its first
>   build, for example `id_registry = "state/id_registry.db"` (a path from
>   the workspace). Its first build then begins that registry, with
>   `--first-build`. Without a registry of its own, the build is refused
>   because it would retire too many ids, and letting it through would
>   retire every other id of NZGD.
> - A build can retire many ids at once. A retired id is never given
>   again. The build is refused when it would retire more than one in
>   twenty of the ids of a kind, because the usual cause is a fault: a
>   stage of `gex extract` that stopped, a wrong folder of files, or a build
>   of only part of NZGD. Letting it through is right only when you know
>   that the tests are truly gone from NZGD. The option for it is
>   `--allow-mass-retirement`.
> - A sync run that stops at its plan names three options in its `Error:`
>   line. One of them carries out the plan as it is. Do not give any of
>   them before you read
>   [Recover a stopped sync](recover-a-stopped-sync.md).

## Practise first

The practice workspace holds eight made-up records, and its steps take
seconds. Make it as the page [Getting started](../getting-started.md)
shows. Then set `NEW` to its workspace, the folder that holds its
`config.toml`:

```bash
NEW=/path/to/the/practice/workspace
```

Then do steps 8 to 13 below. The practice workspace has no earlier build,
so in steps 8 and 10 it needs an option that the real data must never get:
those steps say which.

## Part 1: bring the mirror up to date

Part 1 needs the network and the API key.

1. Set two names in your terminal. `SYNC` is the folder of the sync's
   workspace. `RUNS` is the folder `nzgd/state/runs` under the folder that
   `root` names in `$SYNC/config.toml`.

```bash
SYNC=/path/to/the/sync/workspace
RUNS=/path/to/the/root/nzgd/state/runs
```

   Use the same workspace of the sync for every run. Its `config.toml`
   has `name = "nzgd"`, `root` and `types` under `[source]`. If a type
   leaves `types`, the plan sends every file of its records to the archive,
   and the run stops at its plan. If you
   have no workspace of the sync, make one with
   `gex init /path/to/the/sync/workspace --source nzgd`, and add the lines
   `root = "/path/to/the/root"` and `types = [...]` under `[source]` in its
   `config.toml`. Take the types from step 2.

2. Check `types` against the last run that ended as done. First see how
   each run ended. The first two lines of each report say it:

```bash
head -2 "$RUNS"/*/report.txt
```

   A run that went well says `ended as done` (the words may be split over
   two lines). Then see the types of each run:

```bash
grep -A1 "Listed records of each configured type" "$RUNS"/*/report.txt
```

   You see a line for each run, such as
   `Listed records of each configured type: DMT 1, RC 2, SCP 4.` The types
   in `$SYNC/config.toml` must be the types on the line of the last run
   that ended as done, and none may have 0 records.

3. Set the API key. It does not show on the screen, and it does not go
   into the history of your terminal. Never write it in a file.

```bash
read -rsp "NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

4. If you want to read the plan before anything moves (the first time you
   run the sync, or after a change to `config.toml`), make the plan only:

```bash
gex sync run "$SYNC" --plan-only
```

   It lists all of NZGD (about 90 minutes) and stops at the plan. Nothing
   in the mirror changes. It prints one line:
   `run <name>: a plan of <n> actions in <path>/plan.tsv; the report is <path>/report.txt`.
   Read the report and the plan. The report lists the safeguards that the
   plan trips, if any. This run is then ended: the next run lists NZGD
   again.

5. Run the sync:

```bash
gex sync run "$SYNC"
```

   It lists all of NZGD (about 90 minutes), makes the plan, fetches the new
   files, moves them into the mirror, and writes the catalog. While it
   works, it prints lines that begin with a time and `INFO`, and sometimes
   `WARNING` (for example `429; asking again in <n> s`, or
   `record <n> is held back`). If the run ends without a line that begins
   `Error:`, these lines are not faults. Keep the terminal open. If it
   closes, the run stops, and the next `gex sync run` takes it up where it
   stopped.

   When the run went well, its last line is
   `run <name>: <n> files fetched, <n> archived, <n> renamed; the report is <path>`.
   The line may also say `not done, for the next run:` and name files not
   fetched or records held back. These are not faults: the next run tries
   them again.

   If the last line begins `Error:`, the run stopped. Go to
   [Recover a stopped sync](recover-a-stopped-sync.md).

6. Read the start of the run's report. Put the name of the run in place of
   `<name>`:

```bash
head -3 "$RUNS/<name>/report.txt"
```

   It says `ended as done` (the words may be split over two lines).

## Part 2: build the databases

7. Make a new workspace for the build. Copy into it the configuration and
   the location assignments of the last build. A record keeps its place
   names from one build to the next because you copy
   `location_assignments.csv.gz`: the build only adds the new records to
   it. Keep the workspace of the last build as it is. Above all, keep its
   `databases/as_extracted.db`: it holds a copy of the registry of ids,
   from which a lost registry is made again.

```bash
LAST=/path/to/the/workspace/of/the/last/build
NEW=/path/to/the/new/workspace
mkdir "$NEW"
cp "$LAST/config.toml" "$LAST/location_assignments.csv.gz" "$NEW/"
gex init "$NEW"
```

   You see `Kept the existing configuration at <NEW>/config.toml`. Check
   that `root` in `$NEW/config.toml` is the same folder as `root` in
   `$SYNC/config.toml`. Each path in the file must be a full path, which
   begins with `/`: a relative path is read from the workspace, and the new
   workspace is in another place.

8. Make the record index:

```bash
gex index "$NEW"
```

   On the practice workspace only, which has no earlier build, the
   location assignments must be started afresh, from the boundary files.
   There, give this command instead:

```bash
gex index "$NEW" --new-location-assignments
```

   You see (practice workspace):

```text
Records with no place at all (1): [5]
Sampling model rasters...
Wrote <NEW>/results/record_index.csv.gz (8 rows).
Newly classified IDs appended to sidecar: 8
  IDs: [1, 2, 3, 4, 5, 6, 7, 8]
  of which fully unclassified: [4, 5]
NaN model-value counts:
model_gwl_westerhoff_2018_m         1
model_gwl_nlm_2025_m                1
model_gwl_nlm_2025_stddev_m         1
model_vs30_foster_2019_m_per_s      1
model_vs30_stddev_foster_2019_ln    1
```

   None of these lines is a fault:
   - `Records with no place at all`: the catalog gives these records
     (named by NZGD's id) neither a latitude and longitude nor Northings
     and Eastings. They stay in the index, with the place names
     `unclassified`.
   - `Records placed by their Northings/Eastings` (on the real data): the
     catalog gives 0 for the latitude and longitude of the records made
     since November 2024, so their place comes from their Northings and
     Eastings.
   - `Newly classified IDs appended to sidecar`: the "sidecar" is
     `location_assignments.csv.gz`. Records new since the last build got
     their place names. `fully unclassified` records are outside the
     boundary files, or have no place.
   - `NaN model-value counts`: for each model, how many records have no
     value (no place, or a place outside the model's map).

   On all of NZGD the index has about 220,000 rows, and the step takes
   about 2 minutes (December 2026).

9. Extract the results from the files of each record:

```bash
gex extract "$NEW"
```

   You see a progress bar for each part of each stage. On the real data
   the step takes about 2 hours. It also prints many lines that begin with
   a time and `WARNING` (such as `Cannot set gray non-stroke color`,
   `No diameter data found in` or
   `Data Validation extension is not supported`), and a few with
   `ERROR python_ags4`. They come from reading single files. They are not
   faults of the step.

   The step went well if it ended without a line that begins `Error:`, and
   each stage left its statement:

```bash
ls "$NEW/results/statements"
```

```text
cpt.json  dilatometer.json  index.json  spt.json  velocity.json
```

10. Build the as-extracted database and the site context:

```bash
gex build-db "$NEW"
```

   On the real data the build reads the registry of ids at
   `<root>/nzgd/state/id_registry.db`, and adds the new ids to it. The
   practice workspace has no registry yet: it needs a new one, of its own,
   in its `state/` folder. There only, give this command instead:

```bash
gex build-db "$NEW" --first-build
```

   You see (practice workspace):

```text
as_extracted.db: Summary(records=4, soundings=2, boreholes=2, profiles=0, dilatometers=0, findings=10, retired=0, tests_without_a_depth=0, layers_without_a_top=0)
site_context.db: {'record_place_name': 3, 'model': 5, 'record_model_value': 20}
```

   `retired` counts the ids of the last build that this build no longer
   holds, for example of files that left NZGD. A few are normal. The two
   numbers after it count the SPT tests left out because their file gives
   them no depth, and the soil layers left out because their log gives
   them no top. None of these is a fault. On the real data the step takes
   about 15 minutes.

11. Make the curated database:

```bash
gex curate "$NEW"
```

   You see (practice workspace):

```text
quality filter: 0 soundings rejected, 0 records left with nothing, 0 pore pressures held empty
within records: 0 soundings folded
cpt records merged: 1 for identical readings, 0 for near-identical
borehole records merged: 0 for identical readings, 0 for near-identical
boreholes: 0 readings folded into the one borehole of their record; 0 with tests that lie apart
curated.db: 4 records, 1 soundings, 2 boreholes, 0 profiles, 0 dilatometer tests
```

   The words `rejected`, `held empty`, `folded` and `merged` are decisions
   of curation, not faults. The glossary explains each:
   [rejected](../glossary.md#rejected),
   [emptied channel](../glossary.md#emptied-channel),
   [folded copy](../glossary.md#folded-copy),
   [merged record](../glossary.md#merged-record). On the real data the
   step takes about 11 minutes.

12. If you want one file to hand over, put the curated database and the
    site context together:

```bash
gex combine "$NEW"
```

   You see `combined.db: <n> rows` (117 on the practice workspace).
   `gex combine` never writes over a combined file. If `combined.db` is
   already there, move it away first.

13. If you want them, make the summary and the Vs30 estimates:

```bash
gex summary "$NEW"
gex vs30 "$NEW"
gex combine "$NEW" --with-vs30
```

   You see `record_summary.csv: 8 records` on the practice workspace; then
   the counts of the Vs30 estimates, which end
   `vs30_estimates.db: 3 tests; ...`; then
   `combined_with_vs30.db: 166 rows`. On the practice workspace no test
   has an estimate: its tests are too shallow, so each is `not eligible`.
   This is not a fault. The Vs30 estimates are not part of the published
   database.

## How to check the result

1. No step ended with a line that begins `Error:`.
2. The folder of the databases holds the three files of the build:

```bash
ls "$NEW/databases"
```

   You see `as_extracted.db`, `curated.db` and `site_context.db`, and the
   files of steps 12 and 13 if you made them.

3. Count the records and tests of the new build and of the last build.
   Save these lines as a file `counts.py`, put your two folders in it, and
   run it in the folder of the repository with `uv run python counts.py`.

```python
from geotech_extract import read

last = "/path/to/the/workspace/of/the/last/build/databases"
new = "/path/to/the/new/workspace/databases"
for databases in [last, new]:
    con = read.open_database(databases + "/curated.db", databases + "/site_context.db")
    for table in ["record", "cpt", "borehole", "velocity_profile", "dilatometer"]:
        count = con.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        print(databases, table, count)
    con.close()
```

   Each count of the new build should be close to the last build's: a few
   more for new records of NZGD, a few fewer for files that left it. A
   large fall is a fault: read again what each step printed.
   `read.open_database` also checks that `curated.db` and
   `site_context.db` are of one build: if they are not, it stops and says
   so.

## What to hand over, and what never leaves the group

Hand over, from `$NEW/databases/`:

- `curated.db` and `site_context.db`, together; or `combined.db`, which
  holds both in one file. This is the data to use. Each file describes
  itself in its tables `data_dictionary`, `vocabulary` and `build_info`.
- If asked: `$NEW/reports/record_summary.csv`, with one row for each record
  of the catalog.
- If asked: the Vs30 estimates (`vs30_estimates.db`, or
  `combined_with_vs30.db`). Say that they are not part of the published
  database.
- To people who used the old single database: the page
  [Moving from the old database](../migrating-from-the-old-shape.md).
- Only to a person who wants to check a decision of curation, and say so:
  `as_extracted.db` and the files of `$NEW/reports/curation/`. They are
  not the data to use.

Never hand over these. They never leave the group:

- The sync's folder, `<root>/nzgd/`. The mirror and the archive hold
  NZGD's files, and the reports among them hold personal data. The store
  and the catalog are the sync's own records.
- The registry of ids, `<root>/nzgd/state/id_registry.db`. It is not data.
  Every later build needs it, to give each record and test the same id
  again.
- The `results/` folder of a workspace. The databases are made from it;
  it is not the data.
- The API key. It goes in no file and no message.

Never delete, move or replace these:

- the registry of ids, `<root>/nzgd/state/id_registry.db`;
- the sync's store, `<root>/nzgd/state/sync.sqlite`: it knows each file of
  the mirror and the archive;
- the archive, `<root>/nzgd/archive/`: it holds the files that NZGD no
  longer has;
- the `databases/as_extracted.db` of the last build: it holds the copy
  from which a lost registry is made again.

## If it refuses

A refused step ends with one line that begins `Error:`. It changes
nothing. Read the line before you add an option. For a sync run that
stopped, read [Recover a stopped sync](recover-a-stopped-sync.md): it has
every stop of the sync.

### The registry of ids is missing: never a first build on the real data

`gex build-db` says:
`no registry of ids is at <path>: a build would number every record and reading afresh, ...`.
The line ends by naming two commands: one for the first build ever, and
`gex restore-registry`. On the real data the first is wrong. Do this:

1. Check `root` in `$NEW/config.toml`. A wrong `root` finds no registry.
   If it was wrong, mend it, and run `gex build-db "$NEW"` again.
2. If `root` is right, the registry is lost. Make it again from the copy
   in the `as_extracted.db` of the last build. Give the workspace of the
   last build, `$LAST`, not the new one:

```bash
gex restore-registry "$LAST"
```

   You see `<path>: made again from as_extracted.db`. The path must be
   `<root>/nzgd/state/id_registry.db`.

3. Run `gex build-db "$NEW"` again.

Use the LAST build made with the registry. The database of an older build
lacks the ids given since, and a build would then give them a second
time. If the workspace of the last build is gone but you have its
`as_extracted.db`, first copy that file into `$NEW/databases/`, then run
`gex restore-registry "$NEW"`.

If you give the new workspace instead, before its first build,
`gex restore-registry` answers
`the as-extracted database not found at <path>; run gex build-db first`.
Do not run `gex build-db` then: in a workspace with no registry and no
database, it names the first build, and you are back at the start. Give
`$LAST`, as in step 2.

### Every other refusal

| Step | You see (after `Error:`) | Usual cause | What to do |
| --- | --- | --- | --- |
| `gex index` | `there are no location assignments at <path>` | A new workspace, without the file of the last build. | Copy `location_assignments.csv.gz` from `$LAST` (step 7). On the practice workspace only, give `--new-location-assignments`. |
| `gex index` | `--new-location-assignments was given, but there are already location assignments at <path>` | The option was given a second time. | Leave the option out. |
| `gex index` | `there is no catalog of the source at <path>, where source.root puts it` | `root` is wrong, or no sync has run under it. | Mend `root`. |
| `gex index` | `<setting> names <path>, which does not exist` | A file named under `[context]` was moved. | Mend the path in `config.toml`. |
| `gex index`, `gex extract` | `the lock <root>/nzgd/state/lock cannot be held shared now: it is held by gex sync run ...` | A sync run works now. | Wait until it ends, then run the step again. |
| `gex index`, `gex extract` | `run <name> of the sync of <path> has not ended and is at phase apply: ... the mirror half applied` | A sync run stopped while it moved files into the mirror. | Run `gex sync run "$SYNC"`. It finishes the run, with no key and no network. Then run the step again. |
| `gex extract` | `there is no mirror of the source at <path>` | `root` is wrong. | Mend `root`. |
| `gex extract` | `no record of the index has a folder of source files in <path>` | The folder of the files is wrong. | Mend `root`, or `files_dir`. |
| any step | `the record index not found at <path>; run gex index first` (or another file, and another step) | A step was left out. | Run the step that the words name. |
| `gex build-db` | `there is no statement of what the results of <stages> were made from` | A stage of `gex extract` stopped before it ended. | Run the command that the words name, such as `gex extract "$NEW" --only cpt`. |
| `gex build-db` | `the results of <stages> were extracted from another record index` | `gex index` was run again after `gex extract`. | Run the command that the words name. |
| `gex build-db` | `<stages> was run with other settings than those of the configuration now` | `config.toml` changed after `gex extract`. | Run the command that the words name, or set the settings back. |
| `gex build-db` | `the raster of context.models.<model> is not the file that gex index sampled` | A model raster changed after `gex index`. | Run `gex index`, then `gex extract`. |
| `gex build-db` | `no registry of ids is at <path>` | The registry is lost, or `root` is wrong. | See [the section above](#the-registry-of-ids-is-missing-never-a-first-build-on-the-real-data). |
| `gex build-db` | `a database is at <path> and no registry of ids at <path>` | The registry is lost. | `gex restore-registry` in the workspace of the last build, as in the section above. |
| `gex build-db` | `a registry of ids is at <path>: this is not the first build.` | The option for a first build was given where a registry exists. | Leave the option out. |
| `gex build-db` | `the registry of ids at <path> is behind the database at <path>` | An older copy of the registry was put back. | Move that registry file aside (do not delete it). Then `gex restore-registry` in the workspace of the last build. |
| `gex build-db` | `... Nothing safe can be advised ...`, or words that the registry and the databases have to be looked at by hand | The registry and the database disagree about ids. | Stop. Do not build. Read the README's section [Ids](../../README.md#ids). |
| `gex build-db` | `this build would retire <n> of the <n> ids of kind <kind> that the last build held, more than 5%` | A stage of `gex extract` stopped or was cut short, the folder of the files is wrong, or the mirror is half applied. Or this is a build of only part of NZGD, with the registry of NZGD. | Find the cause, mend it, and build again. A build of part of NZGD needs a registry of its own (see the box at the top). Let the build through only if the tests are truly gone from NZGD (see the box at the top). |
| `gex build-db`, `gex restore-registry` | `a registry of ids is at <path>, in this workspace, but its builds now number with the registry at <path>` | The workspace was copied with its own `state/` folder. | Move `state/id_registry.db` out of the workspace, as the words say. |
| `gex build-db`, `gex restore-registry` | `the lock <path>/id_registry.lock cannot be held exclusively now: it is held by ...` | Another build uses the registry now. | Wait until it ends. |
| `gex restore-registry` | `the as-extracted database not found at <path>; run gex build-db first` | You gave a workspace with no build, such as the new one. | Do not run `gex build-db` there. Give the workspace of the last build: see [the section above](#the-registry-of-ids-is-missing-never-a-first-build-on-the-real-data). |
| `gex restore-registry` | `a registry of ids is already at <path>; a registry is never written over` | The registry is there. | Nothing to make again. |
| `gex curate` | `the as-extracted database not found at <path>; run gex build-db first` | `gex build-db` was not run, or was refused. | Run `gex build-db`. |
| `gex combine` | `<path>/combined.db is already there; a combined file is made new` | `gex combine` was run before in this workspace. | Move the old file away, or give another name with `--output`. |
| `gex combine "$NEW" --with-vs30` | `<path> holds the Vs30 estimates of the build <id> and <path> is of the build <id>`, or `the Vs30 estimates of <path> were made from another curation` | `gex build-db` or `gex curate` was run again after `gex vs30`. | Run `gex vs30` again. |
| `gex summary` | `<path> is not the record index that <path> was built from` | `gex index` was run again after the build. | Run `gex extract`, `gex build-db` and `gex curate` again. |

## Where the code is

- The steps of a build: `geotech_extract/pipeline.py::build_index`,
  `geotech_extract/pipeline.py::extract`,
  `geotech_extract/pipeline.py::build_databases`,
  `geotech_extract/pipeline.py::curate`.
- What `gex index` prints:
  `geotech_extract/context/record_index.py::build_record_index`.
- The refusals of a build that cannot give ids:
  `geotech_extract/db/assemble.py::refuse_to_number`. Where the registry is
  found: `geotech_extract/registry_place.py::checked_registry`.
- Making the registry again: `geotech_extract/pipeline.py::restore_registry`.
- The options of each command, and their help: `geotech_extract/cli.py`,
  such as `geotech_extract/cli.py::build_db`.
- The sync: `geotech_extract/sync/run.py::run`. The page
  [How the package works](../how-it-works.md) follows the data through
  each step.
