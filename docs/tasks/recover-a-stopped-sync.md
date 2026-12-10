# Recover a stopped sync

- **What this page is for:** it shows you how to find why a run of the
  sync stopped, and what to do about it.
- **When you need it:** when `gex sync run` ended with a line that begins
  `Error:`, or when the `report.txt` of the last run does not say
  `ended as done`.
- **Before you start:** you need the workspace of the sync (its
  `config.toml` names `root` and `types`) and its folder `<root>/nzgd/`.
  Sections 1 and 2 need no network and no API key.

Each command begins with `gex`. If your terminal does not find it, put
`uv run` before it, in the folder of the repository. The words of the
package are explained in the [glossary](../glossary.md).

> **Read this before you give any option.**
>
> - A run that stopped at a safeguard waits at its plan. First read
>   `plan.tsv` and `report.txt`, and find why the plan is large (sections
>   1 and 2). If `config.toml` is wrong, mend it, and do not carry this
>   plan out: section 2 says what to do. A plan that is right can be
>   carried out as it is, but only when you have found every action of it
>   right, and within 24 hours of the start of the run. The run makes the
>   plan again from the same listing. If that plan is the same as the one
>   you read, action for action, it carries it out: it fetches, archives
>   and renames every file that the plan names. If not, it writes the new
>   plan and stops again. This is never the way to "see what happens". The
>   option for it is `--allow-large-plan`. Once the run carries the plan
>   out, the plan is final: mending `config.toml` no longer changes it.
> - A run that has not yet begun to change the mirror (it is before its
>   phase `apply`) can be ended by hand. Nothing in the mirror is moved,
>   and the next run lists NZGD again from the start (about 90 minutes). This
>   is right when the plan can never be carried out, for example when the
>   apply refuses it, or when you want a new listing within 24 hours. You
>   do not need it after you mend `types`: the next run ends a run of
>   other types by itself. The option for it is `--abandon`.

## 1. Find the run and read what it says

1. Set two names in your terminal, once. `SYNC` is the folder of the
   sync's workspace. `RUNS` is the folder `nzgd/state/runs` under the
   folder that `root` names in `$SYNC/config.toml` (a relative `root` is
   taken from the workspace):

```bash
SYNC=/path/to/the/sync/workspace
RUNS=/path/to/the/root/nzgd/state/runs
```

2. List the runs:

```bash
ls "$RUNS"
```

You see one folder for each run, named by the time it began and a
number, oldest first. The last one is the newest run:

```text
20261208T004704Z-1  20261209T224704Z-2
```

3. Read the start of its report. Put the name of the newest run in place
   of `20261209T224704Z-2`:

```bash
head -20 "$RUNS/20261209T224704Z-2/report.txt"
```

The first sentence says how the run stands:

| The report says | What it means |
| --- | --- |
| `ended as done` | The run is finished. There is nothing to recover. |
| `plan only` | A run with `--plan-only`. It changed nothing, and it is ended. |
| `stopped in phase <phase>: <why>` | The run stopped. `<why>` holds the same words as the `Error:` line. The next sentence says `The run is left unfinished at phase ...` (the next `gex sync run` takes it up) or `The run is ended` (the next `gex sync run` lists NZGD again). |
| `is under way at phase <phase>` | A `gex sync run` works now, or the run was cut off (a crash, a kill). Do step 4. |

4. Only if the report says `is under way`: look for a sync that works now.

```bash
pgrep -af "gex sync"
```

If this prints a line, a sync works now: wait until it ends. If it
prints nothing, the run was cut off. The next `gex sync run` takes it
up where it stopped.

5. Compare the types of this run with the types of the last run that ended
   as done:

```bash
grep -A1 "Listed records of each configured type" "$RUNS"/*/report.txt
```

You see the line of each run. A type with 0 records is almost always a
typo in `types`:

```text
.../20261208T004704Z-1/report.txt:Listed records of each configured type: DMT 1, RC 2, SCP 4.
.../20261209T224704Z-2/report.txt:Listed records of each configured type: DMT 1, RC 2, SPC 0.
```

6. If the run stopped at its plan, read the plan. It has one action on
   each line: its number, its kind (`archive`, `rename`, `fetch` or
   `mark`), the record, the file, where the file is, where it goes, and the
   reason.

```bash
column -t -s $'\t' "$RUNS/20261209T224704Z-2/plan.tsv" | less -S
```

