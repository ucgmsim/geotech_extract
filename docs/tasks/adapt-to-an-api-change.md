# Adapt to a change of NZGD's API

- **What this page is for:** it helps you change the package when NZGD's
  API answers in a shape that the [sync](../glossary.md#sync) was not
  made for, so that the sync runs again and the catalog keeps its
  columns.
- **When you need it:** a run of `gex sync run my-workspace` stopped with
  `UnexpectedAnswer` in its report: an answer of NZGD lacks a field, has
  a field of another kind, or is not the object or list the sync expects.
  Or a run ended, but its report lists many records under
  `links not had`, with words that begin with a request that ends in
  `/Files`, then `200, but`. Or a run stopped at its plan, because it
  would archive and fetch again nearly every file that the mirror holds:
  NZGD may have renamed one of the six fields of a file whose loss does
  not stop a run (step 3).
- **Before you start:** a clone of the repository with its environment
  (`uv sync --all-extras --dev`), and the folder of the
  [run](../glossary.md#run). You can do steps 1, 2 and 4 to 6 without the
  API key and without the network.

**Where you work.** Run each command of this page in the folder of your
clone of the repository: its steps change the code and run its tests.
There, give the workspace by its full path in place of `my-workspace`: a
short path starts at the folder where you run the command. Save the script
of step 3 outside the clone, as step 3 says. The commands `gex` and python
on this page are those of the environment where the package is installed.
If you work from a clone of the repository, activate its environment in
each new terminal:

```bash
source /path/to/the/clone/.venv/bin/activate
```

In most shells your prompt then begins with (geotech-extract). Then `gex`
and python are found in any folder, and `gex --version` prints the version
of the package.

The sync stops on purpose at most answers of another shape. It does not
guess, and it does not store a value that it cannot read. The words of
the stop name what was expected and where, and nothing else of the
answer. One answer does not stop a run: the answer with the links to the
files of a record. Step 1 says how you see a change there. And six fields
of an entry of the files of a record do not stop a run when they are
missing: step 3 says what each does then.

The example on this page is made up: the records of the listing give
their end date as `InvestigationEndDate` in place of `EndDate`.

## Steps

### 1. Read the report of the run

Open `report.txt` in `<root>/nzgd/state/runs/<run>/`. The
[root](../glossary.md#root) is `root` under `[source]` in the workspace's
`config.toml` (a relative path starts at the workspace), and `<run>` is
the newest folder there. Its first lines say how the run ended.

**A run that stopped.** For the example, the first lines are:

```text
gex sync run: run 20251124T160000Z-1 of nzgd, begun 2025-11-24T16:00:00Z,
stopped in phase list: UnexpectedAnswer: record 1 of the listing: it has no
field EndDate
```

`UnexpectedAnswer` is the stop of this page. The
[phase](../glossary.md#phase) says how far the run came. A run stopped in
`list`, `compare` or `plan` has fetched and moved nothing: you do not need
to fix anything in the mirror. The next lines of the report say what the
next run does, and name an option that abandons the run. Do not give it:
step 7 takes the run up, after your change.

**A run that ended, with files not fetched.** If the links to the files
of a record come in another shape, the run does not stop. The record gets
the event `links not had`, its files are not fetched, and the run goes on
and ends as done. Its one line says how many files were not fetched,
and the report says, under `Not fetched`, why each file was not fetched:

```text
Not fetched (3):
  record 1, file 0000000b-0000-4000-8000-00000000000b (mirror/1/f11.pdf): GET
    .../Investigation/1/Files: 200, but entry 0 of record 1's
    files has no sasUri that is a text beginning https://
```

A file or two not fetched for another reason (a blob gone, a request
that failed) is usual. The same words for many records are a change of
the answer. The mirror is not harmed: the files stay to fetch, and the
next run plans them again.

### 2. Find the code that read the answer

For a run that stopped, the last lines of `run.log`, beside the report,
show where the code stopped:

```text
  File ".../geotech_extract/sync/listing.py", line 168, in parse_record
    raise UnexpectedAnswer(f"{place}: it has no field {name}")
geotech_extract.sync.errors.UnexpectedAnswer: record 1 of the listing: it has no field EndDate
```

The line number moves each time `geotech_extract/sync/listing.py`
changes, so yours can differ: look for the file and the function
(`parse_record`). Each answer of NZGD is read in one place. Find the
start of your words in this list:

- `a row of the listing ...`, or `record <id> of the listing: ...`: a
  record of a page of the listing. Read by
  `geotech_extract/sync/listing.py::parse_record`.
- `record <id> of the listing: entry <n> of its Files ...`: an entry of
  the files of a record of the listing. Read by
  `geotech_extract/sync/listing.py::_parse_file`.
- `the page after record <id> is not in order: ...`: the order of the
  pages. Read by `geotech_extract/sync/listing.py::_check_order`, which
  `list_all` calls.
- a request such as `GET .../Investigation/$count`, then
  `200, but the body is not ...`: the count, a page, or one record asked
  for directly. Read by `geotech_extract/sync/client.py::NzgdApi`, in its methods
  `count`, `page` and `record_exists`. A page must be an object whose
  field `value` holds the list of its records.
- a request that ends in `/Files`, then
  `200, but the files of record <id> ...` or
  `200, but entry <n> of record <id>'s files ...`: the links
  to the files of a record. This is the event `links not had` of step 1,
  never a stop. Read by `geotech_extract/sync/links.py::parse_linked_files`,
  which `geotech_extract/sync/record_links.py::Links` calls in the fetch
  of a run and in `gex sync verify my-workspace`.
- `GET <host>: ...` or `HEAD <host>: ...`, with a host and no path, and
  then a status or what failed, such as `200 without etag`: the answer of
  NZGD's [file store](../glossary.md#file-store-and-blob) about one file.
  A `GET` is a download: its words are under `Not fetched`, and the next
  run fetches the file again. A `HEAD` checks a held file, in a run or in
  `gex sync verify`: its words are in the event `blob not had`, and the
  file stays as it is, unchecked. The run goes on, except in the one case
  of the next entry, where the host is not of the file store's form: that
  is a stop. The same words for many files are a change of the file store. Read by
  `geotech_extract/sync/blobs.py::_Call.length_and_etag` (the length and
  the ETag of an answer), `geotech_extract/sync/blobs.py::_Call.take_another_status`
  (a status that is not the blob) and
  `geotech_extract/sync/blobs.py::Blobs._begin` (the start of a download).
- `GET <host>: the link's host is not a standard address of Azure Blob
  Storage on port 443`, or the same words after `HEAD <host>:` (a verify
  gives `HEAD`), with the host only. This is a stop, not a file given up.
  Read by `geotech_extract/sync/blobs.py::_Call._check`. The run stopped,
  because the API gave a link to a host that is not of the form
  `<account>.blob.core.windows.net`. No request was sent to that host.
  Either NZGD moved its file store, or an answer of the API is wrong.
  Every next `gex sync run` or `gex sync verify` stops at the same link
  until it is mended. Do this:
  1. Ask NZGD whether its file store has moved, and to which host. Keep
     the link private: it holds a signature. The host in the words is
     safe to quote.
  2. Change the pattern `geotech_extract/sync/blobs.py::_FILE_STORE` only
     for a host that NZGD confirms. Add a test for a first link and one
     for a renewed link (see `test_only_the_file_store_is_contacted` in
     `tests/sync/test_blobs.py`), and an entry in `CHANGELOG.md`.
  3. If NZGD says the host is wrong, tell NZGD, and do not change the
     pattern.

A record of the listing must give the 26 fields of
`geotech_extract/catalog_columns.py::CATALOG_FIELDS`, and `Files` as a
list.

### 3. Compare with the fake API of the tests, and with NZGD today

The tests never ask NZGD. They ask a made-up API, in
`tests/sync/fake_api.py`, that answers in the shape the sync was made
for. Its first lines say what it answers to each request. `record` makes a
record of the listing, `file_entry` an entry of its files, and
`FakeNzgd._files` the answer with the links. In the folder of the
repository, find the field of the stop there:

```bash
grep -n "EndDate" tests/sync/fake_api.py
```

It shows the line of `record` that gives `"EndDate": "2020-01-02T00:00:00"`.

Now compare it with what NZGD's API gives today. The sync keeps nothing
of the answer, so you must ask NZGD once. This script asks for the first
page of the listing, and prints only the NAMES of the fields of its
records, and of their files, never their values. Values hold personal
data. A field that only some records of the page have is counted, not
named: a name that is data, such as a surname, would differ from record
to record, and you will paste these lines. Save it as `field_names.py`:

```python
import re
import tempfile
import time
from pathlib import Path

from geotech_extract.catalog_columns import CATALOG_FIELDS
from geotech_extract.sync.common import make_client, read_key
from geotech_extract.sync.layout import SourceLayout
from geotech_extract.sync.store import Store

# A field of NZGD is in every record of the page, and its name is letters and
# digits. Any other key could be data, such as a surname or the name of a file:
# it is counted, and not printed.
NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,39}")

# The client counts its requests in a store of the sync. Give it a new, empty
# store in a folder that is deleted at the end: the sync's own store is not used.
with tempfile.TemporaryDirectory() as folder, Store(Path(folder) / "s.sqlite") as store:
    # read_key refuses a practice data folder; this new folder is not one.
    # None is the transport: NZGD itself.
    key = read_key(SourceLayout(Path(folder)), None)
    api = make_client(store, key, None, time.time, time.sleep)
    # The first page of the listing, up to 50 records.
    rows = api.page(0)

# From here on, print names and kinds only, never a value: values hold personal data.
if not rows:
    raise SystemExit("NZGD gave an empty page: see Where this page ends.")
if not all(isinstance(row, dict) for row in rows):
    raise SystemExit("A record is not an object.")
# The keys that every record has; set().union gives every key of any record.
in_every_record = set.intersection(*(set(row) for row in rows))
names = sorted(key for key in in_every_record if NAME.fullmatch(key))
print("The fields of a record:", names)
print("Keys of the records not printed:", len(set().union(*rows)) - len(names))
lacks = [name for name in CATALOG_FIELDS if name not in names]
not_kept = [name for name in names if name not in CATALOG_FIELDS]
print("Fields of the catalog that it lacks:", lacks)
print("Its fields that the catalog does not keep:", not_kept)

# The files: every entry of every record of the page.
files = [row.get("Files") for row in rows]
entries = [entry for listed in files if isinstance(listed, list) for entry in listed]
kinds = {type(listed).__name__ for listed in files if not isinstance(listed, list)}
kinds |= {type(entry).__name__ for entry in entries if not isinstance(entry, dict)}
if kinds:
    print("Files is not a list of objects. Kinds found:", sorted(kinds))
elif not entries:
    print("No record of the page has files.")
else:
    in_every_file = set.intersection(*(set(entry) for entry in entries))
    names = sorted(key for key in in_every_file if NAME.fullmatch(key))
    print("The fields of a file of a record:", names)
    print("Keys of the files not printed:", len(set().union(*entries)) - len(names))
    # The fields of a file that the sync reads (sync/listing.py, _parse_file).
    # Only a missing FileId or FileName stops a run; the other six do not.
    read = ["FileId", "FileName", "Id", "FileSize", "IsDeleted"]
    read += ["OriginalFileName", "CreatedOn", "LastModifiedOn"]
    lacked = [name for name in read if name not in names]
    print("Fields that the sync reads and a file lacks:", lacked)
```

Before you run it:

- It sends one request to NZGD, with the API key. If NZGD does not
  answer, or answers with an error of its server (a status from 500 to
  599), it waits and asks again, as the sync does: 2 s, then 4 s, 8 s
  and so on, at most ten requests in all. If NZGD asks it to slow down
  (429), it waits five minutes, or longer if NZGD asks (at most an
  hour), and asks again; it stops at the third time. A 429 does not
  count toward the ten.
- Put the key in `NZGD_API_KEY` as step 4 of [Run a sync and a
  build](run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date)
  says. Never type the key on a command line.
- When the script has ended, run `unset NZGD_API_KEY`. An exported key
  goes to every program that you start from that terminal, until you
  unset it or close the terminal.
- Never run it while a sync runs. The sync does not count these
  requests, so wait five minutes after the script before you start a
  sync.
- Never paste an answer of the API into an issue, a chat or an
  assistant. Paste only the names that the script prints.
- Save it outside the clone, such as in your home folder. Then the
  checks of step 6 do not read it, and git does not see it.

```bash
python ~/field_names.py
```

The block below is an example, which you cannot run as it is: the script
asks NZGD. These lines were printed when the made-up API of the tests,
with `EndDate` renamed `InvestigationEndDate`, answered in place of NZGD
(the lists are cut here). On NZGD you see its own fields:

```text
The fields of a record: ['CreatedOn', 'Eastings', ..., 'InvestigationEndDate', ...]
Keys of the records not printed: 0
Fields of the catalog that it lacks: ['EndDate']
Its fields that the catalog does not keep: ['Files', 'InvestigationEndDate', 'MadeUpExtra']
The fields of a file of a record: ['CreatedOn', 'EntityKey', ..., 'OriginalFileName']
Keys of the files not printed: 0
Fields that the sync reads and a file lacks: []
```

A count of keys not printed above 0, or the line "Files is not a list of
objects", is a change of the answer too. The script then prints only the
kind of the thing ("dict" for an object, "str" for a text), never the
thing.

The last line names each field of a file that the sync reads and that a
file of the page lacks. If `FileId` or `FileName` is among them, a run
stops (step 2). The other six do not stop a run: the sync reads a missing
one as null (`IsDeleted` as false) in every file, and gives no warning.
If one of them is in that line, NZGD has renamed it or taken it away.
For example, on the made-up API, with `LastModifiedOn` renamed, the line
is:

```text
Fields that the sync reads and a file lacks: ['LastModifiedOn']
```

What each of the six does when it is missing:

- `LastModifiedOn` or `FileSize`: each file that the mirror holds looks
  changed at the source, unless the store already has null for that
  field of the file. The plan archives and fetches each file that looks
  changed. If they are more than `max_archived_files` (100 by default),
  as with the real mirror, that safeguard stops the run at its plan. Do
  not carry that plan out. If they are not more, that safeguard lets the
  run go on, and the plan is carried out.
- `IsDeleted`: a file that NZGD flags as deleted looks kept. The sync
  keeps it in the mirror, or fetches it.
- `Id`, `OriginalFileName` or `CreatedOn`: the store keeps null, an empty
  value, in place of the field's value, with no warning.

These six fields are read in
`geotech_extract/sync/listing.py::_parse_file`. To read one under its new
name, change its name there, where it is read.

If the script stops, its last line says why:

- `UnexpectedAnswer: GET ...: 200, but the body is not a page ...`, or
  `... is not JSON`: the page itself has another shape.
- `UnexpectedAnswer: GET ...: 400, an answer this client does not expect`,
  or the same with 301 or another status: NZGD wants another request, or
  the API has moved.
- `UnexpectedAnswer: GET ...: 404, where an answer must be found`: the
  address of the API has changed.
- `Refused: GET ...: 401, the API refuses the key`, or the same with 403:
  the key is wrong, or NZGD wants the key given in another way.
- `NZGD gave an empty page: see Where this page ends.`: NZGD lists no
  record on the first page.

For each of these, see [Where this page ends](#where-this-page-ends).

The names do not say what a field holds. Find out from NZGD what the new
field holds before you change anything. A field with a new name can hold
something else, or the same thing written in another way. Do not judge
by its name alone.

Note each difference: a field with a new name, a field that is gone, a
field of another kind (a text in place of a number), or another place in
the answer. A new field that the sync does not read does no harm: the
sync ignores the fields it does not need.

### 4. Keep the names of the catalog

The names of `CATALOG_FIELDS` are two things at once. They are the
fields of NZGD's API, and they are the columns of the
[catalog](../glossary.md#catalog),
`<root>/nzgd/state/investigation_catalog.csv.gz`. The record index has
them as its columns too, the store keeps each known record under them,
and `gex build-db my-workspace` reads `EndDate` for the column
`investigation_date` of the table `record`. Do not rename them. If you
rename one:

- the catalog and the record index get a new column name.
  `gex build-db my-workspace` then finds no `EndDate`, and leaves
  `investigation_date` empty without a word. The summary leaves out a
  column it does not find;
- every record that the store knows looks changed to the next run. Its
  plan gets one `record fields changed` mark for each known record, and
  no safeguard stops it;
- the catalog phase of a run stops, because the store's known records
  lack the new name (written from the code, `sync/catalog.py`).

So change the code that reads the answer. Let it read the new shape, and
keep the catalog's name for what it reads. For the example, make two
changes in `geotech_extract/sync/listing.py`. First, add a table of the
renamed fields, near the top of the file: put its three lines just above
the line that begins `_LONE_SURROGATE =`. Second, read each field through
that table in the function `parse_record`. In the two blocks below, a
line that begins with `+` is added, a line that begins with `-` is taken
out, and the other lines stay as they are:

```diff
 """The kind of the event of a listing that reached its end."""
+RENAMED_FIELDS = {"EndDate": "InvestigationEndDate"}
+"""Fields of the catalog that NZGD's API now gives under another name: the
+catalog's name, then the API's. The catalog keeps its own name."""
 _LONE_SURROGATE = re.compile("[\ud800-\udfff]")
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
should. Its words still say `it has no field EndDate`: the catalog's
name, not NZGD's. Do not make the sync ignore a missing field without a
word: then it would store no value, and it would not stop at the next
change either.

Only that loop reads the table. `Id`, `Type` and `Files` are read by
name in `parse_record` too: `Id` and `Type` above the loop, and `Files`
below it. For a rename of one of them, change the line that reads it
too. `Id` and `Files` are also named in the request for a page
(`geotech_extract/sync/client.py::NzgdApi.page`: its parameters
`$orderby`, `$filter` and `$expand`), in
`geotech_extract/sync/client.py::NzgdApi.record_exists`, and in the fake
API of the tests (`tests/sync/fake_api.py::record`,
`tests/sync/fake_api.py::FakeNzgd._answer` and
`tests/sync/fake_api.py::FakeNzgd._page`). If NZGD renames `Id` or
`Files`, change each of these places; see "A new parameter that the API
needs" in [Where this page ends](#where-this-page-ends).

If a field is gone and no other field gives the same thing, there is no
right value to read. Stop there, and decide with the people who use the
catalog and the databases what the column should hold.

### 5. Write a test of the new shape, and see it fail

Write the test before the change of step 4 if you can, so that you see it
fail first. Add it at the end of `tests/sync/test_listing.py`, which has
the tests of `parse_record`. It makes a row of the new shape from a row
of the fake, and checks that the sync reads it as it reads the old one.
`-> None` says that the function gives back nothing; every test of the
repository is written so.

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

The first takes seconds. The tests of the sync (`tests/sync/`) take
about 8 minutes; longer on a busy machine. The whole suite takes longer:
see [Run the tests](../changing-the-code.md#2-run-the-tests). They must
all pass. Then run the checks of the repository:

```bash
uv run ruff check
uv run ruff format --check
uv run ty check
uvx npdlint check
```

### 7. Read a plan made with the new code

This step and the next ask NZGD's API. They need the API key in
`NZGD_API_KEY`.

```bash
gex sync run my-workspace --plan-only
```

If the stopped run began less than 24 hours ago, and `types` under
`[source]` is still the same, this call
[takes it up](../glossary.md#take-up): it lists again from the page where
the run stopped, plans, and ends the run as planned. Else it begins a new
run. Either way it moves nothing. Its one line names the plan and the
report.

A plan-only call never asks for the links to the files. So it cannot
show a change of the links answer: for that, step 8 is the check.

In the report, read every line under `The plan`, and the line that begins
`Safeguards:`. For the example, with the change of step 4:

```text
The plan (plan.tsv beside this report):
  no actions

Safeguards: none is tripped.
```

Compare each count with the same line in the report of the last run that
ended as done: open the reports of the earlier runs, newest first, and
take the first that says `ended as done`. Each count should be about the
same. A kind of action with no line has the count 0. If one count is
near the number of records or of files that the store knows, the new
code reads a field in another way than before. For example, if `EndDate`
were renamed in `CATALOG_FIELDS`, the plan would have one
`record fields changed` mark for each known record:

```text
The plan (plan.tsv beside this report):
  3 mark: record fields changed
  3 actions in all
```

If the report says `Safeguards:` and a number tripped, it also names an
option that would carry out such a plan. Do not give it: the plan comes
from your change. Read the lines that begin `this plan would be stopped:`,
and go back to step 3.

### 8. Run the sync

```bash
gex sync run my-workspace
```

After step 7, this call begins a new run, which lists NZGD again (about
90 minutes for all of NZGD). Its one line says how many files were
fetched, archived and renamed. If it also says that files were not
fetched, read `Not fetched` in its report, as in step 1.

Then remove the key from this terminal. An exported key goes to every
program that you start from it, until you unset it or close the terminal:

```bash
unset NZGD_API_KEY
```

Then commit the change and its test, with a message that says what NZGD
changed and how the sync now reads it. Write it in `CHANGELOG.md` too.

## If it refuses

### The run stops again with UnexpectedAnswer

The words are not those of the first stop: NZGD changed more than one
thing. Go back to step 2 with the new words.

### The API key is missing

You see:

```text
Error: environment variable NZGD_API_KEY is not set or is empty
```

The key is not in the environment of this shell. Set it as step 4 of
[Run a sync and a
build](run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date)
says, then run the command again.

### The folder of the sync can be written by others

You see:

```text
Error: the sync's folder ... can be written by its group or by others (owner ..., mode ...): ... Its owner fixes it: chmod -R g-w,o-w ...
```

Another account could write in a folder of the sync. Nothing was done.
Run the chmod command that the line gives, as the owner of the folder.
If the words are `is owned by ..., not by ..., who runs gex`, you run the
sync as another account than the one that owns its folder: run it as the
owner.

### The lock is held

You see:

```text
Error: the lock .../state/lock cannot be held ... now: it is held by ...
```

Another run of the sync, or an extraction that reads the mirror, is
running. Wait for it to end, then run the command again.

### The run stops at its plan

You see:

```text
Error: run ... stops at its plan, which trips ...
```

A safeguard: the plan is larger than the limits of `[source.sync]`, or
something else looks wrong. Nothing was fetched or moved. After a change
of the shape, this most often means that the new code reads the listing
wrongly. Read `plan.tsv` and `report.txt` in the folder of the run, and
find out why the plan is large.

The line of the stop names an option that carries out the plan as it is:
it fetches, archives and renames every file the plan names. Give that
option only if you have read the plan and found every action right,
never to get past a plan that you do not understand. Read
[safeguard](../glossary.md#safeguard) first.

If the plan comes from a mistake in your change, fix the code first.
Then end the run that waits at its plan. Its plan was made from a
listing that the wrong code read, so the run must not be taken up. When
you abandon a run, it ends as stopped. This moves nothing, needs no key,
and asks nothing of NZGD. The next run lists again. It is right only for
a run that has not begun its apply. Read
[abandon](../glossary.md#abandon) first. The command is:

```bash
gex sync run my-workspace --abandon
```

## Where this page ends

This page covers a field of the listing, or of an entry of the files of
a record, that NZGD renamed or gives as another kind of value; also one
of the six fields of a file that do not stop a run (step 3). It covers
the links answer too: its reader is
`geotech_extract/sync/links.py::parse_linked_files`, and its test file is
`tests/sync/test_links.py`. It does not cover these changes:

- **A field written in another form,** such as a date as `02/01/2020`.
  Nothing stops for a date of a record: `investigation_date` is left
  empty (`geotech_extract/db/records.py::day`). For the time of a file,
  each held file looks changed: the plan archives and fetches each one.
  If they are more than `max_archived_files`, a safeguard stops the run
  at its plan; do not carry it out.
  Look at the readers of step 2 and at `db/records.py`.
- **A new parameter that the API needs.** You see
  `UnexpectedAnswer: GET ...: 400, an answer this client does not expect`.
  The requests are made in `geotech_extract/sync/client.py::NzgdApi`.
  Teach the fake API of the tests the same parameter or path:
  `tests/sync/fake_api.py::FakeNzgd._page` checks the exact set of the
  parameters of a page, and `tests/sync/fake_api.py::FakeNzgd._answer`
  the paths. Until then, every test that asks for a page fails with a bare
  `AssertionError`.
- **A moved API.** If the old address redirects, you see a 301, 302, 307
  or 308 in place of the 400 above: the sync never follows a redirect. If
  it does not, you see `404, where an answer must be found`, or, if the
  old host no longer answers, a stop at the tenth failure in a row. The
  address is `geotech_extract/sync/transport.py::BASE_URL`.
- **Another way to give the key.** You see `..., the API refuses the key`
  (401 or 403). First check that the key is right. The name of the header
  that carries it is `geotech_extract/sync/transport.py::KEY_HEADER`.
- **Another way to page the listing.** You see
  `the page after record <id> is not in order: ...`, or a run ended
  because `the listing is short`. The first comes from
  `geotech_extract/sync/listing.py::_check_order`, and the second from
  `geotech_extract/sync/listing.py::list_all`.
- **A new record type.** Nothing is said: the records of a type that is
  not in `types` under `[source]` are listed, but their files are not
  mirrored. Add the type to `types` if it should be.
- **A renamed record type.** A plan-only report lists the safeguards: a
  record with files in the mirror that left the configured types, and a
  configured type with no record. Change `types`; do not carry out that
  plan.

For each of these, and for anything else, ask someone who knows HTTP and
NZGD's API, and give them the words of the report.

## How to check the result

- The new test fails without your change and passes with it (step 5).
- Every test passes (step 6).
- The plan made with the new code has about the same counts as the last
  run that ended as done, and no safeguard is tripped (step 7).
- After step 8, the catalog still has its 26 columns, with `EndDate`
  among them. Print the names of its columns, with `<root>` written out:

  ```bash
  python -c "import pandas as pd; print(list(pd.read_csv('<root>/nzgd/state/investigation_catalog.csv.gz', nrows=0)))"
  ```

## Where the code is

- `geotech_extract/catalog_columns.py::CATALOG_FIELDS`: the 26 fields of
  a record, as NZGD's API and the catalog name them.
- `geotech_extract/sync/listing.py::parse_record`: reads a record of the
  listing.
- `geotech_extract/sync/listing.py::_parse_file`: reads an entry of the
  files of a record.
- `geotech_extract/sync/listing.py::list_all`: asks for the pages of the
  listing, and checks their count.
- `geotech_extract/sync/listing.py::_check_order`: checks the order of the
  records of a page.
- `geotech_extract/sync/client.py::NzgdApi`: asks the API, and checks the
  count, a page and a record asked for directly.
- `geotech_extract/sync/links.py::parse_linked_files`: reads the links to
  the files of a record.
- `geotech_extract/sync/record_links.py::Links`: asks for the links of a
  record in the fetch and in `gex sync verify my-workspace`.
- `geotech_extract/sync/transport.py::BASE_URL`: where the API is.
- `geotech_extract/sync/blobs.py::Blobs`: fetches a file from NZGD's file
  store.
- `geotech_extract/sync/compare.py::RECORD_FIELDS_CHANGED`: marks a known
  record whose fields changed.
- `tests/sync/fake_api.py::FakeNzgd`, `tests/sync/fake_api.py::record` and
  `tests/sync/fake_api.py::file_entry`: the made-up API of the tests.
- `tests/sync/test_listing.py`: the tests of the reading of the listing.
