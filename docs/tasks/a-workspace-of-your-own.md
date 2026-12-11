# A workspace of your own on the shared data

- **What this page is for:** it sets up a workspace of your own that
  reads the shared data folder: the mirror, the catalog and the registry of
  ids that the sync keeps there. Your builds in it give every test the id
  that the shared build gave it, and write nothing in the shared folder.
- **When you need it:** when you want to try a change of the code, or
  check a value, on the real data, and the data folder belongs to another
  account: the owner, the account that runs the sync. You may read that
  folder, and not write in it.
- **Before you start:** the package installed in a clone of your own, as
  [Getting started](../getting-started.md) shows; the path that `root`
  names, the folder that holds the shared data folder `<root>/nzgd/`; and
  the workspace of the last shared
  build, to copy two files from. You must be able to read the boundary
  files and the rasters that its `config.toml` names. A build uses about
  11 GB of disk.

**Where you work.** Work in a folder of your own, outside the folder of
the repository: your workspace, `my-workspace`, and the script of step 4
are made there, and every command of this page runs there. The
commands call the folder that `root` names `$ROOT` (the shared data
folder is then `$ROOT/nzgd`), and the workspace of the last shared build
`$LAST`. You set both in step 1. The commands `gex` and
python on this page are those of the environment where the package is
installed. If you work from a clone of the repository, activate its
environment in each new terminal:

```bash
source /path/to/the/clone/.venv/bin/activate
```

In most shells your prompt then begins with (geotech-extract). Then `gex`
and python are found in any folder, and `gex --version` prints the version
of the package.

## What you get, and what you must know

Your build numbers each record and test that the shared registry of ids
knows with the id that the shared build gave it. You can compare your
databases with the shared ones id by id.

What you must know, each with its reason:

