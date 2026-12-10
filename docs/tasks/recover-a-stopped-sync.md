# Recover a stopped sync

- **What this page is for:** it shows you how to find why a run of the
  sync stopped, and what to do about it.
- **When you need it:** when `gex sync run` ended with a line that begins
  `Error:`, or when the `report.txt` of the newest run does not say
  `ended as done`.
- **Before you start:** you need the workspace of the sync (its
  `config.toml` names `root` and `types`) and its folder `<root>/nzgd/`.
  Sections 1 and 2 need no network and no API key.

Each command begins with `gex`. If your terminal does not find it, put
"uv run" before it, in the folder of the repository. The words of the
package are explained in the [glossary](../glossary.md). The times in the
names of runs and in the messages are in UTC (they end with `Z`). New
Zealand summer time is UTC+13.

`types` in `config.toml` holds NZGD's codes of the types of record to
mirror, such as `SCP` for CPT records. Section 1, step 6 lists every code
with NZGD's name of it. What the next run does with a run begun under
other `types` is in the box below.

> **Read this before you give any option.**
>
> A run that stopped at a safeguard waits at its plan. You can have the
> plan carried out as it is, but only in this order:
>
> 1. Read `report.txt` and `plan.tsv` (section 1).
> 2. Find out why the plan is large (section 2).
> 3. If `config.toml` is wrong, fix it, and do not carry this plan out.
>    Section 2 says what to do instead.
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
> is right when the plan can never be carried out, or when you want a new
> listing within 24 hours. You do not need it after you fix `types`: the
> next `gex sync run` ends a waiting run whose types differ from those in
> `config.toml`. A run at phase `fetch` or later is not ended: the next
> `gex sync run` finishes it with the types it began with. The option is
> `--abandon`.

## 1. Find the run and read what it says

1. Set three names in your terminal, once. `SYNC` is the folder of the
   sync's workspace. `ROOT` is the folder that `root` names in
   `$SYNC/config.toml` (a relative `root` is read from the workspace's
   folder).

```bash
SYNC=/path/to/the/sync/workspace
ROOT=/path/to/the/root
RUNS=$ROOT/nzgd/state/runs
```

2. See how each run ended. The first two lines of each report say it:

```bash
head -2 "$RUNS"/*/report.txt
```

   For example:

```text
==> .../20261208T004704Z-1/report.txt <==
gex sync run: run 20261208T004704Z-1 of nzgd, begun 2026-12-08T00:47:04Z, ended
as done.
```

   Each report begins with the name of the command that made it:
   - `gex sync run`: a run that brings the mirror up to date. This page is
     about these runs.
   - In the first folder only, the words `baseline, applied`: once, before
     the first run, the mirror that existed already was taken into the
     sync. It is not a fault.
   - `gex sync verify`: a check of the files of the mirror. It changes no
     file. A verify that stopped is taken up by the next
     `gex sync verify`, whatever its age. A `gex sync run` does not wait
     for it.

3. Find the newest run of `gex sync run`:

