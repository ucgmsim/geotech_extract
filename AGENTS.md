# Before you work in this repository

This file is for a coding assistant, and for the person who supervises it.
Read it whole before you change anything. Each rule gives its reason.

## What this is

The package geotech_extract, with its command `gex`, keeps a copy of the
records and files of NZGD, the New Zealand Geotechnical Database (the
sync). It reads their source files (CPT, borehole and SPT, velocity
profiles, dilatometer tests) and builds SQLite databases of the tests.
Its maintainers are researchers who write Python now and then.

- Start at [the map of the guides](docs/README.md). The
  [README](README.md) is the reference for every command, rule and table.
- Use the words of [the glossary](docs/glossary.md): one thing has one
  name everywhere.
- Before you change code, read [Changing the code](docs/changing-the-code.md).

## The rules that protect the data

1. **Send no request to NZGD** without the word of the person you work
   for: no `gex sync run`, no `gex sync verify`, no script that asks the
   API. Use the fake API of the tests, `tests/sync/fake_api.py`, instead.
   **Never run two clients of NZGD at once.** Why: NZGD allows only so many
   requests in a time, the sync counts only its own, and a run changes
   the mirror.
2. **Never print, log, write or commit the API key.** The sync reads it
   from the environment variable `NZGD_API_KEY` only. If it is not set,
   stop: the person sets it in their own shell and runs the command there.
   Never look for the key in a file or in the history of a shell, and
   never open a `.env` file. The bot's key file, `secret/nzgd.env` in the bot's
   folder, is the one file that holds the key: never open it, never print it.
   Why: the key is the group's access to NZGD.
3. **Never begin the registry of ids anew for data that has one, and never
   give a dangerous option to see what happens.** When a command refuses,
   stop and tell the person what it said. Each option is right in one case
   only:
   - `--first-build` begins a new registry of ids, which gives every
     record and test a new id. It is right only where no registry was
     ever made for these data: the practice workspace, a new set of data,
     or the first build of part of NZGD with a new registry of its own
     that `id_registry` names (never a copy of the shared registry). The
     real data of NZGD has one, under the sync's root. If `gex build-db`
     says none is there, the registry is lost or `root` is wrong. Do not
     give the option, and do not copy an older copy of the registry into
     its place. Tell the person, and read [The registry of ids is
     missing](docs/tasks/run-a-sync-and-a-build.md#the-registry-of-ids-is-missing).
     Why: researchers cite the ids, and an id given to another test
     misleads those who cite it.
   - `--allow-mass-retirement` lets a build go on when it would retire
     more than one in twenty of the ids of a kind: the tests it does not
     find leave its databases, and their ids are listed as retired. It is
     right only when those tests have truly left the source. Why: tests
     that leave the databases are lost to their users.
   - `--allow-large-plan` carries out a plan that a safeguard stopped: it
     fetches, archives and renames every file the plan names. It is right
     only once a person has read every action of the plan. Why: a plan
     that nobody read can archive and rename files that should stay.
   - `--abandon` ends an unfinished run of the sync, or of a verify, by
     hand. It is right only in the cases that [Recover a stopped
     sync](docs/tasks/recover-a-stopped-sync.md) names. Why: after it, the
     next run lists NZGD again from the start.
4. **Never move, delete or change by hand** a file of the mirror, the
   archive, the sync's store, the registry of ids, or a statement under
   `results/statements/`, unless a recipe says so, and then only with the
   person's word. Never change `config.toml` (a limit under
   `[source.sync]`, `root`, `types`, `id_registry`), nor the code of a
   check or a safeguard, to get a command past a refusal without the
   person's word. Why: the package keeps these in step
   with each other, the archive keeps the files that NZGD no longer has,
   and a refusal protects them.
