# Recover a stopped sync

- **What this page is for:** it shows you how to find why a run of the
  sync stopped, and what to do about it.
- **When you need it:** when `gex sync run` ended with a line that begins
  `Error:`, or when `gex sync status` does not say that the last run ended
  as done.
- **Before you start:** you need the workspace of the sync (its
  `config.toml` names `root` and `types`) and its folder `<root>/nzgd/`.
  Sections 1 and 2 need no network and no API key.

**Where you work.** The commands of this page name the workspace of the
sync `$SYNC`, which you set in section 1, so you can give them in any
folder. The commands `gex` and python on this page are those of the
environment where the package is installed. If you work from a clone of
the repository, activate its environment in each new terminal:

```bash
source /path/to/the/clone/.venv/bin/activate
```

In most shells your prompt then begins with (geotech-extract). Then `gex`
and python are found in any folder, and `gex --version` prints the version
of the package.

The words of the package are explained in the
[glossary](../glossary.md). The times in the
names of runs and in the messages are in UTC (they end with `Z`). New
Zealand summer time is UTC+13.

`types` in `config.toml` holds NZGD's codes of the types of record to
mirror, such as `SCP` for CPT records. This command lists every code in
the sync's catalog, with NZGD's name of it and its number of records. Set
`DATA` to the folder that the line `Data folder:` of `gex sync status`
names (section 1, step 4 says more):

```bash
DATA=/path/printed/after/Data/folder
python -c 'import pandas as pd, sys; print(pd.read_csv(sys.argv[1], usecols=["Type", "TypeDisplay"]).value_counts().to_string())' "$DATA/state/investigation_catalog.csv.gz"
```

What the next run does with a run begun under other `types` is in the box
below.

