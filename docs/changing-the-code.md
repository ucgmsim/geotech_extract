# Changing the code

- **What this page is for:** it shows how to change the code of the
  package safely. It covers the set-up, the tests, the checks of a commit,
  the Python you will meet in the code, how to show what a change did, and
  where to change what.
- **When you need it:** before you change a line of the package, or when a
  recipe sends you here because it cannot fix your case.
- **Before you start:** a clone of the repository with its environment, as
  [Getting started](getting-started.md) makes it, and the programs git and
  uv. If you work with a coding assistant, read [AGENTS.md](../AGENTS.md)
  too.

Run every command on this page in the folder of your clone. The words in
the [glossary](glossary.md) mean the same here.

On this page:

- [1. Set up](#1-set-up)
- [2. Run the tests](#2-run-the-tests): [run one test](#run-one-test),
  [what a failure looks like](#what-a-failure-looks-like)
- [3. The checks a commit runs](#3-the-checks-a-commit-runs):
  [what a check's complaint means, and what to do](#what-each-check-says-and-what-to-do)
- [4. Python you will meet here](#4-python-you-will-meet-here)
- [5. Make a change safely](#5-make-a-change-safely)
- [6. Where to change what](#6-where-to-change-what)

## 1. Set up

Make the clone and its environment as
[Getting started](getting-started.md#1-install-the-package) says. Always
make the environment with both options:

```bash
uv sync --all-extras --dev
```

It installs the package, the tool of the tests (pytest), the libraries
that read maps, and the tools of the checks (ruff, ty, npdlint and
deptry). Without its options, uv sync takes pytest and the libraries of
the maps out of `.venv` again. Never run uv sync without them. Run it
again after the code changes, such as after git pull or a switch of
branch: the version that `gex --version` prints, and that each database
stores, is fixed when it runs.

Then set up the checks that run when you commit and when you push. You do
this once for each clone:

```bash
uvx lefthook install
```

```text
› sync hooks: pre-commit · pre-push
```

The two hooks may be named in the other order.

Now check that the environment is ready: run one file of tests.

```bash
uv run python -m pytest tests/cpt/test_names.py
```

```text
tests/cpt/test_names.py ................................................ [ 43%]
..............................................................           [100%]

============================= 110 passed in 0.10s ==============================
```

Each dot is a test that passed. If you see this, your clone is ready.

If you see `No module named pytest` instead, the environment was made
without its options: run uv sync --all-extras --dev again. This check
runs pytest through the Python of `.venv` so that it fails plainly. In
that state, uv run pytest may find another pytest on your computer and
seem to work, with other libraries.

## 2. Run the tests

```bash
uv run pytest                                  # every test
uv run pytest tests/cpt                        # the tests of one folder
uv run pytest tests/cpt/test_names.py          # the tests of one file
uv run pytest tests/cpt -k unit                # those whose name holds the word unit
```

All the tests together, about 7,200, take from a few minutes to more than
half an hour, by how fast and how busy the computer is. Run them all
before each commit. While you work, run the file of tests of the part you
change: that takes seconds. A folder can take minutes: on a busy computer
`tests/cpt` took 15 seconds and `tests/curate` 7 minutes; `tests/sync`
takes about 8 minutes, longer on a busy machine.

### Run one test

To run one test, write two colons and its name after the file. For
example, this runs the test
`tests/cpt/test_names.py::test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2`
alone:

```bash
uv run pytest tests/cpt/test_names.py::test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2
```

```text
tests/cpt/test_names.py ...                                              [100%]

============================== 3 passed in 0.03s ===============================
```

One test function gave three tests: it runs once for each row of its
list (see [pytest fixtures and parametrize](#pytest-fixtures-and-parametrize)).

### What a failure looks like

This is what that test printed before the change that it was written for
(see [A test first](#a-test-first)). The lines are cut where you see `...`:

```text
_ test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2[qc (MN/m\xc2\xb2)-qc-mn/m2] _
...
        read = names.read_cell(cell, LEXICON)

>       assert (read.quantity, read.unit) == (quantity, unit)
E       AssertionError: assert (None, None) == ('qc', 'mn/m2')
E
E         At index 0 diff: None != 'qc'
E         Use -v to get more diff

tests/cpt/test_names.py:155: AssertionError
...
=========================== short test summary info ============================
FAILED tests/cpt/test_names.py::test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2[u2 (kN/m\xc2\xb2)-u-kn/m2]
FAILED tests/cpt/test_names.py::test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2[qc (MN/m\xc2\xb2)-qc-mn/m2]
FAILED tests/cpt/test_names.py::test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2[kN/m\xc2\xb2-None-kn/m2]
======================== 3 failed, 107 passed in 0.15s =========================
```

Read it from the bottom up:

1. The last line counts the tests that failed and passed.
2. Each line `FAILED` names a test that failed. The words in square
   brackets are the row of its list that it ran with.
3. Above them, each failed test has a block. Its first line names it. The
   line marked `>` is the line of the test that failed.
4. The lines marked `E` say why. Here the test expected the quantity `qc`
   and the unit `mn/m2`, and the package gave None for both.
5. The line before the summary gives the file and the line number:
   line 155 of `tests/cpt/test_names.py`.

If the code raised an error, and no assertion failed, the block ends with
the error, such as `KeyError: 'depth'`. Above it is the traceback: the
calls that led to the error. Find the lowest line that names a file of
`geotech_extract/`: the error happened there.

### How the tests are laid out

- A folder of `tests/`, such as `tests/cpt/`, tests the folder of the
  same name in `geotech_extract/`, such as `geotech_extract/cpt/`.
- A file `test_<name>.py` at the top of `tests/`, such as
  `tests/test_locks.py`, tests the file of the same name at the top of
  `geotech_extract/`, such as `geotech_extract/locks.py`.
- `tests/test_end_to_end.py` tests the whole build, run with the `gex`
  commands on made-up records.
- `tests/test_docs.py` tests the guides and the README (see
  [How the guides are written](README.md#how-the-guides-are-written)).
- `tests/test_repo_hygiene.py` tests that no data, path, address, key or
  session link is committed.

Some files in `tests/` hold no tests. They make what the tests need:

- `tests/synthetic_workspace.py::make_practice` makes the practice
  workspace: nine made-up records (see
  [Getting started](getting-started.md)).
  `tests/synthetic_workspace.py::make` makes its records 1 to 8, which
  most tests use.
- A file synthetic.py in a folder, such as `tests/cpt/synthetic.py`,
  writes made-up source files of that kind.
- `tests/sync/fake_api.py` and `tests/sync/fake_blobs.py` answer as NZGD's
  API and file store answer, so that no test of the sync asks NZGD.
- `tests/sync/states.py` makes a sync folder in a known state (done,
  stopped at its plan, stopped in its fetch or in its apply) by real runs
  on that made-up NZGD; many tests of the sync start from one.
  `tests/sync/practice.py` is the practice command of the recipes of the
  sync: it makes such a folder, marked as a practice data folder, and
  gives its runs against the made-up NZGD (see the
  [glossary](glossary.md#practice-data-folder)).
- A file conftest.py in a folder holds the fixtures of the tests of that
  folder. `tests/conftest.py` holds those of every test.

The name of a test says the rule it checks, as a sentence:
`tests/cpt/test_names.py::test_a_cell_that_is_not_exactly_a_name_names_nothing`.

### The fixture built

A fixture is a function that makes something that tests need (see
[pytest fixtures and parametrize](#pytest-fixtures-and-parametrize)). The
one you meet first is `tests/conftest.py::built`. It makes records 1 to 8
of the practice workspace, with the workbooks of velocities of records 1,
2 and 6, but without the files of records 7 and 8 and without record 9.
It runs `gex index` and `gex extract` on them, makes the databases as a
first build, curates them, and makes `combined.db`. It does this once for
the whole run of pytest, and gives each test that asks for it the same
result: the workspace, and the paths of the record index and of the four
databases.

So the first test that asks for `built` takes some seconds, and the others
take none. A test must never write to these files: the other tests read
them. To change them, copy the workspace first.

The workspace of the guides, all nine records built as
[Getting started](getting-started.md) builds them, is
`tests/conftest.py::practice_built`. It too is made once for the whole
run of pytest, and it keeps what each command of the build printed. The
tests of the guides use it. `tests/test_docs.py::practice` copies its
workspace before it runs more commands on it: do the same.

Two other fixtures of `tests/conftest.py` run for every test without being
asked: one sets the permissions of new folders, and one clears the
secrets and the logging that a test set up.

## 3. The checks a commit runs

### When you type git commit

The hook that lefthook installed runs three checks on the Python files
you staged. They fix what they can and report the rest. They never stop a
commit:

1. **ruff check, with fixes:** finds faults in the code, by the rules
   under "[tool.ruff.lint]" in [pyproject.toml](../pyproject.toml). It
   fixes some, such as an import that nothing uses.
2. **ruff format:** writes the layout of the code (spaces, line ends,
   quotes) in the one form the package uses.
3. **ty check:** checks the types that the code states (see
   [Type hints](#type-hints)), in the whole package.

What ruff fixed is put into the commit. So read what it printed: a fault
it could not fix is in your commit now. The last line of lefthook says,
for example, 3 passed: that means only that the three checks ran, not
that they found nothing. These checks are set in
[lefthook.yml](../lefthook.yml), which brings in the file lefthook/ci.yml
of the repository ucgmsim/meta-ci-action: lefthook fetches it when you
install the hooks.

### When you push, and on GitHub

When you type git push, the hook runs the gates, and stops the push if
one fails: ruff check, ruff format --check, ty check, npdlint, deptry,
every test, and yamllint for a changed YAML file. Each gate runs only if
the push changes a file of its kind: the tests run only when a Python file
changed. So a push that changes only a guide runs no test: run
uv run pytest tests/test_docs.py yourself. To find what the push changes,
lefthook compares the branch with the branch it pushes to, or, for a new
branch, with the main branch of the remote. If it finds neither, it checks
every file and runs every test. GitHub runs the same checks again for a
pull request and for the branch main. It also checks that
the tests run 95% of the lines of the package (the files listed under
"[tool.coverage.run]" in [pyproject.toml](../pyproject.toml) aside), and
that no commit message holds a link to an assistant's session.

Run the gates yourself before each commit, so that a push finds nothing:

```bash
uv run ruff check
uv run ruff format --check
uv run ty check
uvx npdlint check --statistics
uv run deptry .
uv run pytest
```

Each must end without a complaint. Never skip a check, and never commit
with git's option that turns the hooks off. If you cannot fix a
complaint, ask for help (see [Ask an assistant](#ask-an-assistant-for-help)).

### What each check says, and what to do

The examples come from a file made up to show each complaint,
geotech_extract/planted.py. Your file and line numbers will differ.

**ruff check.** The complaint you meet most often:

```text
D103 Missing docstring in public function
 --> geotech_extract/planted.py:4:5
```

`D103`: a function has no docstring. Write one, in the form of the
functions around it. `ANN001`: a parameter has no type hint; add one. The
line that begins `-->` gives the file, the line and the column. The rules are
explained at https://docs.astral.sh/ruff/rules/.

**ruff format --check.** It says `1 file would be reformatted` and shows
the lines it would change. Run uv run ruff format, read what it changed,
and commit that. The check of a commit does it for you, but only in the
Python files you staged. Run on the whole repository, as above, ruff
format also reads the blocks of Python in the guides: write a script of
a guide as ruff formats it.

**ty check.** For example:

```text
error[invalid-return-type]: Return type does not match returned value
  --> geotech_extract/planted.py:17:12
   |
17 |     return names[0]
   |            ^^^^^^^^ expected `int`, found `str`
```

The type hint says one thing, and the code gives another. Fix the one
that is wrong. ty does not check the files listed under "[tool.ty.src]"
in [pyproject.toml](../pyproject.toml); that list may only grow shorter.

**npdlint.** It checks the docstrings of the files that "[tool.npdlint]"
in [pyproject.toml](../pyproject.toml) includes:

```text
geotech_extract/planted.py:9:1: RT01 No Returns section found
```

`RT01`: the function gives back a value, and its docstring has no
section `Returns`. `PR01`: a parameter is missing from the section
`Parameters`. `GL08`: there is no docstring. Write the sections as the
functions around yours do: Parameters, Returns (or Yields), Raises.

**deptry.** It checks that the libraries the code imports are those that
[pyproject.toml](../pyproject.toml) lists:

```text
geotech_extract/planted.py:18:8: DEP001 'requests' imported but missing from the dependency definitions
```

Use a library that is listed. A new library is a decision for the
people who keep the package: every library must be kept up. If it is
agreed, add it under "dependencies" in [pyproject.toml](../pyproject.toml),
run uv sync --all-extras --dev (it also writes [uv.lock](../uv.lock)),
and commit the two files together.

**A link to a session in a commit message.** A coding assistant may end
its commit messages with a line that begins Claude-Session: and holds
such a link. Nothing stops it when you commit. Then the test
`tests/test_repo_hygiene.py::test_commit_messages_have_no_session_links`
fails the next time the tests run, and the check on GitHub fails too. If
it is your last commit, and you have not pushed it, run
git commit --amend: the message opens in your editor. Take the line out,
save and close. For an older commit, or one you pushed, ask for help
before you change the history.

**Data or a private path in a commit.**
`tests/test_repo_hygiene.py::test_tracked_files_are_clean` fails when a
file that git keeps holds a path of a home folder, an e-mail address, a
street address, an API key or a link to a session. It also fails for a
data file (`.csv`, `.db`, `.parquet`, `.xlsx`, `.pdf`, `.ags` and others).
Take the file out of the commit. Tests make their files themselves, from
made-up records.

A street address is a number, one to three words that begin with a
capital letter, and a word such as Street, Road or Lane: `12 Kowhai Lane`.
A test never copies a name or an address from a record. It makes one up,
of the same shape. A test that needs a made-up address names it in
`tests/test_repo_hygiene.py::ALLOWED_ADDRESSES`.

<!-- The py blocks from here on are excerpts of the code, held to it by the
test of excerpts in tests/test_docs.py: ruff format must leave them as they are. -->
<!-- fmt: off -->

## 4. Python you will meet here

Each part below names where the package uses a piece of Python, shows a
few lines of it, and says what they do. Open the file of the pointer,
such as `geotech_extract/locks.py::LockHeldError`, and search for def or
class followed by the name, here class LockHeldError. For a name given a
value, search for the name followed by ` =`. You will see the same
lines. A test fails when the code no longer holds them:
`tests/test_docs.py::test_an_excerpt_of_the_code_is_in_the_definition_it_points_to`.
Each part ends with a link to a fuller explanation.

### Classes

A class can be made from another class, which is named in brackets after
it. `geotech_extract/locks.py::LockHeldError`:

```py
class LockHeldError(RuntimeError):
    """Raised when a lock cannot be taken at once because others hold it."""
```

A `LockHeldError` is a kind of `RuntimeError`: `except RuntimeError` also
catches it. The package names each of its errors in this way. Code
raises one with `raise LockHeldError(...)`, and the command that ran the
step catches it and prints one line that begins `Error:`.

A function inside a class is a method. Its first parameter, self, is the
object it is called on. With `@property` above it, you read it as a value,
without brackets. In `geotech_extract/sync/layout.py::SourceLayout`:

```py
    root: Path

    @property
    def mirror(self) -> Path:
```

So `SourceLayout(root).mirror` gives the folder of the mirror: the method
returns `self.root / "mirror"`.

More: https://docs.python.org/3/tutorial/classes.html

### Dataclasses

A dataclass is a class that holds named values, its fields. Python writes
the method that makes one for you. `geotech_extract/sync/plan.py::Limits`
begins so:

```py
@dataclass(frozen=True)
class Limits:
```

Below its docstring are its three fields, each with its type and its
default:

```py
    max_archived_files: int = 100
    max_records_gone: int = 20
    max_fetched_files: int = 1000
```

`Limits(max_fetched_files=5000)` makes one with that value and the
defaults for the other two. `frozen=True` means that a field cannot be
changed once the object is made: `limits.max_fetched_files = 5` raises
`FrozenInstanceError`. To have other values, make a new object, or a
copy with `dataclasses.replace(limits, max_fetched_files=5)`. About half
of the package's classes are frozen dataclasses: a value that cannot
change cannot be changed by mistake in another part of the code.

More: https://docs.python.org/3/library/dataclasses.html

### Type hints

After a name, `: int` says what kind of value it holds. After a function,
`-> Path` says what it gives back. In
`geotech_extract/sync/model.py::Action`:

```py
    kind: str
    record_id: int
    file_id: str | None
    source: str | None
    target: str | None
    reason: str
```

`str | None` means a text, or None. An action on a whole record has no
file, so its `file_id` is None. Other hints you will see:
`list[str]` (a list of texts), `dict[str, int]` (a dictionary from text
to whole numbers), `tuple[str, ...]` (a tuple of texts of any length).

Python does not check the hints when the code runs. ty checks them before
you commit and push (see [The checks a commit runs](#3-the-checks-a-commit-runs)).
Read them as notes that a program has checked.

More: https://docs.python.org/3/library/typing.html

### Generators and yield

A function with `yield` in it gives its values one at a time, as a loop
asks for them, and not all at once in a list. In
`geotech_extract/sync/store.py::Store._known_records`:

```py
for record_id, record_type, fields, *rest in self._connection.execute(
    f"SELECT {_KNOWN_RECORD_COLUMNS} FROM record ORDER BY record_id"
):
    yield KnownRecord(record_id, record_type, json.loads(fields), *rest)
```

Each record of the sync's store is read when the loop of the caller asks
for the next one, so the records are never all in memory at once. In the
first line, `*rest` gathers the values of the row after the first three
into a list. In the last, `*rest` gives them back, one by one, as the next
arguments. The words yield from, followed by another generator, give
one at a time every value of that generator.

More: https://docs.python.org/3/tutorial/classes.html#generators

### Context managers and with

A block `with ... as name:` does some work before the block and some
after it. The package uses it for files, locks, databases and pools of
processes.

The decorator `@contextmanager` makes such a thing from a generator. The
code before `yield` runs before the block; the value after `yield` is the
one `as` names. The code after `yield` runs after the block only if the
block ended without an error: an error in the block comes out at the
`yield`. To run it also after an error, put the `yield` inside `try:` ...
`finally:`, or inside another `with`, as `writing_text` does.
`geotech_extract/fileio.py::writing_text` begins so:

```py
@contextmanager
def writing_text(final_path: Path) -> Generator[TextIO, None, None]:
```

and its body is:

```py
    with (
        atomic_path(final_path) as temporary,
        temporary.open("w", newline="", encoding="utf-8") as stream,
    ):
        yield stream
```

The caller writes to the file that `as` names. The text goes to a
temporary file. When the block ends without an error, the file takes its
final name. When it ends with an error, the `with` around the `yield`
still ends its work: the temporary file is deleted, and the file that was
there before stays as it was. So no reader ever sees half a file.

A class can be used with `with` too, if it has the methods `__enter__`
and `__exit__`. Python calls `__exit__` after the block, also after an
error: `geotech_extract/sync/store.py::Store.__enter__` lets you write
`with Store(path) as store:`, and the store is closed after the block,
whatever happened in it.

More: https://docs.python.org/3/library/contextlib.html#contextlib.contextmanager

### Decorators

A line that begins with `@` above a `def` or a `class` is a decorator. It
hands the function or class to another function, which changes it or
records it. `@property`, `@dataclass` and `@contextmanager` above are
decorators. Three more are common here.

**The commands of gex.** The command-line library typer makes a command
of each function marked `@app.command`. In
`geotech_extract/cli.py::summary`:

```py
@app.command(help="Write the summary: one row for each record of the record index.")
def summary(workspace: WorkspaceArgument) -> None:
```

The name of the function, `summary`, becomes the command `gex summary`,
and `help` is the text that `gex summary --help` prints. Each parameter
becomes an argument or an option. Its type hint says how typer reads it,
in `geotech_extract/cli.py::WorkspaceArgument`:

```py
WorkspaceArgument = Annotated[
    Path, typer.Argument(help="The workspace directory, as made by `gex init`.")
]
```

`Annotated` adds to the type `Path` what typer must know: an argument,
and its help. The commands of `gex sync` are marked `@sync_app.command`
in the same file.

**A store of answers.** `functools.lru_cache`, in
`geotech_extract/cpt/names.py::_unit`:

```py
@lru_cache(maxsize=4096)
def _unit(text: str) -> _Unit | None:
```

It keeps the answers for up to 4096 texts, those used last. When the
same text comes again, the answer is given without the function being
run. This is right only for a function whose answer depends on its
arguments alone.

**pytest.** `@pytest.fixture` and `@pytest.mark.parametrize` mark the
fixtures and the lists of cases of the tests: see
[pytest fixtures and parametrize](#pytest-fixtures-and-parametrize).

More: https://docs.python.org/3/glossary.html#term-decorator and
https://typer.tiangolo.com/

### Functions passed as arguments

A function can be given to another function, as any value can: without
brackets, so that it is not called yet. The command `gex curate` hands
the step to run, `geotech_extract/pipeline.py::curate`, to a helper that
first takes the lock of the workspace. In `geotech_extract/cli.py::curate`:

```py
    _run_step(workspace, pipeline.curate)
```

`geotech_extract/cli.py::_run_step` calls it, once the lock is held:

```py
            step(target, config)
```

`functools.partial` makes a new function from a function and some of its
arguments. In `geotech_extract/cpt/run.py::extract_cpt_soundings`:

```py
    read = functools.partial(
        record_soundings,
        parameters=parameters,
        trace_dir=trace_dir,
        failed_dir=failed_dir,
    )
```

`read(folder)` is then `record_soundings(folder, parameters=..., ...)`:
the workers of the stage call it with the folder of each record.

**The sync's clock and transport.** The sync asks for the time, for a
pause and for each request of the network through functions and objects
that it is given. In `geotech_extract/sync/run.py::run`:

```py
    transport: Transport | None = None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
```

`Callable[[], float]` is a function that takes nothing and gives a
number. In a real run these are the clock and the pause of Python, and
the transport sends real requests. The tests give their own. In
`tests/sync/test_client.py::test_the_251st_request_within_300_s_waits_until_the_first_is_300_s_old`:

```py
    time = FakeTime()
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)
```

`FakeTime`, in `tests/sync/fake_api.py`, is a clock that moves only when
something pauses, and a pause that does not wait. So a test of a limit of
300 seconds runs in a moment.

The transport is an object, not a function.
`geotech_extract/sync/transport.py::Transport` says what it must have: a
method open that sends a request and gives the answer. The real one is
`geotech_extract/sync/transport.py::UrllibTransport`. The tests give
`FakeNzgd`, of `tests/sync/fake_api.py`, which answers as NZGD does, so
no test asks NZGD. This is what makes the sync testable: keep it so when
you change the sync.

More: https://docs.python.org/3/library/functools.html#functools.partial

### SQL beyond SELECT

The databases are SQLite files. Besides `SELECT`, the code uses these.

**ATTACH.** It opens a second database on the same connection, under a
name. In `geotech_extract/curate/combine.py::_attached`:

```py
    connection.execute("ATTACH DATABASE ? AS source", (read_only_uri(path),))
    yield
    connection.execute("DETACH DATABASE source")
```

While it is attached, the tables of the second file are
`source.<table>`, and those of the first are `main.<table>`. The code
after this bare `yield` runs only when the block ends without an error:
when the block raises, the database stays attached, and the error reaches
the caller as it was raised, as the docstring of `_attached` says. The `?`
stands for a value given beside the SQL, here the path, read-only. Give
every value so. Only the names of tables and columns are written into the
text of the SQL, as below.

**INSERT ... SELECT.** It copies rows from one table into another. In
`geotech_extract/curate/combine.py::_copy`:

```py
        copied[table.name] = connection.execute(
            f"INSERT INTO main.{table.name} ({columns})"
            f" SELECT {columns} FROM source.{table.name} {where}"
        ).rowcount
```

**A transaction.** Writes between `BEGIN` and `COMMIT` are kept all
together, or not at all. In
`geotech_extract/sync/store.py::Store._transaction`:

```py
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except BaseException as error:
```

On an error, the lines below these undo every write of the block
(`ROLLBACK`). So the store never keeps a part of a write. A connection
of Python used with `with connection:` commits at the end of the block,
or undoes the block's writes on an error. It does not close the
connection.

`gex compare`, given two databases, uses no `EXCEPT`: a query such as
`SELECT ... EXCEPT SELECT ...` builds a temporary table as large as the
table it reads. `geotech_extract/compare_outputs.py::compare_databases`
opens each database alone, read-only, with
`geotech_extract/sql.py::connect_writing_nothing`, and reads a table of
each side by side, in the order of its primary key (`ORDER BY` the key,
which SQLite keeps an index of), 10,000 rows at a time.

More: https://www.sqlite.org/lang_attach.html and
https://www.sqlite.org/lang_transaction.html

### File locks

A [lock](glossary.md#lock) keeps two commands from changing the same
files at once. In `geotech_extract/locks.py::hold`:

```py
        operation = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(descriptor, operation | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise LockHeldError(_refusal(path, shared=shared)) from error
```

`fcntl.flock` asks the operating system for a lock on a file. `LOCK_SH`
is a shared lock: many commands that only read may hold it at once. `LOCK_EX`
is a lock held alone, by a command that writes. `LOCK_NB` means: do not
wait. If another command holds the lock, the command is refused at once,
and its words name the holder. The operating system frees the lock when
the process that held it ends, also by a crash. The lock of a workspace,
`geotech_extract/workspace.py::Workspace.lock`, uses the library
filelock in the same way.

More: https://docs.python.org/3/library/fcntl.html#fcntl.flock

### HTTP

The sync asks NZGD's [API](glossary.md#api) over HTTP. A request names
an address and carries headers, one of them the API key. The answer has
a status (200 means that all went well) and a body, here in JSON. In
`geotech_extract/sync/client.py::NzgdApi.count`:

```py
        request, body = self._ask_found("/Investigation/$count")
        value = _json(request, body)
        if not is_whole(value) or value < 0:
            raise UnexpectedAnswer(
                f"{request}: 200, but the body is not a whole number of 0 or more"
            )
```

It asks how many records NZGD has. If the answer is not a whole number of
0 or more, it does not guess: it raises `UnexpectedAnswer`, and the run
stops. The requests themselves are sent by
`geotech_extract/sync/transport.py::UrllibTransport`, with the library
urllib of Python. Never send a request to NZGD to see what happens: read
[Adapt to an API change](tasks/adapt-to-an-api-change.md) first.

More: https://docs.python.org/3/library/urllib.request.html

### Work in several processes

`gex extract` reads many files. It starts several worker processes, one
for each processor unless `--workers` says how many, and each reads one
record at a time. In `geotech_extract/cpt/run.py::extract_cpt_soundings`:

```py
        imap_with_progress(
            read,
            record_dirs,
            processes=os.cpu_count() if workers is None else workers,
            stage="cpt",
        ) as results,
```

`geotech_extract/pools.py::imap_with_progress` hands the folder of each
record to a worker, which runs `read` on it, and gives the results back in
the order of the folders, under a progress bar that begins `cpt:`. Each worker is a Python
of its own. It cannot change a variable of the main process: it can only
give back a result. An error that a worker does not catch reaches the
main process when its result is asked for, and the stage stops.

More: https://docs.python.org/3/library/multiprocessing.html

### pytest fixtures and parametrize

A test asks for a fixture by naming it as a parameter. pytest runs the
fixture first, and gives the test what the fixture gave. In
`tests/conftest.py::built`:

```py
@pytest.fixture(scope="session")
def built(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
```

`scope="session"` makes it once for the whole run of pytest (see
[The fixture built](#the-fixture-built)). Its parameter, tmp_path_factory,
is a fixture of pytest itself: it makes new folders that pytest deletes
later. A test that needs one empty folder asks for tmp_path, another
fixture of pytest.

`@pytest.mark.parametrize` runs one test once for each case of a list.
In `tests/test_repo_hygiene.py::test_path_violations_accepts`:

```py
@pytest.mark.parametrize(
    "path",
    ["geotech_extract/cli.py", "README.md", ".github/workflows/ci.yml", "uv.lock"],
)
def test_path_violations_accepts(path: str) -> None:
    assert path_violations(path, 100) == []
```

This is four tests, one for each path. When one fails, its name shows
the case in square brackets.

More: https://docs.pytest.org/en/stable/how-to/fixtures.html and
https://docs.pytest.org/en/stable/how-to/parametrize.html

### Virtual environments and uv

The package and the libraries it needs live in `.venv`, a folder of the
clone: a virtual environment. It is apart from the rest of your computer,
so its versions of the libraries are its own.

- uv sync --all-extras --dev makes `.venv`, or brings it up to date, from
  [pyproject.toml](../pyproject.toml) (the libraries the package needs)
  and [uv.lock](../uv.lock) (the exact version of each).
- uv run runs a command in `.venv`, such as uv run pytest or uv run gex.
- uvx runs a tool from uv's own store, apart from `.venv`, such as
  lefthook. The gates run npdlint with uvx too, though it is also in
  `.venv`.

There is no Python code to show here.

More: https://docs.astral.sh/uv/

## 5. Make a change safely

### A test first

Write a test that shows what the code should do. Run it, and see it fail.
Then change the code until it passes. The test then keeps the change
from being undone later.

An example from the history of the package: commit 76d76af. A unit of a
CPT header written `kN/mÂ²` was read as no unit. The two bytes of "²" in
UTF-8 had been read as two characters, "Â²". First, a test of three
cases was added in
`tests/cpt/test_names.py::test_a_raised_2_written_in_a_broken_encoding_is_a_raised_2`:

```py
        ("u2 (kN/m\u00c2\u00b2)", "u", "kn/m2"),
        ("qc (MN/m\u00c2\u00b2)", "qc", "mn/m2"),
        ("kN/m\u00c2\u00b2", None, "kn/m2"),
```

Each case is a cell, the quantity it names and its unit. Run without the
change, the test failed three times, as
[What a failure looks like](#what-a-failure-looks-like) shows. Then one line
of `geotech_extract/cpt/names.py::_unit` changed, with a comment that says
why:

```py
    # A file written in UTF-8 but read one byte at a time shows "²" as "Â²",
    # which is "â²" in lower case.
    unit = text.replace(" ", "").replace("â²", "2").replace("²", "2").replace("^", "")
```

The test passed, and so did the other tests of `tests/cpt`. The commit
holds the test, the change and an entry in the CHANGELOG. To see it whole:

```bash
git show 76d76af
```

### Show that nothing stored changed

"Stored" means every file that a build leaves to keep or to hand over:
the results under `results/` with their statements, the databases, and
the reports under `reports/`. A change that is not meant to change them
must leave them as they were. The tests do not show this: only a
comparison of a build before and after the change shows it.

The [steps](tasks/add-a-column-name-or-layout.md#steps) of the recipe
Add a column name or a layout show how. In short:

1. Try your change on the practice workspace first (see
   [Getting started](getting-started.md)). Run it on a workspace of the
   real data only when its tests and the practice workspace show nothing
   unexpected, and with the word of the person responsible for the
   databases. On a workspace of the real data, `gex build-db` numbers with
   the shared registry of ids: a test that your changed code finds anew
   gets an id there for good. If a later build does not find that test,
   its id is listed as retired. A workspace whose `id_registry` names a
   copy of your own leaves the shared registry as it is, and needs that
   word all the same: it reads the real data for hours, and keeps the sync
   out meanwhile. See
   [A workspace of your own on the shared data](tasks/a-workspace-of-your-own.md).
2. Before you change the code, keep a copy of `results/`, `databases/`
   and `reports/` of the workspace (step 3 of the recipe).
3. Change the code. For a change of a stage, first extract the few
   records it is about, alone, into a folder of their own, and compare
   them with the workspace's results. It takes minutes, where the whole
   extraction takes hours:

   ```bash
   gex extract my-workspace --only <stage> --record <NZGD id> --to my-records
   gex compare my-workspace my-records
   ```

   Everything in `my-records/results` is removed first. Their results
   there are those that the whole extraction would give them (see
   [Trying a change on a few
   records](../README.md#trying-a-change-on-a-few-records) in the
   README). On a workspace of the real data, this too reads the source
   files and keeps the sync out while it runs: ask for the word of the
   person of step 1. It does not take the place of the whole extraction:
   `gex build-db` takes only the workspace's `results/`. So then run
   again the step that your change touches, and each step after it up to
   `gex curate`. For a change of a stage, that is
   `gex extract --only <stage>`, then `gex build-db` and `gex curate`. For
   a change of curation, it is `gex curate` alone.
4. Compare with the copy (step 8 of the recipe): `gex compare` for the
   results, diff -rq for the reports, and `gex compare` again for each
   database, such as
   `gex compare my-workspace-before/databases/curated.db my-workspace/databases/curated.db`.
   The README says what each line of `gex compare` means, in
   [Comparing two extractions](../README.md#comparing-two-extractions-gex-compare).

Know what to expect when nothing changed. On the practice workspace, with
no change of the code, `gex compare` ends with the line `Equal.` and the
exit status 0, after `gex extract` of any stage: it does not compare the
times, the commit and the version of a statement, which differ in every
run. The reports differ in nothing. After `gex build-db` and
`gex curate`, `gex compare` of `curated.db`, `as_extracted.db` and
`site_context.db` each ends with `Equal.` too: it leaves out the columns
that say when and by which build a row was made, and names them in its
line `columns not compared (they change in every build):`. Any
other line is a change: find out why before you go on. When you show the
lines of `gex compare` to anyone, or to an assistant, give it
`--no-values` (see [Ask an assistant for help](#ask-an-assistant-for-help)).
A coding assistant gives it to every `gex compare` it runs, as rule 7 of
[AGENTS.md](../AGENTS.md) says.

### A change that is meant to change what is stored

Such a change needs three things:

- **A decision of a person** who is responsible for the databases. Write
  down what changes, and why.
- **An entry in [CHANGELOG.md](../CHANGELOG.md)**, under "Unreleased",
  in "Changed", "Fixed", "Added" or "Removed": what the package now does,
  and how many records or tests it changes, from your comparison. Name a
  record by NZGD's id only, and only where it helps. Never write a file
  name, a sheet name, a person's name or an address from a source file.
- **A proof:** the comparison above, with every difference explained.

Then build again from `gex index` to `gex curate` with the new code. The
results of one build must all come from one commit of the code: never
hand over a build of mixed results. The recipe says how to check this,
in [Before you hand the databases
over](tasks/add-a-column-name-or-layout.md#before-you-hand-the-databases-over),
and also how to check that each file is sound, with check 5 of [Run a sync
and a build](tasks/run-a-sync-and-a-build.md#how-to-check-the-result).
To try the change on the real data first, where the data folder belongs to
another account, use [A workspace of your own on the shared
data](tasks/a-workspace-of-your-own.md): its databases are for the proof.
Compare each of them with the copy you kept before the change, and, if you
want, with the database of the last shared build, which you may read and
not write:

```bash
gex compare "$LAST/databases/curated.db" my-workspace/databases/curated.db --no-values
```

The comparison with the last shared build also shows what the mirror
gained or lost since that build. Give `--no-values` when an assistant
runs the command, or when what it prints leaves your computer: a key that
holds anything but whole numbers, such as those of `id_registry`, is then
not printed.

### Make a release

A release is a tag of the repository, named `v` and the version. The
databases that an unattended build makes name the release that built them,
so make one whenever the code that builds for others changes.

1. Choose the number. The start of [CHANGELOG.md](../CHANGELOG.md) says
   what each of the three numbers means: read the entries under
   "Unreleased", and raise the first number that their changes ask for.
2. In `CHANGELOG.md`, put a heading with the new version and the date
   above those entries, and leave "Unreleased" above it with the words
   "Nothing yet." In the README, change the number of the install line
   near its start, and the first sentence of "Status".
3. Bring that change to `main` as any other, with every check passing.
4. Tag that commit of `main`, and push the tag. For version 1.0.1:

```bash
git switch main
git pull
git tag -a v1.0.1 -m "geotech_extract 1.0.1"
git push origin v1.0.1
```

5. Check it, in the clone: run uv sync --all-extras --dev, then
   `gex --version`. It prints the number alone, such as 1.0.1. A longer
   version, with `.dev` in it, means that the clone is not at the tag.

Never move or delete a tag of a release: a database names it. To mend a
release, make the next one.

### What never to do to find out

- **Never ask NZGD to see what happens:** no `gex sync run`, no
  `gex sync verify` and no script that sends a request to the API,
  without the word of the person who is responsible for the sync. NZGD
  limits the requests that a client may send, and a listing of all of
  NZGD takes about 90 minutes of requests. Never run two of these at
  once. The tests answer every request of the sync with the fake API.
- **Never give a dangerous option to see what it does.** Each is right
  only in one case, which the glossary and the recipes name:
  - `--first-build` begins a new registry of ids, which gives every
    record and test new ids. It is right only where no registry was ever
    made for these data: the practice workspace, a new set of data, or
    the first build of part of NZGD with a new registry of its own that
    `id_registry` names (never a copy of the shared registry; see [first
    build](glossary.md#first-build)). The real data of NZGD has one,
    under the sync's root.
  - `--allow-mass-retirement` lets a build go on when it would retire
    more than one in twenty of the ids of a kind: the tests it does not
    find leave its databases, and their ids are listed as retired. It is
    right only when those tests have truly left the source
    ([mass retirement](glossary.md#mass-retirement)).
  - `--allow-large-plan` carries out a plan that a safeguard stopped: it
    fetches, archives and renames every file the plan names. It is right
    only once a person has found every action of the plan right
    ([safeguard](glossary.md#safeguard)).
  - `--abandon` ends an unfinished run of the sync, or of a verify, by
    hand. After it, the next run of the sync lists NZGD again from the
    start, and the next verify begins a new pass. It is right only in the
    cases that [Recover a stopped sync](tasks/recover-a-stopped-sync.md)
    names ([abandon](glossary.md#abandon)).
- **Never move, delete or change by hand** a file of the mirror, the
  archive, the sync's store or the registry of ids, unless a recipe says
  so, and then only with the word of the person responsible for them. The
  package keeps them in step with each other; a change by hand breaks
  that.

### Ask an assistant for help

A coding assistant can help you read and change the code. Before it does,
have it read [AGENTS.md](../AGENTS.md) at the top of the repository: it
holds the rules of this page in short. Claude Code, one such assistant,
reads it by itself, through `CLAUDE.md`.

- Never paste a source file, a sheet, a row of a result or of a
  database, a log of a run or an answer of NZGD's API into a chat with an
  assistant, into an issue, or into any service outside your computer,
  such as a search or a paste site. They hold names and addresses of
  people. Paste the words of an error, NZGD's id of a record, counts, and
  the names of columns. To show what a change did to the results or to
  the databases, paste what `gex compare --no-values` prints: no value of
  a file or of a database.
- Read each change that it proposes, and run the tests and the gates
  yourself.
- It must not run `gex sync run` or `gex sync verify`, nor give a
  dangerous option, unless you decided so yourself, as above.

## 6. Where to change what

For each kind of change: where to make it, the tests that guard it, and
what to run and check after. Where a rule has a page of the methods, the
row names it under Why: read it before you change the rule. It says why
the rule is as it is, with its evidence, what was tried and given up, and
who decided.

**A column name of a CPT table, or a label of a supplemental value**

- Where: the recipe
  [Add a column name or a layout](tasks/add-a-column-name-or-layout.md).
- Tests: `tests/cpt`, `tests/test_parameters.py`, `tests/test_config.py`.
- Then: the recipe's step 8.
- Why: [Reading a CPT trace](methods/cpt-traces.md) and [Reading the
  values beside a CPT trace](methods/supplemental-cpt-values.md).

**How a header cell of a CPT table is read, or a unit in it**

- Where: `geotech_extract/cpt/names.py::read_cell`. The units are
  `geotech_extract/cpt/names.py::_UNITS`, read by
  `geotech_extract/cpt/names.py::_unit`.
- Tests: `tests/cpt/test_names.py`, then `tests/cpt`.
- Then: `gex extract --only cpt --record <NZGD id> --to <folder>` and
  `gex compare` for a few records; then `gex extract --only cpt`; then the
  recipe's step 8: the report of the sheets, and the columns.
- Why: [Reading a CPT trace](methods/cpt-traces.md).

**A heading of an AGS file, or a type of record, that the borehole stage
does not read**

- Where: the recipe [Add an AGS heading, a PDF form or a record
  type](tasks/add-an-ags-heading-or-a-pdf-form.md). The map of the
  headings is at the top of `geotech_extract/borehole/ags_miner.py`.
- Tests: `tests/borehole`, `tests/files`; for a type,
  `tests/test_parameters.py` and `tests/test_config.py`.
- Then: `gex extract --only spt`, and the recipe's
  [How to check the result](tasks/add-an-ags-heading-or-a-pdf-form.md#how-to-check-the-result).
- Why: [Boreholes from AGS files](methods/boreholes-from-ags-files.md).

**A form of a PDF log that is not read**

- Where: the same recipe. The map of the forms is at the top of
  `geotech_extract/borehole/pdf_log.py`.
- Tests: `tests/borehole/test_pdf_log.py`, then `tests/borehole`.
- Then: `gex extract --only spt`, and the recipe's
  [How to check the result](tasks/add-an-ags-heading-or-a-pdf-form.md#how-to-check-the-result).
- Why: [Boreholes from PDF logs](methods/boreholes-from-pdf-logs.md).

**How an AGS file is read into its groups**

- Where: `geotech_extract/files/ags_parser.py::load_ags_tables`, which
  reads an AGS file into its groups for the stages `spt`, `dilatometer`
  and `velocity`; and `geotech_extract/files/ags.py`, which gives the rows
  of a group and the heading of its hole, for those stages and for `cpt`.
  The stage `cpt` reads its files with python_ags4
  (`geotech_extract/cpt/grids.py`).
- Tests: `tests/files`, `tests/borehole`, `tests/cpt`,
  `tests/dilatometer`, `tests/velocity`.
- Then: `gex extract` of a few records, with `--record` and `--to`, and
  `gex compare`; then `gex extract` of every stage, without `--only`, and
  compare all the results with `gex compare`.

**A new kind of file**

- Where: the endings of the names of files that the stages read are in
  `geotech_extract/files/suffixes.py`. How a workbook or a text file is
  read into cells: `geotech_extract/files/sheets.py::read_grids`. Which
  files a stage reads: the code of the stage, found from
  [How the package works](how-it-works.md#4-the-results-gex-extract).
- Tests: `tests/files`, and the folder of tests of each stage that reads
  it.
- Then: `gex extract` of those stages for a few records, with `--record`
  and `--to`, and `gex compare`; then `gex extract` of those stages, and
  compare the results with `gex compare`. A file read anew can give new
  tests: run `gex build-db` and `gex curate` too, and compare each
  database with `gex compare`.

**A column of a result file that holds the rows of many records**

- Where: the stage that writes the file, through
  `geotech_extract/files/tables.py::write_rows`. Its text at the top says
  how a new column is written: as a decimal, as a whole number, or as each
  value came. Never let pandas write such a file: it would choose the type
  of the column from the rows of every record, and a record's row would
  then change with the other records of a run. Some files are written row
  by row with Python's module csv instead: `cpt_sheets.csv` and the four files
  of `supplemental_values/` (`geotech_extract/cpt/run.py` and
  `geotech_extract/cpt/supplemental_record.py`), and `spt/pdf_pages.csv`
  (`geotech_extract/borehole/miner.py`). A new column there goes into the
  list of the file's columns in that code.
- Tests: `tests/files/test_tables.py`, `tests/test_results_of_each_record.py`
  (each record's results are the same in a run over every record and in
  runs over fewer), and the folder of tests of the stage.
- Then: a new column changes what is stored. It needs the word of the
  person responsible for the databases, and an entry in
  [CHANGELOG.md](../CHANGELOG.md): see [A change that is meant to change
  what is stored](#a-change-that-is-meant-to-change-what-is-stored). Run
  `gex extract` of the stage for a few records, with `--record` and
  `--to`, and `gex compare`; then `gex extract` of the stage, and compare
  the results with `gex compare`.

**A rule of curation**

- Where: `geotech_extract/curate/`. The text at the top of
  `geotech_extract/curate/run.py` lists the passes. The rules in words are
  in the README, [What curation decides](../README.md#what-curation-decides).
- Tests: `tests/curate` (about 7 minutes on a busy computer).
- Then: `gex curate` alone; compare `curated.db` with `gex compare`, and
  `reports/curation/` with diff -rq.
- Why: [Curation](methods/curation.md).

**A table or a column of the databases**

- Where: `geotech_extract/db/shape.py`, where each is declared once; those
  of the Vs30 estimates in `geotech_extract/vs30/shape.py`. The version of
  the shape is `geotech_extract/db/schema.py::SCHEMA_VERSION`.
- Tests: `tests/db`, `tests/vs30/test_shape.py`, `tests/test_docs.py`.
- Then: this changes what is stored. See
  [A change that is meant to change what is
  stored](#a-change-that-is-meant-to-change-what-is-stored), and the
  README's section [The databases](../README.md#the-databases).

The package also holds the SQL that makes the tables, in
`geotech_extract/resources/schema.sql`, for a person to read. It is
written from `geotech_extract/db/shape.py`, not by hand, and
`tests/db/test_schema.py::test_the_sql_in_the_package_is_the_sql_of_the_shape`
fails until it is equal to `geotech_extract/db/schema.py::statements`
again. After each change of the shape, write it again, in the folder of
your clone:

```bash
uv run python -c 'from geotech_extract.db import schema; print("\n\n".join(schema.statements()))' > geotech_extract/resources/schema.sql
git diff geotech_extract/resources/schema.sql
```

The diff must show your change and nothing else. Commit the file with the
change of the shape.

**A word of a closed set, such as a soil type**

- Where: `geotech_extract/db/shape.py`, which holds each closed set of
  words with the meaning of each word; the table `vocabulary` of each
  database is written from it. The soil types are
  `geotech_extract/db/shape.py::SOIL_TYPES`.
- Tests: `tests/db`, `tests/vs30/test_spt.py`, `tests/test_docs.py`.
- Then: write `geotech_extract/resources/schema.sql` again, as the row
  above shows: its checks list the words. A new word changes what is
  stored: see [A change that is meant to change what is
  stored](#a-change-that-is-meant-to-change-what-is-stored).

Be careful with a soil type. The borehole stage reads the soil types of
`geotech_extract/db/shape.py::SOIL_TYPES` from the descriptions of a log,
so extract the boreholes again (`gex extract --only spt`). The Vs30 step
needs each soil type in `geotech_extract/vs30/spt.py`, as the text at its
top says (`tests/vs30/test_spt.py` fails where one is missing), and its
two unit weights under `[parameters.vs30.soil_unit_weights_kn_per_m3]` in
`geotech_extract/resources/defaults.toml`. Without that row, no `gex`
command starts, not even `gex --version`: the package checks the defaults
when it is loaded, and Python stops with a traceback whose last line names
the missing row, here for a new soil type named shell:

```text
geotech_extract.config.ConfigError: parameters.vs30.soil_unit_weights_kn_per_m3.shell is missing
```

**How the sync asks NZGD, or reads its answers**

- Where: the recipe [Adapt to an API change](tasks/adapt-to-an-api-change.md);
  `geotech_extract/sync/client.py::NzgdApi` and
  `geotech_extract/sync/listing.py::parse_record`.
- Tests: `tests/sync`, on the fake API (about 8 minutes; longer on a
  busy machine), and `tests/test_catalog_columns.py`.
- Then: the recipe's step 6. Its step 7 asks NZGD, so take it only with
  the word of the person responsible for the sync.
- Why: [The sync's safeguards](methods/the-syncs-safeguards.md), rules 1
  and 2: one client, its pace, and how it lists NZGD.

**A setting under `[parameters]`**

- Where: `geotech_extract/resources/defaults.toml` (each setting with a
  comment), checked by `geotech_extract/parameters.py`.
- Tests: `tests/test_parameters.py`, `tests/test_config.py`.
- Then: extract again with the stage that reads it (`gex build-db`
  refuses results made with other settings): first for a few records,
  with `--record` and `--to`, and `gex compare`; then the whole stage, and
  compare its results with `gex compare`.

**A command or an option of gex**

- Where: `geotech_extract/cli.py`.
- Tests: `tests/test_cli.py`, and `tests/test_docs.py` for the commands of
  the guides.
- Then: the README's section [Usage](../README.md#usage), and the recipe
  that uses it.

**Another file of the sync**

The other files of `geotech_extract/sync/` keep the mirror, the archive
and the store safe when a run stops at any point. Read the text at the top
of a file before you change it. Change them only to fix a fault that a
test of `tests/sync` shows, and run every test of `tests/sync` after:
about 8 minutes; longer on a busy machine. Why the safeguards are as they
are: [The sync's safeguards](methods/the-syncs-safeguards.md).