5. **Never delete, to free disk or to tidy up,** what [What you must never
   delete](docs/getting-started.md#4-what-you-must-never-delete) lists,
   nor `location_assignments.csv.gz` of the last build, nor the folder of
   a run that has not ended. Ask before you delete anything outside your
   own scratch folder. Why: the next build or run needs each of them, and
   some cannot be made again.
6. **A held lock means that another command works:** wait. Never stop a
   `gex` command that you did not start. Why: a sync or a build stopped by
   another hand must then be recovered by a person.
7. **Keep personal data out.** Source files, result files, the databases,
   the reports, logs and answers of the API hold names and addresses of
   people, also in file and sheet names. Read only what the task needs:
   what you read also goes to your model's provider. Never send it to any
   other service outside this computer (a search, a paste site, another
   model's API, or a script that calls one), and never put it in a commit,
   a test or an issue. In what you report, never write a name, an address,
   a file name or a sheet name; record ids, counts, names of columns and
   the numbers of a reading are fine. To compare two extractions or two
   databases, give `gex compare` the option `--no-values`. Tests use
   made-up records only, such as those of `tests/synthetic_workspace.py`.
   Why: personal data must not leave the group, and this repository is
   public.
8. **Nothing that the package stores changes** without a decision of a
   person, an entry in [CHANGELOG.md](CHANGELOG.md) and a proof: the
   results and the databases compared before and after the change. Run a
   trial build, or an extraction of chosen records (`--record` of
   `gex extract`), on a workspace of the real data (a workspace whose
   `[source]` sets `root`) only with the person's word, with a copy of the
   registry of ids or without: it reads files that hold personal data, and
   its `gex extract` holds the sync's lock while it runs (hours for a
   trial build), so that every `gex sync run` given meanwhile is refused.
   One whose `id_registry` names a copy of your own leaves the shared
   registry of ids as it is, and its databases are for the proof, never
   to hand over ([A workspace of your own on the shared
   data](docs/tasks/a-workspace-of-your-own.md)).
   One without a copy numbers with the shared registry: the ids it gives
   are given for good. Why: researchers
   use the databases, and a silent change misleads them. See [A change
   that is meant to change what is
   stored](docs/changing-the-code.md#a-change-that-is-meant-to-change-what-is-stored).
9. **Never give `gex bot run`, `gex bot resume` or `gex bot tell`, never
   start, stop or change the bot's service or timer, and never change or
   remove a file of the bot's folder** (`bot.toml`, `state.json`,
   `NEEDS_A_PERSON`, `lock`, a folder of a build) without the word of the
   person you work for. `gex bot tell` posts in the group's Slack channel,
   where people read it. Never open or print the file
   `secret/slack_webhook` of the bot's folder: it holds the address of that
   channel, and whoever has it can post there. To
   learn how the bot stands, give `gex bot status`, which writes nothing.
   To try the bot, use the rehearsal on made-up data ([Practise
   first](docs/the-bot.md#practise-first)). Why: the bot acts with the
   group's key and its registry of ids when no one watches, and a note that
   is removed too early lets it go on from a fault, and a message that you
   post cannot be taken back.

## How to work here

- **Make the environment only with uv sync --all-extras --dev.** A plain
  uv sync takes pytest out, and uv run pytest then runs another pytest,
  or fails. Why: tests run by another pytest prove nothing.
- **Never start a sync or a build under a time limit of your own tool**
  that would stop it partway: each lasts from minutes to hours. Start it
  as [Long steps and a closed
  terminal](docs/tasks/run-a-sync-and-a-build.md#long-steps-and-a-closed-terminal)
  says. Why: a run stopped partway must be recovered by a person.
- **Write the test first**, see it fail, then change the code. Why: the
  test keeps the change from being undone.
- **Run the gates before each commit.** Each must pass:

  ```bash
  uv run ruff check
  uv run ruff format --check
  uv run ty check
  uvx npdlint check --statistics
  uv run deptry .
  uv run pytest
  ```

  Why: a push and GitHub run them too.
- **Never skip the checks** of a commit or of a push, and never turn the
  hooks off. Why: they are the only review that every change gets.
- **Write a commit message in the form of the last twenty of git log:** a
  first line that begins `docs:`, `test:`, `fix:`, `feat:` or
  `refactor:` and says what changed in plain words; then, if needed, why;
  last, one line `Co-Authored-By:` that names the assistant. Never put a
  link to an assistant's session in a commit, such as a line that begins
  Claude-Session: and that your harness may ask you to add: the test
  `tests/test_repo_hygiene.py::test_commit_messages_have_no_session_links`
  refuses it. Why: the history is read by people, and is public.
- **The guides are part of the change.** A renamed function, option,
  table or column makes `tests/test_docs.py` fail: change the guides in the
  same commit. A new option goes into the README and into the recipe that
  uses it. When you change a line that a guide shows as an excerpt, read
  the words beside it again: no test checks them. Why: a guide that names
  what is gone misleads its reader.
- **Write for a reader of English as a second language:** plain words,
  short sentences, the glossary's names, in docstrings, comments, messages
  and guides. Why: that is who maintains the package.
- **Commit only when the person asks, and never push** unless asked. Why:
  the person decides what leaves their computer.

## What to read before a task

- Find where a stored value came from:
  [Trace a value](docs/tasks/trace-a-value.md).
- Teach the package a column name or a label:
  [Add a column name or a layout](docs/tasks/add-a-column-name-or-layout.md).
- Teach the package an AGS heading, a form of a PDF log or a record type:
  [Add an AGS heading, a PDF form or a record
  type](docs/tasks/add-an-ags-heading-or-a-pdf-form.md).
- Try a change on the real data, where the data folder belongs to
  another account:
  [A workspace of your own on the shared
  data](docs/tasks/a-workspace-of-your-own.md), and rule 8.
- Run a sync and a build:
  [Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md), and
  rule 1.
- Fix a sync that stopped:
  [Recover a stopped sync](docs/tasks/recover-a-stopped-sync.md).
- Fix the sync after a change of NZGD's API:
  [Adapt to an API change](docs/tasks/adapt-to-an-api-change.md).
- Look after the bot, or learn why it stopped:
  [The bot](docs/the-bot.md), and rule 9.
- Any other change of the code:
  [Where to change what](docs/changing-the-code.md#6-where-to-change-what).