> **Read this before you give any option.**
>
> A run that stopped at a safeguard waits at its plan. You can have the
> plan carried out as it is, but only in this order:
>
> 1. Read `report.txt` and `plan.tsv` (section 1, steps 5 and 6).
> 2. Find out why the plan is large (section 2).
> 3. Check the two settings of `config.toml` that most often make a plan
>    large. `types` must hold the types of the newest run that ended as
>    done, unless you changed them on purpose (section 1, step 4).
>    `root` must name the folder of the real mirror: the line
>    `Data folder:` of `gex sync status` shows the folder `<root>/nzgd`
>    (section 1, step 2). If either is wrong, fix it, and do not carry
>    this plan out. Section 2 says what to do instead.
> 4. Only after you have checked every action and found each one correct,
>    and only within 24 hours of the start of the run, give the option.
>    The run then makes the plan again from the same listing. If that plan
>    is the same as the one you read, action for action, the run carries
>    it out: it fetches, archives and renames every file that the plan
>    names. If not, it writes the new plan and stops again.
>
> Never give the option to see what happens. The option is
> `--allow-large-plan` (section 3).
>
> A run that has not yet begun to change the mirror (it is before its
> phase `apply`) can be ended by hand. Nothing in the mirror is moved.
> Files that the run already fetched are thrown away. The next
> `gex sync run` lists NZGD again from the start (about 90 minutes). This
> is right when the listing may be wrong (section 2 says for which stops),
> or when you want a new listing within 24 hours. It does not help a stop
> that a new run meets again in the same way. You do not need it after you
> fix `types`: the next `gex sync run` ends a waiting run whose types
> differ from those in `config.toml`. A run at phase `fetch` or later is
> not ended: the next `gex sync run` finishes it with the types it began
> with. The option is `--abandon`. If you gave `--allow-large-plan` and
> then find that the plan is wrong, read
> [The option was given and the plan is wrong](#the-option-was-given-and-the-plan-is-wrong).

## Practise first

You can practise this page on a practice sync before you meet a real
stop. A practice sync is a workspace and a data folder of made-up records,
made by real runs of the sync on a made-up NZGD that is part of the
package's tests. It asks NZGD nothing and needs no API key. The practice
command makes one in the state you choose. Give it in the folder of the
repository, with the environment active:

```bash
python -m tests.sync.practice make ~/gex-practice-sync --state stopped-at-plan
PRACTICE_SYNC=~/gex-practice-sync
SYNC=~/gex-practice-sync/workspace
```

You see:

```text
Made a practice sync in .../gex-practice-sync, state stopped-at-plan: the workspace .../gex-practice-sync/workspace and the data folder .../gex-practice-sync/data/nzgd (marked as practice: gex sync never reads the API key for it). Next: gex sync status .../gex-practice-sync/workspace
```

The second line names the practice folder `PRACTICE_SYNC`, and the third
names its workspace `SYNC`: the commands of this page then work on it as
they are. The command writes over nothing: if the folder is there from an
earlier try, delete it, or choose another name.

The word after --state chooses how the sync stands:

| State | How the sync stands | What you practise |
| --- | --- | --- |
| `done` | The last run ended as done. | Nothing to recover: Part 1 of [Run a sync and a build](run-a-sync-and-a-build.md#practise-the-sync). |
| `stopped-at-plan` | A run stopped at its plan, for a typo in `types`. | Section 5, step by step. |
| `interrupted-in-fetch` | A run was stopped (Ctrl-C) while it fetched. | Section 1: the next run takes it up by itself. |
| `interrupted-in-apply` | A run was stopped (Ctrl-C) as its apply began. | [The run stopped in its apply or its catalog](#the-run-stopped-in-its-apply-or-its-catalog): `gex sync run "$SYNC"` itself finishes the run, with no key and no network, on the practice sync too. |

Then follow the page. These work on the practice sync as on the real one:
`gex sync status "$SYNC"`, reading the report, the plan and the log,
`gex sync run "$SYNC" --abandon`, and fixing `config.toml`. On the
practice sync, `gex sync status "$SYNC"` says so after its first line:

```bash
gex sync status "$SYNC"
```

```text
Data folder: .../gex-practice-sync/data/nzgd
This is a practice data folder: the steps that ask NZGD run with python -m tests.sync.practice run.
State: run ... stopped, and waits for a person: the next run cannot get past its stop without one.
```

`gex sync run` and `gex sync verify` are refused on a practice sync, where
they would read the key, so that nothing is asked of NZGD:

```bash
gex sync run "$SYNC"
```

```text
Error: .../nzgd is a practice data folder (it holds practice-folder.txt): gex sync never reads NZGD_API_KEY for it, so nothing is asked of NZGD. Practise this step with the practice command, from the repository: python -m tests.sync.practice run <the practice folder>. Nothing was asked, and no run was changed
```

The file practice-folder.txt in the practice data folder marks it as one
for practice. Never delete the file practice-folder.txt, and never copy it
into another folder: it is the only thing that keeps gex sync from asking
NZGD for this folder, and a copy makes another folder look like one for
practice.

So where this page gives `gex sync run "$SYNC"` with the network and the
key, give the practice command in its place, in the folder of the
repository. It runs the sync against the made-up NZGD, and takes
`--plan-only` and `--allow-large-plan` as `gex sync run` does. On the
state stopped-at-plan, the run is taken up and stops at its plan again:

```bash
python -m tests.sync.practice run "$PRACTICE_SYNC"
```

```text
Error: run ... stops at its plan, which trips 2 safeguards: records with files in the mirror that left the configured types: 4, more than the limit of 0; no record of type SPC is listed. ...
```

The practice sync is not the practice workspace of
[Getting started](../getting-started.md). The practice workspace
practises a build, on made-up records whose files the steps of a build
read. The practice sync practises the sync: the files of its mirror are
made-up bytes, which no step of a build can read. Do not build it: its
`config.toml` has no `[context]`, so `gex index` refuses it at once.

## 1. Find the run and read what it says

1. Set the name of the sync's workspace in your terminal, once:

```bash
SYNC=/path/to/the/sync/workspace
```

2. Ask how the sync stands. This asks NZGD nothing, needs no key, and
   changes nothing:

```bash
gex sync status "$SYNC"
```

   For example, for a run that stopped at its plan because of a typo in
   `types`, you see the lines below. They were printed for a made-up sync
   folder of the package's tests (`tests/sync/states.py`), whose root is
   shown here as `/srv/geotech_data`:

```text
Data folder: /srv/geotech_data/nzgd
State: run 20261210T055801Z-2 stopped, and waits for a person: the next run cannot get past its stop without one.
Run: 20261210T055801Z-2, begun 2026-12-10T05:58:01Z, at phase plan.
Why: run 20261210T055801Z-2 stops at its plan, which trips 2 safeguards: records with files in the mirror that left the configured types: 4, more than the limit of 0; no record of type SPC is listed.
Types: configured now DMT, RC, SPC; the last run that ended as done, 20261209T055801Z-1, kept DMT, RC, SCP.
  Configured now but not kept by that run: SPC. Kept by that run but not configured now: SCP.
  Records listed of each type: by run 20261210T055801Z-2, DMT 1, RC 2, SPC 0; by run 20261209T055801Z-1, DMT 1, RC 2, SCP 4.
  A type with no record listed is almost always a typo in types, in config.toml.
Next: the next gex sync run takes run 20261210T055801Z-2 up at its phase plan, if it is given before 2026-12-11T05:58:01Z (24 hours after the run began) and the configured types stay as they are; else it ends the run and begins a new one; it stopped there before, and stops the same way until a person fixes the cause.
Do: read the report, fix what its stop names, then give gex sync run; the page under Read: says how, stop by stop.
Report: /srv/geotech_data/nzgd/state/runs/20261210T055801Z-2/report.txt
Plan: /srv/geotech_data/nzgd/state/runs/20261210T055801Z-2/plan.tsv
Log: /srv/geotech_data/nzgd/state/runs/20261210T055801Z-2/run.log
Read: docs/tasks/recover-a-stopped-sync.md
```

   Each line begins with what it tells:
   - `State:` how the sync stands. Find it in the table of step 3.
   - `Run:` the newest run, when it began, and its phase, or how it ended.
   - `Why:` what stopped the run, and the first sentence of its message.
     Find that message in section 2.
   - `Let through:` the safeguards of a plan that `--allow-large-plan`
     let through, which the next `gex sync run` carries out. The line is
     there only for such a run: read
     [The option was given and the plan is wrong](#the-option-was-given-and-the-plan-is-wrong).
   - `Types:` the types of record (step 4).
   - `Next:` what the next `gex sync run` will do.
   - `Do:` what you do now.
   - `Report:`, `Plan:` and `Log:` the run's files (steps 5 and 6).
   - `Read:` this page. The line is there only when a person must look,
     or when a line `Let through:` is there.

   If it prints a line that begins `Error:` instead, or your version of
   the package has no `gex sync status`, read the reports by hand, as
   [When status cannot tell](#when-status-cannot-tell) shows.

3. Find the state in this table. The first column is how the line
   `State:` begins; the second is the same state as a word, as
   `gex sync status "$SYNC" --json` gives it to a program.

| `State:` begins | State | What to do |
| --- | --- | --- |
| `no run of gex sync run has begun here yet.` | `no_run_yet` | Nothing to recover. Run the sync, as [Run a sync and a build](run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date) shows. |
| `a gex sync command works on this data folder now` | `working` | Wait until that command ends, then ask again. Never delete the lock file. |
| `the last run ended as done` | `done` | Nothing to recover. |
| `the last run ended as planned` | `planned` | Nothing to recover: a run with `--plan-only` made its plan and changed nothing. |
| `the last run was ended as stopped` | `ended_stopped` | If the line ends `A person should look before the next run.`, find the message of `Why:` in section 2. If not, nothing: the next `gex sync run` lists NZGD again. |
| `run <name> stopped, and waits for a person` | `waits_for_a_person` | Find the message of `Why:` in section 2, and do what it says. Read steps 4 to 6 first. |
| `run <name> stopped, and the next gex sync run goes on with it by itself` | `next_run_takes_it_up` | Run `gex sync run "$SYNC"` when you choose, with the network and the key. If the line goes on `it carries out the plan that --allow-large-plan let through`, read [The option was given and the plan is wrong](#the-option-was-given-and-the-plan-is-wrong) first. |
| `run <name> has not ended, and the next gex sync run ends it` | `next_run_ends_it` | Run `gex sync run "$SYNC"` when you choose, with the network and the key. It lists NZGD again, and the new run meets every safeguard again. |
| `run <name> stopped in its apply` (or `catalog`) | `half_applied` | Run `gex sync run "$SYNC"` soon: it finishes the run, with no key and no network. If the line says `A person must look first`, read [The run stopped in its apply or its catalog](#the-run-stopped-in-its-apply-or-its-catalog) first. |

   An adoption of the old mirror that an earlier version of the package
   began, and did not end, also shows `waits_for_a_person`: see
   [the baseline has not ended](#the-baseline-name-has-not-ended).

   After you fix the cause of a stop, `gex sync status` still says that
   the run waits for a person, until a `gex sync run` is given: the store
   holds what the runs noted, not what you did. Only a change to `types`
   in `config.toml` shows at once.

4. Compare the types of this run with the types of the newest run that
   ended as done: the lines under `Types:`. They give the types configured
   now, the types of that run, the types that differ, and the records
   listed of each type. A type with 0 records is almost always a typo in
   `types`, and status then says so on a line of its own.

   To see every code that NZGD has, with NZGD's name of it and its number
   of records, read the sync's catalog. Set `DATA` to the folder that the
   line `Data folder:` names, then:

```bash
DATA=/path/printed/after/Data/folder
python -c 'import pandas as pd, sys; print(pd.read_csv(sys.argv[1], usecols=["Type", "TypeDisplay"]).value_counts().to_string())' "$DATA/state/investigation_catalog.csv.gz"
```

   It prints every code, one on each line, with its number of records.
   In December 2026 its first lines were:

```text
Type  TypeDisplay
HA    Hand Auger                                84634
SCP   CPT - Cone Penetration Test               60424
RC    Rotary Cored borehole                     38280
```

5. If the run stopped at its plan, read the plan, the file that the line
   `Plan:` names. It has one action on each line: its number, its kind
   (`archive`, `rename`, `fetch` or `mark`), the record, the file, where
   the file is, where it goes, and the reason.

```bash
column -t -s $'\t' "/path/printed/after/Plan" | less -S
```

   The list [The reasons in a plan](#the-reasons-in-a-plan) says what each
   reason means. The report, the file that the line `Report:` names,
   counts the actions by kind and reason, under `The plan`.

6. Read the end of the run's log, the file that the line `Log:` names. It
   has the messages of every `gex sync run` that worked on this run, with
   their times. The last lines say what stopped the run, with a traceback
   for the person who reads the code.

```bash
tail -n 30 "/path/printed/after/Log"
```

Now find the message of `Why:` in section 2.

### When status cannot tell

`gex sync status` is refused when the store is of another schema version,
or cannot be read (section 2,
[`gex sync status` was refused](#gex-sync-status-was-refused)); and an
older version of the package has no `gex sync status`. Then read the
reports of the runs by hand.

1. Set two names. `ROOT` is the folder that `root` names in
   `$SYNC/config.toml` (a relative `root` is read from the workspace's
   folder).

```bash
ROOT=/path/to/the/root
RUNS=$ROOT/nzgd/state/runs
```

2. Find the newest run of `gex sync run`, and set `RUN` to its folder (put
   your run's name in place of this one):

```bash
grep -l "^gex sync run" "$RUNS"/*/report.txt | tail -n 1
RUN=$RUNS/20261210T055801Z-2
```

3. Read the start of its report:

```bash
head -20 "$RUN/report.txt"
```

   The first sentence says how the run stands. The words in the list
   below are on one line, so a search for them finds them. `<why>` can go
   on over several lines. In a report that an earlier version of the
   package wrote, the words can be split over two lines.
   - `ended as done`: the run is finished. There is nothing to recover.
   - `plan only`: a run with `--plan-only`. It changed nothing, and it is
     ended.
   - `stopped in phase <phase>: <why>`: the run stopped. `<why>` begins
     with the kind of stop, such as `SyncStop:`, then the message of the
     `Error:` line. Find that message in section 2.
   - `is under way at phase <phase>`: a `gex sync run` is running now, or
     the run was cut off (a crash, or a kill). Look for one that is running
     now: if `pgrep -af "gex sync"` prints a line with `gex sync run`,
     wait until it ends. If it prints nothing, the next `gex sync run`
     takes the run up where it stopped.

4. The types listed of each run are in its report, after
   `Listed records of each configured type:`. The plan is
   `$RUN/plan.tsv`, and the log `$RUN/run.log`.

## 2. What the message means, and what to do

Each stop below has a heading with the first words of its message. Search
this page for the first words of your message: those after `Error:`, or,
in what `gex sync status` prints, those after `Why:` and the words that say
what stopped the run (such as `NZGD gave an answer the sync was not built
for:`). `<...>` stands for a number, a name or a path.

### The run stopped at its plan: a safeguard

The message begins `run <name> stops at its plan, which trips`, then
names each safeguard. Nothing was fetched or moved. The run waits at its
plan. The next `gex sync run` takes it up and makes the plan again from
the same listing, if the run began less than 24 hours before and `types`
is the same. Otherwise the next `gex sync run` ends it and lists NZGD
again.

`gex sync status` shows such a run as `waits_for_a_person`. Once
`types` is changed, or 24 hours after the run began, it shows
`next_run_ends_it`: the next `gex sync run` ends the run and lists NZGD
again.

The message of `gex sync run` then says what to read and which two
settings to check, `types` and `root`. Last, it names three options:
`--abandon`, with when it is right, `--plan-only`, and last of all
`--allow-large-plan`, with the one case it is right for. Do not give any
of them before you have read the box at the top of this page.

#### `no record of type <type> is listed`

Usual cause: a typo in `types` in `config.toml`, such as `SPC` for `SCP`.
Rarely, NZGD no longer has the type.

What to do:

1. Compare with the newest run that ended as done (section 1, step 4).
2. Fix `types` in `$SYNC/config.toml`. `gex sync status "$SYNC"` then
   says that the next run ends the waiting run (`next_run_ends_it`).
3. With the network and the key, run `gex sync run "$SYNC"`. It ends the
   waiting run by itself, because its types differ from those in
   `config.toml`, and lists NZGD again.

Section 5 shows this case step by step.

#### `records with files in the mirror that left the configured types`

Usual cause: a type was taken out of `types`, by a typo (often with the
stop above) or on purpose. The plan sends every file of those records to
the archive.

What to do: if it is a mistake, do as for the stop above. If you took the
type out on purpose, read `plan.tsv`: each such line is `archive`, with
the reason `record left the configured types`. If every line is right,
the plan can be carried out (section 3).

#### `files to archive: <n>, more than the limit of <limit>`

Usual cause: NZGD replaced or removed many files. Or files in the mirror
were changed by hand.

What to do: read the reasons of the `archive` lines of `plan.tsv`. If
each is right, the plan can be carried out (section 3).

#### `records no longer listed: <n>, more than the limit of <limit>`

This stop is rare. The records that a plan marks as no longer listed are
among the known records missing from the listing. The run counted those
against the same limit, `max_records_gone`, at its compare, and if there
were more, it ended the run there, with the listing in doubt (see
[Two stops end the run instead](#two-stops-end-the-run-instead)). So this
stop comes only when `max_records_gone` was lowered after the run's
compare, between two `gex sync run` commands of the run: for example,
when the limit was set back while the run waited at its plan for another
safeguard.

What to do:

1. Read `plan.tsv`. Each record that the plan marks as no longer listed
   has a line `mark` with the reason `record no longer listed`, and each
   file in its folder of the mirror a line `archive` with the same reason.
2. If those records are truly gone from NZGD, raise `max_records_gone`
   under `[source.sync]` in `$SYNC/config.toml` to `<n>` or more, and run
   `gex sync run "$SYNC"` within 24 hours of the run's start. It takes the
   run up, makes the plan again from the same listing, and checks it
   against the other safeguards. When the run has ended as done, set the
   limit back.
3. If you doubt the listing, end the run instead:
   `gex sync run "$SYNC" --abandon`. The next run lists NZGD again. If as
   many records are still missing, that run is ended at its compare, as
   the section linked above says.

#### `held files lost without a copy`

Usual cause: files were deleted or moved out of the mirror by hand.

What to do:

1. Put the same files back where they were, from a copy of the mirror if
   you have one. Then run `gex sync run "$SYNC"`.
2. If you cannot put them back, the plan can be carried out (section 3).
   The store then notes them as lost.

Never move or delete files in the mirror by hand.

#### `files to fetch: <n>, more than the limit of <limit>`

Usual cause: many new files, because the last run was long ago, or
because a type was added to `types`.

What to do: read `plan.tsv`. If it is right, do one of these:

- Carry out this plan (section 3). This changes nothing for later runs.
- Or raise `max_fetched_files` under `[source.sync]` in
  `$SYNC/config.toml` for this one run, and run `gex sync run "$SYNC"`.
  When the run has ended as done, set the limit back (delete the line).
  The limit is there so that a full download is never begun by accident,
  and it holds for every later run.

#### `bytes free: <n>, fewer than the <n> the plan needs`

Usual cause: the disk of `<root>` is too full. The plan needs twice the
bytes that it fetches.

What to do: make room on that disk. Then run `gex sync run "$SYNC"`: it
takes the run up and checks again.

#### `known records missing from the listing that answer when asked for directly`

Usual cause: NZGD's listing left out records that are still there.

What to do:

1. End the run: `gex sync run "$SYNC" --abandon`. A plain
   `gex sync run` within 24 hours would take the run up with the same
   listing, and stop again.
2. Run the sync again later, for a new listing.
3. If the same records are named again, and the rest of the plan is right,
   the plan can be carried out (section 3). These records keep their
   files.

#### The option was given and the plan is wrong

Usual cause: `--allow-large-plan` was given, and the run stopped before
it had carried the plan out (for example, NZGD did not answer). Then you
find that the plan is wrong, for example because of a typo in `types`.

`gex sync status "$SYNC"` shows a line that begins
`Let through: --allow-large-plan let the plan of run <name> through`,
with the safeguards. The plan is final: the next `gex sync run` carries it
out as it stands, with the types the run began with, even after you fix
`types`. The line `Do:` says so.

What to do:

1. Read the plan (section 1, step 5). If every action is right, run
   `gex sync run "$SYNC"` when you choose: it finishes the run.
2. If the plan is wrong, and the line `Run:` says that the run is at phase
   `fetch`, end the run. This needs no network and no key, and moves
   nothing in the mirror:

```bash
gex sync run "$SYNC" --abandon
```

3. Fix what made the plan wrong, such as `types` in `config.toml`. The
   next `gex sync run` lists NZGD again, and its new plan meets every
   safeguard again.

At phase `apply` or `catalog`, the run has begun to move files. It cannot
be ended, only finished: see
[The run stopped in its apply or its catalog](#the-run-stopped-in-its-apply-or-its-catalog).

### Two other stops at the plan

#### `the plan made again from its listing is not the plan written before`

Usual cause: you gave the option that carries out the plan, and the
mirror or the store changed since the plan was written. The new plan is
written in its place.

What to do: read the new `plan.tsv`. Give the option again only if the
new plan is right.

#### `action <n> (<kind> <path>): ...`

For example, the message goes on
`mirror/<name> is named as <name>, a name the archive keeps for its own`.

Usual cause: the mirror holds something that the plan cannot move, put
there by hand.

What to do:

1. Move the folder that the message names out of `<root>/nzgd/`. Do not
   delete it. A record's folder in the mirror is named by NZGD's id, so a
   folder of another name is not a record's.
2. Run `gex sync run "$SYNC"`. It makes the plan again.

Ending the run with `--abandon` does not help: a new run lists NZGD
again, plans against the same folder, and stops in the same way. Step 2
is enough. The option that carries out a plan does not get past this
stop.

### The command was refused before it began

Nothing was asked of NZGD.

#### `environment variable NZGD_API_KEY is not set or is empty`

Usual cause: the key is not set in this terminal.

What to do: set it. The key does not show on the screen. Never write it
in a file. Give the line alone: type or paste the key at its question,
and press Enter. A line pasted together with it is taken as the key. In
bash:

```bash
read -rsp "NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

If that line answers `-p: no coprocess`, your terminal runs zsh. Then
give this line:

```zsh
read -rs "?NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

When the sync command has ended, run `unset NZGD_API_KEY`. An exported
key goes to every program that you start from this terminal, until you
unset it or close the terminal. A build needs no key.

#### `the environment variable NZGD_API_KEY holds a character that cannot be sent`

Usual cause: the key was pasted with a space or a line break.

What to do: set the key again.

#### `is a practice data folder`

Usual cause: `SYNC` names the workspace of a practice sync, which
python -m tests.sync.practice make made (see [Practise first](#practise-first)).
Its data folder holds the file practice-folder.txt, and `gex sync run` and
`gex sync verify` never read the key for it.

What to do: to practise the step, give the practice command in its place,
in the folder of the repository, as [Practise first](#practise-first)
shows. If you meant the real sync, set `SYNC` to its workspace: the first
line of `gex sync status "$SYNC"` names its data folder. Never delete
the file practice-folder.txt, and never copy it into another folder: it is
the only thing that keeps gex sync from asking NZGD for this folder, and a
copy makes another folder look like one for practice.

#### `knows only the source 'nzgd'`

Usual cause: the workspace is not the sync's workspace.

What to do: use the sync's workspace, or set `name = "nzgd"` under
`[source]`.

#### `needs source.root in <file>; there is no default`

Also `source.root names <path>, which is not a folder`.

Usual cause: `root` is missing or wrong in `config.toml`.

What to do: fix `root`.

#### `source.types must be set to a list of strings`

Usual cause: `types` is missing.

What to do: set `types` to the types of the newest run that ended as done.
`gex sync status` is refused too, so read them in its report, as
[When status cannot tell](#when-status-cannot-tell) shows.

#### `configuration file not found`

Also a message that begins with the path of `config.toml`.

Usual cause: `config.toml` is missing, or has a mistake. The message
names it.

What to do: fix `config.toml`.

#### `the sync's folder <folder> is owned by <account>`

The message goes on `not by <account>, who runs gex`. Or it says that the
folder `can be written by its group or by others`.

Usual cause: the folders of the sync belong to another account than the
one you work as. Or others can write in them.

What to do:

1. Work as the account that owns the folders.
2. If you cannot, do not change the owner or the modes of the folders
   yourself, and never make them writable by a group. The administrator
   of the machine gives `<root>/nzgd/` and the workspaces to the account
   that runs the sync and the builds.
3. If the folder can be written by its group or by others, the message
   gives the command that the owner of the folder runs to fix it.

#### `the lock <root>/nzgd/state/lock cannot be held exclusively now`

The message goes on `it is held by <command> (process <n>, since <time>)`.

Usual cause: another command of the sync (`gex sync run` or
`gex sync verify`) is running, or a `gex index` or a `gex extract` that
reads the mirror. `gex sync status "$SYNC"` shows a command of the sync
as `working`, and names it; it names a `gex index` or a `gex extract` in a
line `Readers:`, and the state stays as it was.

What to do: wait until it ends. Never delete the lock file.

#### `--allow-large-plan carries out the plan an earlier gex sync run wrote`

Usual cause: the option was given, but no run waits at its plan that it
can carry out. None waits, the run has not made its plan yet, it began
24 hours ago or more, or `types` changed since it began. The message says
which.

What to do: what the message says. Run `gex sync run "$SYNC"` without the
option.

#### `run <name> has not ended and is at phase <phase>: its plan is final`

Usual cause: `--plan-only` was given while a run carries out its plan.

What to do: run `gex sync run "$SYNC"` without `--plan-only`.

#### `--abandon is given alone`

Usual cause: another option was given with `--abandon`.

What to do: give `--abandon` alone.

#### `no run is unfinished`

Usual cause: there is no run to end.

What to do: nothing.

#### `run <name> is at phase apply: its plan is half carried out`

The message can also say "phase catalog".

Usual cause: you tried to end a run that is moving files into the mirror.

What to do: run `gex sync run "$SYNC"`. It finishes the run. It needs no
key and no network.

#### `the baseline <name> has not ended`

Usual cause: the baseline, which took the old mirror into the sync, did
not end. An earlier version of the package made it.

What to do: what the message says. That version must finish it or end it.

#### `the run's log <path> is a symbolic link`

Also `the run's folder <path> is a symbolic link or a file`.

Usual cause: something was put in the place of the run's log or folder.

What to do: move it out of `<root>/nzgd/`, then give the command again.
Before this refusal, the command may already have ended a waiting run and
begun a new one.

#### `is a sync store of schema version <n>`

The message goes on `this version of gex reads and writes schema version`.

Usual cause: the store, `<root>/nzgd/state/sync.sqlite`, was written by
another version of the package: a newer one, or one too old to bring up
to date.

What to do: use the newest version of the package. Change nothing in the
store. `gex sync status` is refused too: see
[`gex sync status` was refused](#gex-sync-status-was-refused).

### The run stopped while it listed, compared or fetched

The run is left unfinished. The next `gex sync run` takes it up where it
stopped (before its plan, only within 24 hours of its start).

`gex sync status` shows such a run as `waits_for_a_person`, but for the
stops that the next run gets past by itself, which it shows as
`next_run_takes_it_up`: NZGD's request to slow down, `10 failures in a
row`, no answer from the network, Ctrl-C or a signal, and a file in
`staging/` where the folder of a record goes. A run before its fetch that
began 24 hours ago or more is `next_run_ends_it`: the next run ends it and
lists NZGD again.

#### `the API refuses the key`

The message begins with the request, then `401` or `403`.

Usual cause: the key is wrong, or no longer works.

What to do: set a key that works, then run `gex sync run "$SYNC"`.

#### `the API has asked this client to slow down 3 times`

Usual cause: NZGD asked the sync to send fewer requests.

What to do: wait. The next `gex sync run` waits by itself (an hour at
most) before it asks again. `gex sync status` shows the run as
`next_run_takes_it_up`: no person is needed.

#### `the API asks this client to wait <n> s, more than the 3600 s it waits`

Usual cause: NZGD asked for a long wait.

What to do: wait `<n>` seconds, counted from the stop, then run
`gex sync run "$SYNC"`. `gex sync status "$SYNC"` names the time the wait
ends, in its line `Do:`. Do not run it earlier: by itself the next run
holds back for an hour at most. Status shows the run as
`next_run_takes_it_up` or `next_run_ends_it`, and `needs_a_person` is
false: that says the next run can go on with no person, not that the wait
has passed. `Do:` also says what the run you give after the wait does. A
run stopped before its fetch is taken up only within 24 hours of its
start: if the wait ends later, the next run ends it and begins a new one,
which lists NZGD from the start.

The same words can stop a `gex sync verify`. Then wait as long before
either command: no run waits for a verify, so `gex sync run` would ask
NZGD too early as well. While the verify has not ended and no run has
begun since it stopped, `gex sync status "$SYNC"` names the time in its
line `Do:`. The verify's report, `report.txt` in its folder under
`state/runs/`, gives the stop and its time too.

Write the time down when status first names it. The lines of status read
the wait only from the stop that ended the last call. So they name the
wait no longer once you end the run or the verify with `--abandon`, or
once a command given too early is cut off (Ctrl-C, a closed terminal, a
kill) while it holds back: that command has asked NZGD nothing. The wait
still holds in both cases. If you did not write the time down,
`gex sync status "$SYNC" --json` still gives it, in the key
`nzgd_wait_until`, which is read from every stop since the last run that
ended as done. The report of the run or the verify gives it too: its list
`Events` keeps every stop, with its time and the seconds that NZGD asked
for.

#### `10 failures in a row`

The message begins with the request, then the status or `no answer`.

Usual cause: NZGD, its file store or your network does not answer.

`gex sync status` says
`Why: NZGD or the network failed 10 times in a row: ...`, and that the
next run goes on with the run by itself.

What to do: run `gex sync run "$SYNC"` again later. If one record caused
the stop while the run fetched, and it fails again in the next
`gex sync run`, that command passes the record by: it skips the record
and goes on (see [passed by](../glossary.md#passed-by)). A later run
fetches its files.

#### `the request cannot be sent`

Usual cause: a proxy setting in the environment is wrong.

What to do: fix the proxy setting of your terminal, then run again.

#### `the link's host is not a standard address of Azure Blob Storage`

The message begins `GET <host>:` or `HEAD <host>:`, with the host only.

Usual cause: NZGD moved its file store to another host, or an answer of
the API is wrong. The sync asks a file only of a host of the form
`<account>.blob.core.windows.net`, and it sent no request to this one.

`gex sync status` shows the run as waiting for a person: every next run
stops at the same link.

What to do: read the entry of this message in
[Adapt to an API change](adapt-to-an-api-change.md). Ask NZGD whether its
file store moved. Keep the link private. Do not change the code to get
past the stop until NZGD confirms the new host.

#### `an answer this client does not expect`

Also a message about a row, a field or a page of the listing, such as
`record <n> of the listing: it has no field <name>`. That message names
the field as the catalog names it: NZGD may have renamed the field, which
the message does not say.

Usual cause: NZGD had a short fault, or NZGD changed its API.

What to do:

1. Run `gex sync run "$SYNC"` once more, later.
2. If it stops in the same way, read
   [Adapt to an API change](adapt-to-an-api-change.md).

#### `KeyboardInterrupt`, `SystemExit: 129` or `SystemExit: 143`

Usual cause: you pressed Ctrl-C, the terminal was closed, or the computer
shut down. `gex sync status` says `Why: interrupted from the keyboard (Ctrl-C).`
or `Why: ended by a signal (143).` (or `129`), and that the next run goes
on with the run by itself.

What to do: run `gex sync run "$SYNC"` again. To run it so that a closed
terminal does not end it, see
[Long steps](run-a-sync-and-a-build.md#long-steps-and-a-closed-terminal).

#### `No space left on device`

Usual cause: the disk of `<root>` is full.

What to do: make room on that disk, then run again.

#### `the folders of run <name> cannot take its moves`

Usual cause: `mirror/`, `archive/` and `staging/` are not on one disk, or
the account cannot write in one of them. The run is left at phase fetch.

What to do: fix the folders, then run `gex sync run "$SYNC"`. It takes the
run up at phase fetch and keeps the files it fetched. The message also
names `--abandon`, but ending the run does not help here: a new run lists
NZGD again and stops in the same way until the folders are fixed.

#### `staging holds <path>, which is neither a file, a symbolic link nor a folder`

Also `<path> is not a folder but a symbolic link or a file`.

Usual cause: something unexpected is in `staging/`.

What to do:

- If the message ends `the sweep at the start of the next call removes it`,
  a file or a link is where the folder of a record goes. Run
  `gex sync run "$SYNC"`: it removes it first. `gex sync status` shows
  the run as `next_run_takes_it_up`.
- Otherwise, move what the message names out of `<root>/nzgd/`, then run
  again. If `staging/` itself is not a folder (the message ends
  `until a person fixes it`), every run is refused until it is moved.

#### `cannot be stored`

For example
`record <n>: file <id> cannot be stored: both its cleaned name and ...`, or
`record <n>: file <id> cannot be stored: its name <name> is taken`.

Usual cause: two files of one record whose names, once cleaned, are the
same even with their ids.

What to do: change nothing in the store or the mirror. Keep `report.txt`
and `run.log`. The sync cannot go on until its code keeps such a name.
The rule for names is in `geotech_extract/sync/names.py::stored_names`. Start
with the text at the top of that file.

### Two stops end the run instead

Their listing may be wrong, so the run is ended. The next `gex sync run`
lists NZGD again. `gex sync status` shows the state `ended_stopped`.

#### `the listing is short: <n> records listed`

Usual cause: NZGD gave fewer records than it counted.

What to do: run `gex sync run "$SYNC"` again later. `gex sync status`
shows no line `Read:`: no person is needed.

#### `<n> known records are missing from the listing, more than the limit of <limit>`

Usual cause: the listing left out many records, or NZGD removed them.
`gex sync status` says `A person should look before the next run.`

What to do:

1. Run `gex sync run "$SYNC"` again later.
2. If the same happens, and you are sure that the records left NZGD,
   raise `max_records_gone` under `[source.sync]` in `$SYNC/config.toml`
   for this one run.
3. When the run has ended as done, set the limit back (delete the line).
   The limit guards two things: this stop, and the safeguard
   `records no longer listed`. While it is raised, a plan can send the
   folders of many records to the archive without a stop.

### The comparison stopped

The run compares the listing with the store and the mirror before it
makes its plan.

#### `the mirror holds <name>, whose name is not UTF-8`

Also `... whose name has a tab or a line break`, and
`the mirror holds a folder inside a folder`.

Usual cause: someone put this in the mirror by hand.

What to do: move what the message names out of `<root>/nzgd/`. Do not
delete it. Then run `gex sync run "$SYNC"`.

#### `file <id> is <status>, but the store has its copy at`

Also `files <id> and <id> are both held at`, and
`record <id> is known as listed and the listing lacks it, but the run did not ask for it directly`.

Usual cause: the records of the store disagree among themselves, in a way
the sync was not built for. A change to the mirror does not cause this,
and a change to the mirror does not cure it.

What to do:

1. Change nothing in the store or in the mirror.
2. Keep `report.txt` and `run.log`.
3. Read the code where the message comes from. Start with the text at the
   top of `geotech_extract/sync/compare.py`. The first two messages come
   from `geotech_extract/sync/compare.py::_Comparison._add_copy`, the
   third from `geotech_extract/sync/compare.py::_Comparison._compare_missing`.
   The store is `geotech_extract/sync/store.py::Store`.

### The run stopped in its apply or its catalog

The run was moving files into the mirror (phase `apply`) or writing the
catalog (phase `catalog`). The mirror is half applied: `gex index` and
`gex extract` are refused until the run is finished. Such a run cannot be
ended, only finished. `gex sync status` shows it as `half_applied`, and,
for the two stops below that a person must fix first, its line `State:`
says `A person must look first`.

#### Any stop: a crash, Ctrl-C, a full disk

Usual cause: the run did not finish.

What to do: run `gex sync run "$SYNC"`. It finishes the run. It needs no
key and no network.

#### `a person must fix the folder before it can go on`

The message ends
`the run is at phase apply: a person must fix the folder before it can go on`.

Usual cause: files in the mirror were changed while the run worked.

What to do:

1. Read the start of the message. It names the record and what is wrong.
2. Change nothing else. Keep `report.txt` and `run.log`.
3. To understand the message, start with the text at the top of
   `geotech_extract/sync/apply_run.py`. The stop is made in
   `geotech_extract/sync/apply_run.py::_Call.engines`.
4. When the folder of that record is as the message asks, run
   `gex sync run "$SYNC"`.

#### `record <n> is refused (<why>), and cannot be held back`

The message goes on `its moves have begun`, and ends
`a person must fix its folder before the run can go on`.

Usual cause: the run stopped while it moved the files of that record, and
the record is now refused. `<why>` says why.

What to do: as for the heading before this one. The stop is made in
`geotech_extract/sync/apply_run.py::_Call.hold_back`.

#### `the file at <path> is not the file fetched for action <n>`

Usual cause: another file is where the run puts a fetched one.

What to do: move that file outside `<root>/nzgd/`. Do not delete it. The
run then goes on, and the next run fetches the file again.

### `gex sync status` was refused

Nothing was changed. Read the reports by hand meanwhile, as
[When status cannot tell](#when-status-cannot-tell) shows.

#### `the sync's store <path> is of schema version <n>`

The message goes on `this version of gex reads schema version <n>. The
next gex sync run brings it there`, or `which this version of gex does not
know`.

Usual cause: the store was written by another version of the package: an
earlier one, which the next `gex sync run` brings up to date, or a newer
one.

What to do: for an earlier version, run `gex sync run "$SYNC"`, with the
network and the key. Copy the store aside first if an earlier version of
the package must still open it: the change is one way. For a newer one,
use the newest version of the package, and change nothing in the store.

#### `the sync's store <path> cannot be read without writing`

Usual cause: a command was cut off (a kill, a power cut) while it wrote
the store, and left its changes beside it. SQLite can take them in only by
writing in `state/`, and here it could not. Where the folder is owned by
another account than the one you work as, the message names both.

What to do: run `gex sync run "$SYNC"` as the account that owns the folder
(yours, if the message names no other): it takes the changes in, and then
`gex sync status` reads the store.

#### `is not a sync store: it has no table store_info`

Also `the sync's store <path> cannot be read (<why>)`.

Usual cause: the file `<root>/nzgd/state/sync.sqlite` is not the sync's
store, or it is damaged.

What to do: change nothing in it, and do not run the sync. Keep
`report.txt` and `run.log` of the newest run. The store is
`geotech_extract/sync/store.py::Store`.

### `gex sync verify` was refused

#### `there is no sync store at <path>`

Usual cause: no sync has run under this `root`.

What to do: run `gex sync run "$SYNC"` first.

#### `run <name> has not ended; a verify waits for it`

Usual cause: a run of `gex sync run` is unfinished.

What to do: finish the run, or end it, first.

#### `verify <name>, begun <time>, checks the records of the types <types>`

The message ends `and is unfinished`.

Usual cause: the verify began under other `types`.

What to do: give `gex sync verify` from a workspace of those types. Or end
the verify. The files that it found to fetch stay marked, and the next
`gex sync run` fetches them. The next verify begins a new pass. A verify
can be ended at any point, with no network:

```bash
gex sync verify "$SYNC" --abandon
```

## 3. Carry out a plan that you have read

A plan that trips a safeguard is sometimes right: for example, NZGD truly
replaced many files. Then the plan can be carried out as it is. Do it only
when each of these is true:

- you have read `report.txt` and every line of `plan.tsv`, and you know
  why the plan is large (sections 1 and 2);
- you have checked every action and found each one correct. Each
  `archive` line takes a file out of the mirror: you know why for each;
- the run began less than 24 hours ago. The message of the stop gives the
  time until when this is possible;
- `types` in `config.toml` is as it was when the run began, and holds the
  types you mean to mirror (section 1, step 4);
- `root` in `config.toml` names the folder of the real mirror: the line
  `Data folder:` of `gex sync status` (section 1, step 2);
- the API key is set, and the network works.

Then:

```bash
gex sync run "$SYNC" --allow-large-plan
```

It takes the run up and makes the plan again from the same listing. If
the new plan is the same as `plan.tsv`, action for action, it carries it
out, and the report names the safeguards let through. It then ends as a
run does (section 6). If the new plan differs (the mirror or the store
changed), it writes the new plan in its place and stops again: read it.

Once the run begins to carry the plan out (phase `fetch`), the plan is
final. Fixing `config.toml` no longer changes it. Before the apply
begins, `--abandon` can still end the run; after that, the run can only
be finished. See
[The option was given and the plan is wrong](#the-option-was-given-and-the-plan-is-wrong).

## 4. What you can do without the network

These need no network and no API key:

- read `report.txt`, `plan.tsv` and `run.log` (section 1);
- fix `config.toml`;
- end a run that has not yet begun to change the mirror, where the box
  at the top of this page says that this is right:
  `gex sync run "$SYNC" --abandon`;
- end a verify: `gex sync verify "$SYNC" --abandon`;
- finish a run that stopped in its apply or its catalog:
  `gex sync run "$SYNC"`;
- make room on the disk, fix the folders, move out what a message names.

These need the network and the key, so they must wait: `gex sync run` for
a run before its apply, `gex sync run "$SYNC" --plan-only`, carrying out a
plan that stopped at a safeguard, and `gex sync verify`. On a practice
sync, the practice command gives each run in their place, with no network
and no key: python -m tests.sync.practice run, as
[Practise first](#practise-first) shows.

## 5. Example: a typo in `types`

The outputs below are those of a made-up sync folder of the package's
tests (`tests/sync/states.py`), its root shown as `/srv/geotech_data`.
To play this example, you need a practice sync in the state
stopped-at-plan. If you made this state in Practise first, go on with that
folder: you need not make it again. Otherwise make it now, as
[Practise first](#practise-first) shows. If the folder gex-practice-sync is
there from another try, the command refuses: give another name in the
three lines, or delete your own practice folder first.

```bash
python -m tests.sync.practice make ~/gex-practice-sync --state stopped-at-plan
PRACTICE_SYNC=~/gex-practice-sync
SYNC=~/gex-practice-sync/workspace
```

Then follow the steps below. In steps 5 and 6, give
python -m tests.sync.practice run "$PRACTICE_SYNC", with and without
`--plan-only`, in place of `gex sync run`. The names of the runs and the
times you see differ from those shown.

The run stopped with this message (shortened):

```text
Error: run 20261210T055801Z-2 stops at its plan, which trips 2 safeguards:
records with files in the mirror that left the configured types: 4, more than
the limit of 0; no record of type SPC is listed. Nothing was fetched or moved.
```

1. Ask how the sync stands (section 1, step 2), and read the lines under
   `Types:`:

```text
Types: configured now DMT, RC, SPC; the last run that ended as done, 20261209T055801Z-1, kept DMT, RC, SCP.
  Configured now but not kept by that run: SPC. Kept by that run but not configured now: SCP.
  Records listed of each type: by run 20261210T055801Z-2, DMT 1, RC 2, SPC 0; by run 20261209T055801Z-1, DMT 1, RC 2, SCP 4.
  A type with no record listed is almost always a typo in types, in config.toml.
```

   The newest run that ended as done had `SCP 4`; this run has `SPC 0`.
   NZGD's type of CPT records is `SCP`.
2. Read the plan (section 1, step 5). Seven lines are `archive`, with the
   reason `record left the configured types`: every file of the four CPT
   records. This plan must not be carried out.
3. Fix the typo in `$SYNC/config.toml`. The line `types` under
   `[source]` becomes:

```toml
types = ["SCP", "RC", "DMT"]
```

   Ask again: `gex sync status "$SYNC"`. You see, on the line `State:`:

```text
State: run 20261210T055801Z-2 has not ended, and the next gex sync run ends it and begins a new run: no person is needed, and the new run meets every safeguard again.
```

4. You may leave the waiting run as it is: the next `gex sync run` ends it
   by itself, because its types differ from those in `config.toml`. If you
   want it ended now, this needs no network and no key:

```bash
gex sync run "$SYNC" --abandon
```

   You see:

```text
run 20261210T055801Z-2 abandoned at phase plan: it is ended as stopped, and nothing was moved; the next gex sync run begins a new run, which lists the source again
```

   A line that begins with a time and `INFO` says the same.
   `gex sync status "$SYNC"` then says
   `State: the last run was ended as stopped (abandoned by hand).`

5. With the network and the key, make a new plan and read it. It must not
   archive the CPT files.

```bash
gex sync run "$SYNC" --plan-only
```

6. Then run the sync:

```bash
gex sync run "$SYNC"
```

## 6. How to check that the sync is well again

- `gex sync run` prints one line that begins `run <name>:` and says how
  many files were fetched, archived and renamed. It ends with
  `the report is <path>`.
- `gex sync status "$SYNC"` says `State: the last run ended as done.`,
  and no type under `Types:` has 0 records.
- Files `not fetched` and records `held back` are not faults. The report
  names them, and the next run plans them again.

## The reasons in a plan

Each line of `plan.tsv` has a reason. Here is each reason, its kind of
action, and what it means.

- `new record` (mark): NZGD lists a record that the store does not know.
- `record fields changed` (mark): NZGD changed a field of a known record.
- `record listed again` (mark): a record that was missed, or no longer
  listed, is listed again.
- `record first missed` (mark): a known record is missing from the
  listing for the first time. Its files stay.
- `record no longer listed` (mark, archive): a record is missing from the
  listing for the second run. Its files go to the archive.
- `record left the configured types` (archive): the record's type is not
  in `types`. Its files go to the archive.
- `new file` (fetch): NZGD lists a file that the store does not know.
- `still to fetch` (fetch): a file that an earlier run could not fetch.
- `listed again` (fetch): a file that went to the archive is listed again.
- `changed at the source` (archive, fetch): NZGD changed the file (its
  time or its size). The old copy goes to the archive, and the new one is
  fetched.
- `differs from the source` (archive, fetch): a check found that the copy
  is not the file that NZGD serves.
- `held file missing` (fetch): a file is not in its folder of the mirror.
  It is fetched again.
- `renamed at the source` (rename): NZGD gave the file another name.
- `no longer listed` (archive): NZGD no longer lists the file.
- `flagged deleted` (archive): NZGD marks the file as deleted.
- `held file lost` (mark): a file was to go to the archive, but it is not
  in the mirror.
- `unknown to the store` (archive): something in the mirror that the sync
  did not put there.

The sync never deletes a file and never writes over one: a file that
leaves the mirror goes to `<root>/nzgd/archive/<run>/`. The README says
more in its section
[Keeping a mirror of NZGD](../../README.md#keeping-a-mirror-of-nzgd).

## Where the code is

- How the sync stands, and what the next run will do, as
  `gex sync status` says it: `geotech_extract/sync/status.py::read_status`.
  The stops that the next run gets past by itself:
  `geotech_extract/sync/status.py::GOT_PAST_BY_ITSELF`, and those told by
  their words, `geotech_extract/sync/status.py::_told_by_its_words`.
- What a command checks before a run goes on, in its order:
  `geotech_extract/sync/run.py::run`. The phases, one after the other,
  and what a stop in each leaves:
  `geotech_extract/sync/run.py::_Running.carry_out`. The text at the top
  of that file lists the phases.
- The safeguards and their messages:
  `geotech_extract/sync/plan.py::findings`, and their limits,
  `geotech_extract/sync/plan.py::Limits`. The stop at a plan:
  `geotech_extract/sync/run.py::_Running._through_the_safeguards`.
- Which run a command takes up, and the refusals of `--plan-only` and of
  the option that carries out a plan:
  `geotech_extract/sync/take_up.py::current_run` and
  `geotech_extract/sync/take_up.py::refuse`.
- Ending a run by hand: `geotech_extract/sync/run.py::_abandon`.
- The refusals before a run: `geotech_extract/sync/common.py::check_source`,
  `geotech_extract/sync/common.py::read_key`,
  `geotech_extract/sync/layout.py::refuse_others`,
  `geotech_extract/sync/common.py::refuse_while_another_waits`.
- The stops of the requests to NZGD:
  `geotech_extract/sync/client.py::NzgdApi`. A short listing:
  `geotech_extract/sync/listing.py::list_all`. A record that stopped a
  run with 10 failures in a row, which the next command passes by if it
  fails so again: `geotech_extract/sync/stops.py::once`.
- The names in the mirror: `geotech_extract/sync/folder.py::check_name`
  and `geotech_extract/sync/folder.py::scan`.
- The reasons of a plan: `geotech_extract/sync/compare.py::REASONS`.
- The report, `report.txt`, part by part:
  `geotech_extract/sync/report.py::_Report`. When it is written: the text
  at the top of `geotech_extract/sync/report.py`.
- The refusal of `gex index` and `gex extract` while a run is half
  applied: `geotech_extract/sync/reading.py::refuse_half_applied`.
- How a run works, phase by phase, and which file holds each phase:
  [How the sync works](../how-the-sync-works.md).
