# Run a sync and a build

- **What this page is for:** it takes you through one update of the data.
  The sync brings the mirror up to date with NZGD. A build makes the
  databases from the mirror. Then you hand the databases over.
- **When you need it:** when the group needs data newer than the last
  build. You can practise the sync and the build first, on made-up
  records.
- **Before you start:** you need the package installed, as the page
  [Getting started](../getting-started.md) shows. You also need NZGD's API
  key (for the sync only), the workspace of the sync, and the workspace of
  the last build, with its `databases/as_extracted.db`. A build uses about
  11 GB of disk, and about 19 GB with the files of steps 13 and 14. Have
  25 GB free.

If your files are a folder of your own, not NZGD's, this page is not for
you. Run the steps of [Getting started](../getting-started.md#3-build-it) on
your workspace, whose `config.toml` names your catalog and your files (see
[Usage](../../README.md#usage) in the README). For each later build, run
them again in the same workspace, without `--new-location-assignments`
and `--first-build`.

When a step refuses, do not read [If it refuses](#if-it-refuses) through:
search it for the first words of the message.

**Where you work.** The commands of this page name each folder by a name
that you set in your terminal, such as `$NEW`, so you can give them in any
folder. Save the script of check 3 of [How to check the
result](#how-to-check-the-result) in a folder of your own, outside the
folder of the repository, so that it does not land in the repository.
The steps of [Practise first](#practise-first) that run a module of the
package's tests, python -m tests..., must run in the folder of the
repository: they say so. The commands `gex` and python on this
page are those of the environment where the package is installed. If you
work from a clone of the repository, activate its environment in each new
terminal:

```bash
source /path/to/the/clone/.venv/bin/activate
```

In most shells your prompt then begins with (geotech-extract). Then `gex`
and python are found in any folder, and `gex --version` prints the version
of the package.

A build is the steps from `gex index` to `gex curate`: the databases of
one build share one build id. The words of the package are explained in
the [glossary](../glossary.md).

> **Read this before step 1.**
>
> - Each build gives every record and test an id, and keeps the ids in the
>   registry of ids. For the real data this is the shared registry of ids,
>   `<root>/nzgd/state/id_registry.db`. Every build reads it and adds to
>   it, so that each record and test keeps its id from one build to the
>   next. Never begin a new registry for the real data: every record and
>   test would get a new id, and the ids of every earlier database would
>   mean something else. If a step says that the registry is missing, it
>   is lost: read [The registry of ids is missing](#the-registry-of-ids-is-missing).
>   The option that begins a new registry is `--first-build`. It is only
>   for data for which no registry was ever made: the practice workspace,
>   a new set of data, or the first build of part of NZGD with a new
>   registry of its own that `id_registry` names (never a copy of the
>   shared registry), as the next point says. Never give it only because
>   a build said that no registry is there: the registry may be lost, or
>   the configuration may name the wrong place.
> - A build of only part of NZGD (some types, some records, a test) must
>   have a registry of its own. Set it under `[source]` in that
>   workspace's `config.toml` before its first build, for example
>   `id_registry = "state/id_registry.db"` (a path from the workspace). Its
>   first build begins that registry, so it takes the option:
>   `gex build-db "<that workspace>" --first-build`. Without the option it
>   is refused with `no registry of ids is at <that workspace>/state/id_registry.db`.
>   Give the option only if that refusal names that workspace's
>   `state/id_registry.db`. If it names `<root>/nzgd/state/id_registry.db`,
>   `id_registry` is not set: set it first.
>   Without a registry of its own,
>   `gex build-db` refuses, because the build would retire the ids of the
>   rest of NZGD.

## Practise first

You can practise both parts of this page on made-up records before you
touch the real data. Each part has a practice folder of its own, and the
two are not the same:

- The practice sync, for Part 1: a workspace and a data folder made by
  real runs of the sync, on a made-up NZGD that is part of the package's
  tests. It asks NZGD nothing and needs no API key. The files of its
  mirror are made-up bytes, which no step of a build can read: do not
  build it. Its `config.toml` has no `[context]`, so `gex index` refuses
  it at once.
- The practice workspace, for Part 2: nine made-up records, whose files
  the steps of a build read. It has no sync.

The commands below put them in two folders of your home folder:
`~/gex-practice-sync` holds the practice sync, for Part 1 only, and
`~/gex-practice-run` the practice workspace, for Part 2 only. Any folder
that you can write will do: change the folder in each line that names it.

### Practise the sync

Make a practice sync in the state `done`, in the folder of the
repository, with the environment active:

```bash
python -m tests.sync.practice make ~/gex-practice-sync --state done
PRACTICE_SYNC=~/gex-practice-sync
```

You see:

```text
Made a practice sync in .../gex-practice-sync, state done: the workspace .../gex-practice-sync/workspace and the data folder .../gex-practice-sync/data/nzgd (marked as practice: gex sync never reads the API key for it). Next: gex sync status .../gex-practice-sync/workspace
```

The second line names the practice folder `PRACTICE_SYNC`. If the folder
gex-practice-sync is there from an earlier try, the first line refuses:
it is your own practice copy, so delete it and run the line again.

Then do the steps of [Part 1](#part-1-bring-the-mirror-up-to-date) on it,
with these changes:

- Step 1: set the two names to the practice sync:

```bash
SYNC=~/gex-practice-sync/workspace
ROOT=~/gex-practice-sync/data
```

- Step 2: `gex sync status "$SYNC"` says, after its first line, that the
  data folder is a practice one:

```bash
gex sync status "$SYNC"
```

```text
Data folder: .../gex-practice-sync/data/nzgd
This is a practice data folder: the steps that ask NZGD run with python -m tests.sync.practice run.
State: the last run ended as done.
```

- Step 4: leave it out. The practice sync needs no key.
- Steps 5 and 6: give the practice command in place of `gex sync run`,
  in the folder of the repository. It runs the sync against the made-up
  NZGD, in a few seconds, and takes `--plan-only` as `gex sync run` does.
  The made-up NZGD now has one record more than when the folder was made,
  and one of its files has changed:

```bash
python -m tests.sync.practice run "$PRACTICE_SYNC" --plan-only
```

```text
run ...: a plan of 4 actions in .../plan.tsv; the report is .../report.txt
```

```bash
python -m tests.sync.practice run "$PRACTICE_SYNC"
```

```text
run ...: 2 files fetched, 1 archived, 0 renamed; the report is .../report.txt
```

  Before its last line, each prints lines that begin with a time and
  `INFO`, as the log of step 6 has. `gex sync run "$SYNC"` itself is
  refused on a practice sync, where it would read the key, so that
  nothing is asked of NZGD:

```bash
gex sync run "$SYNC"
```

```text
Error: .../nzgd is a practice data folder (it holds practice-folder.txt): gex sync never reads NZGD_API_KEY for it, so nothing is asked of NZGD. ...
```

  Never delete the file practice-folder.txt, and never copy it into
  another folder: it is the only thing that keeps gex sync from asking
  NZGD for this folder, and a copy makes another folder look like one for
  practice.

- Step 7: `gex sync status "$SYNC"` says that the last run ended as done,
  as in step 2.

To practise a sync that stopped, read
[Practise first](recover-a-stopped-sync.md#practise-first) in Recover a
stopped sync.

### Practise the build

The practice workspace holds nine made-up records, and its steps take
seconds. Make a new one for this page, as section 2 of
[Getting started](../getting-started.md#2-make-the-practice-workspace)
shows, but do not build it there: the steps below build it. A practice
workspace that Getting started built already has location assignments
and a registry of ids, so steps 1 and 3 refuse on it. In the folder of
the repository:

```bash
python -m tests.synthetic_workspace ~/gex-practice-run
NEW=~/gex-practice-run/workspace
```

The second line sets `NEW` to its workspace, the folder that holds its
`config.toml`. If the folder gex-practice-run is there from an earlier
try, the first line refuses: it is your own practice copy, so delete it
and run the line again.

The practice workspace has no earlier build. So it has no location
assignments to copy and no registry of ids to read: its first build makes
both. The two options below do that. They are never for the real data.

1. Make the record index. The option `--new-location-assignments` places
   every record anew from the boundary files:

```bash
gex index "$NEW" --new-location-assignments
```

   You see:

```text
Records with no place at all (1): [5]
Sampling model rasters...
Wrote <NEW>/results/record_index.csv.gz (9 rows).
Records given place names in the location assignments (location_assignments.csv.gz): 9
  NZGD's ids: [1, 2, 3, 4, 5, 6, 7, 8, 9]
  of which have the place names unclassified (no place, or outside the boundary files): [4, 5]
Records with no value of each model (no place, or a place outside the model's map):
model_gwl_westerhoff_2018_m         1
model_gwl_nlm_2025_m                1
model_gwl_nlm_2025_stddev_m         1
model_vs30_foster_2019_m_per_s      1
model_vs30_stddev_foster_2019_ln    1
```

   Step 9 explains these lines.

2. Extract the results from the files of each record. You see a progress
   bar for each part of each stage.

```bash
gex extract "$NEW"
```

3. Make the as-extracted database. The option `--first-build` begins a
   new registry of ids, the practice workspace's own, in its `state/`
   folder:

```bash
gex build-db "$NEW" --first-build
```

   You see:

```text
as_extracted.db: Summary(records=7, soundings=2, boreholes=2, profiles=5, dilatometers=2, findings=14, retired=0, tests_without_a_depth=0, layers_without_a_top=0)
site_context.db: {'record_place_name': 6, 'model': 5, 'record_model_value': 35}
.../state/id_registry.db: the registry of ids that this build numbered with, which holds 18 ids after this build
```

   Step 11 explains these lines.

4. Then do steps 12 to 14, and [How to check the result](#how-to-check-the-result).
   The practice workspace has no last build. For the checks, copy its
   databases into a folder `last`, and set `LAST` to it, as if it were the
   last build:

```bash
LAST=~/gex-practice-run/last
mkdir "$LAST"
cp -r "$NEW/databases" "$LAST/"
```

   In the script of check 3, write the full paths of the two folders of
   databases, which `echo "$LAST/databases" "$NEW/databases"` prints.

## Long steps and a closed terminal

The sync takes about 90 minutes or more, and `gex extract` about 2 hours
on the real data. If you close the terminal, the command running in it
ends. To keep it running, start it with nohup, and send what it prints
to a file in the `logs/` folder of the workspace. For example, for
`gex extract`:

```bash
nohup bash -c 'gex extract "$1"; echo "ended with status $?"' _ "$NEW" > "$NEW/logs/extract.log" 2>&1 &
```

The command is the part `gex extract "$1"`, inside the quotes: `"$1"`
stands for the workspace, which comes after the `_`. For another step,
change only the command and the name of the log. Copy the rest as it is.
You can now close the terminal. To see how far it is, give:

```bash
tail -n 3 "$NEW/logs/extract.log"
```

While it runs, the last line is a progress bar, which begins with the
name of its stage, or a message. When it has
ended, the last line is `ended with status <n>`. Status 0 means that it
went well. Any other number means that it failed: the lines before it say
why. The log of `gex extract` on the real data also holds many thousands
of warnings that are not faults: step 10 of Part 2 says which, and how to
find the package's own lines among them.
The first line of the log may be `nohup: ignoring input`. It is not a fault.

## Part 1: bring the mirror up to date

Part 1 needs the network and the API key. Practise it first on a practice
sync, which needs neither, as [Practise the sync](#practise-the-sync)
shows.

1. Set two names in your terminal. `SYNC` is the folder of the sync's
   workspace. `ROOT` is the folder that `root` names in
   `$SYNC/config.toml` (a relative `root` is read from the workspace's
   folder).

```bash
SYNC=/path/to/the/sync/workspace
ROOT=/path/to/the/root
```

   Use the same workspace of the sync for every run. Its `config.toml`
   has `name = "nzgd"`, `root` and `types` under `[source]`. If a type
   leaves `types`, the plan sends every file of its records to the
   archive, and the run stops at its plan.

   Before the first run, and after `$ROOT` is moved or its permissions
   are changed, check who can write `$ROOT` and each folder above it:
   only the account that runs the sync, and the administrators of the
   computer. The sync checks `$ROOT/nzgd` and the folders in it. It does
   not check `$ROOT` or the path to it, and an account that can write
   there can put another folder in the place of `$ROOT/nzgd`.

   On Linux, give these three as the account that runs the sync, with
   the whole path in `ROOT`, from `/`:

```bash
namei -l "$ROOT"
getfacl -p "$ROOT"
id -gn
```

   - `namei -l` shows every folder of the path, with its mode, its owner
     and its group. Each should belong to the account that runs the sync
     or to `root`, and have no `w` for its group or for others
     (`drwxr-xr-x`, not `drwxrwxr-x`). Where a group can write a folder,
     find out who is in that group.
   - `getfacl -p` shows the access control list of `$ROOT`. A line that
     begins `user:` or `group:` with a name gives that account or group
     access of its own. A line that begins `default:` is a default list:
     under such a folder, Linux gives new files their modes from that
     list and not from the sync's umask, so more accounts may read or
     write what the sync makes. Give it for `$ROOT/nzgd` too, once that
     folder is there.
   - `id -gn` shows the group that new files get (a folder with an `s`
     in its mode gives its own group in its place). The sync lets that
     group read what it makes (a umask of 027: folders 750, files 640),
     whatever the umask of your shell. The mirrored files hold personal
     data, so ask the administrator of the computer who is in that group.

   If one of these commands is not installed, ask the administrator to
   check the same three things.

2. Ask how the sync stands. This asks NZGD nothing, needs no key, and
   changes nothing:

```bash
gex sync status "$SYNC"
```

   For example, when the last run went well, you see the lines below.
   They were printed for a made-up sync folder of the package's tests
   (`tests/sync/states.py`), whose root is shown here as
   `/srv/geotech_data`:

```text
Data folder: /srv/geotech_data/nzgd
State: the last run ended as done.
Run: 20261210T051719Z-1, begun 2026-12-10T05:17:19Z, ended 2026-12-10T05:17:19Z as done.
Types: configured now DMT, RC, SCP; the last run that ended as done, 20261210T051719Z-1, kept DMT, RC, SCP.
  Records listed of each type: by run 20261210T051719Z-1, DMT 1, RC 2, SCP 4.
Next: the next gex sync run begins a new run, which lists NZGD from the start.
Do: nothing is needed; give gex sync run when you want the next sync.
Report: /srv/geotech_data/nzgd/state/runs/20261210T051719Z-1/report.txt
Plan: /srv/geotech_data/nzgd/state/runs/20261210T051719Z-1/plan.tsv
Log: /srv/geotech_data/nzgd/state/runs/20261210T051719Z-1/run.log
```

   The first line names `$ROOT/nzgd`: check that `ROOT` is right. If a
   line begins `Read:`, a person must look before the next run: read
   [Recover a stopped sync](recover-a-stopped-sync.md) first. If `State:`
   says that a command works now, wait until it ends. Otherwise go on: the
   line `Next:` says what the next run will do with an earlier run that did
   not end, and the line `Do:` says what you do now.

   For a program, such as a script that runs the sync with no one at the
   screen, `gex sync status "$SYNC" --json` prints one JSON object. Its
   keys are listed in the README, in
   [How the sync stands](../../README.md#how-the-sync-stands-gex-sync-status).
   A program follows these rules, which the README gives in the same words,
   and says why, in
   [What status cannot see](../../README.md#what-status-cannot-see):

   - It wakes a person when `gex sync status` exits with 1: its JSON then
     holds `error`, and none of the keys that the rules below read. For
     `older_schema` it may first give one `gex sync run`, which brings the
     store to this version of gex.
   - It wakes a person when `needs_a_person` is `true`, and when a value of
     `state`, of `next_action` or of the `kind` of `error` is one it does
     not know.
   - It gives no `gex sync run` and no `gex sync verify` before a wait of
     more than an hour that NZGD asked for has passed. It reads
     `nzgd_wait_until`, the latest end of such a wait, read from every
     stop since the last run that ended as done, and compares it with its
     own clock: status reads no clock. Such a wait alone does not make
     `needs_a_person` true. It remembers the latest end of a wait that it
     has read, and gives no command before that time, even if a later
     status shows the wait no longer: a store that was replaced, or a
     status that cannot be read, must not hide a wait. It wakes a person
     when `nzgd_wait_unknown` is `true`: no clock can show the end of a
     wait that NZGD asked for. The person finds out from NZGD what is
     wrong, then gives a `gex sync run`; once a run has ended as done, the
     key is false again.
   - It wakes a person when `runs_since_last_done` reaches 3, or when
     `last_done.ended_at` is older than the longest time that the mirror
     may be out of date: each of those runs may have stopped by itself, but
     a stop that lasts needs a person. Those who run the program must
     choose that time, such as three times the time between two runs: a
     run that stops at its fetch each night is taken up as the same run, so
     `runs_since_last_done` does not grow, and only the age of
     `last_done.ended_at` tells. A run given with `--plan-only` counts
     among the 3 too: where a person gave several plans in a row, the
     person woken may pass over it.
   - When a `gex sync run` exits with a status other than 0 and leaves
     `run.name`, `run.phase` and `run.stopped_at` as they were, it reads
     status once more. If status shows a holder (`working_now` is `true`,
     or `readers` is not empty or is `null`, which counts as a reader that
     may be there), it tries again later; if no holder shows, or the same
     happens three times in a row, it wakes a person.
   - It waits and tries again later while `readers` is not empty, and it
     tells that a build is due by `mirror`.
   - `gex sync run` exits with 0 also when some files were not fetched: the
     next run fetches them. A step of a build exits with 1 for a refusal
     and for a crash alike.

3. Check `types` against the newest run that ended as done: the lines
   under `Types:` of the same output. In the example:

```text
Types: configured now DMT, RC, SCP; the last run that ended as done, 20261210T051719Z-1, kept DMT, RC, SCP.
  Records listed of each type: by run 20261210T051719Z-1, DMT 1, RC 2, SCP 4.
```

   The types configured now must be the types of the newest run that
   ended as done, and none may have 0 records. Where they differ, status
   names the types on a line of its own.

4. Set the API key. It does not show on the screen, and it does not go
   into the history of your terminal. Never write it in a file. Give the
   line alone: type or paste the key at its question, and press Enter. A
   line pasted together with it is taken as the key. In bash:

```bash
read -rsp "NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

   If that line answers `-p: no coprocess`, your terminal runs zsh. Then
   give this line:

```zsh
read -rs "?NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

5. If you want to see what a run would do (the first time you run the
   sync, or after a change to `config.toml`), make a plan only:

```bash
gex sync run "$SYNC" --plan-only
```

   It lists all of NZGD (about 90 minutes) and stops at the plan. Nothing
   in the mirror changes. It prints one line:
   `run <name>: a plan of <n> actions in <path>/plan.tsv; the report is <path>/report.txt`.
   Read the report and the plan. The report lists the safeguards that the
   plan trips, if any.

   The plan you read is not the plan that is carried out. This run ends at
   its plan. The next `gex sync run` lists NZGD again and makes a new plan.
   It carries that plan out without stopping, unless the plan trips a
   safeguard.

6. Run the sync. It lists all of NZGD (about 90 minutes), makes the plan,
   fetches the new files, moves them into the mirror, and writes the
   catalog. Run it so that a closed terminal does not end it (see
   [Long steps](#long-steps-and-a-closed-terminal)):

```bash
mkdir -p "$SYNC/logs"
nohup bash -c 'gex sync run "$1"; echo "ended with status $?"' _ "$SYNC" > "$SYNC/logs/sync.log" 2>&1 &
unset NZGD_API_KEY
```

   The last line removes the key from this terminal. The sync that runs
   in the background keeps its own copy of the key, so that last line does
   not stop it. An exported key goes to every program that you start
   from this terminal, until you unset it or close the terminal, and a
   build needs no key. If you stop after the plan, run
   `unset NZGD_API_KEY` then, or close the terminal.

   The log gets lines that begin with a time and `INFO`, and sometimes
   `WARNING` (for example `429; asking again in <n> s`, or
   `record <n> is held back`). If the run ends with status 0, these lines
   are not faults.

   While it runs, `gex sync status "$SYNC"` says that a gex sync command
   works on this data folder now, and names its process: the run is still
   working, so wait. If status no longer says so, and the last line of the
   log is not `ended with status <n>`, the run was cut off: read
   [Recover a stopped sync](recover-a-stopped-sync.md), which begins with
   `gex sync status`.

   When the run went well, the last two lines of the log are
   `run <name>: <n> files fetched, <n> archived, <n> renamed; the report is <path>`
   and `ended with status 0`. The first may also say
   `not done, for the next run:` and name files not fetched or records
   held back. These are not faults: the next run tries them again.

   If the status is 1, the line before it begins `Error:`: the run
   stopped. That message can name options, and one of them carries out
   the plan as it is. Do not give any of them. Go to
   [Recover a stopped sync](recover-a-stopped-sync.md): its section 1
   asks `gex sync status "$SYNC"` how the sync stands.

7. Ask how the sync stands again:

```bash
gex sync status "$SYNC"
```

   It says `State: the last run ended as done.`, as in step 2.

## Part 2: build the databases

Do not run `gex sync run` between `gex index` and `gex build-db`: all the
steps of a build must read one state of the mirror. While `gex index` and
`gex extract` run, they hold the sync's lock, so a sync is refused then.
Between the steps, nothing stops a sync.

This part is for the account that owns the data folder and runs the sync.
To build under an account that may read the data folder and not write in
it, as a researcher does to check a change of the code, follow
[A workspace of your own on the shared data](a-workspace-of-your-own.md)
instead.

8. Bring the package up to date, then make a new workspace for the build.

   Each database stores the version of the package that built it
   (`package_version`), and that version is fixed when
   uv sync --all-extras --dev runs. If the code of the clone changed since
   then, for example after git pull, run it again, in the folder of the
   clone:

```bash
uv sync --all-extras --dev
```

   Then check that the version names the commit of the clone:

```bash
gex --version
git -C /path/to/the/clone rev-parse --short HEAD
```

   `gex --version` prints a version such as `0.0.1.dev1349+gdfb190cab`.
   The letters after `+g` are the start of the commit that was installed;
   git prints the start of the commit of the clone, here dfb190ca. One of
   the two must be the start of the other, as here. If not, run
   uv sync --all-extras --dev in that clone again. A date after the
   commit, such as `.d20261211`, means that the clone had changes not
   committed when it was installed: it is not part of the commit.
   (`git_commit`, which each database stores too, is read when the build
   runs, so in a checkout it is right either way. For a database built by an
   installed release, it is the other way: `package_version` is exact, and
   `git_commit` holds `v` and that version, the name of the release's tag.)

   Then make the new workspace. Copy into it the configuration and
   the location assignments of the last build. A record keeps its place
   names from one build to the next because you copy
   `location_assignments.csv.gz`: the build only adds the new records to
   it. Keep the workspace of the last build as it is.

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
   begins with `/`: a relative path is read from the workspace, and the
   new workspace is in another place.

9. Make the record index. On the real data, never add an option to this
   command.

```bash
gex index "$NEW"
```

   None of the lines it prints is a fault:
   - `Records placed by their Northings/Eastings`: the catalog gives 0 for
     the latitude and longitude of the records made since November 2024,
     so their place comes from their Northings and Eastings.
   - `Records with no place at all`: the catalog gives these records
     (named by NZGD's id) neither a latitude and longitude nor Northings
     and Eastings. They stay in the index, with the place names
     `unclassified`.
   - `Records given place names in the location assignments`: the records
     new since the last build got their place names, in
     `location_assignments.csv.gz`. Those with the place names
     `unclassified` are outside the boundary files, or have no place.
   - `Records with no value of each model`: for each model, how many
     records have no value (no place, or a place outside the model's map).

   In December 2026 the index had 220,899 rows, about 22,600 records were
   placed by their Northings and Eastings, and the step took about
   2 minutes.

10. Extract the results from the files of each record. The step takes
    about 2 hours, so run it as [Long steps](#long-steps-and-a-closed-terminal)
    shows:

```bash
nohup bash -c 'gex extract "$1"; echo "ended with status $?"' _ "$NEW" > "$NEW/logs/extract.log" 2>&1 &
```

   The log gets a progress bar for each part of each stage. Each bar
   begins with the name of its stage, such as `cpt:` or
   `spt (AGS files):`. The log also gets many lines from the libraries
   that read the source files. A run on the real data that went well, in
   December 2026, gave about these:
   - about a hundred thousand lines with `WARNING` from pdfminer, the
     library that reads PDF files, most of them
     `Cannot set gray non-stroke color`;
   - some fifteen thousand Python warnings, lines with
     `WARNING py.warnings`, each followed by the line of code that gave
     it. Most of them are `its AGS file gives no diameter`, from the
     package, or `Data Validation extension is not supported`, from
     openpyxl, the library that reads workbooks;
   - about ten lines with `ERROR python_ags4`, from the library that reads
     AGS files.

   Each is about one source file: a part of it that could not be read, or
   a value that it lacks, such as the diameter of a borehole. The step
   goes on with the other files. They are not faults of the step, and
   their numbers change as the files of NZGD change.

   The step went well if the last line of the log is
   `ended with status 0` (the exit status of `gex extract`), and each
   stage left its statement:

```bash
ls "$NEW/results/statements"
```

```text
cpt.json  dilatometer.json  index.json  spt.json  velocity.json
```

   If the log ends with another status, the step failed: the lines
   before it say why. To read only the lines of the package itself, its
   own warnings and errors without those of the libraries, search the
   log for the package's name:

```bash
grep -a -E 'geotech_extract(\.|/[a-z_/]+\.py:)' "$NEW/logs/extract.log" | less -S
```

   `-a` makes grep show the lines even where the log holds characters
   that grep does not take for text. A line found holds the time (at
   times after a progress bar), then the level, INFO, WARNING or ERROR,
   then where in the package it was written: the name of a module, such
   as geotech_extract.cpt.supplemental_record, or, for a Python warning,
   py.warnings, then the file of the package and the line in it, such
   as geotech_extract/borehole/ags_miner.py:2629.

   On the real data this finds some thirteen thousand lines, nearly all
   `its AGS file gives no diameter`: an AGS file that gives no diameter of
   the record's hole (no `HDIA_DIAM` that is a number other than 0). To
   see the others, nine in December 2026, leave those out:

```bash
grep -a -E 'geotech_extract(\.|/[a-z_/]+\.py:)' "$NEW/logs/extract.log" | grep -a -v 'its AGS file gives no diameter' | less -S
```

   Of a failure, the search finds little: not the line `Error: ...` of a
   refusal, and of a traceback at most its last line, where the error is
   one that the package defines, such as
   geotech_extract.config.ConfigError. So when the status is not 0, read
   the end of the log:

```bash
tail -n 30 "$NEW/logs/extract.log"
```

11. Make the as-extracted database and the site context. On the real data,
    never add an option to this command.

```bash
gex build-db "$NEW"
```

   It reads the shared registry of ids, and adds the new ids to it. It
   prints three lines: `as_extracted.db: Summary(...)`,
   `site_context.db: {...}`, and the registry of ids that the build
   numbered with, with how many ids it holds after the build (step 3 of
   [Practise first](#practise-first) shows them). The path of the
   registry must be `<root>/nzgd/state/id_registry.db`. If it is not,
   stop and tell the person who looks after the data. In the first line:
   - `retired` counts every id in the registry that this build does not
     hold: ids retired by this build or by any build before it. It grows
     a little from build to build (125 in December 2026). `gex build-db`
     refuses by itself a build that would retire too many at once.
   - `tests_without_a_depth` counts the SPT tests left out because their
     file gives them no depth, and `layers_without_a_top` the soil layers
     left out because their log gives them no top.

   None of these is a fault. The step took about 15 minutes in December
   2026.

12. Make the curated database:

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
curated.db: 7 records, 1 soundings, 2 boreholes, 4 profiles, 2 dilatometer tests
```

   The words "rejected", "held empty", "folded" and "merged" are decisions
   of curation, not faults. The glossary explains each:
   [rejected](../glossary.md#rejected),
   [emptied channel](../glossary.md#emptied-channel),
   [folded copy](../glossary.md#folded-copy),
   [merged record](../glossary.md#merged-record). The step took about
   11 minutes in December 2026. The build ends here.

13. If you want one file to hand over, put the curated database and the
    site context together:

```bash
gex combine "$NEW"
```

   You see `combined.db: <n> rows` (181 on the practice workspace).
   `gex combine` never writes over a combined file. If `combined.db` is
   already there, move it away first.

14. If you want them, make the summary and the Vs30 estimates:

```bash
gex summary "$NEW"
gex vs30 "$NEW"
gex combine "$NEW" --with-vs30
```

   You see `record_summary.csv: 9 records` on the practice workspace; then
   the counts of the Vs30 estimates, which end
   `vs30_estimates.db: 3 tests; ...`; then
   `combined_with_vs30.db: 230 rows`. On the practice workspace no test
   has an estimate: its tests are too shallow, so each is `not eligible`.
   This is not a fault. The Vs30 estimates are not part of the published
   database.

15. When the checks below pass, the new workspace is the last build. Write
    its path down: the next update copies from it, and a lost registry is
    made again from it. Then keep a dated copy of the registry, which no
    one can change by mistake. Do this when no build is running:

```bash
COPIES=/path/to/your/folder/of/registry/copies
mkdir -p "$COPIES"
cp "$ROOT/nzgd/state/id_registry.db" "$COPIES/id_registry_$(date +%Y-%m-%d).db"
chmod a-w "$COPIES/id_registry_$(date +%Y-%m-%d).db"
```

   A copy is right only as of its date. Never copy it back after a later
   build: the ids that the later build gave would then be given again to
   other tests.

## How to check the result

1. No step printed a line that begins `Error:`, or ended with a
   `Traceback`. Right after a step, `echo $?` prints `0` if it went well.
   For a step run with nohup, the last line of its log says the status.
2. The folder of the databases holds the three files of the build:

```bash
ls "$NEW/databases"
```

   You see `as_extracted.db`, `curated.db` and `site_context.db`, and the
   files of steps 13 and 14 if you made them.

3. Count the records and tests of the new build and of the last build.
   Save these lines as a file `counts.py` in a folder of your own, put
   your two folders in it, and run it there with python counts.py.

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

4. Check that the new build kept every id of the last build. The counts
   of step 3 do not show this. `$LAST` must be the last build: the
   workspace you wrote down in step 15 of the last update.

```bash
gex compare "$LAST/databases/as_extracted.db" "$NEW/databases/as_extracted.db" --ids-only --no-values
```

   Each `as_extracted.db` holds a copy of the registry of ids, in its
   table `id_registry`. The command looks for each id of the last build's
   copy (A) in the new build's copy (B): the same kind and number, for the
   same record of the same source, given by the same build
   (`first_build_id`). A file that NZGD renamed or changed keeps its id,
   so its name and its content are not compared. An id that the new build
   lists as retired counts as kept: its number still means the same test,
   and is given to no other, but the test itself has left the databases.
   The retired ids are in the table `retired_id`, and the whole comparison,
   without `--ids-only`, shows a line for it when it differs. The command
   only reads the two databases. With `--ids-only` it prints only the line
   of counts below, with or without `--no-values`; give `--no-values` all
   the same, as rule 7 of [AGENTS.md](../../AGENTS.md) asks of a coding
   assistant for every `gex compare`. You see (practice workspace):

```text
ids of A that B does not keep: 0 of 18
```

   The second number, the ids of the last build, was about 166,000 in
   December 2026, and the command took a few seconds. The first number is
   always 0, and the command then ends with the exit status 0.

   If the first number is not 0, the new build was numbered with the
   wrong registry. Hand nothing over, and do this:

   1. Move the registry, the new databases and the new reports aside. Do
      not delete them, and never hand them over. The reports hold the
      wrong ids too:

```bash
mv "$ROOT/nzgd/state/id_registry.db" "$ROOT/nzgd/state/id_registry.db.wrong-$(date +%Y-%m-%dT%H%M)"
mv "$NEW/databases" "$NEW/databases.wrong-$(date +%Y-%m-%dT%H%M)"
mv "$NEW/reports" "$NEW/reports.wrong-$(date +%Y-%m-%dT%H%M)"
```

   2. Make the registry again from the last build:

```bash
gex restore-registry "$LAST"
```

   3. Do steps 11 to 14 again, then these checks. On this path too, give
      `gex build-db` no option. If it refuses, read its heading under
      [If it refuses](#if-it-refuses).

5. Check that each database you hand over is sound. `gex compare` does not
   check that a file is sound: a damaged file can still give `Equal.`.
   SQLite's own check, `PRAGMA quick_check`, reads the whole file. Save
   these lines as a file `sound.py` in the folder of `counts.py`, put the
   path of the new databases in it, and run it there with python sound.py.
   Add to the list any other file of `$NEW/databases/` that you hand over,
   such as `combined.db`.

```python
import sqlite3

new = "/path/to/the/new/workspace/databases"
for name in ["curated.db", "site_context.db"]:
    con = sqlite3.connect(f"file:{new}/{name}?mode=ro", uri=True)
    print(name, con.execute("PRAGMA quick_check").fetchall())
    con.close()
```

   You see (practice workspace):

```text
curated.db [('ok',)]
site_context.db [('ok',)]
```

   `[('ok',)]` is the answer of a sound file. On the real `curated.db` the
   check took about 4 minutes in December 2026. If a file gives any other
   answer, it is damaged: do not hand it over. Do steps 11 to 14 again,
   which make the databases anew, then these checks.

## What to hand over, and what never leaves the group

Each file that a build leaves in `$NEW/databases/` and `$NEW/reports/`
is named in one of the two lists below. Hand over only a database that
check 5 of [How to check the result](#how-to-check-the-result) found
sound (`PRAGMA quick_check` answered `[('ok',)]`).

Hand over, from `$NEW/databases/`:

- `curated.db` and `site_context.db`, together; or `combined.db`, which
  holds both in one file. This is the data to use. Each file describes
  itself in its tables `data_dictionary`, `vocabulary` and `build_info`.
- The table `id_registry` inside these databases goes with them: it is
  part of the data. It is a copy of the registry of ids as of this build,
  and gives, for each id, the record and the reading it stands for. Its
  `data_dictionary` describes it.
- If asked: `$NEW/reports/record_summary.csv`, with one row for each record
  of the catalog.
- If asked: the Vs30 estimates (`vs30_estimates.db`, or
  `combined_with_vs30.db`). Say that they are not part of the published
  database.
- To people who used the old single database: the page
  [Moving from the old database](../migrating-from-the-old-shape.md).
- `as_extracted.db` and the files of `$NEW/reports/curation/`: only to a
  person who asks why curation merged, folded or kept something. Say
  that they are not the data to use. They never go with the databases to
  everyone.

Never hand over these. They never leave the group:

- The sync's folder, `<root>/nzgd/`. The mirror and the archive hold
  NZGD's files, and the reports among them hold personal data. The store
  and the catalog are the sync's own records.
- The file of the registry of ids, `<root>/nzgd/state/id_registry.db`,
  and its dated copies (step 15). The databases already hold its ids, in
  the table `id_registry`. The file is the tool of the builds: a build
  made with a copy of it elsewhere, or a copy put back here later, gives
  the same ids to other tests. Every later build here reads it.
- The `results/` folder of a workspace. The databases are made from it;
  it is not the data.
- The API key. It goes in no file and no message. The one exception is the
  bot's key file, which only the bot's account and root can read (see the
  [set-up of the bot](../the-bot.md#set-the-bot-up-on-a-machine)).

Never delete or move these:

- the shared registry of ids, `<root>/nzgd/state/id_registry.db`;
- the sync's store, `<root>/nzgd/state/sync.sqlite`: it knows each file
  of the mirror and the archive;
- the mirror, `<root>/nzgd/mirror/`: never change a file in it by hand;
- the archive, `<root>/nzgd/archive/`: it holds the files that NZGD no
  longer has;
- the `databases/as_extracted.db` of the last build: it holds the copy
  from which a lost registry is made again;
- the `location_assignments.csv.gz` of the last build: without it, the
  next build must place every record anew (see
  [there are no location assignments at](#there-are-no-location-assignments-at));
- the folder of a run that has not ended, `<root>/nzgd/state/runs/<run>/`:
  the next `gex sync run` takes the run up from its plan there.

## If it refuses

A refused step prints one line that begins `Error:`, and its status
is 1. Only the build has a refusal of more lines: when some stages must
be extracted again, the first cause is on the line that begins `Error:`,
each further cause has a line, and the command that cures them is on the
last line. So even one cause gives two lines (see the three messages from
`there is no statement of what the results` on, below). A refused step
changes nothing, but for `gex index`: a refused `gex index`
removes the statement of the record index that was there, and its line
says what it left and what to run next. Read the message before you add
an option. A
step that ends with a `Traceback` failed: see
[Traceback](#a-traceback-for-example-of-a-full-disk). For a sync run that
stopped, read [Recover a stopped sync](recover-a-stopped-sync.md).

Each stop below has a heading with the first words of its message. Search
this page for the first words of your message. `<...>` stands for a
number, a name or a path.

### The registry of ids is missing

`gex build-db` refuses with one of two messages. They begin:

- `no registry of ids is at <path>`: the new workspace has no
  `databases/as_extracted.db` yet;
- `a database is at <path> and no registry of ids at <path>`: the build of
  the new workspace already ended once, so it has one.

Both messages say first to stop and tell the person who looks after the
data: the registry is lost, or the configuration names the wrong place.
Both name `gex restore-registry`. The first names it with
`<workspace of the last build>`, because the new workspace has no
database to make the registry from. The first also ends by naming the
option that begins a new registry: with the shared registry it is wrong. Do
this:

1. Check `root` in `$NEW/config.toml`. A wrong `root` finds no registry.
   If it was wrong, fix it, and run `gex build-db "$NEW"` again.
2. If `root` is right, the registry is lost. Make it again from the
   `as_extracted.db` of the last build: the last workspace where
   `gex build-db` ended with this registry. First look whether the new
   workspace has one:

```bash
ls "$NEW/databases/as_extracted.db"
```

   If the file is listed, the last build is the new workspace. Give:

```bash
gex restore-registry "$NEW"
```

   If ls says `No such file or directory`, the last build is the one
   before. Give:

```bash
gex restore-registry "$LAST"
```

   You see
   `<path>: made again from as_extracted.db, the database of build <build id>, with its <n> ids ...`.
   The path must be
   `<root>/nzgd/state/id_registry.db`. If it is not, stop and tell the
   person who looks after the data.

3. Run `gex build-db "$NEW"` again.

Why the last build: a registry made again from an older build lacks the
ids given since, and a later build would give those ids again to other
tests. If you made a build in yet another workspace after these two, that
workspace is the last build.

If the workspace of the last build is gone but you have its
`as_extracted.db`, copy that file into the `databases/` folder of the new
workspace before its build, then give `gex restore-registry "$NEW"`.

If no `as_extracted.db` of the last build is left either (the disk that
held every workspace is lost), take the `curated.db` of the last build
that was handed over: for the bot, the newest version on the storage. It
holds the same copy of the registry. Copy it into the `databases/` folder
of the new workspace under the name `as_extracted.db`, then give
`gex restore-registry "$NEW"`. The build of the new workspace writes its
own `as_extracted.db` over that copy. The ids of a later build that was
never handed over are not in it: nobody holds them, and a build may give
them to other tests.

If you give a workspace that has no build, `gex restore-registry` answers
`there is no as-extracted database at <path> to make the registry from ...`.
Do not run `gex build-db` there: with no registry and no database, it
names the option that begins a new registry, and you are back at the
start. Give the workspace of the last build.

### Any step

#### A `Traceback`, for example of a full disk

The step ends with a `Traceback`, not with `Error:`. Its last line is,
for example, `sqlite3.OperationalError: database or disk is full` or
`OSError: [Errno 28] No space left on device`.

Usual cause: the disk is full, or a file cannot be read or written.

What to do:

1. The step failed, whatever it printed before. If `gex build-db` failed
   after it printed `as_extracted.db: Summary(...)`, the registry and
   `as_extracted.db` are already of the new build, and `site_context.db`
   is not. The next two steps fix this too.
2. Make room on the disk, or fix what the last line names.
3. Run the same step again, until it ends with status 0.

#### `Permission denied` under `<root>/nzgd/state`

For example `[Errno 13] Permission denied: '<root>/nzgd/state'`, or
`the lock of the registry of ids, <path>, cannot be held: [Errno 13] Permission denied`
from `gex build-db` or `gex restore-registry`. The same holds for a
message of `gex build-db` that says `this account cannot write` the
registry of ids, its folder or its lock; for `the lock <path> is not there`;
and for `the sync's store <path> cannot be read without writing`.

Usual cause: you work as another account than the one that owns the
folders under `<root>/nzgd/`, or their modes are wrong.
`ls -ld "$ROOT/nzgd/state"` shows the owner in its third column. Then
there are two cases.

You are a reader: your account may read the data folder, and the sync and
the shared builds are another account's.

1. If you do not work in a workspace of your own yet, build in one, with
   a copy of the registry of ids:
   [A workspace of your own on the shared data](a-workspace-of-your-own.md).
   Your `gex index` and `gex extract` need no write access to the data
   folder; your `gex build-db` numbers with your copy.
2. If you do, and the message is `the lock <path> is not there` or
   `the sync's store <path> cannot be read without writing`, only the owner
   can fix it: ask the owner, as
   [If it refuses](a-workspace-of-your-own.md#if-it-refuses) on that page
   says.
3. Never change the owner or the modes of the folders, and never run
   `gex sync run` there.

You are the owner: you run the sync and the shared builds, and the
folders should be yours.

1. Check that every folder and file under `<root>/nzgd/` is yours, and
   that you may write each folder: a copy or a move by another account
   can leave some of them its own.
2. Do not change the owner or the modes yourself, and never make them
   writable by a group. The administrator of the machine gives
   `<root>/nzgd/` and the workspaces to the account that runs the sync and
   the builds.

#### `workspace <path> is in use by another run`

Usual cause: another command of `gex` is running in this workspace now.

What to do: wait until it ends. `pgrep -af gex` shows the commands of
`gex` that are running.

#### `the record index not found at <path>; run gex index first`

Also other files: `<file> not found at <path>; run <command> first`.

Usual cause: a step was left out, or was refused.

What to do: run the step that the message names. For
`gex restore-registry`, read
[The registry of ids is missing](#the-registry-of-ids-is-missing) instead.

#### `results/record_index.csv.gz is not a whole gzip file`

Also `results/record_index.csv.gz is empty`. Both go on
`it is cut short or damaged`. This comes from `gex index`, `gex extract`
and `gex summary`. `gex build-db` says
[there is no statement of what the record index at <path> was made from](#there-is-no-statement-of-what-the-record-index-at-path-was-made-from)
instead.

Usual cause: the record index was damaged after `gex index` wrote it, for
example by a copy of the workspace that stopped part way.

What to do: move the file out of the folder `results`, then run
`gex index "$NEW"`, which writes it anew. Then run the step that refused
again, if it was not `gex index`. Run `gex extract "$NEW"` only if a step
then asks for it. The same catalog gives the same index, so the results
of `gex extract` still hold. Where the catalog changed since the index was
made, `gex build-db` and `gex summary` refuse the new index, and their
messages name `gex extract`.

From `gex index`, the message ends as every refusal of `gex index` does:
the statement of the record index was removed. With
`--new-location-assignments`, the run also began a file of location
assignments that holds no record: read
[--new-location-assignments was given](#--new-location-assignments-was-given-but-there-are-already-location-assignments-at)
before you run `gex index` again.

#### `the lock <root>/nzgd/state/lock cannot be held shared now`

The message goes on `it is held by gex sync run ...`. This comes from
`gex index` or `gex extract`.

Usual cause: a sync is running.

What to do: wait until it ends, then begin again at step 9 (`gex index`).

#### `run <name> of the sync of <path> has not ended and is at phase apply`

The message goes on `its plan is half carried out, and the mirror half applied`.

Usual cause: a sync run stopped while it moved files into the mirror.

What to do: run `gex sync run "$SYNC"`. It finishes the run, with no key
and no network. Then begin again at step 9 (`gex index`).

### `gex index`

#### `there are no location assignments at`

Usual cause: a new workspace, without the file of the last build.

What to do: copy `location_assignments.csv.gz` from `$LAST` (step 8).

If the file of the last build is lost, the only way left is to place
every record anew from the boundary files. An old record may then get
other place names than in the last build: say so when you hand the
databases over. The option for it is `--new-location-assignments`. The
message says so too: it names the option, but only for data that has no
build yet, such as the practice workspace, or if the assignments of the
last build are lost.

#### `--new-location-assignments was given, but there are already location assignments at`

Usual cause: the option was given where the file is already there. Or
an earlier `gex index` with the option was refused: the file that it
began holds no record.

What to do: leave the option out. With a file that holds no record,
`gex index` then places every record anew from the boundary files, as
the option does. The message of the refused run names another way: move
the file that it began, which holds no record, away, and give the option
again. Both end with the same file.

The message also says to start afresh only if the assignments of the last
build are lost. If they are, read
[there are no location assignments at](#there-are-no-location-assignments-at),
and tell the person who looks after the data before you go on.

#### `there is no catalog of the source at <path>, where source.root puts it`

Usual cause: `root` is wrong, or no sync has run under it.

What to do: fix `root` in `$NEW/config.toml`.

#### `<setting> names <path>, which does not exist`

Usual cause: a file named under `[context]` was moved.

What to do: fix the path in `$NEW/config.toml`.

#### `state/investigation_catalog.csv.gz is not a whole gzip file`

Also `... is empty`. Both go on `it is cut short or damaged`. For a
catalog that `investigation_catalog` names, the message begins with its
folder and its name instead.

Usual cause: the catalog was damaged after the sync wrote it, for example
by a copy that stopped part way.

What to do: stop, and tell the person who looks after the data. Where the
sync wrote the catalog, the next run of the sync that ends as done writes
it anew ([Part 1](#part-1-bring-the-mirror-up-to-date)). A run with
`--plan-only` does not. Then run `gex index "$NEW"` again.

The message ends as every refusal of `gex index` does: the statement of
the record index was removed. With `--new-location-assignments`, the run
also began a file of location assignments that holds no record: read
[--new-location-assignments was given](#--new-location-assignments-was-given-but-there-are-already-location-assignments-at)
before you run `gex index` again.

#### `<workspace>/location_assignments.csv.gz is not a whole gzip file`

Also `... is empty`. Both go on `it is cut short or damaged`. `<workspace>`
is the name of the folder of the workspace.

Usual cause: the file was damaged after `gex index` wrote it, or when it
was copied from `$LAST` (step 8).

What to do: keep the file as it is, stop, and tell the person who looks
after the data. Do not delete it, and do not give
`--new-location-assignments`: an old record may then get other place
names than in the last build. If the file was copied from `$LAST`, and
the file there is whole, that person may copy it again. If the file of
the last build is itself damaged, this page names no other copy: that
person decides what to do. Then run `gex index "$NEW"` again. The message
ends as every refusal of `gex index` does: the statement of the record
index was removed.

### `gex extract`

#### `there is no mirror of the source at <path>`

Usual cause: `root` is wrong.

What to do: fix `root` in `$NEW/config.toml`.

#### `no record of the index has a folder of source files in <path>`

Usual cause: the folder of the files is wrong.

What to do: fix `root`, or `files_dir`, in `$NEW/config.toml`.

### `gex build-db`

#### `no registry of ids is at`

Read [The registry of ids is missing](#the-registry-of-ids-is-missing).

#### `a database is at <path> and no registry of ids at <path>`

Read [The registry of ids is missing](#the-registry-of-ids-is-missing).

#### `the registry of ids at <path> is behind the database at <path>`

If the message goes on `in <n> ids` and then `and ahead of it in <n>`, this
is not your heading: read the next one, and move nothing.

Usual cause: an older copy of the registry was put back, for example a
copy from your folder of registry copies.

What to do:

1. Move the registry file aside. Do not delete it:

```bash
mv "$ROOT/nzgd/state/id_registry.db" "$ROOT/nzgd/state/id_registry.db.put-back-$(date +%Y-%m-%dT%H%M)"
```

2. The database that the message names (`behind the database at <path>`)
   is of the last build, unless a build in another workspace came after
   it. Give `gex restore-registry` the workspace of the last build.
3. Run `gex build-db "$NEW"` again.

#### `the registry of ids at <path> disagrees with the database at <path>`

Also `the registry of ids at <path> is behind the database at <path> in <n> ids`,
when it goes on `and ahead of it in <n>`. Both end by saying that the
registry and the databases built with it have to be looked at by hand.

Usual cause: the registry and the database disagree about ids.

What to do:

1. Stop. Do not run `gex build-db`. Change nothing in the registry or the
   databases.
2. Read the README's section [Ids](../../README.md#ids).
3. The checks are in `geotech_extract/db/assemble.py::_registry`, and the
   registry is explained at the top of `geotech_extract/db/registry.py`.

#### `a registry of ids is at <path>: this is not the first build`

Usual cause: the option for a first build was given where a registry is
already there.

What to do: leave the option out.

#### `this build would retire <n> of the <n> ids of kind <kind>`

The message goes on `that the last build held, more than 5%`. It ends by
naming the option that lets the build through. Do not give it before you
have read this.

Usual cause, one of these:

- a stage of `gex extract` stopped or was cut short;
- the folder of the files is wrong;
- the mirror is half applied;
- this is a build of only part of NZGD, with the shared registry of ids;
- the code was changed, and now knows readings by other keys (the message
  says `what a reading is known by has changed`).

What to do:

1. Find the cause and fix it. Then run `gex build-db "$NEW"` again.
2. A build of part of NZGD needs a registry of its own (see the box at the
   top of this page).
3. If the code was changed, do not let the build through. How a reading
   is known is explained at the top of `geotech_extract/db/registry.py`.

Letting the build through takes those tests out of its databases, and
lists their ids as retired: no other test is ever given them, and a test
that comes back takes its old id again. It is right only when you have
checked that the tests are truly gone from NZGD. The option is
`--allow-mass-retirement`.

#### `a registry of ids is at <path>, in this workspace`

The message goes on `but its builds now number with the registry at <path>`.
It also comes from `gex restore-registry`.

Usual cause: the workspace was copied with its own `state/` folder.

What to do: on the real data the shared registry of ids is the one to
number with. Move the workspace's `state/id_registry.db` out of the
workspace (do not delete it), then run the step again.

#### `the lock <path>/id_registry.lock cannot be held exclusively now`

It also comes from `gex restore-registry`.

Usual cause: another build uses the registry now.

What to do: wait until it ends.

#### `there is no statement of what the record index at <path> was made from`

Usual cause: `gex index` did not end, or the record index was copied in.

What to do: run `gex index "$NEW"`, then `gex extract "$NEW"`.

A build refused for several causes of the next three kinds names each on
a line of its own. The last line is one command that cures them all.

#### `there is no statement of what the results of <stages> were made from`

Usual cause: a stage of `gex extract` stopped before it ended.

What to do: run the command on the last line of the message, such as
`gex extract "$NEW" --only cpt`.

#### `the results of <stages> were extracted from another record index`

Usual cause: `gex index` was run again after `gex extract`.

What to do: run the command on the last line of the message.

#### `the stage <stage> was run with other settings than those of the configuration now`

Usual cause: `config.toml` changed after `gex extract`. Each stage that
was run with other settings has a line, which names the settings.

What to do: run the command on the last line of the message, or set the
settings back.

#### `the raster of context.models.<model> is not the file that gex index sampled`

Usual cause: a model raster changed after `gex index`.

What to do: run `gex index "$NEW"`, then `gex extract "$NEW"`.

#### `the record index was made from the catalog of another run of the sync`

Also `... of another sync than the one whose mirror ... read`.

Usual cause: the results were not made together: a sync run ended, or
`root` changed or was moved, between the steps.

What to do: run `gex index "$NEW"`, then `gex extract "$NEW"`. Do not run
a sync until `gex build-db` has ended.

#### `were extracted from different states of the source files`

The message adds `(a run of the sync ended between them)`. Also
`were extracted from the files of different syncs, or of a sync that was moved`.

Usual cause: the results were not made together: a sync run ended, or
`root` changed or was moved, between the steps.

What to do: run `gex index "$NEW"`, then `gex extract "$NEW"`. Do not run
a sync until `gex build-db` has ended.

#### `the databases were not built: <file> is not a whole parquet file`

Also, for a CSV file of a stage, `the databases were not built: <file>`
and then `is empty`, `is not a whole CSV file` or `holds bytes that are
not text (UTF-8)`. `<file>` is a file of a stage, by its folder and its
name, such as `cpt_trace/<record>.parquet` or `results/cpt_sheets.csv`.
The message ends with the command to run again:
`gex extract --only <stage>`, with the stage that wrote the file.

Usual cause: the file was damaged after its stage wrote it, for example
by a copy of the workspace that stopped part way.

What to do: run the command that the message names, such as
`gex extract "$NEW" --only cpt`. Then run `gex build-db "$NEW"` again.
Some damaged files are not seen: a CSV file cut short between two rows can
still build, with no message.

### `gex restore-registry`

#### `there is no as-extracted database at <path> to make the registry from`

Usual cause: you gave a workspace with no build, such as a new one.

What to do: do not run `gex build-db` there. Give the workspace of the
last build: read [The registry of ids is missing](#the-registry-of-ids-is-missing).

`gex curate` says another thing when there is no as-extracted database:
`the as-extracted database not found at <path>; run gex build-db first`.
From `gex curate`, that means that `gex build-db` did not end in this
workspace: run step 11.

#### `a registry of ids is already at <path>; a registry is never written over`

Usual cause: the registry is there.

What to do: it depends on what `gex build-db` said before.

- If it said that the registry is behind the database, follow [that
  entry](#the-registry-of-ids-at-path-is-behind-the-database-at-path)
  from its step 1. `gex restore-registry` makes the registry again only
  where none is there.
- Else do nothing. There is nothing to make again.

### `gex combine`

#### `<path>/combined.db is already there; a combined file is made new`

Usual cause: `gex combine` was run before in this workspace.

What to do: move the old file away, or give another name with `--output`.

#### `<path> holds the Vs30 estimates of the build <id>`

Also `the Vs30 estimates of <path> were made from another curation`. This
comes from `gex combine "$NEW" --with-vs30`.

Usual cause: `gex build-db` or `gex curate` was run again after
`gex vs30`.

What to do: run `gex vs30 "$NEW"` again.

### `gex summary`

#### `<path> is not the record index that <path> was built from`

Usual cause: `gex index` was run again after the build.

What to do: run `gex extract`, `gex build-db` and `gex curate` again, as
the message says.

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
- How a run of the sync works, phase by phase:
  [How the sync works](../how-the-sync-works.md).