The table [The reasons in a plan](#the-reasons-in-a-plan) says what each
reason means. The report has a count of the actions by kind and reason,
under `The plan`.

7. Read the end of the run's log. It has every call of the run, with
   times. The last lines say what stopped the run, and give a traceback
   for a person who reads the code.

```bash
tail -n 30 "$RUNS/20261209T224704Z-2/run.log"
```

Now find the words of the stop in the tables of section 2.

## 2. What the words mean, and what to do

Each table gives the start of the words you see (in the `Error:` line, in
`report.txt` and in `run.log`), the usual cause, and what to do. `<...>`
stands for a number, a name or a path. Search this page for a few words
of your message.

### The run stopped at its plan: a safeguard

The words begin
`run <name> stops at its plan, which trips <n> safeguards:`, then name
each safeguard. Nothing was fetched or moved. The run waits at its plan.
The next `gex sync run` takes it up and makes the plan again from the same
listing, if the run began less than 24 hours before and `types` is the
same. Otherwise the next `gex sync run` ends it and lists NZGD again.

| You see | Usual cause | What to do |
| --- | --- | --- |
| `no record of type <type> is listed` | A typo in `types` in `config.toml`, such as `SPC` for `SCP`. Rarely, NZGD no longer has the type. | Compare with the last run that ended as done (section 1, step 5). Mend `types` in `$SYNC/config.toml`. Then, with the network and the key, run `gex sync run "$SYNC"`. It ends the waiting run by itself, because its types are not the configured types, and lists NZGD again. Section 5 shows this case step by step. |
| `records with files in the mirror that left the configured types: <n>, more than the limit of 0` | A type was taken out of `types`: by a typo (often with the row above), or on purpose. The plan takes every file of those records to the archive. | If it is a mistake, do as in the row above. If you took the type out on purpose, read `plan.tsv`: each such line is `archive`, with the reason `record left the configured types`. If every line is right, the plan can be carried out (section 3). |
| `files to archive: <n>, more than the limit of <limit> (source.sync.max_archived_files)` | NZGD replaced or removed many files. Or files in the mirror were changed by hand. | Read the reasons of the `archive` lines of `plan.tsv`. If each is right, the plan can be carried out (section 3). |
| `records no longer listed: <n>, more than the limit of <limit> (source.sync.max_records_gone)` | NZGD removed many records, or its listing left them out by mistake. | End the run (`gex sync run "$SYNC" --abandon`) and run the sync again later, for a new listing. If the new plan names the same records, and they are truly gone from NZGD, the plan can be carried out (section 3). |
| `held files lost without a copy (not in the mirror and no longer wanted): <n>, more than the limit of 0` | Files were deleted or moved out of the mirror by hand. | Put the files back where they were, if you have them, then `gex sync run "$SYNC"`. Never move files in the mirror by hand. If you cannot put them back, the plan can be carried out (section 3): the store then notes them as lost. |
| `files to fetch: <n>, more than the limit of <limit> (source.sync.max_fetched_files)` | Many new files: a long time since the last run, or a type added to `types`. | Read `plan.tsv`. If it is right, carry it out (section 3), or raise `max_fetched_files` under `[source.sync]` and run `gex sync run "$SYNC"` again. |
| `bytes free: <n>, fewer than the <n> the plan needs (twice the <n> bytes it fetches)` | The disk of `<root>` is too full. | Make room on that disk. Then `gex sync run "$SYNC"`: it takes the run up and checks again. |
| `known records missing from the listing that answer when asked for directly: <n> (<ids>); the listing may be wrong` | NZGD's listing left out records that are still there. | End the run (`--abandon`) and run the sync again later, for a new listing. If the same records are named again, and the rest of the plan is right, the plan can be carried out (section 3): these records keep their files. |

Two other stops at the plan:

| You see | Usual cause | What to do |
| --- | --- | --- |
| `run <name>: the plan made again from its listing is not the plan written before` | You gave the option that carries out the plan, and the mirror or the store changed since the plan was written. The new plan is written in its place. | Read the new `plan.tsv`. Give the option again only if the new plan is right. |
| `action <n> (<kind> <path>): ...`, for example `mirror/<name> is named as <name>, a name the archive keeps for its own` | The mirror holds something that the plan cannot move. | Mend that folder of the mirror, then `gex sync run "$SYNC"`. Or end the run with `--abandon`. Carrying the plan out does not get past this stop. |

### The command was refused before it began

Nothing was asked of NZGD, and no run was changed.

| You see | Usual cause | What to do |
| --- | --- | --- |
| `environment variable NZGD_API_KEY is not set or is empty` | The key is not set in this terminal. | Set it: `read -rsp "NZGD API key: " NZGD_API_KEY && export NZGD_API_KEY && echo`. The key does not show on the screen. Never write it in a file. |
| `the environment variable NZGD_API_KEY holds a character that cannot be sent in a request header` | The key was pasted with a space or a line break. | Set the key again. |
| `... knows only the source 'nzgd'` | The workspace is not the sync's workspace. | Use the sync's workspace, or set `name = "nzgd"` under `[source]`. |
| `... needs source.root in <file>; there is no default` or `source.root names <path>, which is not a folder` | `root` is missing or wrong in `config.toml`. | Mend `root`. |
| `source.types must be set to a list of strings` | `types` is missing. | Set `types` to the types of the last run that ended as done (section 1, step 5). |
| `configuration file not found` or `<file>: ...` | `config.toml` is missing, or has a mistake. The words name it. | Mend `config.toml`. |
| `the sync's folder <folder> is owned by <account>, not by <account>, who runs gex`, or `... can be written by its group or by others` | The folders of the sync belong to another account, or others can write in them. | Run the sync as the account that owns the folders. The words give the mend for the owner: `chmod -R g-w,o-w <folder>`. |
| `the lock <root>/nzgd/state/lock cannot be held exclusively now: it is held by <command> (process <n>, since <time>)` | Another `gex sync` command, or a `gex index` or `gex extract` that reads the mirror, works now. | Wait until it ends. Never delete the lock file. |
| `--allow-large-plan carries out the plan an earlier gex sync run wrote ...` | The option was given, but no run waits at its plan that it can carry out: none waits, the run has not made its plan yet, it began 24 hours ago or more, or `types` changed since it began. The words say which. | Do what the words say: run `gex sync run "$SYNC"` without the option. |
| `run <name> has not ended and is at phase <phase>: its plan is final and is being carried out, so --plan-only makes none` | `--plan-only` was given while a run carries out its plan. | Run `gex sync run "$SYNC"` without `--plan-only`. |
| `--abandon is given alone` | Another option was given with `--abandon`. | Give `--abandon` alone. |
| `no run is unfinished: --abandon ends the run of gex sync run that has not ended, and none waits` | There is no run to end. | Nothing to do. |
| `run <name> is at phase apply: its plan is half carried out, and is finished, not abandoned` (or `phase catalog`) | You tried to end a run that is moving files into the mirror. | Run `gex sync run "$SYNC"`. It finishes the run. It needs no key and no network. |
| `the baseline <name> has not ended` | A run of an earlier version of the package, which took up a folder held before the sync, did not end. | Follow the words: that version must finish it or end it. |
| `the run's log <path> is a symbolic link` or `the run's folder <path> is a symbolic link or a file` | Something was put in the place of the run's log or folder. | Remove it, then give the command again. |

### The run stopped while it listed, compared or fetched

The run is left unfinished. The next `gex sync run` takes it up where it
stopped (before its plan, only within 24 hours of its start).

| You see | Usual cause | What to do |
| --- | --- | --- |
| `<request>: 401, the API refuses the key` (or `403`) | The key is wrong, or no longer works. | Set a key that works, then `gex sync run "$SYNC"`. |
| `<request>: 429; the API has asked this client to slow down 3 times` | NZGD asked the sync to send fewer requests. | Wait. The next `gex sync run` waits by itself (an hour at most) before it asks again. |
| `<request>: 429; the API asks this client to wait <n> s, more than the 3600 s it waits` | NZGD asked for a long wait. | Wait that long, then `gex sync run "$SYNC"`. |
| `<request>: <status or no answer>; 10 failures in a row` | NZGD, its file store or your network does not answer. | Run `gex sync run "$SYNC"` again later. While it fetches, a record that stopped a run once is passed by in the next call, and its files are left for the next run. |
| `<request>: the request cannot be sent` | A proxy setting in the environment is wrong. | Mend the proxy setting of your terminal, then run again. |
| `<request>: <status>, an answer this client does not expect`, or words about a row, a field or a page of the listing | NZGD changed its API. | Read [Adapt to an API change](adapt-to-an-api-change.md). |
| `KeyboardInterrupt`, `SystemExit: 129` or `SystemExit: 143` | You pressed Ctrl-C, the terminal was closed, or the computer shut down. | Run `gex sync run "$SYNC"` again. |
| `No space left on device` | The disk of `<root>` is full. | Make room on that disk, then run again. |
| `the folders of run <name> cannot take its moves` | `mirror/`, `archive/` and `staging/` are not on one disk, or the account cannot write in one of them. The run is left at phase fetch. | Mend the folders, then `gex sync run "$SYNC"`. Or end the run with `--abandon`. |
| `staging holds <path>, which is neither a file, a symbolic link nor a folder`, or `<path> is not a folder but a symbolic link or a file` | Something odd is in `staging/`. | Remove what the words name, then run again. |

Two stops end the run instead, because its listing may be wrong. The next
`gex sync run` lists NZGD again.

| You see | Usual cause | What to do |
| --- | --- | --- |
| `the listing is short: <n> records listed; the API counted <n> before the listing and <n> after` | NZGD gave fewer records than it counted. | Run `gex sync run "$SYNC"` again later. |
| `<n> known records are missing from the listing, more than the limit of <limit> (source.sync.max_records_gone)` | The listing left out many records, or NZGD removed them. | Run `gex sync run "$SYNC"` again later. If the same happens, and you are sure that the records left NZGD, raise `max_records_gone` under `[source.sync]` for the next run. |

The comparison of the listing with the store and the mirror can stop with
words such as these:

- `file <id> is <status>, but the store has its copy at ...`
- `files <id> and <id> are both held at ...`
- `record <id> is known as listed and the listing lacks it, but the run did not ask for it directly`

The usual cause is a change to the mirror by hand. Do not change the
store. Put the mirror back as it was. The text at the top of
`geotech_extract/sync/compare.py` lists these stops.

### The run stopped in its apply or its catalog

The run was moving files into the mirror (phase `apply`) or writing the
catalog (phase `catalog`). The mirror is half applied: `gex index` and
`gex extract` are refused until the run is finished. Such a run cannot be
ended, only finished.

| You see | Usual cause | What to do |
| --- | --- | --- |
| Any stop (a crash, Ctrl-C, a full disk) | The run did not finish. | Run `gex sync run "$SYNC"`. It finishes the run. It needs no key and no network. |
| `...; the run is at phase apply: a person must mend the folder before it can go on` | Files in the mirror were changed while the run worked. | Do what the words say for the record they name, then `gex sync run "$SYNC"`. |
| `record <n>: the file at <path> is not the file fetched for action <n>` | Another file is where the run puts a fetched one. | Take that file out of the mirror, as the words say. The run then goes on, and the next run fetches the file again. |

### `gex sync verify` was refused

| You see | Usual cause | What to do |
| --- | --- | --- |
| `there is no sync store at <path>` | No sync has run under this `root`. | Run `gex sync run "$SYNC"` first. |
| `run <name> has not ended; a verify waits for it` | A run is unfinished. | Finish the run, or end it, first. |
| `verify <name>, begun <time>, checks the records of the types <types> and is unfinished` | The verify began under other `types`. | Give `gex sync verify` from a workspace of those types. Or end the verify. What it marked stays marked, and the next verify begins a new pass. The command is `gex sync verify "$SYNC" --abandon`. It ends a verify at any point, with no network. |

## 3. Carry out a plan that you have read

A plan that trips a safeguard is sometimes right: for example, NZGD truly
replaced many files. Then the plan can be carried out as it is. Do it only
when each of these is true:

- you have read `report.txt` and every line of `plan.tsv`, and you know
  why the plan is large (sections 1 and 2);
- each action is right. Each `archive` line takes a file out of the
  mirror: you know why for each;
- the run began less than 24 hours ago. The words of the stop give the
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
final. Mending `config.toml` no longer changes it. Before the apply
begins, `--abandon` can still end the run; after that, the run can only be
finished.

## 4. What you can do without the network

These need no network and no API key:

- read `report.txt`, `plan.tsv` and `run.log` (section 1);
- mend `config.toml`;
- end a run that has not yet begun to change the mirror:
  `gex sync run "$SYNC" --abandon`;
- end a verify: `gex sync verify "$SYNC" --abandon`;
- finish a run that stopped in its apply or its catalog:
  `gex sync run "$SYNC"`;
- make room on the disk, mend the folders, remove what the words name.

These need the network and the key, so they must wait: `gex sync run` for
a run before its apply, `gex sync run "$SYNC" --plan-only`, carrying out a
plan that stopped at a safeguard, and `gex sync verify`.

## 5. Example: a typo in `types`

The run stopped with these words (shortened):

```text
Error: run 20261209T224704Z-2 stops at its plan, which trips 2 safeguards:
records with files in the mirror that left the configured types: 4, more than
the limit of 0; no record of type SPC is listed. Nothing was fetched or moved.
```

1. Compare the types (section 1, step 5). The last run that ended as done
   had `SCP 4`; this run has `SPC 0`. NZGD's type of CPT records is `SCP`.
2. Read the plan (section 1, step 6). Seven lines are `archive`, with the
   reason `record left the configured types`: every file of the four CPT
   records. This plan must not be carried out.
3. Mend the typo in `$SYNC/config.toml`. The line `types` under
   `[source]` becomes:

```toml
types = ["SCP", "RC", "DMT"]
```

4. You may leave the waiting run as it is: the next `gex sync run` ends it
   by itself, because its types are not the configured types. If you want
   it ended now, this needs no network and no key:

```bash
gex sync run "$SYNC" --abandon
```

You see:

```text
run 20261209T224704Z-2 abandoned at phase plan: it is ended as stopped, and nothing was moved; the next gex sync run begins a new run, which lists the source again
```

(A line that begins with a time and `INFO` says the same.)

5. With the network and the key, make a new plan and read it. It must not
   archive the CPT files.

```bash
gex sync run "$SYNC" --plan-only
```

6. Then carry out a new run:

```bash
gex sync run "$SYNC"
```

## 6. How to check that the sync is well again

- `gex sync run` prints one line that begins `run <name>:` and says how
  many files were fetched, archived and renamed. It ends with
  `the report is <path>`.
- The first sentence of that report says `ended as done`.
- `grep -A1 "Listed records of each configured type" "$RUNS"/*/report.txt`
  shows no type with 0 records.
- Files `not fetched` and records `held back` are not faults. The report
  names them, and the next run plans them again.

## The reasons in a plan

| Reason in `plan.tsv` | Kind | What it means |
| --- | --- | --- |
| `new record` | mark | NZGD lists a record that the store does not know. |
| `record fields changed` | mark | NZGD changed a field of a known record. |
| `record listed again` | mark | A record that was missed, or no longer listed, is listed again. |
| `record first missed` | mark | A known record is missing from the listing for the first time. Its files stay. |
| `record no longer listed` | mark, archive | A record is missing from the listing for the second run. Its files go to the archive. |
| `record left the configured types` | archive | The record's type is not in `types`. Its files go to the archive. |
| `new file` | fetch | NZGD lists a file that the store does not know. |
| `still to fetch` | fetch | A file that an earlier run could not fetch. |
| `listed again` | fetch | A file that went to the archive is listed again. |
| `changed at the source` | archive, fetch | NZGD changed the file (its time or its size). The old copy goes to the archive, and the new one is fetched. |
| `differs from the source` | archive, fetch | A check found that the copy is not the file NZGD serves. |
| `held file missing` | fetch | A file is not in its folder of the mirror. It is fetched again. |
| `renamed at the source` | rename | NZGD gave the file another name. |
| `no longer listed` | archive | NZGD no longer lists the file. |
| `flagged deleted` | archive | NZGD marks the file as deleted. |
| `held file lost` | mark | A file was to go to the archive, but it is not in the mirror. |
| `unknown to the store` | archive | Something in the mirror that the sync did not put there. |

The sync never deletes a file and never writes over one: a file that
leaves the mirror goes to `<root>/nzgd/archive/<run>/`. The README says
more in its section
[Keeping a mirror of NZGD](../../README.md#keeping-a-mirror-of-nzgd).

## Where the code is

- The order of a run, its phases and what stops each:
  `geotech_extract/sync/run.py::run`. The text at the top of that file
  lists the phases.
- The safeguards and their words: `geotech_extract/sync/plan.py::findings`.
  The stop at a plan: `geotech_extract/sync/run.py::_Running._through_the_safeguards`.
- Which run a call takes up, and the refusals of `--plan-only` and of the
  option that carries out a plan: `geotech_extract/sync/take_up.py::current_run`
  and `geotech_extract/sync/take_up.py::refuse`.
- Ending a run by hand: `geotech_extract/sync/run.py::_abandon`.
- The refusals before a run: `geotech_extract/sync/common.py::check_source`,
  `geotech_extract/sync/common.py::read_key`,
  `geotech_extract/sync/layout.py::refuse_others`,
  `geotech_extract/sync/common.py::refuse_while_another_waits`.
- The stops of the requests to NZGD: `geotech_extract/sync/client.py::NzgdApi`.
  A short listing: `geotech_extract/sync/listing.py::list_all`.
- The reasons of a plan: `geotech_extract/sync/compare.py::REASONS`.
- The report: `geotech_extract/sync/report.py::write_stopped`.
- The refusal of `gex index` and `gex extract` while a run is half applied:
  `geotech_extract/sync/reading.py::refuse_half_applied`.