- **Ids that your build gives to tests that the shared registry has not
  numbered are [provisional](../glossary.md#provisional-id).** Your change
  may find a test anew, or the mirror may hold records that are newer than
  the last shared build. Your build gives each such test the next free id
  of your copy. The owner's next build numbers the same tests with the
  shared registry, which may give them other ids. So the databases of your
  workspace are for checking your change. Never hand them over: an id in
  them may mean another test in the shared databases.
- **Your `gex index` and `gex extract` keep the owner's sync out while
  they run.** They hold the sync's lock shared, so that the mirror cannot
  change under them: a `gex sync run` that starts meanwhile is refused.
  `gex extract` takes about 2 hours on the real data. Tell the owner before
  you start one, and do not leave one running for days. The owner cannot
  see that it is you: your account cannot write a note beside the lock, so
  `gex sync status` does not list you, and the refused sync names only
  `a process that left no note`.
- **If a coding assistant works for you, it asks you before it runs these
  steps on the real data.** Rule 8 of [AGENTS.md](../../AGENTS.md) says so:
  they read files that hold personal data, and they keep the owner's sync
  out for hours.
- **To try a change on a few records, extract them alone.**
  `gex extract my-workspace --record <NZGD id> --to <folder>` extracts
  only those records, into a folder of their own. Then
  `gex compare my-workspace <folder>` compares them with your workspace's
  results (see [Trying a change on a few
  records](../../README.md#trying-a-change-on-a-few-records)). A coding
  assistant gives every `gex compare` the option `--no-values`, as rule 7
  of AGENTS.md says.
  It keeps the owner's sync out for minutes, not hours. A coding assistant
  asks you first all the same: it reads the same files.
- **You cannot run `gex sync run` on the shared folder, and must not.**
  Only the owner runs the sync. Rule 1 of [AGENTS.md](../../AGENTS.md)
  says why. `gex sync status` works for you, as it only reads: give it the
  workspace of the sync (ask the owner where it is), or a workspace of
  your own whose `config.toml` sets the same `root` and `types`. Your
  workspace of this page sets no `types`, and status refuses it.
- **Your copy of the registry is right as of the day you make it.** To
  build again after a later shared build, make a new workspace, with a new
  copy.

## Steps

1. Set two names in your terminal. `ROOT` is the folder that `root`
   names: the shared data folder is `$ROOT/nzgd`. `LAST` is the workspace
   of the last shared build. Set them again in each new terminal:

```bash
ROOT=/path/that/root/names
LAST=/path/to/the/workspace/of/the/last/shared/build
```

2. Make your workspace. Copy into it the configuration and the location
   assignments of the last shared build, so that each record keeps its
   place names:

```bash
mkdir my-workspace
cp "$LAST/config.toml" "$LAST/location_assignments.csv.gz" my-workspace/
gex init my-workspace
```

   You see `Kept the existing configuration at <path>/config.toml`.

3. Name a registry of your own. Open `my-workspace/config.toml`, and add
   this line under `[source]`, below `root`. If the section has a line
   that begins `id_registry` already, change that line instead: a setting
   may be given only once.

```toml
id_registry = "state/id_registry.db"
```

   A relative path is read from the workspace, so this is
   `my-workspace/state/id_registry.db`. Keep `root` as it is: your steps
   read the shared data folder under it.

4. Fill that file with a copy of the shared registry. Save this script as
   `copy_registry.py`:

```python
import sqlite3
import sys
from pathlib import Path

shared, copy = Path(sys.argv[1]), Path(sys.argv[2])
if copy.exists():
    sys.exit(f"{copy} is there already: make a new workspace for a new copy")
copy.parent.mkdir(parents=True, exist_ok=True)
source = sqlite3.connect(f"{shared.resolve().as_uri()}?mode=ro", uri=True)
target = sqlite3.connect(copy)
source.backup(target)
count = target.execute("SELECT count(*) FROM id_registry").fetchone()[0]
target.close()
source.close()
print(f"{count} ids copied from {shared} to {copy}")
```

   Run it with the shared registry and your copy:

```bash
python copy_registry.py "$ROOT/nzgd/state/id_registry.db" my-workspace/state/id_registry.db
```

   You see one line,
   `<n> ids copied from <root>/nzgd/state/id_registry.db to my-workspace/state/id_registry.db`,
   where the number was about 166,000 in December 2026.
   The script opens the shared registry read-only and copies it with
   SQLite's backup, which copies it whole as it stands at that moment,
   also while a build of the owner writes it. It writes nothing in the
   shared folder.

5. Build, as in [Part 2](run-a-sync-and-a-build.md#part-2-build-the-databases)
   of the run recipe. Tell the owner first (see above). Give no option:
   the copy is your registry of ids, and the location assignments are
   copied.

```bash
gex index my-workspace
gex extract my-workspace
gex build-db my-workspace
gex curate my-workspace
```

   `gex extract` takes about 2 hours: start it as
   [Long steps](run-a-sync-and-a-build.md#long-steps-and-a-closed-terminal)
   shows. The last line that `gex build-db` prints names the registry of
   ids that it numbered with. It must be your copy: the path ends
   `my-workspace/state/id_registry.db`.

6. Check that your build kept every id of the last shared build:

```bash
gex compare "$LAST/databases/as_extracted.db" my-workspace/databases/as_extracted.db --ids-only --no-values
```

   Each `as_extracted.db` holds a copy of the registry of ids, in its
   table `id_registry`. The command looks for each id of the last shared
   build (A) in your build's copy (B): the same kind and number, for the
   same record of the same source, given by the same build. It only reads
   the two databases, so it needs no right to write in `$LAST`. With
   `--ids-only` it prints one line of counts, with or without
   `--no-values`; the option is given as rule 7 of AGENTS.md asks of every
   `gex compare`. You see this line; the second number was about 166,000
   in December 2026:

```text
ids of A that B does not keep: 0 of <n>
```

   The first number must be 0, and the command then ends with the exit
   status 0. If it is not, your copy of the registry is
   not that of the last shared build: it was made before that build, or
   from another registry. Your databases do not then have the shared ids.
   Make a new workspace, with a new copy, from step 2. Never move, change
   or remove anything in the shared data folder or in the workspace of the
   last shared build: they are the owner's.

Now change the code, and run again the steps that your change touches, in
the same workspace, as [Changing the code](../changing-the-code.md#show-that-nothing-stored-changed)
says. Your registry goes on from your copy: the same test keeps the same
id in each of your builds. The tests that your change loses do not show
in the check of step 6: their ids stay in the registry, as retired. The
count `retired` in the first line that `gex build-db` prints grows by them.

## If it refuses

Search this section for the first words of the message.

### `this account cannot write` in a message of `gex build-db`

The message begins `source.root puts the registry of ids at <path>`.

Usual cause: `id_registry` is not set in `my-workspace/config.toml`, so
the build would number with the shared registry, which you may not write.

What to do: steps 3 and 4. If the message begins
`source.id_registry names`, the setting names a file that you cannot
write: name a file in your workspace, as step 3 shows.

### `the lock <path> is not there`

Usual cause: the owner has never run `gex sync run` or `gex index` on the
shared folder since it was made or moved, or the folder is on a file
system mounted to be read only.

What to do: ask the owner to run one of them, where the folder can be
written. Then give your command again.

### `the sync's store <path> cannot be read without writing`

Usual cause: a command of the owner was cut off (a kill, a power cut) and
left changes beside the store, in the shared `state/` folder. SQLite can
take them in only by writing there, and you cannot.

What to do: ask the owner to run `gex sync run`. It takes the changes in.
Then give your command again.

### `the lock <root>/nzgd/state/lock cannot be held shared now`

Usual cause: a sync is running. What to do: wait until it ends, then
begin again at `gex index`.

### `<path> is there already: make a new workspace for a new copy`

From `copy_registry.py`. Usual cause: you made a copy before in this
workspace. Your builds there add their provisional ids to it, and a new
copy would disagree with your databases. What to do: make a new
workspace for a new copy.

### `no registry of ids is at my-workspace/state/id_registry.db`

Usual cause: step 4 was not done. `id_registry` names a file of your
workspace, as step 3 says, but nothing was copied there, so there is no
registry to number with.

What to do: step 4, then give `gex build-db my-workspace` again. Never
give `--first-build` here, although the message names it: here it would
give every record and test a new id, and your databases would not agree
with the shared ones. The message's other way, `gex restore-registry`,
is not for this case either: your registry is a copy of the shared one.

### `a registry of ids is at <path>: this is not the first build`

Usual cause: you gave `gex build-db` the option that begins a new
registry. What to do: give the command without it. The copy is your
registry.

For any other message, read [If it refuses](run-a-sync-and-a-build.md#if-it-refuses)
in the run recipe.
