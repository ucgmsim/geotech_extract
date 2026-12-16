# Start here: the guides

- **What this page is for:** it tells you which page to read for the task
  you have.
- **When you need it:** when you come to the package for the first time, or
  come back to it after months away.
- **Before you start:** nothing.

## I want to ...

| I want to ... | Read |
| --- | --- |
| install the package, and try a build on made-up records | [Getting started](getting-started.md) |
| know where a value in a database came from (a value looks wrong) | [Trace a value](tasks/trace-a-value.md) |
| teach the package a new column name of a CPT table, or a new label of a supplemental value (a sheet gave no trace, a label was not read) | [Add a column name or a layout](tasks/add-a-column-name-or-layout.md) |
| teach the package a heading of an AGS file, a form of a PDF log or a type of record (a borehole's tests, layers or water readings were not read) | [Add an AGS heading, a PDF form or a record type](tasks/add-an-ags-heading-or-a-pdf-form.md) |
| update the data: run the sync and a build, and hand the databases over | [Run a sync and a build](tasks/run-a-sync-and-a-build.md) |
| build on the real data in a workspace of your own, where the data folder belongs to another account (to check a change of the code, say) | [A workspace of your own on the shared data](tasks/a-workspace-of-your-own.md) |
| fix a sync that stopped | [Recover a stopped sync](tasks/recover-a-stopped-sync.md) |
| look after the bot: see what it did, mend a stop, give it new code, set it up | [The bot](the-bot.md) |
| fix the sync after NZGD changed its API | [Adapt to an API change](tasks/adapt-to-an-api-change.md) |
| change the code safely | [Changing the code](changing-the-code.md) |
| see what a change of the code or of a setting does, first to a few records, then to every result and database | [Trying a change on a few records](../README.md#trying-a-change-on-a-few-records) and [Comparing two extractions](../README.md#comparing-two-extractions-gex-compare), in the README; [Changing the code](changing-the-code.md#show-that-nothing-stored-changed) says when |
| work on the code with a coding assistant | [AGENTS.md](../AGENTS.md), the rules it must follow here |
| know what a word means | [Glossary](glossary.md) |
| know which step makes a file, where a thing is kept, or which file of the code to open | [How the package works](how-it-works.md) |
| know how the sync works and why: its phases, its store, its safeguards, and how to test it | [How the sync works](how-the-sync-works.md) |
| know why a rule is the way it is, before you change it or write about it: the evidence, what was tried and given up, and who decided | the pages of the methods, listed under [All the pages](#all-the-pages) |
| read the databases with Python or SQL | [Reading the databases](../README.md#reading-the-databases), in the README; to install the package only for that, the note at [the start of the README](../README.md) |
| use the databases after the old single database | [Moving from the old database](migrating-from-the-old-shape.md) |
| know the exact rule for something | [The README](../README.md): the reference for every rule |

## All the pages

- [Getting started](getting-started.md): install the package, make the
  practice workspace with one command, build it, and the files you must
  never delete.
- [How the package works](how-it-works.md): the path of the data from NZGD
  to the databases, step by step, and where each thing is kept.
- [How the sync works](how-the-sync-works.md): the phases of a run of the
  sync, what it keeps where, the rules that protect the mirror, and how to
  read and test its code.
- [Glossary](glossary.md): the words of the package, and the other names
  of each thing.
- The tasks, one page each:
  - [Trace a value](tasks/trace-a-value.md)
  - [Add a column name or a layout](tasks/add-a-column-name-or-layout.md)
  - [Add an AGS heading, a PDF form or a record type](tasks/add-an-ags-heading-or-a-pdf-form.md)
  - [Run a sync and a build](tasks/run-a-sync-and-a-build.md)
  - [A workspace of your own on the shared data](tasks/a-workspace-of-your-own.md)
  - [Recover a stopped sync](tasks/recover-a-stopped-sync.md)
  - [Adapt to an API change](tasks/adapt-to-an-api-change.md)
- [The bot](the-bot.md): see what the bot did, mend a stop, give it new
  code, set it up, and practise on made-up data.
- The methods, one page each: why each rule is the way it is, with the
  evidence, what was tried and given up, what the method cannot do, and
  who decided:
  - [Reading a CPT trace](methods/cpt-traces.md)
  - [Reading the values beside a CPT trace](methods/supplemental-cpt-values.md)
  - [Boreholes from AGS files](methods/boreholes-from-ags-files.md)
  - [Boreholes from PDF logs](methods/boreholes-from-pdf-logs.md)
  - [Velocity profiles](methods/velocity-profiles.md)
  - [Dilatometer tests](methods/dilatometer-tests.md)
  - [Curation](methods/curation.md)
  - [The ids](methods/the-ids.md)
  - [Vs30 estimates](methods/vs30.md)
  - [The sync's safeguards](methods/the-syncs-safeguards.md)
- [Changing the code](changing-the-code.md): set up, run the tests, and
  make a change safely.
- [AGENTS.md](../AGENTS.md), at the top of the repository: the rules that
  a coding assistant must follow before it changes anything.
- [Moving from the old database](migrating-from-the-old-shape.md): where
  each table of the old single database went.
- [The README](../README.md): the full reference. It describes every
  command, rule and table.

## How the guides are written

Each guide opens with three lines: what it is for, when you need it, and
what you need before you start. A pointer to code is a file of the
package, two colons and a name in that file, such as
`geotech_extract/pipeline.py::build_index`: open the file and search for
the name.

The tests in `tests/test_docs.py` read the guides, the README and
[AGENTS.md](../AGENTS.md), and some pages have a test file of their own.
They check:

- each pointer to code, wherever it stands in a piece of code;
- each path that begins `geotech_extract/`, `tests/` or `docs/`;
- each link, and the heading its anchor names;
- each `gex` command, in a shell block or in a sentence: its command, its
  options and their values; and each option written alone;
- each name or phrase in lower case written in backticks, such as
  `merged_test` or `not given`: it must be a table, a column, a word of the
  vocabulary, a setting, a file, a column of a result file, words the
  code writes, a name the code defines (a function, a class, a constant),
  or a script that the page tells you to save just before the script. It
  may also be a name of Python itself, such as `yield` or
  `functools.partial`, if the test lists it by hand. A name that ends
  with `_`, such as `model_`, must begin such names. The note on the old
  database is left out here, as it names that database;
- each section of `config.toml` written in backticks, such as `[source]`,
  each path of a workspace or of the sync's folder, such as
  `results/cpt_sheets.csv`, and each name of the module
  `geotech_extract/read.py`, such as `read.place_names`: it must exist;
- each Python block: it must compile, and what it imports must be there,
  down to each name it takes from the package or its tests. A line such as
  `import sqlite3` in a sentence is checked the same way. The scripts are
  not run, but for the first script of
  [Trace a value](tasks/trace-a-value.md), of
  [Add a column name or a layout](tasks/add-a-column-name-or-layout.md)
  and of [Add an AGS heading, a PDF form or a record
  type](tasks/add-an-ags-heading-or-a-pdf-form.md): each runs on the
  practice workspace, and must print what its page shows;
- each excerpt of the code, a block marked py: it has at most six lines,
  and they must stand, together and as they are, in the definition that
  the pointer nearest above it names;
- each command that runs a module of the tests, such as the command that
  makes the practice workspace: the module must be there, and must take
  the words of the command;
- the queries of the SQL blocks, which run on the practice workspace,
  built: a query whose result the page shows must give a row there;
- the steps of [Getting started](getting-started.md), which run on a new
  practice workspace and must print what the page shows;
- the practice sections of the two recipes of the sync, and section 5 of
  [Recover a stopped sync](tasks/recover-a-stopped-sync.md): they run on a
  new practice sync and must print what the page shows;
- what steps 1, 3 and 12 and checks 4 and 5 of
  [Run a sync and a build](tasks/run-a-sync-and-a-build.md) and steps 5,
  6 and 8 of
  [Add a column name or a layout](tasks/add-a-column-name-or-layout.md)
  show: it must be what the same commands print on the practice workspace
  (`tests/test_practice_workspace.py`);
- every part of [Add an AGS heading, a PDF form or a record
  type](tasks/add-an-ags-heading-or-a-pdf-form.md), with its commands of
  How to check the result in their order, on copies of the practice
  workspace (`tests/test_add_an_ags_heading_or_a_pdf_form.py`);
- the README's list of the generic words of the names of sheets, in What
  curation decides: it must be the list of the code.

Where a test above compares what a page shows with what was printed,
each line shown must be a whole line of what was printed; `...` stands
for any text inside the line.

Apart from those outputs, the tests do not check a word with capitals, a
number, or a label as a file writes it, nor a command of another program
such as uv or git, nor what a script does when it runs, nor that a name
is the right one where it stands, nor whether a sentence is true. If you
rename a function, a table or an option that a guide names, a test
fails: change the guide too.
