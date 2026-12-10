# Adapt to a change of NZGD's API

- **What this page is for:** it helps you change the package when NZGD's
  API answers in a shape that the [sync](../glossary.md#sync) was not
  built for, so that the sync runs again and the catalog keeps its
  columns.
- **When you need it:** a run of `gex sync run my-workspace` stopped with
  `UnexpectedAnswer` in its report: an answer of NZGD lacks a field, has
  a field of another kind, or is not the object or list the sync expects.
- **Before you start:** a clone of the repository with its environment
  (`uv sync --all-extras --dev`), the folder of the stopped
  [run](../glossary.md#run), and a way to learn what NZGD's API now gives.
  You can do steps 1 to 6 without the API key and without the network.

The sync stops on purpose at an answer of another shape. It does not
guess, and it does not store a value that it cannot read. The words of
the stop name what was expected and where, and nothing else of the
answer.

The example on this page is made up: the records of the listing give
their end date as `InvestigationEndDate` in place of `EndDate`.

## Steps

### 1. Read the report of the stopped run

Open `report.txt` in `<root>/nzgd/state/runs/<run>/`. The
[root](../glossary.md#root) is `root` under `[source]` in the workspace's
`config.toml` (a relative path starts at the workspace), and `<run>` is
the newest folder there. Its first lines
say where the run stopped and why:

```text
gex sync run: run 20251124T160000Z-1 of nzgd, begun 2025-11-24T16:00:00Z,
stopped in phase list: UnexpectedAnswer: record 1 of the listing: it has no
field EndDate
```

The lines after them say what the next run will do with this run.

`UnexpectedAnswer` is the stop of this page. The
[phase](../glossary.md#phase) says what was moved. A run stopped in
`list`, `compare` or `plan` has fetched and moved nothing: you do not need
to mend anything in the mirror. A stop in `fetch` has moved nothing into
the mirror either; the files it fetched wait in `staging/`.

### 2. Find the code that read the answer

The last lines of `run.log`, beside the report, show where the code
stopped:

```text
  File ".../geotech_extract/sync/listing.py", line 149, in parse_record
    raise UnexpectedAnswer(f"{place}: it has no field {name}")
geotech_extract.sync.errors.UnexpectedAnswer: record 1 of the listing: it has no field EndDate
```

The line number can differ in your copy. Each answer of NZGD is read in
one place:

| The words of the stop begin with | The answer | Read by |
| --- | --- | --- |
| `a row of the listing`, `record <id> of the listing` | a record of a page of the listing | `geotech_extract/sync/listing.py::parse_record` |
| `record <id> of the listing: entry <n> of its Files` | an entry of the files of a record of the listing | `geotech_extract/sync/listing.py::_parse_file` |
| the request, such as `GET .../Investigation/$count` | the count, a page, or one record asked for directly | `geotech_extract/sync/client.py::NzgdApi` (its methods `count`, `page` and `record_exists`) |
| the request, which ends with `/Files`, then `200, but the files of record <id>` or `200, but entry <n> of record <id>'s files` | the signed links to the files of a record | `geotech_extract/sync/links.py::parse_linked_files` |

The fields that the listing must give are the 26 names of
`geotech_extract/catalog_columns.py::CATALOG_FIELDS`. The signed links are
read in the fetch of a run, and by `gex sync verify my-workspace` too: a
change of that answer stops both.

### 3. Compare with the fake API of the tests

The tests never ask NZGD. They ask a made-up API, in
`tests/sync/fake_api.py`, that answers in the shape the sync was built
for. Its first lines say what it answers to each request. `record` makes a
record of the listing, `file_entry` an entry of its files, and
`FakeNzgd._files` the answer with the signed links. Find the field of the
stop there:

```bash
grep -n "EndDate" tests/sync/fake_api.py
```

It shows the line of `record` that gives `"EndDate": "2020-01-02T00:00:00"`.
Now set beside it what NZGD's API gives now. The sync keeps nothing of the
answer, so you must learn it from NZGD, or from one answer that you
look at yourself. Find out what the new field holds before you change
anything. A field with a new name can hold something else, or the same
thing written in another way. Do not judge by its name alone.

Note each difference: a field with a new name, a field that is gone, a
field of another kind (a text in place of a number), or another place in
the answer. A new field that the sync does not read does no harm: the
sync reads only the fields it needs, and passes the others by.

### 4. Keep the names of the catalog

The names of `CATALOG_FIELDS` are two things at once. They are the
fields of NZGD's API, and they are the columns of the
[catalog](../glossary.md#catalog). The catalog
(`state/investigation_catalog.csv.gz`) has them as its columns, the record
index has them, the store keeps each known record under them, and
`gex build-db my-workspace` reads `EndDate` for the column
`investigation_date` of the table `record`. Do not rename them. If you
rename one:

- the catalog and the record index get a new column name. A step that
  reads the old name finds nothing, and says nothing: `investigation_date`
  is then left empty;
- every record that the store knows looks changed to the next run. Its
  plan gets one `record fields changed` mark for each known record, and
  no safeguard stops it.

So change the code that reads the answer. Let it read the new shape, and
keep the catalog's name for what it reads. For the example, add a table
of the renamed fields near the top of `geotech_extract/sync/listing.py`,
after the other constants such as `EVENT_LISTED`, and read through it in
`parse_record`:

```diff
+RENAMED_FIELDS = {"EndDate": "InvestigationEndDate"}
+"""Fields of the catalog that NZGD's API now gives under another name: the
+catalog's name, then the API's. The catalog keeps its own name."""
```

```diff
     for name in CATALOG_FIELDS:
-        if name not in row:
+        listed = name if name in row else RENAMED_FIELDS.get(name, name)
+        if listed not in row:
             raise UnexpectedAnswer(f"{place}: it has no field {name}")
-        if not _is_scalar(row[name]):
+        if not _is_scalar(row[listed]):
             raise UnexpectedAnswer(
                 f"{place}: its field {name} is not a text, a finite number, a"
                 " boolean or null"
             )
-        value = row[name]
+        value = row[listed]
```

A row that gives the old name is read as before, and a row that gives the
new name is read too. A row that gives neither still stops the run, as it
should. Do not make the sync pass a missing field by in silence: then it
would store no value, and it would not stop at the next change either.

If a field is gone and no other field gives the same thing, there is no
right value to read. Stop there, and decide with the people who use the
catalog and the databases what the column should hold.

### 5. Write a test of the new shape, and see it fail

Write the test before the change of step 4 if you can, so that you see it
fail first. Add it to `tests/sync/test_listing.py`, which has the tests of
`parse_record`. It makes a row of the new shape from a row of the fake,
and checks that the sync reads it as it reads the old one:

```python
def test_an_end_date_under_its_new_name_is_kept_under_the_catalogs_name() -> None:
    row = record(7, "SCP")
    row["InvestigationEndDate"] = row.pop("EndDate")

    listed = parse_record(row, TYPES)

    assert listed == parse_record(record(7, "SCP"), TYPES)
    assert list(listed.fields) == list(CATALOG_FIELDS)
    assert listed.fields["EndDate"] == "2020-01-02T00:00:00"
```

Run it:

```bash
uv run pytest tests/sync/test_listing.py
```

Without the change of step 4, you see `1 failed`, and the failure ends
with `UnexpectedAnswer`. With it, every test of the file passes.

Leave `record` in `tests/sync/fake_api.py` as it is. The old shape is
still read, and the tests that use the fake show that. The new test shows
the new shape.

### 6. Show that you broke nothing

Run the tests of the listing and of the catalog's names, then every test:

```bash
uv run pytest tests/sync/test_listing.py tests/test_catalog_columns.py
uv run pytest
```

The first takes seconds. The whole suite takes some minutes. They must
all pass. Then run the checks of the repository: `uv run ruff check`,
`uv run ruff format --check` and `uv run ty check`.

### 7. Read a plan made with the new code

This step and the next ask NZGD's API. They need the API key in
`NZGD_API_KEY`, as the README says in
[Keeping a mirror of NZGD](../../README.md#keeping-a-mirror-of-nzgd).
If the run stopped in `fetch`, skip this step: its plan is final, so a
plan-only call is refused for it. Go to step 8.

```bash
gex sync run my-workspace --plan-only
```

If the stopped run began less than 24 hours ago, this call
[takes it up](../glossary.md#take-up): it lists again from the page where
the run stopped, plans, and ends the run as planned. Else it begins a new
run. Either way it moves nothing. Its one line names the plan and the
report. In the report, under `The plan`, read the line of the mark
`record fields changed`, such as:

```text
  3 mark: record fields changed
```

This line counts the known records whose fields differ from those the
store knows. Compare it with the same line in the report of an earlier
run: it should be about as small. If it is near the number of records
that the store knows, the new code reads a
field in another way than before (a renamed column, or a date written in
another form). Go back to step 3. A plan-only run is never stopped by a
[safeguard](../glossary.md#safeguard); the report lists the safeguards
that the plan would trip.

### 8. Run the sync

```bash
gex sync run my-workspace
```

After step 7, this call begins a new run, which lists NZGD again (about
90 minutes for all of NZGD). For a run that stopped in `fetch`, it takes
the run up and goes on with the fetch. Its one line says how many files
were fetched, archived and renamed. Then commit the change and its test, with a message that says
what NZGD changed and how the sync now reads it. Write it in
`CHANGELOG.md` too.

## If it refuses

| What you see | The usual cause | What to do |
| --- | --- | --- |
| The run stops again with `UnexpectedAnswer`, with other words | NZGD changed more than one thing. | Go back to step 2 with the new words. |
| `Error: environment variable NZGD_API_KEY is not set or is empty` | The key is not in the environment of this shell. | Set it as the README says, then run the step again. |
| `Error: the sync's folder ... can be written by its group or by others (owner ..., mode ...): ... Its owner mends it: chmod -R g-w,o-w ...` | A folder of the sync can be written by other accounts. Nothing was done. | Run the `chmod` command that the line gives, as the owner of the folder. |
| `Error: ... is owned by ..., not by ..., who runs gex ...` | You run the sync as another account than the one that owns its folder. | Run it as the owner of the folder. |
| `Error: the lock .../state/lock cannot be held ... now: it is held by ...` | Another run of the sync, or an extraction that reads the mirror, is running. | Wait for it to end, then run the step again. |
| `Error: run ... has not ended and is at phase fetch: its plan is final and is being carried out, so --plan-only makes none; ...` | The run stopped in its fetch, and you ran step 7. Nothing was asked. | Go to step 8. |
| `Error: run ... stops at its plan, which trips ...` | A safeguard: the plan is larger than the limits of `[source.sync]`, or something else looks wrong. Nothing was fetched or moved. | See below. |

**A plan that trips a safeguard.** After a change of the shape, this most
often means that the new code reads the listing wrongly. Read `plan.tsv`
and `report.txt` in the folder of the run, and find out why the plan is
large. The line of the stop names an option that carries out the plan as
it is: it fetches, archives and renames every file the plan names. Give
that option only if you have read the plan and found every action right,
never to get past a plan that you do not understand. Read
[safeguard](../glossary.md#safeguard) first.

If the plan comes from a mistake in your change, mend the code first.
Then end the run that waits at its plan. Its plan was made from a
listing that the wrong code read, so the run must not be taken up. When
you abandon a run, it ends as stopped. This moves nothing, needs no key,
and asks nothing of NZGD. The next run lists again. It is right only for a
run that has not begun its apply. Read
[abandon](../glossary.md#abandon) first. The command is:

```bash
gex sync run my-workspace --abandon
```

## How to check the result

- The new test fails without your change and passes with it (step 5).
- Every test passes (step 6).
- The plan made with the new code has few `record fields changed` marks
  (step 7).
- After step 8, the catalog still has its 26 columns, with `EndDate`
  among them. Print the names of its columns, with `<root>` written out:

  ```bash
  python -c "import pandas as pd; print(list(pd.read_csv('<root>/nzgd/state/investigation_catalog.csv.gz', nrows=0)))"
  ```

## Where the code is

| What it does | Code |
| --- | --- |
| The 26 fields of a record, as NZGD's API and the catalog name them | `geotech_extract/catalog_columns.py::CATALOG_FIELDS` |
| Reads a record of the listing | `geotech_extract/sync/listing.py::parse_record` |
| Reads an entry of the files of a record | `geotech_extract/sync/listing.py::_parse_file` |
| Asks the API, and checks the count, a page and a record asked for directly | `geotech_extract/sync/client.py::NzgdApi` |
| Reads the signed links to the files of a record | `geotech_extract/sync/links.py::parse_linked_files` |
| Fetches a file from NZGD's file store | `geotech_extract/sync/blobs.py::Blobs` |
| Marks a known record whose fields changed | `geotech_extract/sync/compare.py::RECORD_FIELDS_CHANGED` |
| The made-up API of the tests | `tests/sync/fake_api.py::FakeNzgd` |
| A record and a file entry of the made-up API | `tests/sync/fake_api.py::record`, `tests/sync/fake_api.py::file_entry` |
| The tests of the reading of the listing | `tests/sync/test_listing.py` |
