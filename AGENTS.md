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
   Why: NZGD limits the requests of its clients, and a run changes the
   mirror.
2. **Never run two clients of NZGD at once.** Why: they share one limit,
   and the sync does not count the requests of another.
3. **Never print, log, write or commit the API key.** The sync reads it
   from the environment variable `NZGD_API_KEY` only. Never open a `.env`
   file. Why: the key is the group's access to NZGD.
4. **Never begin the registry of ids anew for data that has one, and never
   give a dangerous option to see what happens.** When a command refuses,
   stop and tell the person what it said. Each option is right in one case
   only:
   - the option that begins a new registry of ids, which gives every
     record and test a new id, is right only for the first build of new
     data: `--first-build`;
   - the option that retires for ever the ids of the tests that a build
     does not find is right only when those tests have truly left the
     source: `--allow-mass-retirement`;
   - the option that carries out a plan that a safeguard stopped, and
     fetches, archives and renames every file it names, is right only
     once a person has read every action of the plan: `--allow-large-plan`;
   - the option that ends an unfinished run of the sync by hand, so that
     the next run lists NZGD again from the start, is right only when the
     plan no longer fits the folder: `--abandon`.

   Why: researchers cite the ids, and a lost id cannot be given back.
5. **Never move, delete or change by hand** a file of the mirror, the
   archive, the sync's store or the registry of ids. Use the command that
   the recipe names. Why: the package keeps them in step with each other,
   and the archive is the only copy of the files that NZGD no longer has.
6. **Keep personal data out.** Source files, result files, logs and
   answers of the API hold names and addresses of people, also in file
   and sheet names. Read only what the task needs. Never put them in a
   commit, a test, an issue or a chat. Report record ids, counts and
   names of columns, never what a cell holds. Tests use made-up records
   only, such as those of `tests/synthetic_workspace.py`. Why: personal
   data must not leave the group, and this repository will be public.
7. **Nothing that the package stores changes** without a decision of a
   person, an entry in [CHANGELOG.md](CHANGELOG.md) and a proof: the
   results and the databases compared before and after the change. Why:
   researchers use the databases, and a silent change misleads them. See
   [A change that is meant to change what is
   stored](docs/changing-the-code.md#a-change-that-is-meant-to-change-what-is-stored).

## How to work here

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

  Why: a push and GitHub run them too. The environment is made with
  uv sync --all-extras --dev.
- **Never skip the checks** of a commit or of a push, and never turn the
  hooks off. Why: they are the only review that every change gets.
- **Write a commit message in the form of the last twenty of git log:** a
  first line that begins `docs:`, `test:`, `fix:`, `feat:` or
  `refactor:` and says what changed in plain words; then, if needed, why;
  last, one line `Co-Authored-By:` that names the assistant. Never put a
  link to an assistant's session in a commit: the test
  `tests/test_repo_hygiene.py::test_commit_messages_have_no_session_links`
  refuses it. Why: the history is read by people, and is public.
- **The guides are part of the change.** A renamed function, option,
  table or column makes `tests/test_docs.py` fail: change the guides in the
  same commit. A new option goes into the README and into the recipe that
  uses it. Why: a guide that names what is gone misleads its reader.
- **Write for a reader of English as a second language:** plain words,
  short sentences, the glossary's names, in docstrings, comments, messages
  and guides. Why: that is who maintains the package.
- **Commit only when the person asks, and never push** unless asked. Why:
  the person decides what leaves their computer.

## What to read before a task

| Task | Read first |
| --- | --- |
| find where a stored value came from | [Trace a value](docs/tasks/trace-a-value.md) |
| teach the package a column name or a label | [Add a column name or a layout](docs/tasks/add-a-column-name-or-layout.md) |
| run a sync and a build | [Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md), and rule 1 |
| mend a sync that stopped | [Recover a stopped sync](docs/tasks/recover-a-stopped-sync.md) |
| mend the sync after a change of NZGD's API | [Adapt to an API change](docs/tasks/adapt-to-an-api-change.md) |
| any other change of the code | [Where to change what](docs/changing-the-code.md#6-where-to-change-what) |
