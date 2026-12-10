# A workspace of your own on the shared data

- **What this page is for:** it sets up a workspace of your own that
  reads the shared data folder: the mirror, the catalog and the registry of
  ids that the sync keeps there. Your builds in it give every test the id
  that the shared build gave it, and write nothing in the shared folder.
- **When you need it:** when you want to try a change of the code, or
  check a value, on the real data, and the data folder belongs to another
  account: the owner, the account that runs the sync. You may read that
  folder, and not write in it.
- **Before you start:** the package installed in a clone of your own, its
  environment activated (`source /path/to/the/clone/.venv/bin/activate`),
  as [Getting started](../getting-started.md) shows; the path of the
  shared data folder, which `root` names; and the workspace of the last
  shared build, to copy two files from. You must be able to read the
  boundary files and the rasters that its `config.toml` names. A build
  uses about 11 GB of disk.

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
- **Your `gex index` and `gex extract` hold the sync's lock shared while
  they run.** A `gex sync run` that starts meanwhile is refused until they
  end, so the mirror cannot change under them. `gex extract` takes about
  2 hours on the real data. Do not leave one running for days, and do not
  start one when the sync is due: ask the owner when it runs.
- **You cannot run `gex sync run` on the shared folder, and must not.**
  Only the owner runs the sync. Rule 1 of [AGENTS.md](../../AGENTS.md)
  says why. `gex sync status` works for you: it only reads.
- **Your copy of the registry is right as of the day you make it.** To
  build again after a later shared build, make a new workspace, with a new
  copy.

## Steps

The commands run in the folder that holds your workspace. The workspace
is a folder of your own, outside the repository.

1. Set two names in your terminal. `ROOT` is the shared data folder, the
   folder that `root` names. `LAST` is the workspace of the last shared
   build:

```bash
ROOT=/path/to/the/shared/data/folder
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
   this line under `[source]`, below `root`:

```toml
id_registry = "state/id_registry.db"
```

   A relative path is read from the workspace, so this is
   `my-workspace/state/id_registry.db`. Keep `root` as it is: it names
   the shared data folder, which your steps read.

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
   of the run recipe. Give no option: the copy is your registry of ids,
   and the location assignments are copied.

```bash
gex index my-workspace
gex extract my-workspace
gex build-db my-workspace
gex curate my-workspace
```

   `gex extract` takes about 2 hours: start it as
   [Long steps](run-a-sync-and-a-build.md#long-steps-and-a-closed-terminal)
   shows.

6. Check that your build kept the ids of the last shared build: step 4 of
   [How to check the result](run-a-sync-and-a-build.md#how-to-check-the-result).
   In its script, put the path of the `as_extracted.db` of the last shared
   build first, and the path of yours second. Its second number must be 0.
   If the mirror changed since the last shared build, your build may also
   retire ids, as any build does.

Now change the code, and run again the steps that your change touches, in
the same workspace, as [Changing the code](../changing-the-code.md#show-that-nothing-stored-changed)
says. Your registry goes on from your copy: the same test keeps the same
id in each of your builds.

## If it refuses

Search this section for the first words of the message.

### `this account cannot write` in a message of `gex build-db`

The message begins `source.root puts the registry of ids at <path>`.

Usual cause: `id_registry` is not set in `my-workspace/config.toml`, so
the build would number with the shared registry, which you may not write.

What to do: steps 3 and 4. If the message begins
`source.id_registry names`, the setting names a file that you cannot
write: name a file in your workspace.

### `the lock <path> is not there, and this account cannot make it`

Usual cause: the owner has never run `gex sync run` or `gex index` on the
shared folder since it was made or moved.

What to do: ask the owner to run one of them. Then give your command again.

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

### `a registry of ids is at <path>: this is not the first build`

Usual cause: you gave `gex build-db` the option that begins a new
registry. What to do: give the command without it. The copy is your
registry.

For any other message, read [If it refuses](run-a-sync-and-a-build.md#if-it-refuses)
in the run recipe.
