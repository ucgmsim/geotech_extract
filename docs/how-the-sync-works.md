# How the sync works

- **What this page is for:** it tells how `gex sync run` keeps the mirror
  of NZGD, and why it works as it does: the phases of a run, what each
  call does, what is kept where, the rules that protect the mirror, and
  how to read and test the code.
- **When you need it:** before you change the code of the sync; when a
  recipe sends you here; or when you want to know why the sync did what
  it did.
- **Before you start:** nothing. Section 7 shows how to make a made-up
  sync on your own computer, to follow a run without NZGD. The
  [glossary](glossary.md) explains the words. The README is the
  reference for each option and setting:
  [Keeping a mirror of NZGD](../README.md#keeping-a-mirror-of-nzgd).

To run a sync or to mend one, follow the recipes:
[Run a sync and a build](tasks/run-a-sync-and-a-build.md) and
[Recover a stopped sync](tasks/recover-a-stopped-sync.md). This page
explains; it gives no steps to follow on the real data.

A pointer such as `geotech_extract/sync/run.py::run` names a file of the
package and a function, class or constant in it. A pointer such as
`geotech_extract/sync/run.py::_Running.carry_out` names a method of a
class. Open the file and search for the name.

The examples name the folder of the sync `/srv/geotech_data/nzgd/`, that
is `<root>/nzgd/`, where `root` is set in `config.toml`. The paths in the
tables are relative to this folder.

## 1. A run, a call and a phase

These three words are the base of the rest of the page.

**A run** brings the mirror up to date once. It lists what NZGD holds,
compares that with what the mirror holds, makes a plan, and carries the
plan out. Each run has a name such as `20261210T095452Z-2`: the time it
began, in UTC, and its number in the store. Its files are in the folder
`state/runs/<run>/`.

**A call** is one `gex sync run` command, from when you give it to when
it ends. Most runs take one call. A run that stops (Ctrl-C, a safeguard,
a check on the plan before it is carried out, or a failure of NZGD) is left
unfinished, at the phase where it stopped. The next call goes on with it:
it **takes it up** (see the [glossary](glossary.md#take-up)). So one run
can take several calls. No number of calls is fixed; section 3 says how
long a run waits to be taken up.

**A phase** is the step that a run is at. The store keeps it for each
run. A run goes through six working phases, in this order:

```text
list -> compare -> plan -> fetch -> apply -> catalog -> done
                    |
                    +-> planned    (a call given --plan-only)

list, compare or plan -> stopped   (too old, other types, a listing in doubt)
any phase before apply -> stopped  (ended by hand)
```

A run ends in one of three phases: `planned` (a plan only), `done`, or
`stopped`. Take care with the word stopped. A *call* that stops leaves its
run unfinished, and the next call takes it up; the store notes an event
`stopped`. A *run* whose phase is `stopped` has ended, and no call takes it
up again.

The list is in `geotech_extract/sync/model.py::WORKING_PHASES` and
`geotech_extract/sync/model.py::ENDING_PHASES`. Two groups of phases matter
for the rules of section 3:

- fetch, apply and catalog (`geotech_extract/sync/model.py::CARRYING_OUT_PHASES`):
  the run is carrying its plan out, and
  [the plan is final](glossary.md#plan).
- apply and catalog (`geotech_extract/sync/model.py::APPLYING_PHASES`):
  the run is moving files in the mirror. It asks NZGD nothing, needs no
  key, and can only be finished.

Three more words come back on every page of the sync: a record or a file
is [known, listed](glossary.md#known-and-listed) or
[held](glossary.md#held). The glossary says what each means.

The sync makes three promises. It never deletes or writes over a file of
the mirror without a copy in the archive. A run that has begun to move
files in the mirror can only be finished. A call that is refused changes
no run. Section 6 names the tests that hold the sync to each, and to a
fourth promise: the key is written nowhere.

### The kinds of run

The store holds three kinds of run. Each has its own command:

| Kind | Made by | What it does |
| --- | --- | --- |
| run | `gex sync run` | Brings the mirror up to date. This page is about it. |
| verify | `gex sync verify` | Checks held files against NZGD's file store. It moves no file; it only marks a file that differs, for the next run to fetch again. |
| baseline | an earlier version of the package | Brought a mirror made before the sync into the store, once. |

A **baseline** was made by the command gex sync baseline, which this
version no longer has. A store may hold one. If it has ended, it is read as
any other run. If it is unfinished, `gex sync run` and `gex sync verify`
refuse until a person finishes or ends it with that earlier version. See
`geotech_extract/sync/model.py::KIND_BASELINE` and
`geotech_extract/sync/model.py::adoption_left`.

A verify is refused while a run has not ended; a run is never refused
because of a verify
(`geotech_extract/sync/common.py::refuse_while_another_waits`).

## 2. The phases

What each phase does, and what a stop in it leaves:

| Phase | What it does | Asks NZGD? Needs the key? | What it writes | A stop here leaves |
| --- | --- | --- | --- | --- |
| list | Asks NZGD how many records it has, then for its listing, page by page: each record, with its files. | Yes. Yes. | The listing, in the store; the event `listed` at its end. | The pages listed so far. The next call, within 24 hours of the run's start, lists on from the last record listed (event `listing resumed`). |
| compare | Records the store knows from earlier runs may be missing from this listing; it asks NZGD for each, once. Then compares the listing with the store and the mirror, and works out the actions. | Only for the records missing from the listing. Yes. | Whether each record asked for answered; the events `answers but is not listed` and `refused but is not listed`. | The records asked so far. The next call asks only the others. |
| plan | Stores the actions, writes `plan.tsv` and `report.txt`, and checks the safeguards. The engine (`geotech_extract/sync/apply.py`, the code that moves the files) looks at the plan too. | No. The key is read all the same, for the fetch. | The plan, in the store and in `plan.tsv`; `report.txt`. | The plan, for a person to read. The next call, within 24 hours, makes the plan again from the same listing and asks nothing. |
| fetch | Asks NZGD for the links of each record with a file to fetch, then downloads each file into `staging/<record>/<name>`. Checks each held file of those records that was never checked against its blob. | Yes. Yes. | The staged copies (each file fetched, with a note of it in the store, section 3); events such as `fetched` and `not fetched`. | The staged copies, which are kept. The next call takes the run up, whatever its age, and fetches only the files without a staged copy. |
| apply | Moves the files: each old copy into the archive, each rename, each staged copy into the mirror. Writes what the store knows of each record and file. | No. No. | `archive/<run>/`, with its `manifest.tsv`; the mirror; the store. | A mirror half applied. `gex index` and `gex extract` refuse to read it. The next call finishes the apply, with no key. |
| catalog | Writes the catalog of records from the store. | No. No. | `state/investigation_catalog.csv.gz`; then `report.txt` of a run done. | The same as a stop in the apply. |

At each stop, `report.txt` says where the run stopped and why, and
`run.log` keeps the details (section 4).

A run given `--plan-only` stops after its plan and ends as `planned`: it
fetches and moves nothing. Two stops in the list or the compare end the
run instead of leaving it (section 3).

The comparison follows the rules of
`geotech_extract/sync/compare.py`. Each action has one reason, from
`geotech_extract/sync/compare.py::REASONS`. The recipe explains each one:
[The reasons in a plan](tasks/recover-a-stopped-sync.md#the-reasons-in-a-plan).

Two rules of the comparison protect the mirror:

- A known record that the listing lacks is first asked for directly. If
  it answers, it is kept as it is, and the plan trips a safeguard: the
  listing may be wrong. If NZGD refuses it while it accepts the key, it is
  kept too, and the report names it.
- A record that does not answer is
  [first missed](glossary.md#no-longer-listed): the plan marks it
  (reason `record first missed`) and moves nothing. If a later run misses
  it too, it is marked no longer listed, and its files go to the archive.
  The store notes the first run that missed it in the column
  first_missed_run of the table record.

## 3. One call, from its start to its end

Two options of `gex sync run` are each right in one case only (rule 3 of
[AGENTS.md](../AGENTS.md)). The option `--abandon` ends an unfinished run
by hand. It is right only in the cases that
[Recover a stopped sync](tasks/recover-a-stopped-sync.md) names. The
option `--allow-large-plan` carries out a plan that a safeguard stopped.
It is right only once a person has read every action of the plan:
[Carry out a plan that you have
read](tasks/recover-a-stopped-sync.md#3-carry-out-a-plan-that-you-have-read).
This page tells what each does inside a call. Never give one to see what
happens.

A call of `gex sync run` is the function
`geotech_extract/sync/run.py::run`. Its docstring numbers its steps, and
the list below has the same nine, in the same order. The call stops at the
first that fails:

1. The configuration and the owner. The source must be `nzgd`, with `root`
   and `types` set (`geotech_extract/sync/common.py::check_source`,
   `geotech_extract/sync/layout.py::source_layout`,
   `geotech_extract/sync/layout.py::configured_types`), and the limits of
   the safeguards are read (`geotech_extract/sync/plan.py::limits_of`).
   Every folder of the sync that is there must belong to you, and neither
   your group nor others may write in it
   (`geotech_extract/sync/layout.py::refuse_others`).
2. With `--abandon`, the call ends the unfinished run (see below), and goes
   no further.
3. With `--allow-large-plan`, without `--plan-only`, and no store yet:
   refused, nothing made. Then the folders of `<root>/nzgd/` that are
   missing are made (`geotech_extract/sync/layout.py::SourceLayout.create`).
4. The lock: the call holds it alone for the rest of the call, or is
   refused at once. It never waits.
5. With no store yet, the key is read now, so that no store is made
   without a key. Then the store is opened: a new one is made, a store of
   schema version 1 is brought to version 2, and any other version is
   refused.
6. An unfinished baseline: refused. Then an option that does not fit the
   run that waits is refused (`geotech_extract/sync/take_up.py::refuse`).
   `--plan-only` is refused for a run whose plan is final. Without
   `--plan-only`, `--allow-large-plan` is refused when no run waits, when
   the run waits at its list or compare, or when it waits at its plan but
   began 24 hours ago or more, or under other types. For a run at its
   fetch, apply or catalog the flag changes nothing: the run goes on as
   without it. With `--plan-only` it changes nothing either. In the one
   case left, a run at its plan, begun less than 24 hours ago, under the
   types configured now, the flag carries out the plan that the safeguards
   stopped: right only once a person has read every action of it.
7. The clock is read once, for both the refusal of step 6 and the take-up
   of step 9, so the two can never disagree about the 24 hours. (In the
   code it is read just before the refusal of the options.)
8. The key is read, unless the run waits at its apply or its catalog.
9. The unfinished run is taken up, or ended and a new one begun
   (`geotech_extract/sync/take_up.py::current_run`; see below). The run's
   folder and its `run.log` are opened, and the phases are carried out
   (`geotech_extract/sync/run.py::_Running.carry_out`): first, unless the
   call was given `--plan-only`, the sweep of staging (below) and a
   `report.txt` that says the run is under way; then each phase, from the
   one the run is at. The call prints one line, and ends.

Where steps 5 and 8 read the key
(`geotech_extract/sync/common.py::read_key`), they refuse first a practice
data folder (section 7), then a key that is not set, then a key that a
request header cannot carry.

**Why a refusal changes nothing.** Every refusal comes before a row of a
run is written. Steps 1, 3 and 4 refuse before the store is opened, and so
does step 5 when it refuses the key. Step 2 (`--abandon`) refuses another
option, or a missing store, at once; otherwise it holds the lock and opens
the store to see the run, and refuses before it writes. Step 5 (another
schema version), step 6 and step 8 refuse after the store is opened, and
before step 9 writes; step 8 is the key again. Two things can happen
before a refusal all the same. Step 3 makes the folders if they are
missing. Step 5 (or step 2) brings a store of schema version 1 to version
2, which changes no row of a run. So a refusal means that no run was
changed, not that no file was. The README says this too:
[Keeping a mirror of NZGD](../README.md#keeping-a-mirror-of-nzgd).

### What the next call does with an unfinished run

At most one run of each kind is unfinished at a time: the store refuses a
second. Step 9 decides what happens to it:

| The run waits at | It began less than 24 hours ago, with the types configured now | Else |
| --- | --- | --- |
| list, compare or plan | Taken up at its phase (event `taken up`). | Ended as stopped, with the note `abandoned` or `the configured types changed`. A new run begins and lists from the start (event `abandoned run` or `types changed`). |
| fetch, apply or catalog | Taken up at its phase. | Taken up all the same, with its own types. If the types configured now differ, the event `types differ` and a warning say so. |

The rule is in `geotech_extract/sync/take_up.py::current_run`. A run of
exactly 24 hours is no longer taken up: it must have begun *less* than 24
hours ago. The limit is
`geotech_extract/sync/model.py::TAKEN_UP_WITHIN`, in seconds:

```py
TAKEN_UP_WITHIN = 24 * 3600.0
```

**Why 24 hours.** The docstring of `geotech_extract/sync/take_up.py`
gives the reason: a listing older than a day may no longer describe NZGD,
so a plan made from it is not carried out, and a new run lists again. So a
plan is carried out only if it was made from a listing begun less than 24
hours earlier. Once the fetch has begun, the limit no longer applies,
because the run has begun to carry its plan out.

**Why the types are kept from the fetch on.** From the fetch on, the plan
is final: the run only carries out what it planned. The plan was made for
the types the run began with. Other types would need another plan, and a
run cannot carry out half of one plan and half of another. A change of
`types` therefore takes effect at the next run.

**Two stops end the run at once.** These stops do not leave the run
unfinished. They end it as stopped, with a note, and the next call lists
NZGD again from the start:

- the listing is short: it has fewer records than both counts that NZGD
  gave, before and after the listing;
- more known records are missing from the listing than the limit
  `max_records_gone`.

Both are a `ListingInDoubt`
(`geotech_extract/sync/errors.py::ListingInDoubt`). A listing that may lack
records would make a plan that takes files out of the mirror that NZGD
still has, so it is not used. The recipe tells what to do:
[Two stops end the run instead](tasks/recover-a-stopped-sync.md#two-stops-end-the-run-instead).

**Ending a run by hand.** The option `--abandon` ends the unfinished run
by hand: its phase becomes `stopped`, with the event `abandoned by hand`.
It needs no key and asks NZGD nothing, and the next call lists from the
start. It is refused with another option, and refused for a run at its
apply or its catalog: such a run can only be finished. It is right only in
the cases that [Recover a stopped sync](tasks/recover-a-stopped-sync.md)
names. The code is `geotech_extract/sync/run.py::_abandon`.

### The lock and the sweep

**The lock** is the file `state/lock`. The code is
`geotech_extract/locks.py::hold`. A command takes the lock at once or is
refused: it never waits.

| Command | How it holds the lock | For how long |
| --- | --- | --- |
| `gex sync run`, `gex sync verify` | alone | the whole call |
| `gex extract`, `gex index` | shared; where the account cannot write the lock file, it opens it to read only | while they read the mirror or the catalog |
| `gex sync status` | shared | an instant: only to see whether another command holds it |

Many readers can hold the lock shared at once, but none while the sync
holds it alone. So the mirror never changes under a reader. Each holder
leaves a note in the folder `lock.holders/` in `state/`, so that
`gex sync status` can name the command that holds the lock. A reader under
an account that may not write there holds the lock with no note: status
cannot name it, and a
`gex sync run` that it keeps out names only `a process that left no note`.

**Who reads the mirror.** `gex index` and `gex extract` need no write
access to the folder of the sync. So a researcher under an account of
their own may read a sync that another account owns and runs, and build
from it in a workspace of their own:
[A workspace of your own on the shared data](tasks/a-workspace-of-your-own.md).

The readers are refused while a run is at its apply or its catalog, even
when the lock is free: the mirror is then half applied
(`geotech_extract/sync/reading.py::refuse_half_applied`). Two more
refusals come to a reader that may not write in `state/`: the lock file
is not there, and it cannot make it; or a command cut off left changes
beside the store, which SQLite can take in only by writing there. The recipe says
what to do: [If it refuses](tasks/a-workspace-of-your-own.md#if-it-refuses).

**The sweep** is the first thing a call does once it has its run (step
9), unless it was given `--plan-only`
(`geotech_extract/sync/fetch.py::sweep`). It removes everything under
`staging/` that is not a [staged copy](glossary.md#staging), then every
folder left empty: the apply moves only staged copies into the mirror.
Staging is scratch: it may hold a file cut off by a stop in the middle of
a download, a copy whose note was lost, or something a person left there.
Anything else in staging cannot be trusted, so the sweep removes it.

## 4. What is kept where

```text
<root>/nzgd/
  mirror/<record>/<name>            the copy of each file, by record
  archive/<run>/<record>/<name>     the files that a run took out of the mirror
  archive/<run>/manifest.tsv        one line for each file archived
  staging/<record>/<name>           files fetched, waiting for the apply
  state/sync.sqlite                 the store
  state/investigation_catalog.csv.gz   the catalog of records, for gex index
  state/lock                        the lock
  state/runs/<run>/                 plan.tsv, report.txt and run.log of each run
  practice-folder.txt               only in a practice data folder (section 7)
```

A file directly in the mirror, in no folder, goes into the archive in a
folder `_loose`. A file in a folder that is not a record's keeps that
folder in the archive. The manifest has the columns place_in_archive,
was_at, reason, file_id and bytes. The folder `state/` also holds the
registry of ids, which belongs to `gex build-db`, not to the sync.

### The store

The store is the file `state/sync.sqlite`, a SQLite database. Every write
goes through `geotech_extract/sync/store.py::Store`; no other code of the
sync writes to it. The tables are made in
`geotech_extract/sync/schema.py::SCHEMA`.

- Each write is one transaction, committed before the method returns. The
  file has a write-ahead log and is written with synchronous=FULL. So a
  write that returned survives a crash, and one that did not return is
  not there at all.
- At most one run of each kind is unfinished at a time (a unique index).
- The words of every event and of every note of a run pass through
  `geotech_extract/credentials.py::redact` before they are written. No
  column holds a link.
- The store never reads a clock: the caller gives every time.

| Table | What it holds |
| --- | --- |
| store_info | The schema version (2). |
| run | One row for each run: its kind, its phase, when it began and ended, the counts that NZGD gave, its note, and its types. |
| event | What happened in each run, one row an event: its time, its kind, its record and file if any, and its words (section 5). |
| listed_record, listed_file | The listing of a run: each record with its type and fields, and each file as NZGD listed it. When a run ends as done, the listings of the runs that ended before it are cleared. |
| miss | The known records that a run's listing lacked, and whether each answered when asked for directly. |
| action | The plan of each run, one row an action, with its seq; done_at is set when the action is carried out. |
| staged | The files that a run fetched into staging: length, SHA-256, and ETag (the tag that the file store gives each version of a blob). |
| record | Each record the sync knows, with its status (`listed` or `not listed`) and the runs that first saw it, last saw it, and first missed it. |
| file | Each file the sync knows, with its status (`held`, `to fetch`, `archived` or `not held`), its stored name and place, its length, its SHA-256, and when it was checked. |
| request, hold_off | The times of recent requests to NZGD, and the wait it last asked for, so that the rate limit holds from one call to the next. |

**Read the store without writing.** `gex sync status` reads it for you,
and should be your first step. To read it yourself, open it as the
package does to read: with `geotech_extract/sql.py::connect_writing_nothing`.
It opens the store read-only and makes no file beside it, so it works in
a folder that you may not write in (unless a command cut off left changes
beside the store: SQLite must then write beside it to read them, so in a
folder you may not write in the block fails with "unable to open database
file"; the next `gex sync run` of the folder's owner takes the changes
in). Do it only when `gex sync status` does not say that a gex sync
command works on this data folder now. The store is then opened as a file
that does not change, which takes no lock: a command that wrote to it
meanwhile could make what you read wrong. From Python:

```python
from pathlib import Path

from geotech_extract.sql import connect_writing_nothing

store = Path("/srv/geotech_data/nzgd/state/sync.sqlite")
connection = connect_writing_nothing(store, timeout=0)
for row in connection.execute(
    "SELECT run_id, kind, phase, started_at, ended_at, note FROM run ORDER BY run_id"
):
    print(row)
last = connection.execute("SELECT max(run_id) FROM run").fetchone()[0]
for row in connection.execute(
    "SELECT at, kind, record_id, words FROM event WHERE run_id = ? ORDER BY event_id",
    (last,),
):
    print(row)
connection.close()
```

Never open the store to write, and never change a row by hand: rule 4 of
[AGENTS.md](../AGENTS.md) forbids it. The fields of a record and the
names of files can hold the names of people: read only what you need, and
never copy them into an issue, a test or a commit.

### The files of a run

Each run has a folder `state/runs/<run>/` with three files:

| File | Written when | What it holds |
| --- | --- | --- |
| `plan.tsv` | Each time the plan is made, whole or not at all. | The plan: one line an action. |
| `report.txt` | At the start of every call but a plan only; when the plan is made; when the run begins the fetch, the apply and the catalog; at a stop; when the run ends as done. Each time whole, in place of the last. | What the run did, for a person to read. |
| `run.log` | By every call of the run, added to the end. | The lines of the log of every call, and the traceback of each stop. |

**`plan.tsv`** has the header `seq kind record file_id from to reason`,
with tabs between the columns. The paths are relative to `<root>/nzgd/`.
The columns from and to hold the fields source and target of the code's
`geotech_extract/sync/model.py::Action`. What they hold depends on the
kind of action:

| Kind | from | to |
| --- | --- | --- |
| `archive` | `mirror/<record>/<name>` | empty: the apply puts the file at `archive/<run>/<record>/<name>` (`geotech_extract/sync/apply.py::archive_place`) |
| `rename` | `mirror/<record>/<name>` | `mirror/<record>/<name>`, the new name, in the same folder |
| `fetch` | empty: the file waits at `staging/<record>/<name>` | `mirror/<record>/<name>` |
| `mark` | empty | empty: a mark changes only the store |

The code writes the plan with `geotech_extract/sync/plan.py::write_plan`
and reads it back with `geotech_extract/sync/plan.py::read_plan`.

**`report.txt`** is written whole each time, in place of the last
(`geotech_extract/sync/report.py`). Its head names the run and when it
began, and says `ended as done`, `is under way at phase <phase>`, or
`stopped in phase <phase>: <words>`. The glossary says what
[under way](glossary.md#under-way) tells when no call works now. The
report of a plan only says `plan only`. The parts that follow are the
counts of the listing, the plan, the safeguards, what left NZGD, what was
fetched, the catalog, and the events of the run.

**`run.log`** takes the lines of level INFO and above of the logs of the
sync, from every call of the run. Each line begins with its time in UTC.
A stop adds a line of level WARNING, then the traceback of the stop, at
level ERROR, from the log geotech_extract.sync.traceback. The traceback
goes to `run.log` only, never to the terminal. Every line passes through
`geotech_extract/credentials.py::redact`, which replaces the key and the
signature of each signed link with `***`. The log's times come from the
computer's clock. The times of the store and the report come from the
clock given to `run`: the same clock in a real call, a made-up one in the
tests.

For a stop at a safeguard, the traceback goes through
`geotech_extract/sync/run.py::_Running.carry_out`, at the line that calls
`geotech_extract/sync/run.py::_Running._through_the_safeguards`, and
ends in `_through_the_safeguards`, at the line that raises the stop. The
words of the stop are the useful part; the line numbers only say where in
the code it was raised.

## 5. The events

An event is one row of the table event: something that happened in a run,
noted for a person to read later. The report lists every event of the
run, except `the same as its blob`, which it only counts. `gex sync status`
reads the last `stopped` event for its line `Why:`. Most events are also
written to `run.log` as a line. Three kinds come once for each file or
record, so they are logged at level DEBUG, and `run.log` leaves them out:
`fetched`, `the same as its blob` and `record checked`.

| Kind | Written by | When |
| --- | --- | --- |
| `listed` | `geotech_extract/sync/listing.py` | The listing reached its end. |
| `listing resumed` | `geotech_extract/sync/listing.py` | A call goes on with a listing that an earlier call began. |
| `taken up` | `geotech_extract/sync/take_up.py`, `geotech_extract/sync/verify.py` | A call took an unfinished run up. |
| `abandoned run`, `types changed` | `geotech_extract/sync/take_up.py` | A new run began after the last was ended as too old, or of other types. |
| `types differ` | `geotech_extract/sync/take_up.py` | A run past its plan was taken up under other configured types. |
| `new listing` | `geotech_extract/sync/common.py` | A new run began after the last was ended as stopped. |
| `answers but is not listed`, `refused but is not listed` | `geotech_extract/sync/run.py` | A known record missing from the listing was asked for directly. |
| `safeguards let through` | `geotech_extract/sync/run.py` | `--allow-large-plan` let a safeguard through: one event for each. |
| `stopped` | `geotech_extract/sync/common.py` | A call stopped. Its words: `in phase <phase>, <Class>: <words>`. |
| `stopped at record` | `geotech_extract/sync/stops.py` | A record stopped the run, the first time (section 6). |
| `abandoned by hand` | `geotech_extract/sync/common.py` | `--abandon` ended the run. |
| `fetched`, `not fetched`, `links not had`, `empty blob`, `links asked again` | `geotech_extract/sync/fetch.py`; `links not had` also `geotech_extract/sync/verify.py` | What happened to each file to fetch, and to the links of each record. |
| `the same as its blob`, `upload as it was`, `differs from its blob`, `blob not had`, `no link`, `held file missing` | `geotech_extract/sync/check.py` | A held file was checked against its blob. |
| `fetched file lost`, `archived copy differs`, `record held back` | `geotech_extract/sync/apply_run.py` | The look before the apply found a problem. |
| `ring broken`, `manifest mended` | `geotech_extract/sync/apply.py` | The engine moved a ring of renames aside, or mended the manifest. |
| `record checked` | `geotech_extract/sync/verify.py` | A verify checked a record. |

An **upload as it was** is a held PDF of exactly the size that NZGD lists,
whose blob now has another length. NZGD wrote its PDFs anew in November
2024, so our copy is the report as it was uploaded, and it is kept.

The kinds are constants of these files, such as
`geotech_extract/sync/common.py::EVENT_STOPPED`. `gex sync status` reads
the events by their kind, so a kind must never be renamed (section 8).

## 6. The rules that protect the mirror

### How the plan is made, and the safeguards

The plan is made from the listing stored in the store, never from NZGD
directly. That is why a plan can be made again, asking nothing: from the
same listing, the same mirror and the same store, the comparison gives the
same plan.

Before the plan is carried out, it is checked against the safeguards
(`geotech_extract/sync/plan.py::findings`). The code calls each safeguard
that a plan trips a finding (`findings`, `found`); this is not the
glossary's [finding](glossary.md#finding). A plan that trips one stops the
run at its plan, and nothing is fetched or moved.

| Safeguard | It trips when | The limit, and where it is set |
| --- | --- | --- |
| files to archive | the plan takes more files out of the mirror than the limit | 100: `max_archived_files` in `[source.sync]` |
| records no longer listed | the plan marks more records as no longer listed than the limit | 20: `max_records_gone` in `[source.sync]` |
| records that left the types | a record whose files are in the mirror is no longer of a configured type | 0: fixed |
| no record of a type | the listing has no record of a configured type, which is likely a typo in `types` | fixed |
| held files lost | a held file that the plan would take out of the mirror is not in its folder: it was lost with no copy | 0: fixed |
| files to fetch | the plan fetches more files than the limit | 1000: `max_fetched_files` in `[source.sync]` |
| bytes free | the disk has fewer bytes free than twice the bytes to fetch | fixed: twice |
| known records that answer | known records are missing from the listing but answer when asked for directly | 0: fixed. They are kept, but the listing may be wrong |

The limits are `geotech_extract/sync/plan.py::Limits`. The limit of
records no longer listed is used twice. First the comparison ends the run
when more known records than the limit are missing from the listing
(section 3). So in the plain case the safeguard does not trip: it trips
only if the limit was lowered between two calls of the run. The docstring
of the limit says both.

The docstring of `Limits` says where the numbers 100, 20 and 1000 come
from: they were chosen by hand in the design of the sync, far above what a
week of NZGD's changes brings and far below a change of the whole source.
No study is recorded. The comments in
`geotech_extract/sync/plan.py::findings` say the same of the limits of 0
and of the factor twice. The limit of files to fetch is there so that a
full download is never begun by accident.

Then the engine looks at the plan (`geotech_extract/sync/apply.py::check_plan`).
It refuses a plan that it could not carry out safely, for example one
whose archive would take the place of another file. A safeguard can be let
through by a person; a refusal of the engine cannot. The recipe explains
each message: [The run stopped at its plan: a
safeguard](tasks/recover-a-stopped-sync.md#the-run-stopped-at-its-plan-a-safeguard).

### Carrying out a plan that a safeguard stopped

The option `--allow-large-plan` (section 3 says when it is right) carries
a plan out only when the call takes up a run that waits at its plan,
began less than 24 hours ago, and has the types configured now. Step 6
of section 3 says when it is refused, and when it changes nothing. Then:

1. The plan is made again, from the same stored listing.
2. The plan made again is compared with **both** `plan.tsv`, read back by
   `geotech_extract/sync/plan.py::read_plan`, and the plan in the store
   (`geotech_extract/sync/run.py::_Running._plan_written`).
3. If all three are the same, action for action, the run goes on: an
   event `safeguards let through` is noted for each safeguard, and the
   plan is carried out.
4. Else the new plan is written in place of the old, and the run stops
   again at its plan, for a person to read the new one.

So the option carries out only the plan that a person could read. A change
to the mirror or to the store since the plan was written makes another
plan, which the person has not read. A plan that the engine refuses is
not let through.

### A record stops a run once

In the fetch, the sync asks NZGD for each record's links, then the file
store for each file. The clients stop a call at the tenth failure in a
row: an error of the server (a 5xx, or a 429 of the file store) or no
answer. This stop is a
`FailuresInARow`. The run is left unfinished, and the next call takes it
up at the same record. A record whose requests always fail would then
stop every call, for ever.

So the rule of `geotech_extract/sync/stops.py::once` applies:

1. The first time a record stops the run, the event `stopped at record`
   is noted with the record, and the call stops as before.
2. In a later call of the same run, the record is asked for again. If the
   tenth failure in a row is met at it again, it is
   [passed by](glossary.md#passed-by): skipped.
   An event says so; its words end `it stopped an earlier call too: passed by`.
   Each file of the record still to fetch is noted too, and the call goes
   on with the next record.

Passing a record by does not reset the count of failures in a row. If the
next record fails too, NZGD is probably down, and the call stops there, at
that record. So a
run with k records broken for good ends after at most k + 1 calls: each
broken record stops one call, and the last call passes them all by. A new
run can be stopped by the same record once again: the event belongs to
the run.

**Why only this stop.** The rule covers `FailuresInARow` alone. Every
other stop stops every call that meets it, and no record is passed by:
NZGD asking the sync to slow down, a request that cannot be sent, the key
refused, an answer the sync does not expect. These are not the fault of
one record. Passing records by would only hide them. The same rule holds in
`gex sync verify`. In the list and the compare no record is noted, so a
`FailuresInARow` there stops every call that meets it.

### What the sync promises, and the tests that hold it to it

| The promise | How the code keeps it | Tests that pin it |
| --- | --- | --- |
| No file of the mirror is deleted or written over without a copy in the archive. | Every move is made by `geotech_extract/fileio.py::move_new`, which refuses a name that exists. A file leaves the mirror only into the archive. The sync removes only three things: an empty folder, what the sweep clears from staging, and the old name of a file whose move was cut between its link and its unlink (the file stays at its new name). | `tests/test_fileio.py::test_move_new_refuses_an_existing_target`, `tests/sync/test_apply.py::test_a_staged_file_is_moved_onto_the_name_of_the_copy_it_replaces`, `tests/sync/test_apply.py::test_an_archive_whose_place_holds_another_file_is_refused_before_any_move`, `tests/sync/test_run_whole.py::test_a_run_carries_out_changes_renames_and_departures` |
| A run whose apply has begun can only be finished, and a stop anywhere can be taken up. | `--abandon` and `--plan-only` are refused for it; it is taken up whatever its age and types, with no key; readers of the mirror are refused until it ends. | `tests/sync/test_run_whole.py::test_abandon_is_refused_and_changes_nothing`, `tests/sync/test_run_whole.py::test_a_run_at_its_catalog_refuses_plan_only_and_abandon_and_needs_no_key`, `tests/sync/test_run_whole.py::test_a_run_at_apply_is_taken_up_with_no_key_and_its_own_types`, `tests/sync/test_run_whole.py::test_a_run_killed_anywhere_and_run_again_ends_as_an_untouched_run`, `tests/sync/test_apply.py::test_a_stop_at_any_move_is_taken_up`, `tests/test_cli.py::test_extract_is_refused_while_a_run_of_the_source_is_half_applied`, `tests/sync/test_status.py::test_status_says_what_the_next_run_does` (a run at its apply, 25 hours old) |
| A refused call changes no run. | Every refusal comes before a row of a run is written (section 3). | `tests/sync/test_run_whole.py::test_the_flag_without_a_plan_written_before_is_refused_and_asks_nothing`, `tests/sync/test_run_whole.py::test_plan_only_on_a_run_at_fetch_is_refused_and_the_run_left_as_it_is`, `tests/sync/test_run_whole.py::test_abandon_is_refused_and_changes_nothing`, `tests/sync/test_run.py::test_a_second_run_while_the_lock_is_held_is_refused`, `tests/sync/test_run.py::test_a_run_is_refused_while_a_baseline_is_unfinished`, `tests/sync/test_status.py::test_a_run_refused_before_it_begins_leaves_status_as_it_was` (no key), `tests/sync/test_run_whole.py::test_a_run_at_its_catalog_refuses_plan_only_and_abandon_and_needs_no_key` (`--abandon` refused at the catalog) |
| The key is written nowhere. | `geotech_extract/credentials.py::redact` on every event, note, report and line of the log. | `tests/sync/test_run_whole.py::test_nothing_written_holds_a_link_or_the_key`, `tests/sync/test_run.py::test_nothing_written_holds_the_key` |

The test of a kill anywhere kills a run at each of many places (a request
sent, a blob's body read, a file moved, a fetch noted, a record settled, a
phase set, the catalog written), runs it again, and checks that it ends
equal to a run that was never killed.

### What needs the network and the key

Without the network and the key you can give `gex sync status`, read the
files of a run, end a run with `--abandon` (only in the cases the recipe
names), and finish a run at its apply or its catalog. The rest of the sync
needs the key, and most of it asks NZGD: a call reads the key before it
knows whether it will ask anything. The recipe lists both: [What you can
do without the
network](tasks/recover-a-stopped-sync.md#4-what-you-can-do-without-the-network).

### The stops and their classes

A stop is an exception. Its class says what kind of stop it is. The event
`stopped` keeps the name of the class, and `gex sync status` reads that
name to tell whether the next call gets past the stop by itself, or a
person must act. So **a class of stop must never be renamed**: the stores
already hold the old names. The test
`tests/sync/test_status.py::test_every_stop_the_sync_defines_is_classified_once`
checks that each class is in one of the two lists.

| Class | Where | What it means | Next call gets past it by itself? |
| --- | --- | --- | --- |
| `SyncStop` | `geotech_extract/sync/errors.py` | The run must stop; its words say why. The parent of the next four, and of `Refused` and `ApplyStop`. A safeguard is one. | No, but two are told by their words (below) |
| `UnexpectedAnswer` | `geotech_extract/sync/errors.py` | NZGD answered with a status or a body the sync does not expect: its API may have changed. | No |
| `FailuresInARow` | `geotech_extract/sync/errors.py` | The tenth failure in a row of NZGD or its file store. | Yes: in the fetch or a verify the record is passed by; in the list or the compare the next call asks again |
| `ListingInDoubt` | `geotech_extract/sync/errors.py` | The listing cannot be trusted; the run is ended. | A short listing, yes; too many records missing, no |
| `UnstorableName` | `geotech_extract/sync/errors.py` | A listed file cannot be given a name in its record's folder. | No |
| `Refused` | `geotech_extract/sync/client.py` | NZGD refuses the key (401, 403). | No |
| `ApplyStop` | `geotech_extract/sync/apply.py` | The plan cannot be carried out safely; its words name the action. | No |
| `StoreError`, `RowRefused` | `geotech_extract/sync/store.py` | The store cannot be read or written, or refuses a row. | No |
| `TransportError` | `geotech_extract/sync/transport.py` | No answer came: the network failed or the time ran out. | Yes |
| `KeyboardInterrupt`, `SystemExit` | Python | Ctrl-C, a closed terminal, or the computer shut down. | Yes |

The lists are `geotech_extract/sync/status.py::GOT_PAST_BY_ITSELF` and
`geotech_extract/sync/status.py::WAITS_FOR_A_PERSON`. For three stops,
status reads the stop's words, and knows that the next call gets past them
by itself (`geotech_extract/sync/status.py::_told_by_its_words`): NZGD
asking the sync to slow down, a file where a record's folder goes in
staging (which the next sweep removes), and a short listing.

Some errors never stop a run; the code catches them and goes on:
`NotFound` and `RecordRefused` (`geotech_extract/sync/client.py`), an
answer of another shape to a record's links (the event `links not had`,
`geotech_extract/sync/record_links.py`), a blob that cannot be had
(`geotech_extract/sync/blobs.py::BlobError`), and
`geotech_extract/sync/stops.py::PassedBy`. Others are refusals before a run
begins: `geotech_extract/locks.py::LockHeldError`,
`geotech_extract/credentials.py::MissingSecretError` and
`geotech_extract/config.py::ConfigError`.

## 7. Reading and testing the code

### Where each phase is

| Phase or part | Start at |
| --- | --- |
| A call, its checks | `geotech_extract/sync/run.py::run` |
| The order of the phases | `geotech_extract/sync/run.py::_Running.carry_out` |
| Taking up | `geotech_extract/sync/take_up.py::current_run` |
| list | `geotech_extract/sync/listing.py::list_all` |
| compare | `geotech_extract/sync/compare.py::compare` |
| plan | `geotech_extract/sync/run.py::_Running._plan`; the safeguards, `geotech_extract/sync/plan.py::findings` |
| fetch | `geotech_extract/sync/fetch.py::fetch_all` |
| The check of a held file | `geotech_extract/sync/check.py::check_held` |
| The look before the apply | `geotech_extract/sync/apply_run.py::look` |
| The apply | `geotech_extract/sync/apply_run.py::apply_run` |
| The moves in the mirror (the engine) | `geotech_extract/sync/apply.py::carry_out` |
| catalog | `geotech_extract/sync/catalog.py::write_catalog` |
| A record stops a run once | `geotech_extract/sync/stops.py::once` |
| The store | `geotech_extract/sync/store.py::Store` |
| The reports | `geotech_extract/sync/report.py::run_report` |
| The stops of a call | `geotech_extract/sync/common.py::note_stop` |
| `--abandon` | `geotech_extract/sync/run.py::_abandon` |
| The requests to NZGD | `geotech_extract/sync/client.py::NzgdApi` |
| `gex sync status` | `geotech_extract/sync/status.py::read_status` |
| `gex sync verify` | `geotech_extract/sync/verify.py::verify` |

The text at the top of each module says what it does, in more detail than
this page. Each event, phase and reason is a constant with its own
docstring.

**The delicate files.** A mistake in these can lose a file or a run.
Change them only with a test that fails first, and read their tests
before you begin:

- `geotech_extract/sync/store.py` and `geotech_extract/sync/schema.py`:
  what the next call knows. A change of a table needs a new schema
  version (`geotech_extract/sync/schema.py::MIGRATIONS`).
- `geotech_extract/sync/apply.py`, `geotech_extract/sync/apply_run.py` and
  `geotech_extract/fileio.py`: the moves in the mirror.
- `geotech_extract/sync/take_up.py`: which run a call goes on with.
- `geotech_extract/locks.py`: who may read or change the mirror.
- `geotech_extract/sql.py`: `connect_writing_nothing` opens the store as
  a file that does not change, which takes no lock. That is safe only
  because each caller holds the sync's lock shared, or `gex sync status`
  looks at the lock before and after it reads.

**Rules written in two places.** Change both, or neither:

- The rule of taking up is in `geotech_extract/sync/take_up.py::current_run`,
  and again in `geotech_extract/sync/status.py::_next_for_unfinished`, so
  that `gex sync status` can tell what the next call will do without
  changing anything. The report uses
  `geotech_extract/sync/take_up.py::what_next`.
- The size that the listing gives a file is read in
  `geotech_extract/sync/run.py::_bytes_to_fetch`, for the safeguard of
  bytes free, and in `geotech_extract/sync/fetch.py::_Phase.listed_size`.

### How the code is made testable

The function `geotech_extract/sync/run.py::run` takes three things that a
test replaces:

- `transport`: what sends each request. The tests give it a made-up NZGD,
  `tests/sync/fake_api.py::FakeNzgd`, with a made-up file store,
  `tests/sync/fake_blobs.py::FakeBlobs`. No request leaves the computer.
- `clock`: what gives the time. The tests give a made-up clock,
  `tests/sync/fake_api.py::FakeTime`, so a test can make a run 24 hours
  old in an instant.
- `sleep`: what waits. The made-up clock moves on instead of waiting.

The page [Changing the code](changing-the-code.md#functions-passed-as-arguments)
explains functions passed as arguments.

The tests of the sync are in `tests/sync/`. All of them take a long time
(over ten minutes on a busy computer), so run the file of the part you
changed:

- `tests/sync/test_run_whole.py`: whole runs on the made-up NZGD, with
  stops and kills;
- `tests/sync/test_run.py`: the checks of a call, and taking up;
- `tests/sync/test_apply.py` and `tests/sync/test_apply_run.py`: the moves;
- `tests/sync/test_status.py`: `gex sync status`;
- the file named after each module for the rest.

Two files are the exception. After a change of
`geotech_extract/sync/run.py` or `geotech_extract/sync/take_up.py`, run
`tests/sync` whole, though it takes over ten minutes: what they decide is
tested in several files.

```bash
uv run pytest tests/sync/test_run_whole.py
```

`tests/sync/breaking.py` makes a made-up NZGD whose records fail for good,
for the rule of section 6.

### Practise on a practice sync

A practice sync is a workspace and a
[practice data folder](glossary.md#practice-data-folder) of made-up
records, made by real runs of the sync on the made-up NZGD of the tests.
On it you can follow a run, a stop and a take-up with the real commands,
and NZGD is never asked. [Practise first](tasks/recover-a-stopped-sync.md#practise-first)
of the recover recipe holds the walk: the lines to type, and what you see.

The practice command has two parts, both given in the folder of the
repository (`tests/sync/practice.py`):

- python -m tests.sync.practice make, with a new or empty folder outside
  the repository and the option --state, makes a practice sync in one of
  four states (`tests/sync/practice.py::STATES`):
  - `done`: one run, ended as done;
  - `stopped-at-plan`: a run done, then a run whose `types` hold a typo,
    which stops at its plan for two safeguards;
  - `interrupted-in-fetch`: a run done, then a run stopped (Ctrl-C) at the
    first file it fetched;
  - `interrupted-in-apply`: a run done, then a run stopped as its apply
    began; `gex sync run` itself finishes it, with no key.
- python -m tests.sync.practice run, with the same folder, gives the next
  call of the sync on it, as `gex sync run` would, but on the made-up NZGD.
  It takes `--plan-only` and `--allow-large-plan`, and refuses a folder
  that make did not make.

**What keeps NZGD out.** The practice data folder holds the marker file
practice-folder.txt, beside `state/`
(`geotech_extract/sync/common.py::PRACTICE_MARKER`). `gex sync run` and
`gex sync verify` never read the key for such a folder:
`geotech_extract/sync/common.py::read_key` refuses it first, so nothing is
asked of NZGD. The practice command hands the made-up NZGD to the sync as
its transport, so it runs there. The steps that ask NZGD nothing work on a
practice sync as on a real one: `gex sync status` (which says, after its
first line, that this is a practice data folder), `gex sync run --abandon`,
and `gex sync run` for a run stopped in its apply. Never delete the file
practice-folder.txt, and never copy it into another folder: it is the only
thing that keeps gex sync from asking NZGD for this folder, and a copy
makes another folder look like one for practice.

**In a test**, make the same states with `tests/sync/states.py::build`, and
give the next call with `tests/sync/states.py::go_on`. Both use the
made-up NZGD and a made-up clock. `build` writes the marker only when it is
given `practice=True`, as the practice command does.

## 8. What must not change

Some outputs of the sync are stored, and later code reads them. A change
to them misleads the code that reads old stores, and the people who read
old reports:

- **The names of the classes of stop**, kept in each event `stopped`
  and read by `gex sync status` (section 6).
- **The kinds of event**, read by kind by `gex sync status` and by the
  rule of a record that stops a run once.
- **The words of a stop** that `gex sync status` tells by its words: the
  slow-down, the file in staging, and `the listing is short: `.
- **The names of phases, kinds of run, kinds of action, and statuses of
  files and records**: the schema checks them. A change needs a new schema
  version.
- **The reasons of actions**: the store, the plans and the manifests of
  the archive keep them, and the recipe explains each one.
- **The columns of `plan.tsv`**: `--allow-large-plan` reads the file back
  and compares it with the store's plan.
- **The phrases of `gex sync status`** and the keys of its JSON: the
  README lists them, and a program may read them.
- **`report.txt`**: a person reads it, and the recipes quote it.

The line that a call prints at its end, and the words of a refusal before
a run begins, are not stored. But the recipes quote many messages as
their headings, and `tests/test_docs.py` checks that each phrase they
quote in backticks is still in the code. When you change a message,
change the guide that quotes it in the same commit.

## 9. The sync's own words

The words that a person meets in the sync's messages, reports and guides
are in the sync's group of the [glossary](glossary.md#the-sync), each in
one place: [call](glossary.md#call), [take up](glossary.md#take-up),
[passed by](glossary.md#passed-by), [known and
listed](glossary.md#known-and-listed), [held](glossary.md#held), [no
longer listed](glossary.md#no-longer-listed) (and a record first missed),
[plan](glossary.md#plan) (and a plan that is final), [under
way](glossary.md#under-way), [safeguard](glossary.md#safeguard) (and one
let through), [staging](glossary.md#staging) (and a staged copy, and the
sweep), and [baseline](glossary.md#baseline).

The words below are words of the code only: its docstrings and comments
use them in a sense of their own.

| Word | What it means in the code |
| --- | --- |
| the engine | `geotech_extract/sync/apply.py`, which carries out the moves of a plan. |
| the site | NZGD: its API and its file store together. The tests make up their own (`FakeSite`). |
| findings, found | The safeguards that a plan trips (`geotech_extract/sync/plan.py::findings`). Not the [finding](glossary.md#finding) of the glossary, a value read in a source file. |
