# Start here: the guides

- **What this page is for:** it tells you which page to read for the task
  you have.
- **When you need it:** when you come to the package for the first time, or
  come back to it after months away.
- **Before you start:** nothing.

## I want to ...

| I want to ... | Read |
| --- | --- |
| know where a value in a database came from (a value looks wrong) | [Trace a value](tasks/trace-a-value.md) |
| teach the package a new column name or file layout (a sheet gave no trace, a workbook is refused) | [Add a column name or a layout](tasks/add-a-column-name-or-layout.md) |
| update the data: run the sync and a build, and hand the databases over | [Run a sync and a build](tasks/run-a-sync-and-a-build.md) |
| fix a sync that stopped | [Recover a stopped sync](tasks/recover-a-stopped-sync.md) |
| fix the sync after NZGD changed its API | [Adapt to an API change](tasks/adapt-to-an-api-change.md) |
| change the code safely | [Changing the code](changing-the-code.md) |
| know what a word means | [Glossary](glossary.md) |
| know which step makes a file, where a thing is kept, or which file of the code to open | [How the package works](how-it-works.md) |
| read the databases with Python or SQL | [Reading the databases](../README.md#reading-the-databases), in the README |
| use the databases after the old single database | [Moving from the old database](migrating-from-the-old-shape.md) |
| know the exact rule for something | [The README](../README.md): the reference for every rule |

## All the pages

- [How the package works](how-it-works.md): the path of the data from NZGD
  to the databases, step by step, and where each thing is kept.
- [Glossary](glossary.md): the words of the package, and the other names
  of each thing.
- The tasks, one page each:
  - [Trace a value](tasks/trace-a-value.md)
  - [Add a column name or a layout](tasks/add-a-column-name-or-layout.md)
  - [Run a sync and a build](tasks/run-a-sync-and-a-build.md)
  - [Recover a stopped sync](tasks/recover-a-stopped-sync.md)
  - [Adapt to an API change](tasks/adapt-to-an-api-change.md)
- [Changing the code](changing-the-code.md): set up, run the tests, and
  make a change safely.
- [Moving from the old database](migrating-from-the-old-shape.md): where
  each table of the old single database went.
- [The README](../README.md): the full reference. It describes every
  command, rule and table.

## How the guides are written

Each guide opens with three lines: what it is for, when you need it, and
what you need before you start. A pointer to code is a file of the
package, two colons and a name in that file, such as
`geotech_extract/pipeline.py::build_index`: open the file and search for
the name. The tests in `tests/test_docs.py` check that every pointer to
code, path, link and `gex` command line of the guides exists. If you
rename a function that a guide names, a test fails: change the guide too.