```bash
grep -l "^gex sync run" "$RUNS"/*/report.txt | tail -n 1
```

   You see the path of its report, such as
   `<root>/nzgd/state/runs/20261209T224704Z-2/report.txt`. Set `RUN` to
   its folder (put your run's name in place of this one):

```bash
RUN=$RUNS/20261209T224704Z-2
```

4. Read the start of its report:

```bash
head -20 "$RUN/report.txt"
```

   The first sentence says how the run stands. The words can be split over
   two lines.
   - `ended as done`: the run is finished. There is nothing to recover.
   - `plan only`: a run with `--plan-only`. It changed nothing, and it is
     ended.
   - `stopped in phase <phase>: <why>`: the run stopped. `<why>` begins
     with the kind of stop, such as `SyncStop:`, then the message of the
     `Error:` line. The next sentence says `The run is left unfinished`
     (the next `gex sync run` takes it up) or `The run is ended` (the next
     `gex sync run` lists NZGD again).
   - `is under way at phase <phase>`: a `gex sync run` is running now, or
     the run was cut off (a crash, or a kill). Do step 5.

5. Only if the report says `is under way`: look for a sync that is running
   now.

```bash
pgrep -af "gex sync"
```

   If this prints a line with `gex sync run`, a sync is running now: wait
   until it ends. If it prints nothing, the run was cut off. The next
   `gex sync run` takes it up where it stopped.

6. Compare the types of this run with the types of the newest run that
   ended as done:

```bash
for r in "$RUNS"/*/report.txt; do echo "$r: $(tr '\n' ' ' < "$r" | grep -o 'Listed records of each configured type: [^.]*')"; done
```

   You see one line for each report. A type with 0 records is almost
   always a typo in `types`:

```text
.../20261208T004704Z-1/report.txt: Listed records of each configured type: DMT 1, RC 2, SCP 4
.../20261209T224704Z-2/report.txt: Listed records of each configured type: DMT 1, RC 2, SPC 0
```

   To see every code that NZGD has, with NZGD's name of it and its number
   of records, read the sync's catalog. In the folder of the repository:

```bash
uv run python -c 'import pandas as pd, sys; print(pd.read_csv(sys.argv[1], usecols=["Type", "TypeDisplay"]).value_counts().to_string())' "$ROOT/nzgd/state/investigation_catalog.csv.gz"
```

   In December 2026 its first lines were:

```text
Type  TypeDisplay
HA    Hand Auger                                84634
SCP   CPT - Cone Penetration Test               60424
RC    Rotary Cored borehole                     38280
```

7. If the run stopped at its plan, read the plan. It has one action on
   each line: its number, its kind (`archive`, `rename`, `fetch` or
   `mark`), the record, the file, where the file is, where it goes, and
   the reason.

```bash
column -t -s $'\t' "$RUN/plan.tsv" | less -S
```

   The list [The reasons in a plan](#the-reasons-in-a-plan) says what each
   reason means. The report counts the actions by kind and reason, under
   `The plan`.

8. Read the end of the run's log. It has the messages of every
   `gex sync run` that worked on this run, with their times. The last
   lines say what stopped the run, with a traceback for the person who
   reads the code.

```bash
tail -n 30 "$RUN/run.log"
```

Now find your message in section 2.

## 2. What the message means, and what to do

Each stop below has a heading with the first words of its message. Search
this page for the first words of your message. `<...>` stands for a
number, a name or a path.

### The run stopped at its plan: a safeguard

The message begins `run <name> stops at its plan, which trips`, then
names each safeguard. Nothing was fetched or moved. The run waits at its
plan. The next `gex sync run` takes it up and makes the plan again from
the same listing, if the run began less than 24 hours before and `types`
is the same. Otherwise the next `gex sync run` ends it and lists NZGD
again.

The message also names three options. Do not give any of them before you
have read the box at the top of this page.

#### `no record of type <type> is listed`

Usual cause: a typo in `types` in `config.toml`, such as `SPC` for `SCP`.
Rarely, NZGD no longer has the type.

What to do:

1. Compare with the newest run that ended as done (section 1, step 6).
2. Fix `types` in `$SYNC/config.toml`.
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

Usual cause: NZGD removed many records, or its listing left them out by
mistake.

What to do:

1. End the run: `gex sync run "$SYNC" --abandon`.
2. Run the sync again later, for a new listing.
3. If the new plan names the same records, and they are truly gone from
   NZGD, the plan can be carried out (section 3).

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

1. End the run: `gex sync run "$SYNC" --abandon`.
2. Run the sync again later, for a new listing.
3. If the same records are named again, and the rest of the plan is right,
   the plan can be carried out (section 3). These records keep their
   files.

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

Ending the run with `--abandon` does not help: the next plan is the
same. The option that carries out a plan does not get past this stop.

### The command was refused before it began

Nothing was asked of NZGD.

#### `environment variable NZGD_API_KEY is not set or is empty`

Usual cause: the key is not set in this terminal.

What to do: set it. The key does not show on the screen. Never write it
in a file. In bash:

```bash
read -rsp "NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

If that line answers `-p: no coprocess`, your terminal runs zsh. Then
give this line:

```zsh
read -rs "?NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo
```

#### `the environment variable NZGD_API_KEY holds a character that cannot be sent`

Usual cause: the key was pasted with a space or a line break.

What to do: set the key again.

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

What to do: set `types` to the types of the newest run that ended as done
(section 1, step 6).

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
reads the mirror.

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
store.

### The run stopped while it listed, compared or fetched

The run is left unfinished. The next `gex sync run` takes it up where it
stopped (before its plan, only within 24 hours of its start).

#### `the API refuses the key`

The message begins with the request, then `401` or `403`.

Usual cause: the key is wrong, or no longer works.

What to do: set a key that works, then run `gex sync run "$SYNC"`.

#### `the API has asked this client to slow down 3 times`

Usual cause: NZGD asked the sync to send fewer requests.

What to do: wait. The next `gex sync run` waits by itself (an hour at
most) before it asks again.

#### `the API asks this client to wait <n> s, more than the 3600 s it waits`

Usual cause: NZGD asked for a long wait.

What to do: wait that long, then run `gex sync run "$SYNC"`.

#### `10 failures in a row`

The message begins with the request, then the status or `no answer`.

Usual cause: NZGD, its file store or your network does not answer.

What to do: run `gex sync run "$SYNC"` again later. If one record caused
the stop while the run fetched, the next `gex sync run` skips that
record, and a later run fetches its files.

#### `the request cannot be sent`

Usual cause: a proxy setting in the environment is wrong.

What to do: fix the proxy setting of your terminal, then run again.

#### `an answer this client does not expect`

Also a message about a row, a field or a page of the listing.

Usual cause: NZGD had a short fault, or NZGD changed its API.

What to do:

1. Run `gex sync run "$SYNC"` once more, later.
2. If it stops in the same way, read
   [Adapt to an API change](adapt-to-an-api-change.md).

#### `KeyboardInterrupt`, `SystemExit: 129` or `SystemExit: 143`

Usual cause: you pressed Ctrl-C, the terminal was closed, or the computer
shut down.

What to do: run `gex sync run "$SYNC"` again. To run it so that a closed
terminal does not end it, see
[Long steps](run-a-sync-and-a-build.md#long-steps-and-a-closed-terminal).

#### `No space left on device`

Usual cause: the disk of `<root>` is full.

What to do: make room on that disk, then run again.

#### `the folders of run <name> cannot take its moves`

Usual cause: `mirror/`, `archive/` and `staging/` are not on one disk, or
the account cannot write in one of them. The run is left at phase fetch.

What to do: fix the folders, then run `gex sync run "$SYNC"`. Or end the
run with `--abandon`: the files that it fetched are thrown away, and the
next run fetches them again.

#### `staging holds <path>, which is neither a file, a symbolic link nor a folder`

Also `<path> is not a folder but a symbolic link or a file`.

Usual cause: something unexpected is in `staging/`.

What to do: move what the message names out of `<root>/nzgd/`, then run
again.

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
lists NZGD again.

#### `the listing is short: <n> records listed`

Usual cause: NZGD gave fewer records than it counted.

What to do: run `gex sync run "$SYNC"` again later.

#### `<n> known records are missing from the listing, more than the limit of <limit>`

Usual cause: the listing left out many records, or NZGD removed them.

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
ended, only finished.

#### Any stop: a crash, Ctrl-C, a full disk

Usual cause: the run did not finish.

What to do: run `gex sync run "$SYNC"`. It finishes the run. It needs no
key and no network.

#### `a person must mend the folder before it can go on`

The message ends
`the run is at phase apply: a person must mend the folder before it can go on`.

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
`a person must mend its folder before the run can go on`.

Usual cause: the run stopped while it moved the files of that record, and
the record is now refused. `<why>` says why.

What to do: as for the heading before this one. The stop is made in
`geotech_extract/sync/apply_run.py::_Call.hold_back`.

#### `the file at <path> is not the file fetched for action <n>`

Usual cause: another file is where the run puts a fetched one.

What to do: move that file outside `<root>/nzgd/`. Do not delete it. The
run then goes on, and the next run fetches the file again.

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
- `types` in `config.toml` is as it was when the run began;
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
be finished.

## 4. What you can do without the network

These need no network and no API key:

- read `report.txt`, `plan.tsv` and `run.log` (section 1);
- fix `config.toml`;
- end a run that has not yet begun to change the mirror:
  `gex sync run "$SYNC" --abandon`;
- end a verify: `gex sync verify "$SYNC" --abandon`;
- finish a run that stopped in its apply or its catalog:
  `gex sync run "$SYNC"`;
- make room on the disk, fix the folders, move out what a message names.

These need the network and the key, so they must wait: `gex sync run` for
a run before its apply, `gex sync run "$SYNC" --plan-only`, carrying out a
plan that stopped at a safeguard, and `gex sync verify`.

## 5. Example: a typo in `types`

The run stopped with this message (shortened):

```text
Error: run 20261209T224704Z-2 stops at its plan, which trips 2 safeguards:
records with files in the mirror that left the configured types: 4, more than
the limit of 0; no record of type SPC is listed. Nothing was fetched or moved.
```

1. Compare the types (section 1, step 6). The newest run that ended as
   done had `SCP 4`; this run has `SPC 0`. NZGD's type of CPT records is
   `SCP`.
2. Read the plan (section 1, step 7). Seven lines are `archive`, with the
   reason `record left the configured types`: every file of the four CPT
   records. This plan must not be carried out.
3. Fix the typo in `$SYNC/config.toml`. The line `types` under
   `[source]` becomes:

```toml
types = ["SCP", "RC", "DMT"]
```

4. You may leave the waiting run as it is: the next `gex sync run` ends it
   by itself, because its types differ from those in `config.toml`. If you
   want it ended now, this needs no network and no key:

```bash
gex sync run "$SYNC" --abandon
```

   You see:

```text
run 20261209T224704Z-2 abandoned at phase plan: it is ended as stopped, and nothing was moved; the next gex sync run begins a new run, which lists the source again
```

   A line that begins with a time and `INFO` says the same.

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
- The first sentence of that report says `ended as done`.
- The types of the newest run (section 1, step 6) have no 0.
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

- The order of a run, its phases and what stops each:
  `geotech_extract/sync/run.py::run`. The text at the top of that file
  lists the phases.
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
  `geotech_extract/sync/listing.py::list_all`.
- The names in the mirror: `geotech_extract/sync/folder.py::check_name`
  and `geotech_extract/sync/folder.py::scan`.
- The reasons of a plan: `geotech_extract/sync/compare.py::REASONS`.
- The report: `geotech_extract/sync/report.py::write_stopped`.
- The refusal of `gex index` and `gex extract` while a run is half
  applied: `geotech_extract/sync/reading.py::refuse_half_applied`.
