# Getting started

- **What this page is for:** it shows how to install the package, how to
  make the practice workspace of made-up records with one command, and how
  to build it. It also lists the files you must never delete.
- **When you need it:** before you use the package for the first time.
- **Before you start:** a computer with Linux or macOS, and the programs
  git and uv.

## 1. Install the package

To build the databases, or to change the code, you work from a copy of the
repository. To only read databases that the group gave you, install a
release instead, as the start of the [README](../README.md) says.
The package needs Python 3.12 or later; uv gets it for you if your computer
does not have it. Get a copy of the repository, go into its folder, and make
its environment. If someone gave you a copy of the repository, skip the
first two lines and go into its folder:

```bash
git clone https://github.com/ucgmsim/geotech_extract.git
cd geotech_extract
uv sync --all-extras --dev
```

The last command makes the folder `.venv` in the repository. It holds the
package, the libraries it needs, and the tools of the tests. Always give
uv sync the option --all-extras: it brings pytest and the libraries that
`gex index` needs to read maps, and a plain uv sync takes them out of
`.venv` again. Run it again each time the code changes, such as after
git pull: the version that `gex --version` prints, and that each database
stores, is fixed when it runs.

The command installs the version of each library that the lock file of
the repository names ([uv.lock](../uv.lock)), so that two people at the
same commit build with the same libraries. An install with pip, such as
the one at [the start of the README](../README.md) for people who only read
a database, takes the newest version of each library. A newer library can
read a value from a file in another way, so build only from a clone.

Then check that the `gex` command runs. Run it through uv, from the folder
of the repository:

```bash
uv run gex --version
```

It prints the version of the package, such as `0.0.1.dev807+g44b0baa98`.
`uv run gex --help` lists the commands of `gex`. If your shell says that
it cannot find `gex`, run the package as a module of Python in place of
`uv run gex`. It runs the same command:

```bash
uv run python -m geotech_extract --version
```

The examples of the README and of the recipes write `gex` and python
alone. To type them alone too, activate the environment of the clone in
each new terminal. In the folder of the repository:

```bash
source .venv/bin/activate
```

From another folder, give its full path:
`source /path/to/the/clone/.venv/bin/activate`. In most shells your prompt
then begins with (geotech-extract). Then `gex` and python are found in
any folder, and `gex --version` prints the version of the package. The
rest of this page puts uv run before each command, in the folder of the
repository: that works whether the environment is active or not.

## 2. Make the practice workspace

The practice workspace is a small workspace of made-up records. Most
tests of the package use its records 1 to 8. On it you can try every step
of a build, and the recipes, without the real data.

Make it with one command, in the folder of the repository. The first line
gives the name `PRACTICE` to the folder where it goes: gex-practice, in
your home folder. The second line makes it there:

```bash
PRACTICE=~/gex-practice
uv run python -m tests.synthetic_workspace "$PRACTICE"
```

You see:

```text
Made the practice workspace .../gex-practice/workspace (9 made-up records) and its inputs .../gex-practice/inputs. Build it as docs/getting-started.md shows.
```

The workspace is in gex-practice/workspace. Its made-up inputs (a
catalog, boundary files and model rasters) are in gex-practice/inputs.

The command writes over nothing. If the folder is there from an earlier
try and holds something, the command says that it is not empty, and
writes nothing. Delete the folder first, or choose another name.

Your shell knows the name `PRACTICE` only in the terminal where you gave
it. In a new terminal, give the first line again.

## 3. Build it

