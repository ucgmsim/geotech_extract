# Getting started

- **What this page is for:** it shows how to install the package, how to
  make a practice workspace of made-up records, and how to run your first
  build on it. It also lists the files you must never delete.
- **When you need it:** before you use the package for the first time.
- **Before you start:** a computer with Linux or macOS, and the programs
  git and uv.

## 1. Install the package

The package is not released yet: you work from a copy of its repository.
It needs Python 3.12 or later; uv gets it for you if your computer does
not have it. Get a copy of the repository, go into its folder, and make
its environment. If someone gave you a copy of the repository, skip the
first two lines and go into its folder:

```bash
git clone https://github.com/ucgmsim/geotech_extract.git
cd geotech_extract
uv sync --all-extras --dev
```

The last command makes the folder `.venv` in the repository. It holds the
package, the libraries it needs (also those that `gex index` needs to read
maps), and the tools of the tests.

Then run the `gex` command through uv, from the folder of the repository:

```bash
uv run gex --help
```

It lists the commands of `gex`. The examples of the README write `gex`
alone. To type `gex` alone too, first run `source .venv/bin/activate` in
your shell, in the folder of the repository.

## 2. Make the practice workspace

The tests of the package make a small workspace of made-up records: the
practice workspace. You can make one for yourself, and try every step of a
build on it, without the real data.

Start Python in the folder of the repository:

```bash
uv run python
```

Then type or paste these lines:

```python
from pathlib import Path

from tests import synthetic_workspace

folder = Path.home() / "gex-practice"
folder.mkdir()
workspace = synthetic_workspace.make(folder)
print(workspace.root)
```

They make the folder gex-practice in your home folder. The workspace is
in gex-practice/workspace, and its made-up inputs (a catalog, boundary
files and model rasters) are in gex-practice/inputs. The last line prints
where the workspace is. Leave Python with exit().

If the folder gex-practice is there from an earlier try, Python stops with
FileExistsError. Delete the folder first, or choose another name.

The practice workspace has eight records, numbered 1 to 8 as NZGD numbers
its records:

- records 1 and 2: two CPT records with the same sounding;
- record 3: a borehole with an AGS file;
- record 4: a borehole with a PDF log, outside the boundary files;
- record 5: a record with no files and no place;
- record 6: a seismic CPT with no files;
- records 7 and 8: two dilatometer records with no files.

## 3. Your first build

A [build](glossary.md#build) is the steps from `gex index` to
`gex curate`. Run them in order. Under each command is a part of what it
prints; `...` stands for the text left out. Your home folder takes the
place of `~`.

**The record index.** A new workspace has no location assignments, so
`gex index` needs the option `--new-location-assignments`. It gives every
record its place names anew, from the boundary files. It is right here,
and for a first build. For the real data, copy the file
`location_assignments.csv.gz` from the workspace of the last build
instead.

```bash
uv run gex index ~/gex-practice/workspace --new-location-assignments
```

```text
Records with no place at all (1): [5]
Wrote .../gex-practice/workspace/results/record_index.csv.gz (8 rows).
  of which fully unclassified: [4, 5]
```

Record 5 has no place in the catalog, and record 4 lies outside the
boundary files. This is not an error: the two have no place names.

**The results.** `gex extract` reads the files of each record. It shows a
progress bar for each stage, and writes its results under `results/`.

```bash
uv run gex extract ~/gex-practice/workspace
```

**The databases.** `gex build-db` makes `as_extracted.db` and
`site_context.db`. Every build needs the registry of ids of the build
before it, and this is the first build of the practice workspace: no
registry exists for its data yet. Only in such a case, give `gex build-db`
the option `--first-build`. It begins a new registry of ids. Never give it
for the real data: read [first build](glossary.md#first-build).

```bash
uv run gex build-db ~/gex-practice/workspace --first-build
```

```text
as_extracted.db: Summary(records=4, soundings=2, boreholes=2, ...)
site_context.db: {'record_place_name': 3, 'model': 5, 'record_model_value': 20}
```

**Curation.** `gex curate` makes `curated.db`, with one row for each
physical test. Records 1 and 2 hold the same sounding, so record 2 is
merged into record 1, and one sounding is left.

```bash
uv run gex curate ~/gex-practice/workspace
```

```text
cpt records merged: 1 for identical readings, 0 for near-identical
curated.db: 4 records, 1 soundings, 2 boreholes, 0 profiles, 0 dilatometer tests
```

**The summary.** `gex summary` writes one row for each record of the
catalog, with or without data.

```bash
uv run gex summary ~/gex-practice/workspace
```

```text
record_summary.csv: 8 records
```

The databases are now in `databases/` of the workspace. To read them,
see [Reading the databases](../README.md#reading-the-databases) in the
README. To learn what each step did, read
[How the package works](how-it-works.md). To build the real data, read
[Run a sync and a build](tasks/run-a-sync-and-a-build.md).

## 4. What you must never delete

- **The registry of ids:** `state/id_registry.db` in a workspace, or
  `<root>/nzgd/state/id_registry.db` under the sync's root. Every build
  reads it, so that a record or a test keeps its id from one build to the
  next. Without it, the next build cannot give the same ids.
- **The as-extracted database of the last build:**
  `databases/as_extracted.db` in the workspace of the last build. It holds
  a copy of the registry of ids: `gex restore-registry` makes a lost
  registry again from it.
- **The sync's store:** `<root>/nzgd/state/sync.sqlite`. It knows every
  record and file that the mirror holds, what was checked, and every run.
  Without it, the sync no longer knows what the mirror holds.
- **The archive:** `<root>/nzgd/archive/`. It is the only copy of the files
  that NZGD replaced, flagged deleted or no longer lists. The sync never
  deletes a file: it moves it there.

The mirror and the archive hold personal data: never hand them over.