A [build](glossary.md#build) is the steps from `gex index` to
`gex curate`. Run them in order, in the folder of the repository. Under
each command is a part of what it prints; `...` stands for the text left
out.

The same steps build a workspace of your own, whose `config.toml` names
your catalog and your files. Two options below, `--new-location-assignments`
and `--first-build`, are only for data that has no build yet. For data
that has one, such as NZGD's, follow
[Run a sync and a build](tasks/run-a-sync-and-a-build.md), which also says
what to do if a file of the last build is lost.

**The record index.** A new workspace has no location assignments, so
`gex index` needs the option `--new-location-assignments`. It gives every
record its place names anew, from the boundary files. It is right here,
and for a first build. For the real data, copy the file
`location_assignments.csv.gz` from the workspace of the last build
instead.

```bash
uv run gex index "$PRACTICE/workspace" --new-location-assignments
```

```text
Records with no place at all (1): [5]
Wrote .../gex-practice/workspace/results/record_index.csv.gz (9 rows).
  of which have the place names unclassified (no place, or outside the boundary files): [4, 5]
```

Record 5 has no place in the catalog, and record 4 lies outside the
boundary files. This is not an error: the two have no place names.

**The results.** `gex extract` reads the files of each record. It shows a
progress bar for each stage, and writes its results under `results/`.

```bash
uv run gex extract "$PRACTICE/workspace"
```

**The databases.** `gex build-db` makes `as_extracted.db` and
`site_context.db`. Each build gives every record and test an id, and
keeps the ids in the registry of ids, so that the next build gives them
the same ids. This workspace has no registry of ids yet: its first build
begins one, which is right here. The option that begins a new registry
is `--first-build`. Give it only where no registry was ever made for
these data: the practice workspace, a new set of data, or the first
build of part of NZGD with a new registry of its own, set under
`id_registry` before it (never a copy of the shared registry; see [Run a
sync and a build](tasks/run-a-sync-and-a-build.md)). Never give
it for the shared registry of the real data, nor only because a build
said that no registry is there: the registry may be lost, or the
configuration may name the wrong place. Read
[first build](glossary.md#first-build).

```bash
uv run gex build-db "$PRACTICE/workspace" --first-build
```

```text
as_extracted.db: Summary(records=7, soundings=2, boreholes=2, profiles=5, dilatometers=2, ...)
site_context.db: {'record_place_name': 6, 'model': 5, 'record_model_value': 35}
.../state/id_registry.db: the registry of ids that this build numbered with, which holds 18 ids after this build
```

Seven of the nine records gave data. Records 5 and 9 gave none: see
[What each record is](#5-what-each-record-is).

**Curation.** `gex curate` makes `curated.db`, with one row for each
physical test. Records 1 and 2 hold the same sounding and the same
velocity profile, so record 2 is merged into record 1, and one sounding is
left.

```bash
uv run gex curate "$PRACTICE/workspace"
```

```text
cpt records merged: 1 for identical readings, 0 for near-identical
curated.db: 7 records, 1 soundings, 2 boreholes, 4 profiles, 2 dilatometer tests
```

The build ends here. Its four commands take about 15 seconds.

**The summary.** `gex summary` is an optional step after a build. It
writes one row for each record of the catalog, with or without data.

```bash
uv run gex summary "$PRACTICE/workspace"
```

```text
record_summary.csv: 9 records
```

The databases are now in `databases/` of the workspace.

## 4. What you must never delete

- **The registry of ids:** `state/id_registry.db` in a workspace, or
  `<root>/nzgd/state/id_registry.db` under the sync's root. Every build
  reads it, so that a record or a test keeps its id from one build to the
  next. Without it, the next build cannot give the same ids.
- **The as-extracted database of the last build:**
  `databases/as_extracted.db` in the workspace of the last build. It holds
  a copy of the registry of ids: `gex restore-registry` makes a lost
  registry again from it.
- **The location assignments of the last build:**
  `location_assignments.csv.gz` in the workspace of the last build. The
  next build copies it, so that each record keeps its place names. Without
  it, the next build must place every record anew.
- **The sync's store:** `<root>/nzgd/state/sync.sqlite`. It knows every
  record and file that the mirror holds, what was checked, and every run.
  Without it, the sync no longer knows what the mirror holds.
- **The mirror:** `<root>/nzgd/mirror/`. The sync's store knows each of
  its files. Never change a file in it by hand either.
- **The archive:** `<root>/nzgd/archive/`. It is the only copy of the files
  that NZGD replaced, flagged deleted or no longer lists. The sync never
  deletes a file: it moves it there.
- **The folder of a run that has not ended:**
  `<root>/nzgd/state/runs/<run>/`. The next `gex sync run` takes the run
  up from its plan there.

The mirror and the archive hold personal data: never hand them over.

## 5. What each record is

The practice workspace has nine records, numbered 1 to 9 as NZGD numbers
its records. The files of a record are in `files/<NZGD id>/` of the
workspace.

- Records 1 and 2: two CPT records with the same sounding. Each also has a
  workbook with the same velocity profile.
- Record 3: a borehole with an AGS file.
- Record 4: a borehole with a PDF log, outside the boundary files.
- Record 5: a record with no files and no place.
- Record 6: a seismic CPT whose only file holds a velocity profile.
- Record 7: a dilatometer test in a workbook, with a velocity profile on
  another sheet.
- Record 8: a dilatometer test in an AGS file, with its velocity profile.
- Record 9: a CPT record whose sheet gives no trace, because three of the
  names of its columns are not known to the package. The sheet also has a
  label that the package does not read. The recipe
  [Add a column name or a layout](tasks/add-a-column-name-or-layout.md)
  starts from this record.

Every name and address in these files is made up. Records 7 and 8 hold
made-up people on purpose, and the tests check that none of them reaches
a result or a database.

## 6. Where next

- To read the databases, see
  [Reading the databases](../README.md#reading-the-databases) in the
  README.
- To learn what each step did, read
  [How the package works](how-it-works.md).
- To build the real data, read
  [Run a sync and a build](tasks/run-a-sync-and-a-build.md).
- For every other task, start from the map of the guides:
  [Start here](README.md).
