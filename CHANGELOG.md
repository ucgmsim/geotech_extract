# Changelog

Changes that alter what the package produces or how it is used.

A release is a tag of the repository, named `v` and the version, such as v1.0.0. The three
numbers of a version say what a release means for you:

- the first number changes when the shape of the databases or the reader changes so that a script
  written for the release before breaks;
- the second changes when stored values change;
- the third changes when nothing stored changes.

## Unreleased

Changes of the guides, and one test. Nothing that the package stores changes, and no command acts
in another way.

### Changed

- The guides say how the registry of ids comes back when every workspace is lost: from the
  `curated.db` of the last build that was handed over, copied into a new workspace under the name
  `as_extracted.db`, with `gex restore-registry` (the recipe "The registry of ids is missing"; the
  README, the glossary and "How it works" name it). A test keeps it so. The page of the bot says
  that the storage copy of the mirror holds no copy of the sync's store or of the registry of ids.
- "Moving from the old database to the new one" names the file of the Vs30 estimates,
  `vs30_estimates.db`, in place of "will be a separate, optional file", and says that
  `as_extracted.db` does not come with the databases that are handed over.

## 1.0.3 (2026-12-19)

The bot can name people in Slack when it needs a person. Nothing that the package stores changes,
and no command that was there acts in another way where the file below is absent.

### Added

- `gex bot tell` can name people in Slack when the bot needs a person. A person writes the file
  `slack_mention` in the bot's folder: one Slack member id on each line (`#` begins a comment, ten
  ids at most). The messages that need a person then begin with a mention of each id. No other
  message names anyone. A file of a wrong form never stops a message; `--test` ends with status 1
  for it. See the page of the bot, "Messages in Slack".

### Fixed

- Three tests of `tests/test_provenance.py` failed in a checkout that is at a release's tag, such as
  a new clone of `v1.0.2`: the environment says a release's version there, and the tests took it for
  a development version. They set the version themselves now. No code of the package changed for
  this.

## 1.0.2 (2026-12-18)

The bot can post one message in Slack after each weekly firing. Nothing that the package stores
changes (`state.json` keeps its form), and no command that was there acts in another way.

### Added

- `gex bot tell <bot folder>/bot.toml`: posts one message to the team's Slack channel about how the
  last firing ended (all is well, a new version is up, a person is needed, the bot was told to stop,
  it left something for its next start, or it ended with an error it did not expect). The service
  starts it after each firing, also after a crash (`ExecStopPost` in `gex-bot.service`: add the line
  to the unit that is installed, see the page of the bot). It reads the address from
  `secret/slack_webhook` and posts nothing where there is none. It starts no child, takes no lock
  and writes no file. Without `--test` it always ends with status 0; `--test` posts a test message
  and ends with status 1 if Slack did not take it. A week with no message tells that the bot did
  not run.
- `gex bot status` says whether the Slack address is set (the line `The Slack address
  secret/slack_webhook` and the JSON key `slack_address`). It never opens the file.
- `docs/the-bot.md` has a section "Messages in Slack".

### Changed

- `docs/the-bot.md` says that the bot needs rclone 1.69.0 or newer where the storage is Dropbox.
  An older one, such as the 1.60.1 of Ubuntu 24.04, makes `latest` once and then cannot copy a
  newer version over it (`to/conflict/file`). The test of the storage now tries such a copy, the
  set-up says how to give the bot an rclone of its own, and the section on `latest` names the
  message.
- The guide says why the bot can refuse its own code after a `chown` or a `chmod` of its folder
  (uv takes a new owner or mode of `pyproject.toml` for a change), and how to mend it.
- The guide says that a path to a team's folder on Dropbox begins with a slash, and that the
  share link is made to the folder `latest`, never to a file in it.

## 1.0.1 (2026-12-17)

The bot: `gex bot` runs the sync, keeps a copy of the mirror on a storage and builds new
versions of the databases, with no one at the screen. Nothing that the package stores changes.

### Added

- While a version or an update of `latest` is not yet up, the bot keeps a new key,
  `upload_target`, in `state.json`: a hash of the program of rclone, its configuration file, the
  folder of the versions and the list `files`. Before the sync, each firing checks that the
  settings still give that hash. If they do not, or the storage is gone, or the memory holds
  waiting work and no hash, the bot asks for a person (`docs/the-bot.md`, "The upload destination
  changed"). The key is cleared when the work ends. `gex bot status` does not show it. The format
  of `state.json` is still 1. Nothing else that the package stores changes.

- The bot keeps the group's storage copy of the sync's mirror and archive current. Two new keys of
  `[storage]` in `bot.toml`, `mirror_copy` and `mirror_copy_through`, go together; with neither, the
  bot keeps no copy. After each run that ended as done, the bot adds to the copy the files that the
  runs since the last copy fetched, renamed or archived (and the manifest of each archive), and checks them. It only adds and writes
  over, and never deletes or renames on the storage. The bot reads the moves that the runs made
  from the sync's store, also those of a run that ended as stopped. A file that two runs moved
  between two copies reaches the copy under its last name only. The copy holds the sync's lock
  shared while it works, so a `gex sync run` by hand must wait. A copy that fails once is tried again by the next firing; at the second
  failure in a row the bot asks for a person (`docs/the-bot.md`, "The storage copy of the mirror
  failed twice"). `gex bot status` shows how far the copy has come, and its `--json` has the new key
  `storage_copy`. Nothing that the package stores changes.
- `gex sync status --json` has two keys more, for a program that runs the sync with no one at the
  screen. `nzgd_wait_until` is the latest end, in UTC, of a wait of more than an hour that NZGD
  asked for: each wait counted from its stop, over every stop of a run or a verify since the last
  run that ended as done (over every stop, if none did), ended or not. A stop in the same second as the end of that run is read too, because its order
  against the end cannot be told. Until now a program worked
  that time out from the words of one stop, the last of the run or of the verify that has not
  ended, and three cases hid a wait that still held: a run begun after a verify stopped, a command
  given too early and cut off while it held back, and a run or a verify ended by hand
  (`--abandon`). The key keeps the wait in each until a run ends as done: such a run asked NZGD
  and was answered, so an older stop's wait no longer tells anything. Status reads no clock: the
  key gives the end also once it has passed, and a program compares it with its own clock.
  `nzgd_wait_unknown` is `true` where no clock can show the end of one such wait; a person then
  finds out from NZGD what is wrong and gives a run, and once a run has ended as done the key is
  false again. While the state is `working`, or `no_run_yet` with no store yet,
  `nzgd_wait_until` is `null` and `nzgd_wait_unknown` is false. The rules for a program that runs
  the sync now read these keys. `format` stays 1, since a key added does not change it. What
  stays: every other key and its value, the lines for a person (in the three cases they still
  name no wait), and what a run and a verify do. Nothing that is stored changes. The proof is by
  the tests on the made-up NZGD (`tests/sync/test_status.py`, `tests/sync/test_verify.py`).
- The bot, as it is built for the first release, in short. It asks for a person, with a page of
  `docs/the-bot.md` to read, in two more cases: a folder of the version's name was on the storage
  before the bot wrote anything there (a name that differs only in capitals counts as the same;
  it writes nothing into it, marks the build, and a person
  looks), and an error that the program does not expect (the note names the error's class only, and
  the same error goes on to the journal of the service). The first upload of a version and the
  take-up of one that is not yet up are one method: the bot looks first, saves that it began, and
  only then writes. The bot asks rclone to compare by hash, also for the note in
  `latest`; the storage and the disk need a hash in common. Before a later firing tries an upload
  again, the bot reads the staged files again and checks them against the SHA-256 sums that it saved.
  `gex bot resume` lets the next run that the bot gives go past
  the stops by count and by age, once (the key `one_run_allowed` of `gex bot status --json`).
  A run of the bot that leaves the state `next_run_ends_it` asks for a person. Nothing that the
  package stores changes.
- Three commands for the bot, the program that a timer starts once a week to run the sync and to
  build and put up a new version of the databases: `gex bot run` does one firing, `gex bot status`
  (with `--json`) says how the bot stands and writes nothing, and `gex bot resume` takes away the
  note `NEEDS_A_PERSON` after a person has looked. A firing asks `gex sync status` and gives
  `gex sync run` by the table of `geotech_extract/bot/decide.py`; after a run that ended as done it
  takes up a version that is not yet up, brings `latest` up to date, and, if a build is due, checks
  the code, builds, checks the build, keeps a copy of the registry of ids and puts the version up.
  When it cannot go on safely it writes the note, ends with status 1 and starts nothing again
  until `gex bot resume`. It never gives `--first-build`, `--allow-mass-retirement`,
  `--allow-large-plan` or `--abandon`, and only the sync run gets the API key. The README's new
  section "The bot: `gex bot`" lists the commands, their exit statuses, the files of the bot's
  folder and the keys of `gex bot status --json`. Nothing that is stored changes: no existing
  command, table or file is changed. The proof is by the tests on the made-up NZGD
  (`tests/bot/test_firing.py`, `tests/bot/test_cli_bot.py`).
- A page for the people who look after the bot, [The bot](docs/the-bot.md): what a firing does, how
  to see what it did, one section for each reason for which the bot stops, how to give it a new
  release, how to set it up on a machine and move it, and how to stop it. With it come the unit
  files of the service and the timer and a template of `bot.toml` (in `geotech_extract/resources/bot/`,
  and in the installed package), and a rehearsal on made-up data, `python -m tests.bot.rehearsal make`
  and `run`, which refuses any folder that `make` did not make. Rule 9 of `AGENTS.md` keeps a coding
  assistant from giving `gex bot run` or `gex bot resume` or touching the bot's folder. Nothing that is
  stored changes. The proof is by the tests (`tests/bot/test_units.py`, `tests/bot/test_rehearsal.py`).

## 1.0.0 (2026-12-16)

The first release.

### In brief

What a user of the databases must know. Each item is a short form of entries below, which give the
rule and its numbers. Changes of the commands, the sync and the code alone are left out of this
list; the second list, after it, is for the person who maintains the package.

- The databases have a new shape: `curated.db`, one row for each physical test, is the one to use;
  `as_extracted.db` holds every reading of every file; `site_context.db` the place names and model
  values. The old single database is gone: [Moving from the old
  database](docs/migrating-from-the-old-shape.md) says where each table went.
- A velocity profile or a dilatometer test that two records hold stands twice in `curated.db`;
  `reports/curation/not_merged.csv` lists each.
- Each record and test keeps its id from one build to the next; a dilatometer test has an id from
  50,000,001.
- A build id is longer: it now also holds the microseconds of the build's time and a random
  number, so that two builds do not share one. Compare the whole id. The ids of earlier builds, and
  every id of a record or a test, stay as they are.
- A value read beside a test is linked to the cell it came from (`finding`, `value_source`), and
  each decision of curation is a row of a table, such as `merged_test` and `rejected_test`.
- The shape is version 3 (`build_info.schema_version`): `gex curate`, `gex combine` and
  `geotech_extract.read` refuse a database of version 2, and the one file of the old layout.
- New tests: flat dilatometer tests (`dilatometer`) and measured velocity profiles
  (`velocity_profile`), each with its readings. A profile keeps its workbook's comment word for
  word (`test_comment`): for most crosshole tests it says whether the paths cross improved ground.
- A borehole record has one borehole: it takes each part from its AGS file before its PDF log.
- An SPT test has `n_value` and `refusal` beside what the file wrote. An `ISPT_MAIN` of 0 of a
  refused test is not stored, and two rows of an AGS file for a test at one depth are one test.
- The values beside a CPT trace are read by label and layout, not by a search for words: a cell
  that is not understood is reported, not guessed at.
- CPT traces are read by the exact names of their columns. A trace read from an AGS file says so
  (`cpt.trace_origin`). A placeholder for no measurement, such as -9999, is stored empty.
- PDF borehole logs: a row's depth is where it stands on its page, more tests are found, and each
  test and soil layer is stored once, not twice.
- Three more borehole records (NZGD's ids 177651, 177652 and 177653) have SPT tests, 89 in all,
  and soil layers: a newer version of the PDF library reads their logs, which the earlier one
  could not read. `curated.db` holds two of the three boreholes: the third has the readings of a
  borehole already there and is merged into it.
- A borehole's groundwater depth is read from more water readings of its AGS file; the earliest
  dated one is adopted. A borehole's layers (`soil_layer`, `density_layer`) are numbered by depth
  from 1.
- Records listed with latitude and longitude 0, those made since November 2024, are placed by their
  northing and easting, and so get place names and model values.
- Place names are written as the boundary files write them ("Hawkes Bay"), and a model value is
  that of the record's own place.
- Curation fills a sounding's missing values only from copies of the same sounding. It merges
  boreholes with the same readings only within 1 km, near-identical records only if their
  investigations ended within 90 days of each other.
- Vs30 estimates come from an optional step, `gex vs30`, into a file of their own: they are not
  part of the published databases.

What the person who maintains the package gains. Each item but the first is a short form of entries
under Added.

- Guides for a maintainer who writes Python now and then: a map of them (`docs/README.md`),
  Getting started, a recipe for each common task under `docs/tasks/`, the glossary, the pages on
  the methods under `docs/methods/`, and `AGENTS.md` for a coding assistant.
- A practice workspace of made-up records, `python -m tests.synthetic_workspace FOLDER`, and a
  practice sync, `python -m tests.sync.practice make FOLDER --state STATE`, to try each step and
  each recipe without the real data and without asking NZGD.
- `gex extract WORKSPACE --record ID --to FOLDER` extracts chosen records alone, in minutes, to
  try a change on them; `gex compare` says what differs between two extractions or two
  databases, and with `--no-values` prints no value taken from a file or a database.
- `gex sync status` says how the sync stands and what the next `gex sync run` will do. It asks
  NZGD nothing.

### Changed

- A build by an installed release names the release, where it named `unknown`. Where `gex` runs
  from a checkout (or from a copy made by `git archive`), the commit is found as before, and a
  checkout is never given a release, whatever its version says. Where `gex` runs as an installed
  release (its version has no `.dev`, no `+` and is not `0.0.0`, and its folder holds no
  `pyproject.toml`), `git_commit` is now `v` and the version, such as `v1.0.0`: the name of the
  release's tag in the repository, and a tag names a commit. A version such as `1.0.0rc1` is a
  release. A copy that is no release (a development version, or an unpacked source with no git)
  still gives `unknown`. What changes in what is stored, for a build by an installed release only:
  `git_commit` in `build_info`, `curation_run`, `vs30_run` and each statement of a step, and the
  last part of `build_info.build_id`, which is the whole of `v1.0.0` (it was `unknown`; for a
  hash it stays the first seven characters). `package_version` is stored as before and is exact
  for an installed release. A release and a hash, or two releases of two versions, are other
  code, as two hashes are. Nothing changes for a build from a checkout, but the lines of the data
  dictionary that describe `git_commit` (in `build_info`, `curation_run` and `vs30_run`, and the
  `build_info` of `vs30_estimates.db`): each now says what `v` and a version means. No table,
  column or schema version changes. Why: a copy that was installed from a release has no git to
  ask, and `unknown` said nothing of its code.
- A build id is longer, so that two builds do not share one. It was the time of the build to the
  second and the first seven characters of the commit (`2026-12-10T01:38:36Z-2864cb9`, 28
  characters).
  It now holds, between the two, the six digits of that time's microseconds and eight random
  hexadecimal digits (`2026-12-13T01:02:03Z-123456a1b2c3d4-2864cb9`, 43 characters). Why:
  `geotech_extract.read` and `gex combine` take two databases with one build id for the databases
  of one build. Two builds in two workspaces whose `gex build-db` read the clock in the same
  second, with the same code, had one id. Where the package is installed without git the commit is
  `unknown`, so there the same second alone was enough. The curated database of one such build
  could then be opened, or combined, with the site context of the other, without a word. No such
  pair of builds is known. What changes in what is stored: `build_info.build_id` in every database
  of a new build, and the columns that name a build (`first_build_id` and `last_build_id` of
  `id_registry`, `curated_build_id` and `site_context_build_id` of `vs30_run`, and
  `build_info.catalog` of the file of Vs30 estimates). Nothing else changes: `built_at` stays to
  the second, the ids of earlier builds stay as they are, in the registry of ids too, and no id
  of a record or a test changes. The registry of ids still reads the later of two builds from
  their ids as text: the time comes first in both forms. Two builds stamped in the same
  microsecond with the same commit still get one id once in 4,294,967,296 times. Found by an
  outside review. The proof: the steps after the extraction (`gex build-db`, `gex curate`,
  `gex summary`, `gex vs30`) were run with the change, from the extraction results of the build of
  10 December 2026 and with a copy of the registry of ids. Against the build of record of 11
  December 2026, the 56 other tables of the four databases are equal row for row (148,625,211
  rows), and the tables that record a build differ only in the columns that name it or say when
  and by which code it was made. The five reports of curation and `reports/record_summary.csv`
  are equal byte for byte. The copy of the registry holds its 166,057 ids, none added and none
  gone, each with the build that gave it: the 165,932 ids that the build holds name it as their
  last build, in the new form, and the 125 ids let go before keep theirs. The four databases
  hold one build id, of 43 characters.
- `gex sync run` and `gex sync verify` now ask a file only of a host of the form of Azure Blob
  Storage's standard address, `<account>.blob.core.windows.net`, with port 443 or none, and stop
  at a link to another host, or to another port of such a host, before any request to it. A link
  that cannot be asked for at all (not `https`, no plain host), or that names the API's own host,
  is as before the failure of that file alone: it is passed by, and the run goes on. The stop is
  a plain `SyncStop`: the run
  is left unfinished, its words name the host only, and every next call stops at the same link
  until a person mends the cause (`docs/tasks/adapt-to-an-api-change.md` says how). Before, the
  sync asked any plain host that was not the API's own, so a wrong or hostile answer of the API
  could send this computer to any host. On 12 December 2026 the 159 links of the files of 109
  records, of all 35 record types, named one host, of this form. Any storage account of Azure
  fits the form, so it limits where a request goes; it does not prove that a file is NZGD's.
  Nothing stored changes.
- When `gex build-db` refuses results because some stages must be extracted again, it now names
  each cause on a line of its own. The command that cures them all stands on the last line. Before,
  it gave one long sentence. The words of each cause are as before. But the cause "other settings"
  now has a line for each stage, with its own settings, and the command is no longer in that
  line. Nothing stored changes.
- The data dictionary of each database names two commits of the package
  by their times alone, where it named them by their ids too: in what it
  says of `git_commit` in `build_info`, `curation_run` and `vs30_run`, the
  words `from commit <id> (2026-12-04T21:31Z) on` are now `since its commit
  of 2026-12-04T21:31Z`, and likewise for the commit of 2026-12-04T21:50Z.
  The id of a commit does not outlive a history that is rewritten (the
  next entry); its time does. Nothing else that a database holds changes:
  a database built with this version differs from one built before it in
  these descriptions, and in what records the build.
- The history of this repository was rewritten on 11 December 2026, before
  it was first shared, to take personal details out of old versions of
  test files. Every commit but the first few got a new id; no file of the
  newest commit changed. The commits that the guides and the comments
  cite are given by their new ids. Four builds had given ids before that
  day, and their build ids keep the old commit for good:
  [the page on ids](docs/methods/the-ids.md#four-builds-named-with-a-commit-that-the-repository-no-longer-holds)
  gives the commit that took the place of each. A database built before
  that day names an old commit in `git_commit`.
- What commands print. Each line below is a message whose words changed,
  or a line added; no check, limit or exit status changed. These words are
  printed. The sync also keeps some of them: the words of a stop of
  `gex sync run` (below: the stops at fetch and at apply that say "fix",
  and the stop at a plan) go into the head of that run's `report.txt`,
  into its `run.log`, and into its event `stopped` in the sync's store;
  the warning of a stop goes into `run.log` too. The others are printed
  only. `gex sync status` shows the first sentence of a stop after `Why:`,
  and the few words that it looks for in them did not change. No result,
  built database or statement holds any of them.
  - `gex sync status` and the stops of `gex sync run` say "fix", as the
    guides do, where they said "mend": `until a person fixes the cause`
    (`Next:`), `read the report, fix what its stop names` (`Do:`), `Its
    owner fixes it: chmod -R g-w,o-w <folder>`, `a person must fix the
    folder before it can go on`, `a person must fix its folder before the
    run can go on`, `fix the folders and give gex sync run again` and
    `until a person fixes it`.
  - `gex index` says what it counted in the words of the glossary. `Records
    given place names in the location assignments
    (location_assignments.csv.gz): <n>` was `Newly classified IDs appended
    to sidecar: <n>`; under it come `NZGD's ids:`, `of which had the place
    names unclassified before:` and `of which have the place names
    unclassified (no place, or outside the boundary files):`. `Records not
    in the record index before (<n>):` was `IDs added since previous
    index`; `Columns of the catalog whose values changed since the record
    index before (column: NZGD's ids):` was `Catalog-column changes since
    previous index`; `Records with no value of each model (no place, or a
    place outside the model's map):` was `NaN model-value counts:`.
  - The three refusals of `gex index` say what is wrong and what to do:
    `the catalog <path> lists <n> records more than once` (was `catalog has
    duplicate nzgd_id values`), `the catalog lacks <n> records of the record
    index that is there now`, with `Check root, or investigation_catalog,
    in config.toml` (was `previously indexed nzgd_id values would disappear
    (preservation invariant violated)`), and `the place names of a record in
    the location assignments would change`, a fault of the code (was
    `append-only violation: an existing sidecar row changed`). Each says
    what was not written (`none was written`, `the new one was not
    written`, `neither file was written`) and whom to tell. Then every
    refusal of `gex index` that comes while it makes the record index ends
    `Any statement of an earlier record index was removed: run gex index
    again when this is fixed, before gex extract.`, and, with
    `--new-location-assignments`, `This run began the location assignments
    at <path>, which hold no record: move that file away before you give
    gex index again with --new-location-assignments.` They had said
    `nothing was written`, which was false: the step removes the statement
    of the record index first, and the option begins the file of location
    assignments.
  - A PDF log that the borehole stage of `gex extract` cannot read gives
    the warning `record <n>: a PDF log could not be read (<why>); the report
    of the pages, pdf_pages.csv, names the file`. It was `Failed to
    data_extraction <the whole path of the file>: <why>`. A file's name can
    hold a person's name or an address, and the warning goes to the screen
    (standard error) and, with the run recipe's command, into
    `logs/extract.log`, so it names neither the path nor the name: where
    the words of the error give either, they say `the file`, and an error
    of the system that names the file gives only its own words, such as
    `No such file or directory`, since it writes a name with a quote, a
    backslash, a tab or a byte that is not UTF-8 in another form. The note
    in `pdf_pages.csv` is as before.
  - Five more warnings of the borehole stage of `gex extract` name the
    record and no longer the file, for the same reason. `No diameter data
    found in <path>` is now `Record <n>: its AGS file gives no diameter of
    the record's hole (no HDIA_DIAM that is a number other than 0)`, and
    `No casing diameter data found in <path>` is `Record <n>: its AGS file
    gives no casing diameter of the record's hole (no CDIA_DIAM that is a
    number other than 0)`. `Could not read the water readings of <path>:
    <why>` is `Record <n>: the water readings of its AGS file could not be
    read (<why>); the record gets no groundwater depth from it`, where
    `<why>` says `the file` for the path or the name. `AGS file not mined:
    <name> (record <n> is mined from <name>)`, one for each file, is one
    warning for the record: `record <n>: AGS files of the record that are
    not mined, since a record is mined from one alone: <count>; the
    extraction status, all_spt_ags_extraction_status.csv, names the one
    that is`. `PDF file not stored: <name> holds readings or soil layers
    that the report of borehole <n>, from <name>, does not`, one for each
    file, is one warning for the record: `record <n>: PDF logs of the
    record that are not stored, though each holds readings or soil layers
    that its stored report does not: <count>; the report of the pages,
    pdf_pages.csv, names its PDF files`. Three warnings of the same stage
    still name the path of the AGS file, since the function that gives
    each does not know the record: `The group <group> of <path> is not
    read: <why>`, `Efficiency of <n> per cent in <path> is outside <low> to
    <high> and is not stored` and `Could not extract efficiency from
    <path>: <why>`. A fourth, `Record <n>: its AGS file could not be
    mined (<error>)`, names the record, but the words of the error can
    hold the path of the file, and they are shown as the error gives them.
    The run recipe's search of the log of `gex extract` leaves out the new
    words of the diameter.
  - The refusal of `gex build-db` of a velocity profile without all its
    readings ends `velocity_columns.csv and velocity_measurements.csv are
    not of one run: run gex extract --only velocity again.`, as the same
    refusal of a dilatometer test ends with what to run.
  - The refusal of `gex build-db` where a database is there and no registry
    of ids says first `Stop, and tell the person who looks after the data:
    the registry is lost, or the configuration names the wrong place`, and
    where to read; then how the registry is made again, which ends `:
    gex restore-registry <workspace>`. It and the refusal of a registry
    behind its database no longer name the Python function
    `geotech_extract.db.registry.Registry.restore`, nor say twice how the
    registry is made again.
  - `gex restore-registry`, in a workspace with no as-extracted database,
    said `the as-extracted database not found at <path>; run gex build-db
    first`, which leads to the option that begins a new registry. It now
    says `there is no as-extracted database at <path> to make the registry
    from`, asks for the workspace of the last build made with the registry,
    and says not to run `gex build-db` there first. A folder at the place of
    the database now gives these words too, where it gave a traceback of
    SQLite (`disk I/O error`). Its line of success,
    `<path>: made again from as_extracted.db`, now goes on `, the database
    of build <build id>, with its <n> ids`, and says that the ids of any
    later build made with the registry are not in it.
  - `gex build-db` prints, after its two lines, a third:
    `<path>: the registry of ids that this build numbered with, which holds
    <n> ids after this build`.
  - The refusal `no registry of ids is at <path>` of `gex build-db` said
    `Unless this is the first build that gives ids with this registry, stop
    and tell ...`, which a person whose registry is lost could take for
    their case. It now says `If a registry was ever made for these data,
    stop and tell ...`. The help of `--first-build` now gives that one
    condition: `Give it only where no registry was ever made for these
    data`.
  - The same refusal ends with where the option `--first-build` is right,
    and the help of `--first-build` says it too: both now name, beside the
    practice workspace and a new set of data, `the first build of part of
    NZGD with a new registry of its own, set under id_registry before it`,
    as the run recipe's box allows, and add `never a copy of the shared
    registry`: in a workspace of your own whose copy of the shared
    registry was not made, the option would give every test a new id. The
    recipe of a workspace of your own has an entry for that refusal.
  - The stop of `gex sync run` at a plan that trips a safeguard named the
    option `--allow-large-plan` before any advice to read. After `Nothing
    was fetched or moved.` it now says, in this order: read the plan and
    its report, with section 2 of the recover recipe; check `types` in
    `config.toml` against the lines under `Types:` of `gex sync status`,
    and `root`, and do not carry the plan out if either is
    wrong; the other ways on: `--abandon`, with `It is right when the
    listing may be wrong`, and that it is not needed once `types` is fixed,
    and `--plan-only`, after which `--allow-large-plan would no longer be
    taken`; and last,
    `Only if every action of the plan is right, give gex sync run
    --allow-large-plan until <time> ...`. Its first sentence, which
    `gex sync status` shows after `Why:`, is the same. In the warning of a
    stop on standard error and in `run.log`, words that end with a full
    stop are now followed by `It is left unfinished, ...`, not by
    `.; it is left unfinished, ...`.
  - The head of a run's `report.txt` no longer breaks `ended as done`,
    `is under way at phase <phase>` or `stopped in phase <phase>` over two
    lines, so that a search for them, as the recover recipe asks, finds
    them. The words are the same.
- Some words that `gex` prints are plainer, and no longer ask for what
  the guides forbid. These words are printed only: no result, database,
  statement or log holds them. `gex restore-registry`, where a registry of
  ids is already there, now says `a registry of ids is already at <path>;
  a registry is never written over`, and then: where `gex build-db` said
  that the registry is behind the database, read that entry of the run
  recipe first; else there is nothing to make again. Before, it said to
  move the registry away first, which no one may do by hand unless a
  recipe says so. The help of `--first-build` of `gex build-db`, and the
  refusal of a build with no registry, now say that the option is for the first build
  that gives ids with the registry the configuration names (no registry
  was ever made for these data), not for "the first build ever": a build
  of part of NZGD with a registry of its own takes it too. The help adds:
  never give it only because a build said that no registry is there, for
  the registry may be lost, or the configuration may name the wrong place.
  The progress bar of each stage of `gex extract` begins with the name of
  its stage (`cpt`, `spt (AGS files)`, `spt (PDF logs)`, `velocity`,
  `dilatometer`), so that the last lines of a log say which stage is
  running. The refusal of a build where
  no registry of ids is (`no registry of ids is at <path>`) no longer says
  to put the registry of the last build there, which invites a copy of an
  older registry: unless the build is the first with that registry, it
  says to stop and tell the person who looks after the data, and names the
  section "The registry of ids is missing" of the run recipe. It then
  names `gex restore-registry <workspace of the last build>`, as the
  recipe does (the workspace of the build has no database to make the
  registry from), and last `gex build-db <workspace> --first-build`, only
  where no registry was ever made for these data. Most commands that a
  refusal of `gex build-db` names now carry `<workspace>`, where the
  workspace goes: for example `gex extract <workspace> --only cpt`,
  `gex restore-registry <workspace>` or `gex build-db <workspace>
  --allow-mass-retirement`. Those that `gex extract` also prints (such as
  `gex index`), and those of the loaders (such as `gex extract --only
  velocity`), keep the bare command. The refusal of
  `gex index --new-location-assignments` where location assignments are
  already there no longer ends `or move that file away to start afresh.`,
  which asked a person to move away the file that the next build needs. It
  now ends `Leave the option out to keep them. Start afresh only if the
  assignments of the last build are lost
  (docs/tasks/run-a-sync-and-a-build.md).` Its neighbour, the refusal of
  `gex index` where no location assignments are there, still offers
  `--new-location-assignments`, and now ends `but only for data that has
  no build yet, or if the assignments of the last build are lost
  (docs/tasks/run-a-sync-and-a-build.md).` The help of
  `--new-location-assignments` says so too: `Only for data that has no
  build yet, or if the location assignments of the last build are lost:
  otherwise copy location_assignments.csv.gz of the last build into the
  workspace.` It said `Needed for the first build in a workspace that was
  not given the assignments of an earlier one`, as if the option and a
  copy were equal choices. The help of `--allow-mass-retirement` of
  `gex build-db` now ends `It is right only when those tests have truly
  left the source.`, and that of `--allow-large-plan` of `gex sync run`
  says `It is right only once a person has read every action of the
  plan, in its plan.tsv.` The second no longer says `raise
  max_records_gone to have them asked`, since a limit is changed only
  with the word of the person responsible: it says that the flag does not
  let such a run through, and names the recover recipe.
- `gex build-db` and `gex restore-registry` refuse at once, before any
  work, in one line, a registry of ids that this account cannot write: the
  registry, its folder, its lock or the folder of its lock's notes, of
  those that are there. The line names it, and the way out. For the shared
  registry (under `root`, or named by `id_registry` outside the workspace),
  the account that runs the shared builds must own it, and the words of
  `gex build-db` add that a researcher numbers with a copy of the registry
  in a workspace of their own, named by `id_registry`. For a workspace's
  own registry, the command is run as the account that owns it. Before, the
  build ended with the lock's `[Errno 13] Permission denied`, or, with a
  writable lock, after the whole build (about 15 minutes on the real data)
  with a traceback at the registry's commit. The owner's build is as
  before.
- `gex index` and `gex extract` no longer leave `sync.sqlite-wal` and
  `sync.sqlite-shm` beside the store of a sync they read: they open it as
  `gex sync status` does, `immutable` where no log with changes is beside
  it. They hold the sync's lock shared while they read it, so no sync
  writes it meanwhile. Where a command cut off left changes beside the
  store that they cannot take in, they refuse in one line that says so and
  that the next `gex sync run` takes them in; before, they said only that
  the store `cannot be read (attempt to write a readonly database)`.
- A column name listed for two quantities in `column_name_combinations` is
  refused when the settings are read, before any record is read: `gex
  extract` stops with `Error: parameters.cpt.column_name_combinations:
  "depth" is listed for the depth and "Depth" for the pore pressure, and
  the package compares both as 'depth'; list the name for one quantity
  only`, and the results stay as they were. The line gives the two names as
  they are written, so that a search of the settings for each, with its
  quotes, finds it. This holds for every stage that `gex extract` runs, also
  with `--only`. Before, the extraction ran to its end, every CPT record
  with a data file failed with one row of the category `error`, whose
  details gave the `ValueError` with the name as compared and the codes of
  the two quantities, and nothing was printed. The rule is the same as before
  (`geotech_extract/cpt/names.py::lexicon`); the package's own list passes
  it.
- A few cells of a depth in an AGS borehole file are read otherwise, each
  now as the result of the record reads a depth (a figure, with nothing but
  spaces around it), and the status of each file
  (`results/spt/ags_warnings/all_spt_ags_extraction_status.csv`) says what
  its result holds:
  - A depth with one of the ASCII control characters `\x1c` to `\x1f` at an
    edge (`6\x1c`) is no depth. A test so written was stored without a depth
    before too, but the rows a file writes for one test were compared at the
    figure before the character: beside a row at 6 m that stated the same,
    the second of the two in the file was left out as a repeat and counted
    in `repeated_spt_rows_left_out` (the test stored had no depth where the
    row so written came first), and of a whole row so written and its
    remnant at 6 m, the whole row was kept, without a depth, and the remnant
    left out (a file with nothing else was then refused for no meaningful
    data). Now such a test is in no place: both are stored, the one without
    a depth (which the database leaves out and counts), and none is counted
    as a repeat. In `GEOL_TOP` such a figure gave the layer's terms of
    density that top, and in `GEOL_BASE` that bottom, where the soil layer
    of the same row already had none: now those terms are not stored, and
    the bottom is none.
  - A test depth whose figure is followed by a NUL (`6.00\x00`) is no depth,
    as the result stored it before; `extracted_spt_measurements` said that
    it was SPT data, and now does not.
  - A `GEOL_TOP` too large for a number (`1e999`) gives no term of density,
    as the result stored it before; `extracted_density_measurements` said
    that the file gave density data, and now does not.
  - The flags now always say what the result holds:
    `extracted_spt_measurements` a test with a depth,
    `extracted_soil_measurements` a layer with a soil type, and
    `extracted_density_measurements` a term of density. So they do too for
    the other cells whose flag said otherwise, each read into the result as
    before: a test depth of `inf` or `Infinity` in any case or sign (no
    depth: the flag was 1, now 0); a figure with a space that is not ASCII
    at an end (a no-break space), digits that are not ASCII, or digits
    joined by underscores (a depth: the flag was 0, now 1); and a `GEOL_TOP`
    of `nan` or `inf` (no term: the flag was 1, now 0). Where the flag that
    changes was the only one of a file (among the SPT, soil and density data
    and the hammer efficiency), the file is now refused for no meaningful
    data where it was mined, or mined where it was refused, and loses or
    gains its result and its rows of the matching log, the water readings
    and the increments (the row of a refused file in the status is all
    zeros).
  - The borehole stage over the whole source of December 2026 (the mirror of
    the sync run of 2 and 3 December) writes the same 25,114 files under
    `results/spt` as before, byte for byte: no file there is read otherwise.
- `gex extract` extracts the CPT traces and the CPT supplemental values as
  one stage, `cpt`, where they were two kinds, `cpt-traces` and
  `cpt-supplemental`. The kinds are `cpt`, `spt`, `velocity` and
  `dilatometer`: `--only cpt` runs the stage, and `--only cpt-traces` or
  `--only cpt-supplemental` is refused as any unknown kind is. The stage
  reads each workbook and text file of a CPT record once, where the two
  kinds read each twice, under one progress bar: on 7,776 CPT records of
  the source data, with four workers, it took 332 s where the two kinds
  took 550. What it writes under `results/` is what the two kinds wrote,
  to the byte, under the same names. It states what its results were made
  from in one statement, `results/statements/cpt.json`, which holds what
  the statement of every stage holds (the two kinds' statements were
  `cpt-traces.json` and `cpt-supplemental.json`, and the second held the
  SHA-256 of the report of the CPT sheets it read); a stage that stops
  states nothing. `gex build-db` asks for that statement where it asked
  for the two, so a workspace extracted by an earlier version is refused,
  for want of the statement of the stage `cpt`, until
  `gex extract --only cpt` is run; the two old statements are left where
  they are, and nothing reads them. `gex build-db` no longer checks the
  supplemental values against the report of the CPT sheets, and so no
  longer gives the refusal "the CPT supplemental values were made from
  another report of the CPT sheets": one run of the stage writes both, so
  they cannot be of different runs. For that reason, do not run a version
  of `gex` from before this change (`gex extract --only cpt-traces`) on a
  workspace this version extracted: the build would take its report beside
  this version's values without a word. Every message that named one of the
  two kinds names `cpt`. The warnings the workbook libraries give while
  they read a file, and the warning on the types of the record index's
  columns, are printed once where they were printed twice.
- Every PDF file of a borehole record is mined. Where a record's folder had
  a PDF named in the form the old site gave its files
  (`<letters>_<id>_Raw|Rep<n>.pdf`), only the files so named were mined.
  That served a mirror that held most reports twice, under that name and
  under the name they were uploaded with. A mirror that holds each file NZGD
  lists once, under NZGD's own name, has the parts of some logs under names
  of both forms, and the rule dropped a part: on such a mirror record 21106
  lost two SPT tests and four soil layers, and records 13571, 15333, 15335,
  19145 and 19146 the deeper parts of their logs (three of them their
  hammer efficiency). The form of a name now tells nothing; the reader of
  the logs decides what is stored, as it did for every record without such
  a name. It tells logs apart only within one file: of the logs of a file
  it takes the only one with soil descriptions, else the only one that
  prints the borehole's name, else the only one that fits the depth at
  which the borehole ends, else the largest if the others are copies of it
  (or if they alone print the name), and else none. A file that holds one
  log is taken whatever borehole it belongs to: nothing checks a single
  log. Of several files the largest report is stored, and a file is added
  to it only as a further part of a log split over several files. It is
  assumed that a record's folder holds each file NZGD lists for it once, as
  `gex sync` keeps a mirror; where a folder holds a report twice under two
  names, both are mined and the rule for the same log twice decides.
- Of two PDF reports of a borehole that hold as many SPT tests and soil
  layers, the one stored is the first by file name with the numbers in the
  names read as numbers. NZGD names many files by the number the old site
  gave each document, and the old site put a record's documents in the
  order of those numbers; letter by letter they come in another order.
  Record 47834, named for boreholes BH 1 and BH 2, holds a log of each, of
  one size: its report was read from BH 1 while the files bore the old
  site's names, would have been read from BH 2 under NZGD's names, and is
  read from BH 1 again.
- An unknown key under `[source]` in `config.toml` is now refused, with the
  known ones listed: `name`, `root`, `types`, `files_dir`,
  `investigation_catalog`, `id_registry` and `sync` (a table of
  `max_archived_files`, `max_records_gone` and `max_fetched_files`).
- A workspace whose `[source]` sets `root` finds under it what it does not
  name: its files in the source's mirror, `<root>/<name>/mirror`
  (`files_dir`), its catalog in `<root>/<name>/state/investigation_catalog.csv.gz`
  (`investigation_catalog`), and its registry of ids in
  `<root>/<name>/state/id_registry.db` (`id_registry`, a new setting): the
  one registry of the source, which every build of it shares. A build
  workspace then needs only `name` and `root` under `[source]` (`types` is
  read by `gex sync` alone). A build of only a part of the source names a
  registry of its own in `id_registry`: in the shared one it would be
  refused for retiring the ids of the rest. A workspace without `root`
  keeps its registry in its own `state/`, as before. While a workspace's
  own `state/id_registry.db` is there and another registry is in use (a
  workspace that set `root` before this version, or names `id_registry`),
  every `gex build-db` is refused, with or without `--first-build` and
  whether or not a registry is at the place in use, until that registry is
  moved by hand: to the place in use for its ids to go on, or out of
  `state/` if the registry there is the one to number with. Nothing copies
  or moves a registry, and nothing is numbered afresh or with another
  registry. A place of the registry that holds a folder, or a file that is
  not a registry, is refused in one line that names the setting and the
  path, and nothing is written.
- `gex build-db` and `gex restore-registry` hold the registry of ids they
  use alone, whatever it is and however it is named (the workspace's own
  too), by the lock beside it: the file of its name with `.lock`
  (`state/id_registry.lock` beside `state/id_registry.db`). They hold it
  from before they read its rows until they have written it. Another
  command is refused in one line that names the holder, and writes nothing
  (one refused for what needs no lock is refused before it, in its own
  words);
  so are two workspaces that reach one registry, through a root, by naming
  it, or keeping it in their own `state/`. A build refused for what needs
  no lock (no registry without `--first-build`, one with it, a place that
  holds no registry, the workspace's own registry passed by) makes nothing,
  not the lock nor its folder.
- The configuration refuses a string that holds a signed link (a `sig=`
  parameter) in any written form: percent-encoded once or more, with JSON
  escapes, quoted, or after `&amp;`.
- `gex extract` holds the source's lock shared while it reads a sync's
  mirror: the mirror under `source.root` (by default or named in
  `files_dir`), or any folder named `mirror` with a `state/lock` beside it,
  whatever `root`, the source's name and `files_dir` say; so that
  `gex sync` cannot change the mirror under it; it is refused while a sync
  holds the lock, and while a `gex sync run` or `gex sync baseline` of that
  mirror is unfinished at its apply or its catalog (the mirror half
  applied), reading the sync's store only. `gex restore-registry` is
  refused, as `gex build-db` is, while the workspace's own registry is
  passed by, and names the registry it made by its full path. The workers
  of a stage end at once on a hangup, as on SIGTERM, unless it was ignored
  when they were made. A workspace whose files are
  elsewhere than a sync's mirror takes no lock, `root` set or not.
- The package needs a POSIX system (Linux or macOS): its locks are `fcntl`
  locks, and it moves files by hard links. It is built and tested for one
  Linux machine and a local filesystem.

- **The database has a new shape, and the old one is gone.** Three files
  take the place of the main database and its deduplicated copy:
  `curated.db` with one row for each physical test (a sounding, a borehole,
  a velocity profile), `as_extracted.db` with every reading of every file
  under the same ids, and `site_context.db` with the place names and model
  values of the records. Ids are kept from one build to the next by a
  registry (`state/id_registry.db`); a value that was read beside a test
  is linked to the cell it was read from (`finding`, `value_source`); every decision of
  curation is a row of a table (`merged_record`, `merged_test`,
  `rejected_test`, `rejected_record`, `emptied_channel`); each file
  describes itself (`data_dictionary`, `vocabulary`, `build_info`). The
  package can no longer write the old tables.
  [docs/migrating-from-the-old-shape.md](docs/migrating-from-the-old-shape.md)
  says where each old table went and how the usual queries look now.
- The commands of a build are `gex index`, `extract`, `build-db`, `curate`,
  `combine`, `summary` and `restore-registry`. `gex dedup` is gone. The
  first build of a workspace is `gex build-db --first-build`.
- `parameters.dedup` is `parameters.curation`, with only what curation
  reads (`quality_filter`, `identical.same_borehole`, `near_identical`,
  `calibration`). A configuration that still has `parameters.dedup` is
  refused with what to change.
- The summary is `reports/record_summary.csv`, with the column names of the
  new database: `availability` (`has data`, `merged`, `rejected`, `no
  data`) and `source_status` (`listed`, `no longer listed`) for every
  record of the catalog; the level of a borehole in a column of its own;
  the depths of a record over all its soundings; place names and model
  values for the records the databases hold.
- A borehole record has one borehole. The AGS file and the PDF log of a
  record are two readings of it: the borehole takes each part (tests, soil
  layers, density terms, groundwater level, hammer efficiency, diameters)
  from the first reading that has it, the AGS file before the PDF. What a
  copy states and the standing test lacks is kept when two records are
  merged.
- An SPT test has `n_value` and `refusal` beside what the file wrote. The
  count is the blows of a complete main drive where the file gives its
  increments, else the file's total; a total of 50 or more with no word of
  refusal is kept as written.
- Place names are kept as the boundary files write them ("Hawkes Bay",
  "Arthur's Pass", "Christchurch City, Selwyn District"). They were written
  with an underscore for every space, apostrophe, comma and slash.
- A model value is that of the record's own place. The deduplication used
  to fill a value that a record lacked from a record merged into it.
- The borehole stage writes one result file for each report
  (`results/spt/records/`) and no SQLite stores.

- The values beside a CPT trace (the groundwater level, the predrill depth,
  the area ratio of the cone and the reason the sounding ended) are read by
  label and layout, in place of the search for words. The search looked for
  a word such as "water" or "predrill" anywhere in a sheet, took a number
  near it and judged the candidates by their size. The reader takes a value
  only where it stands with a label that is listed for it, in the place
  that goes with the label, and says of each value what kind of figure it
  is; a cell it does not understand is reported, not guessed at. What
  changes, counted in sheets of the 55,894 CPT records against the last run
  of the search over them:
  - Groundwater level: 15,617 sheets hold one, 27,187 before; 15,210 hold
    the same level and 93 another (82 of them give a dipped level and a
    derived one, and now hold the dipped one). 11,884 no longer hold one:
    7,175 held a 0 (what a logging program leaves in its field, or a 0
    that no cell of origin says was measured); 2,016 the depth at which
    the hole had collapsed; 2,025 a level that their sheet calls estimated
    (2,001) or assumed (24), which is now stored as that; 312 a number
    beside words that say no water was met; 186 the depth of the test,
    written in the level's field of a logger's text file (it lies at the
    end of a trace of the same file, within 5% above it, or below it);
    123 a number from other text or under a label that is not read, such
    as the water table given to an analysis; 29 a number where the sheet
    gives no level (a field left at
    0 or at 30, 60 or 100 m, `n/a`); and 18 a value that is refused
    (the differing values of several soundings in rows or side by side 9,
    a negative depth 4, an origin that is not understood 3, more than
    100 m 2). 314 sheets gain a level, 145 of them from a remark.
  - An assumed or estimated level is no longer stored as the groundwater
    level. It has columns of its own, `cptreport.assumed_gwl_m` and
    `assumed_gwl_method_id`; `extracted_gwl_m` holds only levels that were
    measured, derived or stated, and `gwl_method_id` says which. 9,604
    sheets hold an assumed or estimated level; the search stored 8,367
    such levels as groundwater levels. 7,529 are the same. 838 are gone:
    677 were a 0, which is not read; 119 were a number from other text
    (most from the sentence, printed on some sheets, that a level is
    "measured after testing, or estimated in the office"); 32 stand beside
    words that say no water was met; 10 were the depth of a collapse.
    2,075 are new: 2,002 estimated levels, which a cell of origin calls
    estimated and which were stored before without a method, and 73
    assumed ones (48 the level a logging program was given for its line of
    hydrostatic pressure, 24 that a cell of origin calls assumed, 1 other).
  - The depth at which a hole had collapsed is stored in the new column
    `cptreport.collapse_depth_m` (3,083 sheets).
  - Predrill depth: 44,310 sheets, 38,023 before; 37,723 the same and 28
    another. 6,559 gain one, 6,101 of them under the labels of one logging
    program (`prehole depth`), read in centimetres where the sheet says
    so. 272 lose theirs: 142 stand with the differing depths of several
    soundings (123 in rows under one label, 19 side by side); 96 were a
    number from other text (44 of them the depth of the test); 23 are of
    more than 5 m and reach the end of the trace of their file; 11 were
    `n/a`, a default of a program or a negative depth.
  - Area ratio: 22,623 sheets, 22,407 before; 22,255 the same. 135 held the
    area ratio of the sleeve and now hold the cone's, and 233 gain one, 231
    of them from the factor a logging program states. 17 lose theirs (12
    in rows of several soundings, 5 a number from other text).
  - Reason the sounding ended: 20,360 sheets, 12,934 before. The reason is
    stored as it is written (the new column
    `cptreport.termination_reason_as_written`) and in one of ten classes,
    where there were two (`refusal`, `target_depth`): `target depth`, `tip
    resistance`, `total load or thrust`, `sleeve friction`, `inclination`,
    `anchor or reaction`, `rods`, `refusal` (the limit is not named),
    `other` and `target depth not reached`. 12,384 sheets say the same as
    before in terms of the two classes, and 7,542 gain a reason. 258 sheets
    that were stored as refusals are now `target depth`, most of them for a
    `Yes` beside `Target Depth`; 159 with a `No` beside it were stored as
    refusals and are now `target depth not reached`; 17 others change
    class. 116 lose theirs: the word was found in a text that does not say
    why the sounding ended.
  - The rows of `cptgroundwaterlevelmethod` are now `assumed` (1),
    `derived` (3), `estimated` (5), `measured` (6) and `stated` (7). The
    methods `collapsed` (2) and `dipper` (4) are no longer given: a level
    that was dipped is `measured`, and the depth of a collapse is not a
    level. `stated` is a level under a plain label; before, most levels
    had no method. `terminationreason` holds the ten classes; `refusal`
    keeps the number 1 and `target depth` (before `target_depth`) the
    number 2.
  - A value is refused, and reported with the reason, where it cannot be
    what its label says: more than 100 m deep; one of two differing values
    side by side or in rows; a level under `Waterlevel:` of a logger's
    text file that is not less than 95% of the end of a trace of its file
    (that field often holds the depth of the test); a predrill of more
    than 5 m that is not less than 95% of the end of the deepest trace of
    its file; a level whose cell of origin is not understood. A predrill
    of 5 m or less is read whatever the trace, with a note where it
    reaches 95% of that end.
  - One value of each kind is chosen for a sheet, and for a record, by a
    stated rule: by the kind of the value, then from the files the trace
    was read from, then the value most files agree on. Records with a
    value: groundwater level 15,482 (26,825 before, assumed levels not
    counted), assumed or estimated level 9,544 (8,343), collapse depth
    3,071 (none), predrill depth 38,028 (34,500), area ratio 20,980
    (20,756), reason 19,962 (12,645).
  - `results/supplemental_values/` holds three new reports beside
    `cpt_supplemental_values.csv`: `supplemental_findings.csv` (every
    finding, with its kind, its label and the cell as written),
    `supplemental_values.csv` (the values chosen for each record) and
    `supplemental_unread.csv` (the cells that hold a word of these values
    and were not read). `all_potential_cpt_supplemental_values.csv` is no
    longer written. `cpt_supplemental_values.csv` has a row only for a
    sheet that gives a value, and four more columns; a sheet that gives
    neither a trace nor a value has no CPT report in the database.
  - `gex extract --only cpt-supplemental` needs the `cpt_sheets.csv` that
    the CPT stage wrote in the same workspace.
  - Outputs and settings of an earlier version are refused, with a message
    that says what to do. `gex build-db` stops on a
    `cpt_supplemental_values.csv` written by an earlier version: run `gex
    extract --only cpt-supplemental` again. `gex dedup` and `gex summary`
    stop on a database built by an earlier version (its table of the kinds
    of groundwater level has no `stated`, or its CPT reports lack the new
    columns): run `gex extract --only cpt-supplemental` and `gex build-db`
    again. A `config.toml` that sets
    `parameters.supplemental` (the sentinels and the allowed bounds),
    `parameters.cpt.search_patterns`, or a range for one of these columns
    under `parameters.dedup.field_plausibility_ranges.cptreport`, is
    refused: delete the setting. The setting
    `dedup.within_record_supplemental.small_spread_threshold` is gone too.
  - Deduplication chooses these values among the reports of one sounding
    by the same rule, and the report it keeps takes the chosen value. Where
    a record keeps several reports, an empty cell is filled from the
    others only if they agree; values that differ are listed in
    `supplemental_consolidation_report.csv` and nothing is filled. Before,
    a report kept its own value if it lay within a range held to be
    plausible, and an empty cell was filled with the value most reports of
    its record held if their values lay close together. An assumed level
    stays in its own column.
  - The per-record summary gives each record the values so chosen among
    its reports, and has four more columns: `cpt_assumed_gwl_m`,
    `cpt_assumed_gwl_method`, `cpt_collapse_depth_m` and
    `cpt_termination_reason_as_written`.
- The reading of PDF borehole logs is reworked. The depth of a row of a PDF
  log is where the row stands on its page, and the miner before placed
  every row at the middle of its block of text, through one line fitted to
  every number under the first "Depth" heading of the file. Measured on the
  6,542 boreholes that have an AGS file beside their PDF log (56,877 tests,
  79,694 layers), it found 80% of the tests but gave the depth of only 31%
  within 0.03 m of the AGS depth (half lay 0.25 m too deep), and the top of
  a layer within 0.05 m for 8%. Now 87% of the tests are found and 80% are
  within 0.03 m, and 56% of the layer tops are within 0.05 m (82% within
  0.15 m, before 51%). What changes, with figures for the 37,269 borehole
  records that have a PDF file:
  - The depth scale of a page is taken from the numbers that lie on one
    straight line down the page, and a number off the line takes no part;
    each page has its own scale. A stray figure among the labels no longer
    moves every depth, and a column that counts from another datum is not
    taken for the depths.
  - A row that stands outside the scale of its page, or under the line
    that tells the end of the borehole (a heading, a key, a footer), is
    left out. Reports with a soil layer above the ground: 176 before, none
    now. Reports with a row more than 1 m below the depth at which the
    record says the borehole ends: 511 before, 78 now; such rows are kept,
    since that depth can be wrong, and the new report counts them.
  - More forms of a blow count are read: `N>=50` (before, no refusal
    written so was read), `N*=8`, a count after a figure (`6/7N=22`) and
    one with a small letter (`n = 6`).
  - An SPT is stored at the top of the test where it was stored at the
    place of its count rounded to 0.25 m: at the depth the log prints with
    the result (2,192 reports, 333 of them for some of their tests), or
    moved with the other tests of its log onto whole half metres where at
    least 80% of them then stand on one (6,799 reports), or as read off
    the page to 0.05 m (3,160 reports). The text of a test begins with its
    blows, also where they are set up the page above the count (1,131
    records, whose tests were stored 0.5 to 0.75 m too deep). Of the tests
    of records that keep their counts, 49,524 are now 0.25 m shallower,
    12,372 shallower by 0.5 m or more, and 20,256 as before.
  - A soil layer is stored where its description begins, where it was
    stored at the middle of the description. A description that begins
    with the depths of its layer is stored at them, with its bottom (2,401
    layers of 390 reports; before, the descriptions of such a list were one
    layer at the place of the list).
  - A file that holds the logs of several boreholes gives the record's own:
    the log with the record's `InvestigationId` on a page (194 reports) or
    the only one that fits its `FinalDepth` (82). Before, the rows of every
    log of the file were stored together. A plot or a table of counts
    without a soil description does not stand against a log. Where the
    logs are different and neither tells which is the record's, the file
    gives nothing (72 files).
  - 16,764 records have a PDF report, 15,922 before: 998 gain one (logs in
    which the miner before found no depth column or no row, and 77 that it
    gave up for an SPT it had put below 70 m or above the ground) and 156
    lose theirs: 86 whose few numbers on a line are not taken for a depth
    scale (most of them tables of depths and soils of water wells, which
    were read as drawings and stored at wrong depths), 45 for several
    different logs in the file, 21 whose rows all stand outside the scale
    of their page, 4 without a scale. In all, 121,671 SPT rows are
    stored, 111,267 before.
  - New report `results/spt/pdf_pages.csv`: for every page with a depth
    scale of every PDF file mined, the labels of the scale, the log the
    page belongs to, whether it was read, what it gave, and how the depths
    of the tests were found; a file that gives nothing or cannot be read
    has a row that says why. Such a file is no longer reported as a
    failure.
- The extraction of CPT traces is rewritten. It reads every kind of file as
  a grid of cells and finds the table of a sounding by the exact names of
  its columns, where the extraction before found a column by fragments of
  names and by its values. What changes in the traces (figures for the
  3,270 CPT records of the reference sample, 5,350 traces):
  - A column is taken only if its header, with the unit taken off, is
    exactly a name listed in the new parameter `column_name_combinations`,
    which holds the names that have been seen together in a header. A
    table whose names are known but not listed together is not taken, and
    the report gives its names; `take_unlisted_column_name_combinations =
    true` takes such tables and marks them. 16 traces no longer hold a
    friction ratio as their sleeve friction, and one no longer holds a
    depth as its cone resistance.
  - A table without a pore pressure column is stored with its pore pressure
    empty. Before, the pore pressure was taken from the column with the
    most negative values, the cone's inclination in such a file (38
    traces), or the file gave no trace (about 60).
  - Where a table has a depth and a length along the rods, the depth is
    taken (40 traces); where it has readings as logged and "clean" readings
    (the sleeve friction set at the depth of the sleeve), the clean ones.
  - More units are read from a header (ft, bar, kg/cm2, MN/m2, kN/m2, ...),
    also from a row of units under the names.
  - The unit of the sleeve friction is judged by its ratio to the cone
    resistance (and by what a sleeve can measure) and that of the pore
    pressure by the water column and the
    cone resistance, in place of limits on their size (the new parameters
    `unit_judgement`). One wild value no longer divides a column by 1000 (7
    columns, among them pore pressures of 0.09 MPa stored as 0.00009), and
    a pore pressure in kPa under a header that says MPa is found where the
    limits missed it. A pore pressure that is too large in some readings is
    kept and marked as in doubt.
  - Rows are stored in order of depth: 131 traces, most from AGS files
    whose depths are sorted as text, were stored in the order of the file.
    A row is stored if it has a cone resistance or a sleeve friction: rows
    of placeholders were stored, and rows with one of the two and nothing
    else were dropped. A row that repeats another is stored once, rows of
    zeros that fill a sheet under its table are left out, and so are rows
    at negative depths among positive ones. Where a table holds a few
    soundings at the same depths, one under the other, the longest is the
    trace, and a table of many soundings in no order gives none; before,
    they were stored as one. The same holds for several tests of one
    location in an AGS file.
  - A table whose depths have been rounded until many rows share each (AGS
    files whose depths were divided by 100) gives no trace.
  - One make of logger writes every row as pairs of a name and its value
    (`D, 0.01, QC, 5.8, FS, 1, ...`); such files are read, with the units
    that logger writes (MPa for the cone resistance, kPa for the others).
    So are that logger's own files (`.cpt`, and text files of the same
    form), which write a row as `D=0.02,QC=1.58,FS=2.1,U=0.5,...`: 188
    files, 61 of them in records that had no trace.
  - An AGS file is read only where no workbook and no text file of the
    record gives a trace. NZGD made 24,224 of the 31,256 AGS files of the
    CPT records itself, by digitising the other files of the record, and
    says so in them. Read beside the file they were made of, 2,091 such
    copies hold a pore pressure of zero in every row where the file has
    one, ten hold a sleeve friction and a pore pressure divided by 1000
    twice, some hold rounded depths, and five hold a number of the file's
    preamble as their first cone resistance. Before, the file and its copy
    were both stored as traces of the record; now 27,914 AGS files that gave
    a trace are not read. 2,985 records have their trace from an AGS file,
    because nothing else in them gives one: 2,707 from a file that NZGD did
    not make, 278 from one that it made. Of those 278, 143 are in records
    with no other file of readings; a quarter of their readings lie on
    straight lines between their neighbours, as readings taken off the plot
    of a report do, and all but one have no pore pressure.
  - Where a sheet holds a table and, beside it, part of it again under a
    header of its own, the longer table is read.
  - A table goes on after a row of words or a header written again inside
    it, and after rows emptied in place, if its depths go on; before, it
    ended there.
  - A placeholder written in the unit of its column (-9999 MPa as -9999000
    in a column of kPa) is stored as empty.
  - Workbooks named `.xlsm`, workbooks of the 1990s written without their
    container, text files with doubled line endings and files split partly
    by tabs and partly by spaces are read.
  - Over the 55,894 CPT records of the source, against the extraction
    before: 1,262 records that had no trace have one (52,558 in all) and
    one loses its trace (its sleeve friction holds placeholders only). Of
    the 87,721 traces of either, 27,749 were of AGS files that are no
    longer read; 54,780 are the same but for the order of rows, rows
    without readings and repeated rows; 2,326 are new; 98 are gone (87
    sheets without a header of names, 83 of them sheets of derived
    parameters that were read as soundings, and 11 others). Among the rest:
    1,045 take another depth column or a first depth of zero, 721 no longer
    hold another channel as their pore pressure, 352 hold another sleeve
    friction column, 55 pore pressures and one cone resistance are no
    longer divided by 1000 for one wild value, and 11 text files whose
    every column stood one place to the left are read rightly.
- The new report `results/cpt_sheets.csv` has a row for every sheet of the
  CPT records: how its trace was read (header rows, the column, the header
  and the unit of each quantity, the factor applied) or why it gave none.
  An AGS file that was not read has a row with the outcome `not used`.
- A CPT trace that is from an AGS file says so in the new column
  `cptreport.source_note` of the database (empty for a trace of a workbook
  or a text file), which the report of the sheets and the trace files have
  too: `from an AGS file`, or from one that NZGD made by digitising what it
  hosts, with a further remark where the record holds no other file of
  readings.
- The failures of the CPT extraction (`results/failed_cpt_trace`) have the
  categories `no_table` (the sheet has no header that names a depth, a cone
  resistance and a sleeve friction) and `no_trace` in place of
  `missing_columns`, `no_numeric_data` and others; `details` says why.
- The CPT parameters `avoid_columns_containing_if_possible`,
  `min_numerical_surplus_per_row` and `column_data_validation` and the kPa
  limits of `infer_wrong_units_thresholds` are gone; what is left of that
  table is now `parameters.cpt.depth_scale`.
- A borehole's groundwater depth (`sptreport.extracted_gwl_m`) is now read
  from the water strikes (`WSTG_DPTH`) and the drilling-progress water depths
  (`PTIM_WAT`) of its AGS file as well as from `ISPT_WAT`, using only the rows
  of the record's own borehole. Readings that are zero, negative, not a
  number, deeper than the borehole or outside the allowed bounds are not
  used. The earliest dated reading is adopted, and the shallowest when none
  is dated. Before, only the first `ISPT_WAT` value was read, which gave a
  depth for very few boreholes.
- `gex index` stops in a workspace that has no `location_assignments.csv.gz`
  unless it is run with `--new-location-assignments`.
- `gex build-db` needs the outputs of the velocity extraction, and a CPT
  record that has a velocity profile and no CPT trace now has a record row.
- The per-record summary has two more columns, `vs_profile_count` and
  `vp_profile_count`.
- Deduplication merges two borehole records with the same SPT readings only
  if they are within 1 km of each other, share at least two readings and do
  not carry the names of different boreholes (the new settings
  `hash_pass.same_borehole.max_distance_m` and `min_readings`). Before, the
  same readings alone were enough, which merged unrelated boreholes hundreds
  of kilometres apart on a single shared reading, and the boreholes of one
  site. The pairs that are not merged are listed in the new report
  `identical_boreholes_not_merged.csv`. The pass that merges nearly
  identical records keeps boreholes with the names of different boreholes
  apart too.
- The unit of a CPT's depths is judged from the step between them, not from
  their size: a cone records every centimetre or two, whatever the length
  of the sounding. Depths whose step and greatest depth are not those of a
  sounding in metres are taken to be in centimetres or millimetres,
  whichever makes them so. Before, depths were taken to be in centimetres or
  millimetres if most of them were above 99 or 999, which is right only for
  some lengths of sounding and never applied in practice; and a trace whose
  rows are out of order had its depths multiplied by a "guessed scaling
  factor" (51 traces of the source data are stored ten times too shallow).
  The step is now taken between the distinct depths in order, so the order
  of the rows does not matter. Depths that were divided by 100 because
  their header says centimetres, although they were in metres, are
  multiplied by 100 again, as before. The parameters `cm_threshold`,
  `mm_threshold`, `typical_depth_step_size_m` and
  `smaller_depth_step_size_implies_not_in_m` are replaced by
  `min_depth_step_m`, `max_depth_step_m`, `max_depth_m`,
  `usual_depth_step_m` and `min_distinct_depths`.
- Deduplication no longer discards a CPT report because its pore pressure
  holds one constant value (an unmeasured channel written as zeros): the
  pore pressure of such a report is emptied and the report is kept (the new
  setting `quality_filter.emptied_if_constant`; the report
  `quality_filter_report.csv` lists it with the reason
  `constant_column_emptied`). A constant depth, cone resistance or sleeve
  friction still discards the report. In the sample this keeps 247 reports
  of 205 records.
- A value that a CPT file uses to mean "no measurement" (one of
  `known_missing_value_placeholders`, such as -9999) is stored as an empty
  value. Before, it was stored as written, so it read as a measurement
  (about one sounding in five holds such a value, most often as the sleeve
  friction of its first rows).
- The day an investigation ended is stored in the new column
  `nzgdrecord.investigation_end_date`, and the pass that merges nearly
  identical records applies its date window (`fuzzy_pass.date_window_days`,
  90 days) to it. Before, the window compared the dates on which the records
  were uploaded, in a form it could not read, so it never applied: two
  soundings made months apart at one place could be merged as one.
- Mining the AGS files of boreholes is about seven times faster: 2.5
  minutes for the 6,639 files of the source data, before 17. The patterns
  that find density words in soil descriptions (over a thousand) were built
  again for every description, which took nine tenths of the time; they are
  now built once. What is mined is the same.
- One more combination of column names is listed for CPT traces:
  `Depth | Cone resistance qc | Sleeve friction fs | Dynamic pore pressure
  u2`, each with its unit in brackets, the header of the `Data` sheet in
  one contractor's workbooks since 2025. 51 records of the source data
  hold it and nothing else that gives a trace; no other sheet holds these
  names.
- The values beside a CPT trace are read under the labels of the records
  made since 2024. Counted in findings over the 60,398 CPT records of the
  source data, 281 of 154,092 change and the others stay as they were:
  - The sentence that one logging program writes into the remark of the
    office, `Field water measurement: <method>, depth: # m`, gives its
    depth as what its method says it is: a measured level for `Measured
    after testing` (107 sheets), an assumed level for `Assumed from near
    by source` (1), the depth of the collapse for `Hole collapse` (9), and
    nothing for `Unknown`. A depth of 0 is what the sentence holds where
    nothing was got, and gives nothing. What the operator added after
    `comments:` is read as any remark.
  - `Other Testing:` is read as a remark for the collapse of the hole
    (`Hole collapsed (Dry) at 2.25 m`: 33 sheets, each also says that no
    water was met) and for a predrill (8), but not for the reason the
    sounding ended, which stands in the comments.
  - `Cone Tip Net Area Ratio (a):` gives the area ratio of the cone (51
    sheets); `Sleeve Friction Net Area Ratio (b):` is known as the
    sleeve's and is not read.
  - `Water depth (m): 3.90m (Water encountered)` gives a stated level (18
    sheets); `Ground water measured:` gives a measured level (6; 2 say that
    the hole had collapsed); the note `Water level determined with
    electronic dip meter.` beside a level makes it measured (4).
- A run of `gex extract` killed while it wrote one of the files a stage
  writes when it ends leaves that file beside it under a temporary name
  (`<name>.<16 hex>.part`). Each stage now removes such a file when it
  starts again; before, only the CPT stage did so, for `cpt_sheets.csv`. A
  folder of such a name is passed over: before, it stopped the CPT stage
  with an error.
- Five warnings of the borehole stage about an AGS file say in other words
  what the record lost and where to read on. They go to the terminal alone,
  so nothing stored changes. Each begins with the record id, and none prints
  the name of the file or the record's investigation name any more: either
  can hold a person's name, and one AGS file is mined for a record. But the
  warning of a file that could not be mined still prints the text of the
  error, as before, and that text names the file, with its path, where the
  file could not be read, and where it gave no SPT test with a depth, no
  soil type, no density term and no hammer efficiency.
  - `Failed to process <file>: <error>` is now `Record <id>: its AGS file
    could not be mined (<kind of error>: <error>)`, then that nothing of the
    file is kept and that the flags of its row of the extraction status are
    all 0.
  - The two warnings that ended `returning empty DataFrame` where the miner
    has no hole of the record (the record has no investigation name, or no
    hole was found in it) now say that the file names more than one hole,
    that a group of the file gives the record nothing and that others may,
    and point to the record's row of `results/spt/ags_log.csv`. That row is
    written only where anything of the file is kept, and the warnings say
    so: where nothing is kept, the later warning that the file could not be
    mined says it.
  - The third (a group without the record's hole) now says that the group
    names another hole, or other holes, but not the record's own, and that
    the record gets no rows from it. It no longer prints the record's hole,
    which is written in the file and is often part of the investigation
    name: it says that the record's row of `results/spt/ags_log.csv` names
    it under `matched_LOCA_ID`.
  - `No SPT ISPT_MAIN or ISPT_NVAL values found in <file>, creating empty
    SPT measurements` is now `Record <id>: no SPT test is kept from its AGS
    file`, with the headings that would have given one. It says that the
    soil layers, diameters and water readings are still read, and that
    nothing of the file is kept where it gives no soil type, density term or
    hammer efficiency either.

### Fixed

- uv sync --all-extras --dev brings the version of the package up to date after the code
  changed, as the guides say it does. It did not: uv installed the package again only when
  `pyproject.toml` had changed, so after a new commit, or after git pull, `gex --version` and the
  `package_version` that a database stores still named the commit of an earlier install. `uv`
  now also looks at the commit and the tags (`cache-keys` in `pyproject.toml`). What it means
  for what is stored: in a database built from a checkout before this, `package_version` can
  name an older commit than the one that built it. `git_commit` is read when the build runs and
  was always the exact one. One limit stays: in a linked worktree of git, uv 0.11 cannot read
  the commit, and the version stays as it was unless uv sync is also given
  --reinstall-package geotech-extract. A clone, which the guides use, has no such limit.
- After NZGD asks a `gex sync verify` to wait more than an hour, `gex sync status` says so and
  names the time the wait ends. It read the last stop of a run only. So after such a stop of a
  verify it said `nothing is needed; give gex sync run when you want the next sync`, and a run
  given once the store held back no longer (an hour) asked NZGD before the wait had passed: no
  run waits for a verify. Now, while the verify has not ended and no run has begun since its stop,
  `State:` says so, `Do:` names the time before which neither `gex sync run` nor
  `gex sync verify` should be given, and `Read:` names the recipe. The JSON has three keys more,
  `unfinished_verify.stopped_by`, `unfinished_verify.stop_words` and
  `unfinished_verify.stopped_at`, which give the stop that ended the verify's last call as the
  keys of `run` give a run's. `format` stays 1, since a key added does not change it, and the
  rule for a program that runs the sync now reads both stops, holds for both commands, and keeps
  the latest end of a wait that it has read. What stays: every other key and its value, the hold
  of an hour at most in the store, and what a run and a verify do. Nothing that is stored
  changes. The proof is by the tests on the made-up NZGD (`tests/sync/test_status.py`,
  `tests/sync/test_verify.py`): no verify has run on the real data. The README's "What status
  cannot see" says what status still does not show of such a wait, since it reads the wait only
  from the stop that ended the last call: the lines keep the time after it has passed; a run or a
  verify ended by hand keeps no stop; and a command given before the wait has passed, and cut off
  while it holds back, hides the wait though it asked NZGD nothing. The wait still holds in the
  last two cases, and the report keeps every stop in its list `Events`. Found by an outside
  review.
- After NZGD asks for a wait of more than an hour that ends when the stopped run can no longer be
  taken up, `gex sync status` says what the run given after the wait does. A run stopped before
  its fetch is taken up only by a run given less than 24 hours after it began
  (`run.take_up_until`). Where NZGD's wait ended at that time or later, `State:` and `Do:` still
  said that the next run `goes on with the run by itself`. In fact a run given after the wait ends
  that run and begins a new one, and the two lines now say so. Where the wait ends earlier, `Do:`
  now names the time before which the run must be given. What stays: the time the wait ends, the
  line `Next:`, and the keys of the JSON with their values (`state` says what a run given now
  would do). Nothing that is stored changes. The proof is by the tests on the made-up NZGD
  (`tests/sync/test_status.py`). Found by an outside review.
- After NZGD asks a `gex sync run` to wait more than an hour, the stop and `gex sync status` say
  so in every case (for a verify, see the first entry of this list). Two things were wrong. (1)
  Where the third request to slow down (429) of a client also asked for more than an hour, the
  stop said only `the API has asked this client to slow down 3 times`, without the seconds,
  though the guides tell the person to read them there. The stop now
  says `the API asks this client to wait <n> s, more than the 3600 s it waits`, as for a first such
  request; a third request that asks for an hour or less keeps its words. (2) After such a stop,
  `gex sync status` said `no person is needed` and `give gex sync run when you choose`. But the
  store holds back for an hour only, so a run given after that hour asked NZGD before the wait had
  passed. Its line `Do:` now names the time the wait ends (the seconds counted from the stop), and
  `Read:` names the recipe. What stays: the store holds back for an hour at most, the keys of the
  JSON and their values (`needs_a_person` is false after such a stop, since the next run can go on
  with no person), and what a run does. What is stored changes in one case only: the words of the
  stop in (1), in the run's events, its report and its log. The proof is by the tests on the
  made-up NZGD (`tests/sync/test_client.py`, `tests/sync/test_status.py`): the logs of the real
  runs hold no request to slow down, and no database or result file is touched. The README, [Recover
  a stopped sync](docs/tasks/recover-a-stopped-sync.md) and [The sync's
  safeguards](docs/methods/the-syncs-safeguards.md) say it, and the rules for a program that runs
  the sync have one more: no run before such a wait has passed. Found by an outside review.
- The PDF library, pdfminer.six, is now 20260107 (it was 20250506), and the
  package needs 20251230 or later. Why: the versions before 20251230 read
  their character maps with pickle (CVE-2025-64512, CVE-2025-70559), so a PDF
  made for the purpose could have the library run code from a file on the
  computer. What it changes in the results: three borehole records (NZGD's
  ids 177651, 177652 and 177653) are now read from their PDF logs, with 89
  SPT tests and 99 soil layers on 17 pages. The earlier version could not
  read their files: `results/spt/pdf_pages.csv` said `the file could not be
  read: unsupported format string passed to list.__format__`. The proof: the
  SPT stage was run on the mirror of December 2026 with the same code and
  the new library. Of its 25,114 result files, 25,110 are byte for byte
  those of the build of 10 December 2026; the three records' files are new;
  and `pdf_pages.csv` differs in the rows of these three records only (3
  rows gone, 17 new). No other record changes. A whole build with the new
  library was then compared with the build of record. Every row of its
  four databases is there again, and every new row belongs to the three
  records: 3 records, 3 boreholes, 89 SPT tests, 99 soil layers, 18 rows of
  `site_context.db` and 6 ids (166,063 where there were 166,057; none is
  gone). In `curated.db` the borehole of record 177651 is merged into the
  borehole of record 141653, 8.7 m away, by the rule `identical readings`:
  its 14 tests have the same depths and N values. So `curated.db` gains 2
  boreholes, 75 SPT tests and 76 soil layers, and `vs30_estimates.db` 12
  estimates. The next build gives the three records and their boreholes
  their ids.
- The library of the workspace's lock, filelock, must now be 4.2.12 or later
  (the lock file of the environment has 4.2.12; it had 4.2.10). Before
  4.2.12, on Unix, two processes could hold one lock once another account
  had removed the lock file (CVE-2026-144405). Nothing stored changes.
- `gex extract` no longer ends with a traceback at an AGS file that names
  a group of a dilatometer test (`DMTT`, `DMTG` or `DMTP`) and gives it no
  row of headings, such as a file cut just after that line. The dilatometer
  stage and the velocity stage now report such a file as they report every
  AGS file that they cannot read (`unreadable file`), with the reason `the
  group DMTT has no row of headings`, and go on. Before, the file ended the
  whole extraction with `KeyError: 'HEADING'`, which named no record. No
  file of the mirror of December 2026 is of this kind: every extraction of
  it ran to its end. So nothing stored changes for the data of today. The
  proof: the velocity stage and the dilatometer stage were run on that
  mirror with the change. Their 7 result files are those of the build of
  10 December 2026, byte for byte, and their two statements say the same
  but for the time, the commit and the version.
- The guides of the sync say four things rightly that they said wrongly or not at all. Nothing
  in the code changes. (1) The README said that the `gex sync run` given after
  `gex sync run --plan-only` carries out the plan that was read. It does not: the plan-only run
  has ended, and the next run lists NZGD again and makes its own plan, as [Run a sync and a
  build](docs/tasks/run-a-sync-and-a-build.md) said already. (2) The check of the sync's folders
  does not look at `root` or the folders above it: who can write there is for the person who sets
  the sync up to check. The README, the recipe and the page of the safeguards now say so. (3) The
  sync sets its umask of 027 whatever the umask of the shell, so the group that its files get
  can read what it makes. (4) After a stop where NZGD asked for a wait of more than an hour, wait
  that long: the next run by itself holds back for an hour at most.
- The recipe's check of who can write the sync's folders now shows what it asks the reader to
  check. Nothing in the code changes. Its command was `ls -ld` of `root` and of the source's
  folder: that shows no folder above `root`, and names a folder that is not there before the
  first run. [Run a sync and a build](docs/tasks/run-a-sync-and-a-build.md) now gives `namei -l`
  (every folder of the path), `getfacl -p` (the access control lists) and `id -gn` (the group
  that new files get), and says how to read each. The README said that what the sync makes is
  always of modes 750 and 640. That holds where no folder has a default access control list:
  under a folder that has one, Linux gives new files their modes from that list and not from the
  sync's umask. The README, the page of the safeguards and the notes of
  `geotech_extract/sync/layout.py` now say so. Found by an outside review.
- The glossary says that the last part of a build id is `unknown` where the commit of the code
  cannot be found, as for a copy of the package that was installed and is not a checkout.
- `gex sync run` keeps a listed text that holds a NUL character (U+0000)
  with U+FFFD in its place, with a warning in the run's log that names the
  record and the field, as it does for a lone surrogate. The reader of the
  record index (pandas) cuts a cell at a NUL without a word, so the text
  came back cut. The catalog of December 2026 holds no NUL, so no stored
  value changes.
- A new workspace, made by `gex init`, can be read by its owner and its group
  only (mode 750, or tighter under the umask of the account), because its
  results hold personal data. Before, the usual umask left it readable by
  all accounts. A workspace that exists keeps its mode.
- The workers of a build no longer hold the API key in their environment:
  each drops `NZGD_API_KEY` when it starts. This does not hide the key from
  code that runs in a worker, so a build should start in a terminal that does
  not hold the key. The guides now unset the key after the sync commands.
- A 429 of NZGD that says by a date when to ask again (a `Retry-After` that
  is an HTTP date) is now waited out, as one that says it in seconds. Before,
  the client read only seconds, and waited 300 seconds for a date. The limits
  stay: the third 429 stops the run, and so does a wait of more than an hour.
- `gex build-db` refuses in one line a result file that lacks what its
  stage writes now, as a stage that gained a field and was not run again
  leaves its results. The line names the file and what it lacks, and ends
  `it was written by an earlier version of gex. Run` with
  `gex extract --only spt` or `gex extract --only cpt` and `again.` This
  holds for a borehole result (`results/spt/records/<kind>/<record>.json`)
  that lacks a field of the result as a whole, such as
  `hammer_efficiency_percent` (`lacks the fields`), or a column in a row of
  its tests, its soil layers or its density layers, such as `outcome`
  (`lacks the columns`, and in which rows); for a file of
  CPT traces (`results/cpt_trace/<record>.parquet`) that lacks `Depth`,
  `qc`, `fs`, `u`, `file_name`, `sheet_name` or `source_note`; for a
  `cpt_sheets.csv` or a `cpt_supplemental_values.csv` that lacks
  `nzgd_id`, `file_name` or `sheet_name`; and for a
  `supplemental_findings.csv` or an `ags_groundwater_readings.csv` that
  lacks `nzgd_id`. Before, each of these stopped the build with a
  traceback (most with a bare `KeyError`, those two with a `ValueError` of
  pandas), but for a column in the rows of a borehole result: that was
  read as empty, and the build stored the column of those tests or layers
  empty and said nothing (a layer without
  its top stopped the build at the database's check that it is not
  null). A row is asked for every column that the stage writes, also for
  the two that no build stores (`increment_blows`,
  `increment_penetrations_mm`). A result without its soil layers, or with a layer without its
  soil types, was refused before too, as `not a whole result of the
  borehole stage`, with the `KeyError` in its words. The CSV files, the
  first borehole result of each kind and the first file of traces are
  looked at before a database is begun, as the files of the velocity and
  the dilatometer stage were already; a later borehole result or file of
  traces is refused when the build comes to it. Before, a borehole result
  was refused only after every file of traces had been read, minutes into
  a build of the real data (a whole build took 15 to 18 minutes there in
  December 2026). The stages write each of these fields and columns in every
  file and every row, an empty value as null, so a result that a stage
  wrote whole is not refused, and nothing that a build stores changes.
- A step refuses in one line a file that it reads and that is damaged: of
  0 bytes, cut short, or not of its format. The line names the file by its
  folder and its name, says what is wrong (`is empty`, `is not a whole
  gzip file`, `is not a whole CSV file`, `is not a whole parquet file`,
  then `it is cut short or damaged.`; or `holds bytes that are not text
  (UTF-8): it is damaged.`), and says what to do. Before, each of these
  stopped the step with a traceback that named no file, and a gzip file
  cut short with the bare line `Aborted.`, which says nothing of the cause.
  What to do depends on the file:
  - a file of CPT traces or a CSV file of a stage, in `gex build-db`:
    `Run`, `gex extract --only <stage>`, `again.`, as for a file of an
    earlier version. An empty CSV file, one with bytes that are not text
    in its first quarter of a megabyte, and a damaged first file of traces
    are refused before a database is begun; the others when the build
    reads them.
  - the record index, in `gex extract` (also with `--record`) and
    `gex summary`: `Move it out of the folder results, then run`,
    `gex index`, `again, which writes it anew. Then run the step that
    refused again. You need`, `gex extract`, `only if a step then asks for
    it.` In `gex index`, which reads the index it replaces: `Move it out of
    the folder results:`, `gex index`, `then writes it anew.` The same
    inputs give the same index, byte for byte, so the statements of the
    stages still hold, and the steps after it go on without `gex extract`.
    Where the catalog changed in the meantime, `gex build-db` and
    `gex summary` refuse the new index, and their words name `gex extract`.
    `gex build-db` refused such an index before: it is not the index that
    its statement names.
  - the catalog, in `gex index`: `Tell the person who looks after the
    data: where`, `gex sync`, `wrote it, its next run that ends as done
    writes it anew.` A run that ends as planned does not write it.
  - `location_assignments.csv.gz`, in `gex index`: `Keep it as it is,
    stop, and tell the person who looks after the data: a whole copy may be
    in the workspace of the last build`. Assignments made anew can give an
    old record other place names than the last build gave it.

  In `gex index` each of these lines then ends as its other refusals do,
  as the step removed the statement of the record index first: `Any
  statement of an earlier record index was removed: run gex index again
  when this is fixed, before gex extract.`, and, with
  `--new-location-assignments`, `This run began the location assignments
  at <path>, which hold no record: move that file away before you give
  gex index again with --new-location-assignments.`

  `InputError` now ends any step with one line, as `PipelineError` does
  (`cli._STEP_FAILURES`). A CSV file of a stage cut short outside a quoted
  cell is not seen as damaged: some such files still build with no word,
  and some end with a traceback (`KeyError`, or a CHECK of SQLite); a file
  of traces whose bytes were changed, not cut, still ends with a traceback
  of pyarrow (`OSError`). What to do about them is not yet decided. An
  error of the disk or of SQLite still keeps its traceback.
- A record's results no longer depend on the other records that
  `gex extract` reads. A run over all the records of NZGD writes every
  file as before; in the practice workspace one cell changes. A run over
  fewer records now writes each record's rows and files as the run over
  all the records writes them. Before, three things changed with the
  other records of a run:
  - pandas guessed the type of each column of a file of many records
    from all its rows, so a whole number was written `12` in one run and
    `12.0` in another. Now each stage says which columns are written as
    decimals and which as whole numbers, and every other value is
    written as it came; a date, or a `numpy.float32`, in a column of
    decimals too, whatever the other rows hold. This was so in the five
    files of
    `results/dilatometer/`, in `spt/ags_log.csv`,
    `spt/ags_groundwater_readings.csv`, `spt/ags_spt_increments.csv` and
    `spt/ags_warnings/all_spt_ags_extraction_status.csv`, and in the two
    files of `results/velocity/`. Of the practice workspace, the cell
    `effective_vertical_stress_kpa` of record 7 in
    `dilatometer/dilatometer_as_reported.csv` is now `12`, where it was
    `12.0`: on the real data the column holds whole numbers beside
    decimals, as the tables give them.
  - The stages read the record index with pandas, which guessed the type
    of each column from its cells. In an index of a few records, an
    investigation named `01` or `1.50` was read as the number 1 or 1.5,
    and did not match its name in the files. The columns `Type`,
    `TypeDisplay` and `InvestigationId` are now always read as text.
    `gex index` now reads these columns of the catalog as text too: in a
    catalog whose names are all numbers, a name `01` is now written `01`
    in the index, not `1.0`, and a second `gex index` no longer says that
    such names changed. A catalog whose names are words, as NZGD's, gives
    the same index as before.
  - A run without an AGS file of a borehole wrote no
    `spt/ags_warnings/all_spt_ags_extraction_status.csv`. It now writes
    the file with its header alone, as it writes `spt/ags_log.csv`.
- An SPT test that an AGS file writes as two or more rows at one depth
  of one hole is stored once. Some files write a test as a whole row
  (the blows by increment, the totals, the result reported with its N
  value) and a remnant (`ISPT_NPEN` 0, the same N value, the reported
  result cut short), the depth `6.00` in one and `6` in the other; both
  were stored, as two tests of `spt_test` at one depth. The tests of one
  hole at one depth, read as numbers, are now one test where one of them
  states every value that any of them states and no two of them state a
  value differently, the values being those `spt_test` stores of a test,
  its cells as written aside: the N value, the refusal, the blows and
  the length of the main drive, and the energy ratio. That one is
  stored, of several such the first in the file (the whole row beside
  its remnant, a refused test beside a row that states nothing, such as
  a reported `N =`); no cell of another row goes into it, and the
  reported texts are not compared. In every other case each test at the
  depth is stored, as before: where two state a value differently, and
  where none states all that the others state (a remnant's energy ratio
  beside a whole row without one, a main drive stopped short with no N
  value beside a remnant's N value), so that no value of a row left out
  is lost and the energy ratio of a borehole as a whole is what it was.
  A borehole's tests are numbered after this, without a gap.
  `results/spt/ags_warnings/all_spt_ags_extraction_status.csv` gains the
  column `repeated_spt_rows_left_out`, the rows of each file left out
  so. On this version's mirror (7,027 AGS files mined), 46 tests at 46
  depths of 13 boreholes are no longer stored: NZGD 18256 (12), 18400
  (8), 18412 (7), 18410 (6), 18236 (3), 18359 (3), and one each of
  15477, 18203, 18231, 18258, 18367, 18379 and 97514 (whose row of `N =`
  stood beside the test refused at 1.55 m). Each test left out stated no
  main drive and no energy ratio, and the N value of the test kept but
  for that row of `N =`, which stated nothing; its reported result was
  the kept one's cut short in 42 places, `N =` in one, and in three it
  gave other blows than the test kept's, in the seating drive or
  elsewhere (NZGD 18256 at 16.76 and 19.81 m, 15477 at 18.0 m). No
  borehole of an AGS file now holds two tests at one depth, and nothing
  else the miner writes changes.

- Where the pass of near-identical readings folds a matched sounding only
  into one whose depths hold its own, it holds them to the noise of a
  number worked out in floating point (a billionth of a metre), as the pass
  within a record does: a sounding that is a copy of another but for that
  noise moved to the survivor beside it. No such sounding is on the build
  of 3 December or on this version's readings, and nothing stored changes.

- Every row of `reports/curation/value_conflicts.csv` that names a
  sounding names one that stands, under the record that holds it, with the
  value it holds as `kept`. The row of a choice among the copies within a
  record named the sounding of that record also where a merge then folded
  it into another record's sounding, and the value chosen also where that
  sounding kept its own; such a row is now the sounding's that stands, with
  its value and, where the value is not the one chosen, the reason that a
  sounding keeps what it states. On the build of 3 December, and on this
  version's readings, 8 rows change so: those of the copies of NZGD 378,
  381, 390, 400, 403, 412, 54802 and 57717 are now of the soundings of 377,
  380, 389, 399, 402, 411, 54718 and 56949 that stand for them. No stored
  value changes.

- Curation ended with an error, `KeyError: ('cpt', <id>)`, where the
  quality filter rejected a sounding whose sheet states two predrill
  depths and whose trace sets aside the depth the reader kept. Curation
  chooses the predrill depth of every sheet again by its trace, a rejected
  sounding's too. The row of that choice in
  `reports/curation/value_conflicts.csv` then looked for a sounding that
  stands for the rejected one, and there is none. Such a choice now has no
  row. A rejected sounding is not stored as a sounding (no row of `cpt`,
  no readings, no values): `rejected_test` names it, and the findings of
  its sheet stay as extracted where its record stands. A run that ended
  without the error writes what it wrote; the build of 10 December ended
  without it.

- The pass of near-identical readings compares two borehole logs test
  against test: their SPT tests are paired by depth, one to one and the
  nearest first, within 0.25 m, and nothing is interpolated between tests;
  every test that holds a number within the depths both logs reach must
  have its partner, and at least two must pair. A refused test takes part
  by the figure its file writes (the 50 of `50+`), as a number within the
  tolerance; the pass of identical readings still compares the cells as
  written. The pass compared two lines drawn through each log's tests, so
  that two logs of refusals at 50 at different depths matched, and it left
  a refused test out, so that a log that differed at a refusal could match
  and one of refusals matched nothing. On the build of 3 December, NZGD
  107971 and 107970 (33.7 m apart, no test of the one within 0.3 m of a
  test of the other) are no longer merged, and 116586 and 94144, 116587
  and 94145 (BH12 and BH13 filed twice, 0.7 m apart, their tests 0.1 m
  apart) are. On this version's readings, also 94136 and 116578, and
  116582 and 94140 are merged again (one borehole filed twice each), and
  9075 and 9074 (two logs 29 days apart that differ at a refused test) and
  142163 and 142162 (whose reading holds the tests of two holes) are no
  longer merged. Logs whose paired tests hold one and the same value in
  every column compared (refusals at 50 at two depths, counts of 0) are
  not matched, since any two holes side by side could give that: on both,
  NZGD 196716 (`BH09x`, two tests, a day before) is no longer merged into
  196715 (`BH09`), whose only pairs were counts of 0 at 1.5 and 3.0 m and
  whose layers end at other depths. No other merge changes.

- Within a record, a copy of a sounding is folded only into a sounding
  whose readings it matches itself, as well as lying within its depths.
  Copies that each matched a third were one sounding, so that two versions
  of a sounding that differ at their bottom were joined by a sheet of their
  upper part, where they agree, and one of them was dropped. A copy that
  matches only another copy now stands. On the build of 3 December, and on
  this version's readings, NZGD 112050's sheet `Modified_CPT002` stands
  again; nothing else changes. The evidence `joined through another` of
  such folds is no longer written.

- The hint "To make the registry again from the as-extracted database of
  the last build: `gex restore-registry`" follows only the refusals of
  `gex build-db` that making the registry again may mend: no registry (with
  a database there or not) and a registry behind its database. It followed
  "this is not the first build" and the refusals of the numbering itself
  (two readings of one record with one key, an unknown kind, the ids of a
  kind used up) too, where it cannot apply.
- The guard of `gex build-db` against a mass retirement takes as the last
  build the one that the registry of ids knows to have come after the
  others, by what it holds and whatever the clocks: a build that last held
  an id another build gave came after it. Of builds that never held each
  other's ids, it takes the latest by its id, as before; where the registry
  holds two builds each before the other, it takes the latest build id of
  all, the clock alone. A build made with
  its clock set back, after a build that held more ids, was taken for the
  earlier, and a later build that let go of nearly all its ids passed (92 of
  96).
- An AGS dilatometer test whose readings stand under the headings of its
  corrected pressures counts a reading that the exchange leaves with no
  value once, as "left with no value left out"; it was counted again as a
  reading "with A, B or C alone left out", which is not why it went. No AGS
  test of the mirror is of the kind.
- An AGS dilatometer test keeps its readings A, B and C where a heading of
  the readings whose column holds no value states no unit (or another): the
  unit of an empty column is not counted, as for the corrected pressures.
  The three units were taken together, and readings headed kPa beside an
  unused C column with no unit were left empty with the note "the readings
  are headed kpa and with no unit". No AGS file of the mirror is of the
  kind: in the 14 files with the group `DMTT` the three headings state a
  unit; the calibrations of the source's own export, which state none, are
  read as before.
- An AGS dilatometer test whose readings and corrected pressures stand
  under each other's headings, as the values the file holds show it, is
  looked at so before the unit of its readings is judged. The check of
  that unit (p1 = B − ΔB) cannot hold for values in each other's place, so
  A, B and C were left empty, the exchange could then not be seen, and the
  readings were stored as the corrected pressures. Such a test is now
  stored under what its values are, where its readings are headed kPa (the
  unit of a column that holds no value not counted), and refused for its
  units where the headings of the readings, under which its corrected
  pressures stand, are of bar or another unit. Where the values as held do
  not show the exchange (each set in its own unit), a test whose p1 stands
  above B in every reading that holds both (one is enough) once the unit
  of its readings is judged (B, where that unit is not borne out, in the
  unit of its heading) is not
  stored, as the headings contradicted by the values: p1 is B less the
  corrections of the membrane. No AGS file of the mirror has such a test:
  in all 14 files with the group `DMTT` p1 is below B; the 10 files that
  head their readings bar and hold kPa (66983 to 67016) are kept as kPa,
  as before.
- A group that an AGS file read by the tolerant reader writes twice is one
  group with the rows of both copies, where the copies have the same
  headings and, for each heading, the same unit or one of them no value
  under it (the unit of the copy that holds values stands), a row that
  both copies write alike, cell for cell, kept once; copies that differ
  otherwise make a group that is not read, as one that writes a heading
  twice (below). The reader kept the later copy alone, so that a
  file of two exports joined, each with the groups of its own borehole,
  seemed to name one borehole, and its record was given the other
  borehole's tests and layers. On the mirror three files write a group
  twice: 139910 and 139911 their `HDPH` (one row, then eight of the same
  borehole, whose later copy leaves blank the units of the columns it does
  not fill), and 156593 its `MONG`, which no stage reads; nothing stored
  changes.
- A group of an AGS file read by the tolerant reader whose row of data (or
  continuation line) has a value beyond the group's headings is not read:
  a cell too many anywhere in the row would put every later cell under the
  heading on its left, and the reader cut the row at its end without a
  word. Blank cells beyond the headings are cut, as before. The stages
  refuse the group as they refuse one that writes a heading twice (below).
  No group of the mirror that the reader reads has such a row (the three
  rows of `DETL` in 76432, 76504 and 76512, read by python_ags4, are no
  longer than their headings as AGS 4 writes them: a csv reader splits
  their descriptions at a bare quote).
- A group of an AGS file read by the tolerant reader with a row that its
  commas split otherwise than its quotes is not read: a bare quote inside a
  cell makes the csv module split the cell at the commas inside it, and
  where the cells so pushed past the headings are blank, the cell was read
  cut and the rest put under the next heading, without a word. A row is
  so told where a strict reading of the csv format rejects it (a quote
  inside a quoted cell that is not doubled) and its split at `","`, as the
  format writes its cells, gives another number of cells; a cell out of
  quotes, or a quote doubled as the format writes one, is read as before.
  The stages refuse the group as one that writes a heading twice (below).
  No row of the 295 files the reader reads on the mirror is of the kind.
- A group of an AGS file read by the tolerant reader (the files of version
  3, and those of version 4 that python_ags4 refuses) that writes a heading
  twice is not read: its cells cannot be told to their headings. The
  borehole stage leaves it out with a warning that says why and reads the
  file's other groups, where it lost the whole file; the dilatometer and
  velocity stages refuse the file with that reason, where the reading
  stopped on an error they did not catch. No file of the mirror has such a
  group.
- `name_similarity_min` of `[parameters.curation.near_identical]` takes a
  decimal (rapidfuzz gives the likeness of two names with decimals): it was
  refused one, as "a whole number, like the default", because its default is
  written whole. `date_window_days` stays a whole number. What a workspace
  that sets neither records is as before.
- The refusal of a registry of ids that disagrees with the database names
  the ids it disagrees in, by kind and id. Where each of them is a reading
  that a later build made with the registry renamed, its old name given to
  a new reading since, and the registry lacks no id of the database, it says
  that this workspace's results are older than that build's source files,
  and, only if the registry was never lost, put back, copied or made again
  from a database since this database was built, to extract again and set
  the older database aside before building; whoever cannot say so takes no
  step. Otherwise it says that the registry and
  the databases built with it have to be looked at by hand, that no command
  is named as none is safe, and names no step: with the database set aside,
  a build would give its ids to other readings. It said that the registry
  was not the one the database was built with, which is false in the first
  case.
- `gex build-db` refused where a database is there and no registry of ids
  says to make the registry again from the as-extracted database of the last
  build made with it, which is this one unless a build in another workspace
  came after it: it said "from the database", which, followed in a workspace
  whose database is older, gives the ids given since a second time. The
  hint "For the first build ever: `gex build-db --first-build`" follows only
  the refusal where there is neither a registry nor a database; it followed
  every refusal of the registry, a registry behind its database among them.
- The pass of near-identical readings leaves a group of borehole records
  alone where any two of them are named as different boreholes (`BH04`
  and `BH05`), as the pass of identical readings does: an unnamed record
  whose readings were like those of both joined them, and the two
  boreholes became one. No such group is on the build of 3 December, and
  nothing stored changes.
- Curation fills a sounding's missing predrill depth, reason of
  termination, collapse depth, groundwater levels and area ratio only from
  copies of the same sounding, never from another sounding that stands in
  its record: from a copy that stands beside it (one of the two reaches
  deeper), and, in a record of one sounding, from the record's sheets of
  values that are left. It gave each sounding of a record what the other
  sheets of the record agreed on, so that a sounding took another push's
  predrill, reason, collapse depth or level, also over its own statement
  that no water was met. A sheet of values of a record that holds several
  soundings, which could be of any of them, gives nothing. On the build of
  3 December, 366 values leave 243 soundings of `curated.db` (109 reasons,
  85 predrill depths, 80 measured and 40 assumed levels, 32 area ratios, 20
  collapse depths); the 20 values that a sheet of values gave the one
  sounding of its record stay; nothing else changes. Of the 89 rows the
  fill wrote to `value_conflicts.csv`, which compared soundings that are no
  longer compared, 87 go; 2, of records of one sounding whose sheets of
  values differ, stay, with the reason `the sheets of the sounding differ:
  none of them is given the value`.
- `gex curate` writes the curated database and its reports under
  temporary names first, and puts them in place together once every one is
  written. A run that could not write a report (a full disk) failed after
  its database had replaced the one before, which then stood beside the
  reports of the earlier run. A run that fails with an error while it
  writes leaves the database and the reports that were there, and nothing
  of its own; one that finds something other than a file in the place of
  the database or of a report is refused before anything is replaced; and
  where a file cannot be put in place, those put in place before it are
  taken back. The file a new one replaces is kept aside under a second
  name (a link where the file system allows one, else a copy) while the
  new one takes its name in one step, so that `curated.db` holds a whole
  database at every moment. A run that is killed while it puts the files in
  place can leave the new database beside reports of the run before; what
  a killed run leaves under its temporary names (`<name>.<16 hex>.part`,
  `.old`) goes with the next run, which removes it at its start and
  nothing else of the folder. What a run stores and reports is as it was.
- A refused SPT test is a reading to curation's pass of identical readings:
  two borehole records whose logs are the same, test for test as their
  files write them, share as many readings as they have tests, refused or
  not. Since a refused test has no N value (`50+`), two records with one
  log refused at every depth but one fell short of the two readings a merge
  needs. A refused test is compared by the cells its file writes of it, so
  never with a count written as one (what the cells do not show, such as a
  penetration, is not compared), and a result in words that is no refusal
  is still no reading; `n_readings` of `not_merged.csv` counts the refused
  tests too. On
  the build of 3 December nothing changes: its readers stored the refusals
  of PDF logs as counts. On the readings of this version, the merges of
  NZGD 18609 and 34078, 62388 and 62302, 116611 and 116609, 127763 and
  127796, and 127764 and 127837 are made again, and 187503 and 186940 are
  merged again by their identical readings. Where near-identical readings
  are compared, a refused test takes part by its figure (the entry above on
  logs compared test against test).
- Curation ranks the values that the sheets of a sounding state as the
  reader of the values does: by the labels of the findings that hold them,
  an area ratio stated by name before the factor of a logging program, and
  a reason under a label of its own before one in a remark. It ranked every
  area ratio and every reason alike, so that the first sheet's was kept. On
  the build of 3 December one value changes: the sounding of NZGD 114464
  (`cpt_id` 20037289) holds the area ratio 0.6 that its sheet `Header ASTM`
  states by name, in the place of 0.85 from the program's field of its
  sheet `Header`, as the stage's own row for the record chose; its
  `value_source` and its row of `value_conflicts.csv` say so. No reason of
  termination changes.
- A copy of a sounding within a record whose depths lie within those of
  the sounding that stands, but for the noise of a number worked out in
  floating point (7.53 m against 7.52999999999999 m), is folded into it:
  it stood beside it as a sounding of its own. Depths a billionth of a
  metre apart are one; a copy that reaches a reading beyond still stands.
  On the build of 3 December, NZGD 86978's sheet CPTU013B (114 readings,
  6.40 to 7.53 m), a copy of the bottom of its sheet CPTU013, is folded;
  no other sounding changes.
- Two records that hold the very same file of a sounding are merged also
  where one of them had folded that copy into another of its soundings
  first: the pass of identical readings fingerprinted only the soundings
  that stood, so whether two uploads were one investigation depended on
  what else one of them held. The copies a record folded are fingerprinted
  for the sounding that stands for them, and the evidence of such a merge
  names them (`folded_copies`). A sounding matched so is folded only into
  one whose depths hold its own. On the build of 3 December, NZGD 17468
  and 20199 (54.5 m apart) are merged, and one sounding of 776 readings no
  longer stands twice. Four merges that the pass of near-identical readings
  made are made by this pass, through such a copy, with the rule
  `identical readings` and its evidence: NZGD 13933 into 2911, and 38410,
  38411 and 38412 into 47562, 47560 and 47561, each under the survivor and
  with the folds it had. No other merge changes.
- Curation does not let a difference of rounding alone keep two copies of
  a sounding apart. Where it compares two traces, within a record and
  between near-identical records, a sleeve friction or a pore pressure in
  which every difference between the two copies is at most half the
  coarser of their resolutions (the smallest step between two of a copy's
  values) counts nothing; the cone resistance always counts, and a channel
  that has no resolution in a copy counts as before: one of fewer than ten
  distinct values, or with a value that is not a whole number of that
  step (a sleeve friction of 0 or 0.2 MPa steps by 0.2 MPa, which is no
  rounding). Each channel's difference was weighed against its mean size
  alone, so that where the sleeve friction or
  the pore pressure was small (a dry sounding) an export that rounds them
  to 0.01 MPa kept two copies apart by itself. On the build of 3 December,
  seven pairs of records of one series uploaded twice are merged, and seven
  soundings stand once: NZGD 230123 and 244643, 230125 and 244645, 230126
  and 244646, 230127 and 244647, 230128 and 244648, 230131 and 244651,
  230132 and 244652. Copies whose pore pressures differ by more than their
  rounding stay apart: a copy in another unit, or one whose pore pressure
  is off by 0.04 MPa and more (root mean square), which curation cannot
  tell from the right one, and so do the copies of NZGD 5537 and 13818
  within their records, which this version had folded by a least size of
  the pore pressure: the 0.5 MPa that it weighed a small pore pressure
  against is gone. The scores in the evidence of 22 near-identical merges
  change (by 0.05 at most); no survivor, rule or fold changes with them.
- Curation compares two traces only at the depths both reach. The grid of
  depths it compared them on could end half a step beyond the shorter
  trace, where that trace's last value was held against the other's
  readings across the gap to its next one, so that a copy equal reading
  for reading to another at every depth both hold could be kept apart. On
  the build of 3 December and on this version's readings alike, 11 such
  soundings are now folded into the sounding they copy within their
  record: those of NZGD 172, 1167, 1170, 1174, 1176, 1304 and 1306
  (tabulated exports that end a reading short of the raw file), and of
  14292, 111881, 237021 and 237038 (the upper part of a longer sheet).
  NZGD 170175 is merged into 171650 (its sounding is the top 215 readings
  of 171650's, 30.9 m and 2 days apart). The copy in 112050 that is the
  top of both its longer sheets is folded into the one it matches itself
  (20036572), no longer into the other (20036573), which no longer holds
  the values it took from that copy. A sounding a copy is now folded into
  takes the values the copy states and it does not (assumed levels,
  predrill depths of 0, a measured level and reasons: 10 soundings change
  their values), and the scores in the evidence of 5 near-identical merges
  change.
- Curation ranks a stated predrill depth by the trace of its sounding: a 0
  yields only to a depth the trace does not contradict. A trace
  contradicts a depth where at least half of its readings more than 0.1 m
  above the depth (of those with a cone resistance) read more than 1 MPa,
  firm ground where a hole should be, or where its last reading lies more
  than 0.1 m above the depth. A 0 stated beside such a depth is taken
  before it, and of two depths the one the trace does not contradict. A
  depth was taken before a 0 on the reasoning that a field holds 0 before
  anything is entered; but where the logger's raw file states 0 and the
  tabulated export a depth, the trace above that depth reads ground pushed
  from the surface, and where the logger itself states the depth, an open
  hole. A contradicted depth is kept where no 0 and no depth the trace
  does not contradict is stated beside it. A
  sheet that states a 0 and a depth itself is judged by its own trace, and
  a sheet of values by the sounding of its file it is weighed with (the
  entry below on sheets of values), else by its record's only sounding.
  The reader of the values, which has no trace,
  still takes a depth before a 0: `as_extracted.db` is as it was. On the
  build of 3 December and on this version's readings alike, 137 soundings
  change their predrill depth: 109 contradicted depths and 11 that the
  trace ends above become 0, and 17 become another depth stated for them
  that the trace does not contradict. No depth becomes nothing and nothing
  else stored changes. `reports/curation/value_conflicts.csv` gives each
  such choice, with the reason `a 0, or a predrill depth that the trace
  does not contradict, before a depth that it contradicts` and how the
  trace contradicts it (`the trace reads firm ground above this depth`, or
  `the trace ends above this depth`): 12 rows are added for sheets whose
  own values are chosen again (a row of a sheet of values names the
  sounding the sheet gives its value to), and 140 rows change the value
  kept or the reason.
- Curation weighs a sheet of values (a sheet with no trace that states a
  level, a predrill depth, a reason, an area ratio or a collapse depth)
  with the sounding of its file that its name ties it to, where it ties to
  exactly one; else with the first sounding of its file that stands, as
  before. Every sheet of values of a file went with the file's first
  sounding, so that where a workbook gives each push a sheet of its own
  (`General (CPT02)` and `General (CPT02a)`, `402 Header` and `402 B
  Header`), the first push took the other's values and the other got
  none. The name is read for its labels (up to 6 letters, 1 to 4 digits,
  at most one letter: `CPTU001B` counts as `1b`, `HN22` as `hn22`) and its
  other words, less the generic words (`GENERIC_WORDS` of
  `geotech_extract/curate/ties.py`, listed in the README) and Excel's
  `Sheet2`; the sheet ties to the sounding whose name leaves the same,
  else to the only one whose name leaves that and more. A tied sheet
  goes with its sounding where that is folded into a copy, and a
  predrill depth it states as a 0 and a depth is judged by that
  sounding's trace. A sheet is tied among all the soundings of its file,
  those the quality filter rejects too, and one place decides for both
  the pass within a record and the predrill depth: a sheet tied to a
  rejected sounding is left as the sheets of values of a file whose only
  sounding is rejected are (the pass within the record gives its values to
  no sounding, and its predrill depth is judged by the rejected sounding's
  trace), and a sheet that ties to none goes to the first sounding of its
  file that stands, whose trace now judges its predrill depth too (the
  file's first sounding judged it, rejected or not). The cells of a sheet
  are not read: a sheet that holds several soundings' values side by side
  or row by row still goes to one sounding. On the build of 3 December
  and on this version's readings alike, 53 sheets in 39 records tie to
  another sounding than the first of their file, and the values of 42
  soundings in 28 records
  change: 37 soundings gain values they held none of (36 predrill depths,
  7 area ratios, 4 measured and 2 assumed levels, 2 reasons; 402 Data of
  NZGD 155215 its level of 0.7 m and predrill depth of 1.5 m) and 5 first
  soundings lose what was another's (2 measured and 2 assumed levels, a
  predrill depth and a reason; 402 B Data of NZGD 155215 its level). No
  value is replaced by another. The source of one more sounding's level
  of 1.1 m changes to the sheet that names it (NZGD 183890). In the other
  11 records the tied sheet states what its sounding already held, or its
  sounding is a copy folded into the first. No merge, fold or standing
  test changes. `reports/curation/value_conflicts.csv` loses 26 rows, in
  those records, where the first sounding weighed the sheets of two
  pushes. Neither holds a sheet tied to a rejected sounding, nor one that
  ties to none beside a rejected first sounding: the one file that holds a
  rejected sounding beside another (NZGD 104610) has a sheet of values
  that ties to none, and its first sounding stands.
- `reports/curation/value_conflicts.csv` lists every value that copies of
  one sounding state differently, where one of them is kept: among the
  copies within a record and the sheets of values weighed with the
  sounding, the value chosen for the sounding; between a sounding and the
  copy of a merged record folded into it, the sounding's own value, which
  it keeps.
  It listed only the values that the sheets of a record still state
  differently after the copies were folded. Four columns are added:
  `cpt_id` (the sounding; empty for the sheets of a record), `sheets` (each
  value with the file and the sheet that state it), `kept` (the value
  kept; empty where none is given) and `why` (the step of the rule that
  chose it, such as `a predrill depth that is not 0 before a 0`). That is
  the reader's own rule by which a copy's predrill depth is taken over a
  stated 0 within a record, now said in the data dictionary, where the
  trace does not contradict the depth (the entry on the predrill depth
  above); across a merge the sounding keeps its own 0. No stored value
  changes. On the build of 3 December, before the rule of the trace, the
  report gains 774 rows: 739 within 727 records and 35 across a merge in
  26 records (704 predrill depths, 51 assumed and 14 measured levels, 3
  reasons and 2 area ratios). In 290 of them a sheet states a predrill of
  0: within a record the 0 was then never kept, and across a merge 2
  soundings keep their own 0 against the copy's depth.
- The data dictionary says what `cpt.source_sheet` holds for a sounding read
  from a text file (whatever its name) or from an AGS file: "0", the name
  of the one sheet such a file is read as; it said empty. Of `finding`, it
  says that `source_sheet` is "0" for a sounding's file read as text, the
  group of an AGS file for a dilatometer test, and empty for a borehole,
  and that `label_row` and `label_column` are the line and the cell of a
  file read as text, and empty for a borehole and for an AGS file. The
  stored values are as they were.
- `read.resolve`, and the readers that take an id, refuse an id in the range
  of the ids of another kind, with the kind whose range it is in: a
  sounding's id asked as a borehole's was `unknown`, which says the id was
  never given, and gave empty tables. The number of a record written as
  text with a fraction of zeros (`"2.0"`, as a column with gaps read as
  text gives it) is the record's number: it was no record.
- A database with tables and no `build_info`, such as the one file of the
  old layout of the releases up to v0.9.0, is refused by
  `read.open_database`, and by the commands that read a database, with words
  that say it has no `build_info`, that the old layout is such a database,
  that the old one is read with SQL, and which note says where its tables
  went; it was called "not a database made by gex". An empty file and a file
  that is no database are refused as before.
- The guard of `gex build-db` against a mass retirement counts what the
  build would retire of the ids that the latest build held, by the build's
  id, which begins with its time. It took as the last build the one that
  the most ids were last held by: after a build allowed to retire more ids
  than it held, that was the build before it, and every later build, an
  identical one too, was refused as retiring all its ids; where two builds
  held as many, the one taken depended on the order of a set.
- `gex build-db` tells a registry of ids that is ahead of the database
  beside it from one that is behind it. A registry in which a later build
  (another workspace that shares it, or a build here that ended after the
  registry was written and before its database took its place) renamed a
  reading was called behind, and the build was refused with the advice to
  make the registry again from the older database, which would have lost
  the ids given since and given them again: it now builds, as with a
  registry ahead by new ids. A registry behind the database is refused as
  before, now with the advice to make it again from the database of the last
  build made with it; one that gives an id of the database to another
  reading, or is behind and ahead of it at once, is refused with words that
  say so and that no remedy is safe, and no command is named. An id that the
  registry holds for another file of the record than the database, as given
  by another build, was given twice (a renamed reading keeps the build that
  gave its id): it is such a disagreement, whichever build was the later.
- `source_files` of `reports/record_summary.csv` names, for a borehole, the
  files its SPT tests and its soil layers were taken from
  (`borehole.spt_source_file`, `borehole.soil_source_file`) besides the
  file of its reading, each file once. Where a borehole standing on its AGS
  file took its tests or its layers from its PDF log, or from a file of a
  record merged into it, the summary named only the AGS file.
- `gex summary` gives a row to a record without data whatever its catalog
  says of it, as the build, which never reads such a record, did not refuse
  it: a state the package does not know gives an empty `source_status`, and
  a time without its offset from UTC is not read (the summary shows no
  time). The summary ended with a traceback on either, after the build had
  passed.
- `gex index` takes a record's place into the coordinate system of each
  boundary file and each raster before it places the record in a boundary
  or samples the raster, where the file's system is another than that of the
  place (a boundary file in degrees, EPSG:4326; a raster in New Zealand
  Transverse Mercator, EPSG:2193); where they are one, the place is used as
  it is. It joined the places to the boundaries and sampled the rasters as
  if every file were in those systems: a boundary file in another system
  left every record it classified without a name (with a warning only), and
  a raster in another system gave the value of another place, or none. A
  boundary file or a raster that states no coordinate system is refused.
  The files of the builds so far are in those systems, and their names and
  values are as they were.
- The settings of CPT extraction, borehole mining, velocity profiles and
  curation are checked for their range and order before a step starts, as
  those of `[parameters.vs30]` were: a count must be a whole number of 0 or
  more, a length, a radius, a pressure, a ratio, a window of days or a score
  of traces 0 or more, a share from 0 to 1, the least likeness of two names
  (`name_similarity_min`) from 0 to 100, the step of a grid and the largest
  depth of metres above 0, and a
  pair of bounds the smaller below the larger (`min_allowed_gwl` below
  `max_allowed_gwl`; the bounds of the hammer efficiency and of the
  velocities 0 or more); a share at which a unit is in doubt may not be
  above the share that decides it. Reversed bounds of the groundwater
  level, which rejected every water reading, negative bounds, counts and
  radii, and shares above 1 were taken without a word. The refusal names the
  setting and what it must be. `min_allowed_gwl`, `max_allowed_gwl` and
  `spatial_radius_m` take a decimal: they were refused one, as "a whole
  number, like the default", because their defaults are written whole.
- A list of entries given under `[parameters]` in a workspace's
  `config.toml` is added to the packaged list: `column_name_combinations`
  and `known_missing_value_placeholders` of `[parameters.cpt]`,
  `record_types` and `density_related_keywords` of `[parameters.borehole]`.
  Its entries follow the packaged ones, each once; no packaged entry can be
  taken out. It replaced the packaged list whole, where the README said a
  name could be added: one placeholder given dropped the packaged ones (a
  -9999 was then stored as a reading), and one combination of column names
  given dropped the others (no CPT then gave a trace). Every other list (a
  pair of bounds, the two unit weights of a soil, the columns of the quality
  filter of curation) is replaced whole, as before. `build_info.settings`
  and the statements of the stages record the lists in force; a workspace
  that gives no list records what it did.
- The CPT trace stage of `gex extract` removes the report of the sheets,
  `results/cpt_sheets.csv`, when it starts, as it empties its folders of
  traces, and what a run killed while the report was open left of it
  (`cpt_sheets.csv.<16 hex>.part`, which stayed for ever); it writes the
  report when it ends, as before. A stage that stopped
  part way (an interrupt, a closed terminal, a full disk) left the report of
  the run before, which names every record of that run, beside the traces of
  the records it had reached: `gex build-db` took them as whole and built
  without the soundings of every record not reached, and
  `gex extract --only cpt-supplemental` read the old report. Both are now
  refused for want of the report. Each trace is written under a temporary
  name and takes its record's name only when whole: a trace cut short by a
  full disk or a stop was a file under the record's name, on which
  `gex build-db` stopped with a traceback.
- A database, a curation run and a Vs30 run made from a checkout of the
  package that had changes not committed say so: `(uncommitted changes)`
  follows the commit in `build_info.git_commit`, `curation_run.git_commit`
  and `vs30_run.git_commit`. A change is one to a file that git tracks,
  staged or not; a file that git does not track is none. They named the
  commit alone, as if its code had made them. Where git cannot be asked
  whether the checkout has changes, the commit is `unknown`, as where it
  cannot be found. The data dictionary says what the mark means, from
  which commit it is written (the commit of 2026-12-04T21:31Z), that a bare
  commit older than it says nothing of its checkout and that
  `package_version` does not tell which; of `vs30_estimates.db`, that its
  `build_info.git_commit` is the Vs30 run's own stamp.
- `gex index` reads a sync's catalog under the gate under which
  `gex extract` reads its mirror: it holds the sync's lock shared, so that
  no `gex sync` command runs meanwhile, and it is refused, in one line,
  while a run of the sync is at its apply or its catalog. It read the
  catalog whatever the sync was doing, so an index could be made of a
  catalog older than the mirror that a later extraction read. The catalog
  is a sync's when it is the one under `source.root`, or the file named is
  `state/investigation_catalog.csv.gz` with a `state/lock` beside it; any
  other is read as before, and the index needs no mirror.
- `gex build-db` refuses, before anything is begun or written, results that
  were not made together, as the statements of the index and of the stages
  say, and names the command that is owed: an index without its statement,
  or a raster of `[context.models]` that is not the file, by its SHA-256,
  that `gex index` sampled (`gex index`, then `gex extract`); a stage
  without its statement (`gex extract`, with `--only` for the stages
  named); results of another record index than the one there; where the
  index was made from a sync's catalog, a stage that read the mirror of
  another sync, or of that sync moved since, or after another run of it
  that moved a file of the mirror (a run that moved none is no other
  state) (`gex index`, then `gex extract`); stages that read the files of
  different syncs, or different states of the source; supplemental values
  made from another `results/cpt_sheets.csv` than the one there
  (`gex extract --only cpt-supplemental`); and a stage run with other
  settings than the configuration's now, named by their keys and never
  their values; where several of the last four hold at once, it names
  each, and one command that cures them all. A statement that is not the
  JSON of a statement, or whose values are not of their kinds, is no
  statement. It took
  whatever results were there as fresh and whole:
  results of an earlier index beside a new one, with `build_info.catalog`
  naming the new; supplemental values of an earlier run of the CPT traces,
  which could store a water level that the rules refuse; and
  `build_info.settings` and the site context's `model.raster_file` and
  `raster_sha256` named the settings and the rasters of the configuration
  at the build, not those the results were made with. A workspace indexed
  or extracted by an earlier version is refused: run `gex index`, then
  `gex extract`. The index's refusal says also where its statement is of
  another index (one copied in or restored).
- `gex extract` refuses, at its start and before any stage clears anything,
  in the words of `gex build-db`, an index without its statement or with
  one of another index; a raster of `[context.models]` that is not the
  file, by its SHA-256, that the index sampled (or is not there); and an
  index made from the catalog of another sync than the one whose mirror it
  reads, of that sync moved, or before a run of it that moved a file
  (`gex index`, then `gex extract`). The build refused
  them only after the hours of the extraction. The statements of the other
  stages are not looked at. A workspace indexed by an earlier version is
  told to run `gex index` first.
- A build of results made by another commit than its own, or from a
  checkout with changes (a stage extracted again after a fix), is built as
  before, and `build_info.git_commit` follows the build's commit with
  `(results not made by this commit)`, or `(uncommitted changes; results
  not made by this commit)`, as the data dictionary says, from the commit
  of 2026-12-04T21:50Z on. It named the build's commit alone.
- `gex index` writes the record index, and the location assignments, with no
  time and no name in the gzip header, as the sync writes its catalog: the
  same content is the same file. Each `gex index` wrote another file of the
  same content (the time, and the random name of its temporary file), so an
  index made again of the same inputs owed a whole extraction to
  `gex build-db` and was refused by `gex summary`. The content is as before.
- `gex summary` refuses a record index that is not, by its SHA-256, the one
  that `build_info.catalog` of the curated database names. It refused only
  an index that lacked a record of the database, so an index made again
  after the build, listing more records or the same records otherwise, was
  taken: each row mixed the database with the newer catalog, and a record
  the build never read was `no data`.
- `gex sync run` takes a file id that a record lists in two entries or
  more as one file that is there while any of its entries is not flagged
  deleted, its name, time and size from the first such entry. It took the
  id's first entry alone: where that one was flagged deleted and a later
  one was not, the held copy was archived as `flagged deleted`, or the file
  never fetched, though NZGD still listed it. Where every entry is live,
  the first stands, as before, and no held file is renamed; every entry is
  live in each of the 59 file ids that the listing of 3 December gives more
  than once within a record (56 of them under two names or more).
- `gex sync run` compares a held file's `LastModifiedOn` with the one
  listed as the instants they name, where both are written with `Z` or an
  offset, to every digit either gives (`.2`, `.200` and `.2000000` are one
  fraction, `.2000001` another): the same instant written another way, with
  another offset or another number of fraction digits, is no change. It
  compared the two as text, and planned such a file as changed at the
  source: archived and fetched again. Both forms stand in the listing of 3
  December (`Z` with 3 to 7 fraction digits in 115,586 entries, `+12:00`
  with 0 to 3 in 95,340), each file's in the same text in the listings of
  both runs so far (the store keeps only the last; the baseline's was read
  from a copy of the store made before the second run dropped it). Any
  other text, a time without an offset among them, and a time missing, are
  compared as text, as before. The store keeps the time as listed.
- `gex sync run` stops in its fetch, before the first file of each call is
  fetched and again before its apply begins, unless `mirror/`, `archive/`
  and `staging/` (and the run's folder in the archive, if it is there) are
  on one filesystem and the caller can write in each, as every move of the
  apply is a link and an unlink within one filesystem; whatever its plan,
  one that moves nothing too. Its words name the folder (or each folder's
  device) and no record; nothing is moved, the run can still be abandoned,
  and builds are not refused. Such folders were first met by the apply's
  moves, after the point of no return: the run stopped in its apply at
  every call, half applied, could not be abandoned, and every `gex
  extract` was refused until the folders were mended.
- `gex sync run` asks for the count when NZGD refuses (401, 403) a known
  record missing from the listing that it asks for directly, as it does for
  a record's links: if the count answers, the key is accepted and that
  record alone is refused. It is kept as known, its files as they are, with
  an event of its own kind (`refused but is not listed`, noted with its
  miss), and the reports name it under a heading of its own (`Records
  refused but not listed, the key accepted`); it trips no safeguard, as it
  puts the listing in no doubt, and costs two requests a run (the record
  and the count) for as long as NZGD refuses it. Only if the count is
  refused too does the run stop, as the key refused. Such a record stopped
  every run before its plan, its words blaming the key.
- The report and the line of `gex sync verify` count each held file once,
  for what was last found of it: a file not had (its blob given up in an
  outage of the file store, say) and then checked by a later call of the
  same verify counts as checked alone. It counted once for each kind, so
  that it was counted twice, and was said to be left unchecked though it
  was checked.
- `gex sync run` keeps a listed text that holds a lone surrogate (half of
  a character, which JSON may carry as an escape and the store cannot
  hold) with U+FFFD in its place, in a record's catalog fields and type and
  a file's name, original name, times and entry id, with a warning in the
  run's log naming the record, the entry and the field; a file id that
  holds one is refused, in words that say so. The store refused such a
  page, and the run stopped at that page of the listing at every call
  until NZGD changed the record.
- On a row of a CPT trace whose cone resistance is a placeholder, a sleeve
  friction or a pore pressure of the size of a value of
  `known_missing_value_placeholders` or of its thousandth, either sign, in
  64 or 32 bits, is stored as empty: the logger's "no reading" in that
  channel's own scale. Beside a cone resistance that is a reading it stays
  a reading (9.999 MPa is a cone resistance of many soundings). On the
  mirror records 153902 and 153903 (sheets CPT01 and CPT02) write a cone
  resistance of -9999 and a sleeve friction and a pore pressure of 9.999
  MPa on every row of their top: those 71 and 100 rows then hold nothing
  and are no longer stored, and the soundings start at 0.71 and 1.00 m.
- A CPT sheet of a logger's rows of pairs under a header of the file's own
  that names each pair's quantity over its values and gives the sleeve
  friction a unit other than the logger's (kPa) is read in the units its
  values bear out: the header's where the median ratio of the friction to
  the cone resistance, over at least 10 rows whose cone resistance is above
  0.2 MPa, lies between 0.1 % and 15 % in them, the logger's where it does
  in those, and the sheet gives no trace where the values bear out neither
  or both, or where fewer rows give a ratio. The trace's notes say where the header's units
  are read. A header of the file's own that names another quantity over a
  pair's values than the pair's name gives no trace wherever it stands
  (`two rows of names over the table give the ... different columns`), and
  one that gives the friction the logger's unit, or none, is read as if it
  were not there. Such a sheet was refused (two rows of names over one table),
  or read in the logger's units where the header stood apart. On the
  mirror the six TT workbooks of the refusal above (records 242072,
  244362, 244363, 244364, 244365 and 244366, sheets CPT01 to CPT06) give
  their soundings, each column the pair's (D, QC, FS, U) in the header's
  units, m and MPa (friction ratios 2.6 % to 4.6 %); the five files of
  named values whose header gives the friction in MPa over values in kPa
  (records 30078, 30080, 30105, 31621 and 31622) are read in the logger's
  units, as before.
- A value of `known_missing_value_placeholders` is matched also in its
  single-precision form, the 32-bit number nearest it, which a workbook that
  keeps its numbers in 32 bits writes (-9.999 as -9.99899959564209); the
  five placeholders of MPa are readings in that form too under a header that
  states another unit. On the mirror 538 sleeve frictions of
  -9.99899959564209 MPa in 12 soundings (records 88834, 88835, 93571, 93587,
  93689, 93981, 93997, 94104, 102767, 102768, 103151 and 103206, sheet
  `CPT_Data`) are now empty, where they were stored as readings. None of
  their rows holds a cone resistance, so each then holds a pore pressure
  alone and is no longer stored: the soundings start 0.26 to 1.83 m lower
  (in 9 of them), or lose one row (102767, 102768, 103151).
- The layers of a borehole (`soil_layer`) are numbered from 1 downward by
  depth, as the data dictionary says: by top, then by bottom (a layer
  without one after those of its top that have one), then in the order of
  the log; and so are its rows of `density_layer`, each table for itself.
  They were numbered in the order of the file's rows, which in 1,406
  readings of the build of 3 December (1,153 AGS, 253 PDF) and in 1,077 of
  `density_layer` was not that of depth (depths sorted as text, two logs
  in one file, a log written from the bottom up). No layer, type, term or
  depth changes; only the numbers. The numbers of the two tables do not
  correspond, and never did: a term pairs with its soil layer by the
  borehole, the top and the bottom (`bottom_depth_m IS bottom_depth_m`).
  In the results of the build of 3 December, made before the layers that
  an AGS file lists twice were stored once (below), that pairs 66,335 of
  72,360 rows of `density_layer` with one layer, 120 with two (those twins)
  and 5,905 with none (no soil type read for the stretch). The data
  dictionary and the README say so; the soil the Vs30 step takes at a test
  is the same for every test.
- An SPT of an AGS file that writes the lengths of the increments in the
  columns of the blows, read as a main drive stopped short, is complete
  where it is of one of two forms and its file says so. The forms: blows in
  four increments under 75 mm in all six columns (a template; the third and
  fourth the main drive in two figures of 150 mm, the fifth and sixth
  empty), and a first increment of 0 blows given 0 mm before five of 75 mm
  (the main drive the last four, 300 mm, which the reading by the first
  150 mm of penetration made 225 mm). The file says so by a main drive of
  300 mm (`ISPT_NPEN`), seating blows that are those of the first two
  increments (`ISPT_SEAT`), two totals that agree, are the blows of that
  main drive and are fewer than 50, and a reported result (`ISPT_REP`) that
  is that count or nothing. Its `n_value` is those blows; it had none. A
  test stopped at 50 blows, whose 300 mm may be a template too, stays as it
  is, as does a test of other figures, other lengths or other words. On the
  mirror's AGS files the 11 tests of 28344 gain their N value (1 to 44),
  and 25440 at 1.0 m and 28242 at 8.0 m theirs (12 and 5, the N their PDF
  logs print), each over 300 mm; nothing else changes.
- An SPT of an AGS file that writes the lengths of the increments in the
  columns of the blows, and the blows in the columns of the penetrations,
  is read with each in its place, also where its lengths are not 75 or
  150 mm in every increment (a first of 60, or 0 and 25, then 75). Its
  lengths were read as blows. It is so read only where both hold: the
  file's totals say so, and most of the borehole's other tests are written
  so. The totals say so when all of these hold:
  - `ISPT_SEAT` and `ISPT_MAIN` are the blows of the first two and of the
    last four cells of the columns of the penetrations;
  - none of the totals is those of the columns of the blows;
  - the columns of the blows make no more than the 450 mm of a whole test;
  - the columns of the penetrations do not hold 75 or 150 in every
    increment. Those are lengths, which totals written as lengths, 150 and
    300, add up to: the blows of a dense gravel under such totals stay
    where they are.

  On the mirror's AGS files, 17 tests of 11 records are so read:
  - 8 that stored nothing have the N that their totals and PDF logs give:
    28242 at 1.0, 2.0, 4.0, 5.0, 6.0 and 9.0 m (2, 4, 10, 5, 20 and 9), and
    28249 at 2.0 and 16.0 m (3 and 16);
  - 3 lose an N for a refusal: 14306 at 14.0 m (50, in the seating drive);
    27480 at 12.16 m (67) and 28303 at 5.0 m (150), in the main drive,
    which their own lengths make 150 and 295 mm;
  - 2 store a main drive stopped short and no N: 25378 at 2.5 m (3 blows
    over 282 mm) and 28261 at 1.0 m (6 over 232 mm);
  - 4 keep their N and gain a main drive of 300 mm: 25383, 25403, 26474 and
    38083.

  The 8,778 tests read so before stay as they were. Nothing else changes.
- An SPT of an AGS file read as a complete main drive from six increments
  under no lengths of the file's own (none, or one figure in all six),
  whose reported result gives a length short of it, stopped short: a length
  short of an increment (above 0 and below 75 mm, the last increment's), of
  a whole test (above 300 and below 450 mm), or one that the file also
  writes in the last cell of the blows (the length of the increment before
  it, or of the test where the length is short of a whole test, the cell
  no blows). Where the length in that cell is short of an increment or of
  a whole test too, the last figures the reported result lists before the
  length tell which: blows where they are the main drive's cells to the
  last (a last increment of 15 blows `8,12,15,15 for 15mm` went 15 mm; the
  count given for the length may repeat the cell), a length where they are
  its cells to the one before (`12,17,21 for 65mm`), and where they are
  neither (a count after the cells, `12,17,21,8 for 65mm`, or too few
  figures), the main drive's blows and length are not stored. It has no
  `n_value`,
  the blows and the length of its main drive as the row gives them, and
  its refusal by the rule of
  every main drive stopped short; it had the blows of the increments as its
  N value. On the mirror's AGS files 5 tests: 9405 at 1.5 m (N 44, now 44
  blows over 245 mm), 10328 at 19.5 m (115; 50 over 215 mm), 11833 at 12.0
  and 13.5 m (50 and 50; 50 over 275 and 265 mm) and 253645 at 15.0 m
  (100; 100 over 230 mm), each `in the main drive`; nothing else changes.
- An SPT of an AGS file read as a complete main drive of exactly 50 blows
  under no lengths of the file's own, whose reported result puts the count
  above 50 with a `>` (`N > 50`), was stopped at 50 blows: no `n_value`,
  and `refusal` `reported`, as its PDF log reads it. It had N 50. A `+`
  (`N=50+`) or other words (`N=50`) say nothing of the kind, and such tests
  keep their N. On the mirror's AGS files 12 tests: 112919 at 24.4 m,
  112920 at 21.3 m, 120775 at 3.0 m, 187538 at 19.5 m, 187932 at 18.0 m,
  187933 at 7.5 m, 187940 at 13.5 m, 187944 at 10.5 m, 187945 at 19.5 m,
  187947 at 9.0 m, 187959 at 6.0 m and 187998 at 9.01 m; nothing else
  changes.
- An SPT of an AGS file read as a complete main drive of six increments
  whose blows are fewer than 50, beside a reported result that says 50 or
  more (`N > 50`, `N=50+`) or names a bouncing, contradicts itself: the file
  does not let the count be known, and the test has no `n_value` and no
  `refusal` (the data dictionary's `refusal` says so in a clause); its
  cells and words stay as written. It had the blows of its increments as N.
  On the mirror's AGS files 6 tests: 120776 at 1.5 m (N 40), 156592 at
  40.5 m (46), 187945 at 1.55 m (3), 187984 at 9.0 m (38) and 188005 at
  1.51 and 3.0 m (2 and 2); nothing else changes.
- In an AGS file whose SPTs and geology (`ISPT`, `GEOL`) name several
  boreholes, a group (the SPTs, the geology, the diameters of the hole or
  of its casing) that names one borehole gives the record its rows only if
  that borehole is the record's: a group that names only another borehole,
  or any one where the record's borehole was not found, gives nothing,
  with the warning a group of several boreholes gives (`warning_no_match`
  in the log). It was taken whole. A file whose SPTs and geology name one
  borehole is read as before, whatever its other groups name. On the
  mirror's AGS files one record is reached, 127862, whose SPT group names
  only the file's other borehole; its tests, which have no count, were
  already left out, so nothing stored changes: its log row and its
  warnings say so now.
- A layer that an AGS file lists twice, in two GEOL rows of the borehole
  with the same top, the same bottom and the same words, is one layer: it
  is stored once, with its soil types and its terms of density once. It
  was stored twice. Rows of one stretch with other words are all kept, as
  before. The files that do so hold the log twice in the group: the whole
  log with legend codes (`GEOL_LEG`, no part of a layer), and rows without
  them that it repeats, never beside their twins (in 6 files a partial
  listing at the head of the group, in 8 one or two rows elsewhere). Of
  their 89 rows without a legend code, 83 have a twin; the 6 others (no
  bottom, no soil type or term read) store nothing, as before. On the
  mirror's AGS files 73 soil layers of 13 boreholes and 64 rows of
  `density_layer` of 8 boreholes (18472, 20880, 21492, 54531, 55380, 55381,
  55382, 55383) go; nothing else changes.
- The packaged list `known_missing_value_placeholders` holds -9876, which
  one logger writes for every quantity it has no reading of, and -7777.003,
  -7776.9996 and -77770, the listed -7777 written with noise in its last
  digits or ten times over. On the mirror they were stored as readings:
  -9876 in the cone resistance, sleeve friction and pore pressure of 1,492
  rows of three soundings (records 125523, 125556 and 125557: 629, 534 and
  329 rows, the top 3.3 to 6.3 m of each) and in 9 rows of record 209293
  (written -9876 in its columns of kPa too, stored -9.876 MPa), which rows
  are no longer stored; and a sleeve friction of -7776.9996 in 9 rows of
  record 170534, of -7777.003 in 8 of 230456 and of -77770 in 8 of 250093,
  now empty. Nothing else of those soundings changes.
- A unit of a CPT header whose raised 2 is written in a broken encoding
  (`kN/mÂ²`: the two bytes of `²` in UTF-8 read one a character) is read
  as the unit. On the mirror the row of units of the sheet `Raw Dileneated`
  of 104 records (243198 to 253228) writes `qc (MN/mÂ²)`, `fs (kN/mÂ²)` and
  `u2 (kN/mÂ²)`: those sheets now state their units, MN/m2 for the cone
  resistance and kN/m2 for the sleeve friction and the pore pressure, where
  the sleeve friction and the pore pressure were judged to be in kPa. No
  stored value changes; the sheets report and each trace say the
  conversions as stated, not as judged.
- A pore pressure of a CPT trace whose header states no unit is taken to
  be in kPa where the sleeve friction of the same table is in kPa, by its
  header or by its values, and the sheets report says so (`the header gives
  the pore pressure no unit and the sleeve friction is in kilopascals: the
  pore pressure is taken to be in kilopascals too`). It was taken to be in
  MPa unless its size said otherwise, and a pore pressure of a few kPa,
  above the water table, passed for MPa. On the mirror 20 soundings, each
  of its own record, stored a pore pressure a thousand times too large
  (records 24174, 159364, 159772, 159874, 161975, 170414, 170746, 175119,
  175239, 175240, 175241, 187550, 200245, 200246, 216807, 225772, 236737,
  237052, 249367 and 249368); they store a thousandth of it, and the 14 of
  them that have a copy in another sheet of their workbook agree with it
  in every row they share, so curation takes each pair for copies of one
  sounding and the curated database holds each such sounding once. A
  table of an AGS file is not judged so: its row of units alone gives its
  units. A pore pressure whose size says kPa, and one whose header states a
  unit, are stored as before.
- A soil description that names no soil type outside brackets takes the
  types of a bracket after words that give the layer only by reference to
  the layer above or by its kind: `as above`, `as per above`, `similar to
  above`, `as before`, `fill`, `topsoil`, `organic topsoil` or `made
  ground` (`As above (sandy SILT)`, `FILL (silty SAND): ...`, `Organic
  topsoil (clayey SILT)`). Not where the text speaks of doubt or of the
  recovery of a core (a question mark, `possibly`, `probably`, `recovered`,
  `no recovery`, `core loss`), nor where the words before the bracket are
  anything else (a weathered rock and the soil it is recovered as). A label
  in brackets (`(TOPSOIL)`, `[TOPSOIL]`, `(<name> GRAVEL)`) is not read,
  whatever its case: in the logs it is as often the name of a unit or a
  note beside the described layers as a layer. Where the description names
  another type, a type in brackets stays unread unless spaces part it from
  them, as before. On the mirror's AGS files 20 layers of 6 boreholes,
  which had no type and were not stored, are stored (9902, 11359, 129198,
  129982, 129983, 153484); on the text of the mirror's PDF logs 38 layers
  of 24 boreholes appear, 3 of them at or within 0.1 m of the top of a
  described layer of another type (40383 at 0.05 m, 88749 at 2.2 m, 153484
  at 34.45 m). No test, depth or other layer changes.
- A term of density is stored once for a layer of an AGS file whose
  description names it more than once (`Stiff CLAY; stiff, moist`): it was
  stored once for each time. On the mirror's AGS files 338 rows of
  `density_layer` go, in 334 stretches of 170 boreholes. A layer that the
  file writes twice (two rows of the same top, bottom and description, in
  8 boreholes) still gives two soil layers and the term twice, once for
  each.
- A term of density of an AGS layer is read only from words of their own:
  its qualifier no longer from the end of another word (`low loose` from
  `yellow loose`, `over dense` from `clover dense`, `very solid` from
  `recovery solid`), nor a term of several words from inside others. On
  the mirror's AGS files 2 rows change, each from `very solid` to `solid`
  (records 209471 at 7.5 m and 220236 at 15.1 m); nothing else does.
- The words that tell that a test was refused, in an AGS file's reported
  result and on the lines of a PDF log's test, no longer take for one a
  word of refusal or of bouncing (`refus...`, `ref`, `bounc...`) that `no`,
  `not` or `non` stands directly before, with spaces, a hyphen or nothing
  between (`N=22, no refusal`, `not bouncing`, `non-ref`); a denial after
  the word (`refusal not reached`) or parted from it by another sign (`no.
  refusal`) is not read. Nor do they take a `>` or `≥` before a percentage
  (`N=22 (ER > 80%)`) or before no figure: a `>` or `≥` tells a refusal
  before a figure that is no percentage (`N>50`, `N = >50`, `> 50`).
  Blows for 75 or 150 mm still tell one, as they may be those of a drive
  that stopped there, and so does `ref`. On the mirror's AGS files and the
  text of its PDF logs no stored test changes: the one AGS test that the
  review took for a complete test marked refused by its words (record
  218783 at 6.0 m, `12/75 mm`, `ISPT_NVAL` 22) has increments that show its
  main drive stopped 76 mm in, 10 blows for the last 1 mm, and stays
  refused.
- An SPT test of an AGS file whose `ISPT_MAIN` of 0 the miner takes for the
  main drive of a refused test (beside an `ISPT_NVAL` of 50 or more, or a
  reported result of 50 or more, or increments of a seating drive) is
  stored with no `n_value` and as refused: `in the seating drive` where its
  increments show it, else `reported`. Where its increments could not be
  read, its `ISPT_NVAL` was stored as a complete N value with no refusal.
  The miner's result now reports such a test `refused` (its file's words
  stay in `reported_as_written`), and the count is made from that. On the
  mirror's AGS files, 11 tests of 6 boreholes (129917, 129918, 129944,
  129979, 241153, 253646), each with an `ISPT_NVAL` of 50 and blows only in
  its seating drive, change from an `n_value` of 50 to `refusal`
  `reported`; no other count changes. A total of 50 or more with nothing
  else is kept as it is written, as before.
- The SPT rows of an AGS file are kept or left out one by one: a row is a
  test where it gives a total (`ISPT_MAIN` or `ISPT_NVAL`, taken or not),
  the blows of its increments or a reported result (`ISPT_REP`), and a row
  that gives none of these is not stored, whether the file leaves its
  columns of totals empty or lacks them. A table none of whose tests gave
  a total was left out whole where its columns were there and empty, with
  the reported results and the increments in it, and kept whole, empty
  rows and all, where a column was missing. And where the miner holds no
  total for a test (the file gives none, or gives one the miner does not
  take, such as a length), its `n_value` is now read from a reported
  result that is wholly
  the blows of its increments, in the forms the files use: six figures
  parted by slashes and commas with two slashes after the second
  (`2/3//4/5/6/7,`), five with two slashes after the first (a seating drive
  in one figure: `1//2/3/4/5 N=14`), or six without two slashes that state
  the N value of the last four (`2,3,4,5,6,7,N=22`); perhaps with the N
  value they come to, which must be theirs, and a note of the rods'
  weight. They are read as six increments of 75 mm are (the last four are
  the main drive). Where the result is written otherwise (pairs of blows
  and millimetres, the two slashes elsewhere, an increment of more than
  50 blows), states another N value, or shows a test that the ground
  stopped at 50 blows (in its seating drive, or before its last increment
  with nothing driven after: `25/25//0/0/0/0`, `2/3//25/25/0/0`), the test
  has no `n_value`, no refusal unless its words tell one, and keeps its
  words in `reported_as_written`. On the mirror's AGS files, the 42 files
  whose tables were left out give 307 tests in 35 boreholes: 217 with an
  `n_value` from their reported result (169 within 0.2 m of a test of the
  record's PDF log, all with the same N value), 47 refused by the words of
  their reported result, 32 refused in the seating drive by their
  increments, 11 with no `n_value`. A row without a depth stays beside
  tests with one, for the database to leave out and count, but is no SPT
  data of the file by itself: a file whose only rows have no depth gives
  no result where it gives nothing else (35585 and 35590, as before).
  Elsewhere, 96 rows that give nothing, in 41 boreholes, are no longer
  stored as tests, and 17 tests in 7 boreholes
  that give no total gain an `n_value` from their reported result (14 of
  them beside a test of the PDF log with the same N value). Every test
  that has a total keeps its count. As the curation takes a borehole's
  tests from its AGS reading where that has any, 34 of those 35 boreholes,
  which have a PDF log with tests, now take their tests from the AGS file,
  whole; 4 of them lose a test the curated database held, which the AGS
  file does not give or does not let be counted: 2390 the refusal at 19.95
  m and 2391 the N value of 37 at 9.6 m (no AGS row there), 55380 the N
  value of 40 at 25.9 m (its reported result has a seating increment of
  119 blows, which is not read) and 55382 the N value of 4 at 19.8 m (its
  reported result states an N value that is not its increments'). And
  18472, whose AGS file now gives no test with a depth (23 empty rows
  went), takes the 7 tests of its PDF log. The rule of curation that takes
  the tests whole from one reading is left as it is.
- A soil type in capitals that is joined to the word beside it by a sign is
  read, as one between spaces is: by a slash (`SILT/CLAY`), a hyphen or
  dash (`CLAY-SILT`, `TOPSOIL- `), a comma, stop, colon or semicolon with
  no space after it (`CLAY,with`, `grey.SILT`), an ampersand or a plus, an
  ellipsis, a `<` or `>` (as of markup: `<br>SAND`), a bracket that opens
  after it or closes before it (`TOPSOIL(organic silt)`, `(soft)SAND`) or
  the character some PDFs put for a space. It
  is not read where a hyphen joins it to a word after it that is no soil
  type (`SAND-sized`), nor where it is the first half of a type broken at
  the end of a line after a hyphen (`SAND- STONE`; none on the mirror's
  text), nor beside any other sign (`BASALT?`,
  `TS=TOPSOIL`, a quote), nor, as before, in brackets unless it is a word
  between spaces with nothing at its ends but a comma, stop, colon or
  semicolon (`(TOPSOIL)`, `(dense SAND)` and `(fine SAND,grey)` stay
  unread, wherever they stand, unless the words before the bracket are a
  reference to the layer above or a kind of layer (see the entry on
  brackets above): a bracket holds a note of the log, such as the unit or
  origin of a layer or the soil a weathered rock is recovered as). An AGS layer whose only types were so
  joined was not stored at all. The AGS and the PDF reading share the rule.
  On the mirror's AGS files 242 layers of 139 boreholes are now stored and
  136 more gain a type (205 boreholes); 1,094 layers whose types stand only
  in brackets, beside a quote or before a hyphen and a word keep what they
  had, 39 of them no type and so no row. On the text of the mirror's PDF
  logs 1,036 layers appear and 407 gain a type (760 boreholes): a page
  whose only descriptions are so written joins its log, and 3 boreholes
  whose PDF gave nothing get a reading of layers alone. No test, depth or
  other layer changes. The gained PDF layers stand at the depths the PDF
  reader gives every layer, where its text begins on the page unless it
  begins with the depths of its layer: of the 653 gained layers whose text
  prints a depth just before its type, 81 lie more than 0.25 m from that
  depth; 7 lie more than 0.3 m below the depth at which the index says the
  borehole ends (71174, 71619, 144871, 253320); 144871, one of the 3, holds
  layers below the end of its hole, and 79991 holds one layer from a page
  of a well log 101.8 m deep.
- A PDF log that prints one stretch of depths over two sheets, each with
  the labels of that stretch, is read as one log. The second sheet began
  another log, so the file held two, and of them the reader kept the one
  that fits the depth of the borehole (the upper or the lower part alone)
  or, where neither does, none. A page now goes on with the log of the
  page before where it is the next page of the file, its labels are those
  of that page, the log came down to that page from a page above it, its
  tests stand below that page's and its descriptions begin no more than
  0.3 m above that page's last, no test of the page is one of that page's
  (its count within half a metre) and the two do not name the same soils
  in the same order. The depths at which a log begins, shown again, still
  begin another log (another borehole, or a copy), as do a copy of the
  last page and the second sheet of another log after that log's first
  page. Counted on the November cache of the PDF logs and 1,422 records
  read from the mirror (38,691 records): 101 boreholes gain the rest of
  their log, 885 tests and 1,258 soil layers in all, 12 of them where the
  file gave nothing; in 37 of them the depths of 110 tests are settled
  again together with the tests gained, none by more than 0.15 m. Of the
  776 tests gained in boreholes that have an AGS file, 702 stand within
  0.15 m of an AGS test of the same count.
- A line of a PDF log that gives the blows of the six increments of a
  test after `N =` and no total (`N = 1,3/4,5,5,5`) gives the test the
  blows of the main drive that its increments make, read as the
  increments of an AGS file without their penetrations are: the last four,
  each of 75 mm (19). Its first increment was stored as the N value. On
  the November cache of the PDF logs and 1,422 records read from the
  mirror, five tests change: four of record 141630 (2, 0, 0 and 3
  become 5, 1, 2 and 15) and one of record 37349 (1 becomes 19). A count
  followed by its increments (`N=19, 1,3/4,5,5,5`) is read as before. Six
  figures that cannot be the increments of one test, which the ground
  stops at 50 blows (a seating drive of 50 blows or more, a main drive of
  more than 50), do not let the count be known: the line gives no count,
  and so no test, where an AGS file's increments would be read as a whole
  drive of any blows. No line of those records is such.
- A test that a PDF log says was refused is stored with no `n_value`,
  with `refusal` `reported`, and with its count as the log writes it in
  `main_as_written` (`>50`, `50+`, `50/75mm`), as a test whose AGS file
  says so is. Its figure was stored as a complete N value with no
  refusal: `N>50` and `N=50+` as 50, `N=25+` as 25. The line of the count
  says so with the words that tell a refusal in an AGS file (a `>` or `≥`,
  a plus after a figure but not between two, blows for a length in
  millimetres other than the 300 mm of a main drive and the 450 mm of a
  whole test, a word such as `refusal` or `bouncing`), and so does a count
  of 50 or more followed by a slash and a figure below 300 without a unit
  (`N=50/75`). The test's other lines (its blows, depth or words directly
  above a count given last or under a count given first, up to the line
  of another test) say so only with blows for a length, on a line that is
  not the seating drive's, or with a refusal named. With a length, the
  blows they give by increment are read as an AGS file's are (a length is
  that of the figure before it, on its line or the next, never blows): the count
  is kept where they make a whole main drive whose blows are the count,
  where the count and the blows are 0, and where they cannot be read as
  one drive and the count is below 50; a drive they show stopped short,
  or stopped before its main drive, is stored refused whatever its blows
  (`reported`, the one form a PDF result has; an AGS file's short drive
  below 50 blows has no N value and no refusal). A refusal named counts
  under a count of 50 or more or one whose own line gives a short length
  (`N=25/15`); and lines that give the total of the main drive short of
  300 mm (`50 blows for 160mm`, the blows of the main drive of the test's
  increments) say by themselves that it was refused. So a test whose lines give its increments of a whole drive
  (`1/75mm, 0/75mm, 2/75mm ...`), its seating drive (`7 for 150mm//`), a
  level with a plus or the next test is not refused. A count of 50 or more with
  none of these is kept as it is written, as before, and so is a count
  whose words of refusal stand on a line of its block that is not one of
  its own (a remark, the line of the next test). A test that a log prints
  twice at one depth with one count is refused if one of its printings
  says so. Counted on the November cache of the PDF logs and 1,422 records
  read from the mirror (38,691 records): 23,218 tests of 6,630 boreholes
  are now stored so (37 of them in parts of logs that a page repeating its
  depths no longer leaves out); no test, depth or layer appears, moves or
  goes.
- Of the worksheets of a CPT workbook whose names are one once their
  hyphens are underscores (`CPT-01` and `CPT_01`), none is read: the sheets
  report has one row for that name, with no trace and the reason, and the
  failure `same_sheet_name`; the supplemental values stage reads no value
  of them. Both were stored as one sheet, `CPT_01`: the report had two rows
  of that name, and `gex build-db` stopped. The other sheets of the workbook
  are read as before, and every sheet keeps the name it is stored by. No
  workbook of the mirror has two such names.
- A cone resistance, a sleeve friction or a pore pressure of a CPT trace
  written in a column whose header states a unit other than MPa is no
  longer taken for a placeholder where it equals one of the five values of
  `known_missing_value_placeholders` that are placeholders only as numbers
  of MPa: -9.999, -8.888, -7.7777, -7.777 and -7.752. Such a value was made
  empty: -7.752 kPa is a pore pressure of -0.007752 MPa. On the mirror one
  value is stored that was not: the pore pressure of -7.752 kPa at 4.71 m
  of record 178584. Every other listed value written as it is, and any
  other value a user adds to the list, stays a placeholder in a column of any
  unit (-9999 under bar or psi, -777 under kPa), as do the five in a column
  that states MPa or no unit; so does a pressure that equals a placeholder
  once its stated unit is applied (-9999000 in a column of kPa), and a
  depth is matched as before.
- A CPT sheet gives no trace where, of rows of names that stand together,
  another row gives a table as long as the one that would be read and puts
  a quantity of it over another column, whichever row that is, with the
  reason `two rows of names over the table give the depth different
  columns` (the first such quantity; failure `no_table`). Of tables as long,
  the one under the row that names the most, then the upper, was read, in
  the columns of its own names. A workbook of a
  logger's rows of pairs (`D`, 0.01, `QC`, 0.5, ...) with a header of its
  own is such a sheet: its header stands over the cells as the workbook has
  them, and the header the stage builds for the pairs, under it, over their
  values moved together. On the mirror the five soundings read so (records
  242072, 244362, 244364, 244365 and 244366, each its record's only one)
  had every column wrong: the stored depth was the cone resistance, the
  cone resistance the pore pressure, the sleeve friction a temperature
  divided by 1000. They are no longer stored, and those records have no
  sounding: their workbook's header gives the sleeve friction and the pore
  pressure in MPa, which their values bear out, where the header built for
  a logger's pairs gives them in kPa. A sixth such sheet (record 244363)
  gave no trace before and gives this reason now. The 394 other traces read
  from a logger's pairs are as they were.
- Where no SPT test of a borehole's table in an AGS file gives a total,
  neither in its columns nor by its blows by increment, the table's tests
  are not stored also where the file lacks the column `ISPT_MAIN` or
  `ISPT_NVAL`, as they already were not where it has both columns and
  leaves them empty. Where a column was missing, every row of such a table
  was stored as a test with nothing in it. On the mirror, 520 such tests of
  17 boreholes are no longer stored (records 26695 to 26698, 38370 to
  38378, 127861, 127862, 127924 and 143906): those boreholes keep their
  soil layers, density terms, water readings and hammer efficiency. (The
  rule is now one a test at a time: see the entry above on the tests of a
  table that gives no total.)
- A continuation line of an AGS 3 file (`<CONT>`) is joined to the row of
  data it continues: each of its cells is added, as written, to the end of
  the cell of the same heading in that row (the files break a line where
  it is full, often inside a word). It was read as a row of its own, its
  cells one heading to the left, so the end of a description continued
  over lines was never read. On the mirror, 16 soil layers of 15 boreholes
  gain what the end of their description names: 4 a soil type and 12 a
  density term (records 127805, 127820, 127822, 127823, 127824, 127852,
  127853, 127855, 127869, 127878, 127881, 127905, 127912, 127934 and
  227608). No layer, test or reading appears or goes. The dilatometer
  stage reads an AGS 3 file whose groups of tests have such a line: it
  refused it as unreadable (no file of the mirror has one). A continuation
  line below no row of data is still a row of its own.
- A record number of a result file of a stage that is not a whole number
  (`7.5`) is refused when a database is built, by every reader of those
  files alike and as a cell that holds no number is (`ValueError`). It was
  read as the whole number below it, which could be another record's. `7`
  and `7.0` are read as record 7, as before. No stage writes such a number.
- The row of units of an AGS 3 file (`<UNITS>`, which stands in the place
  of the unit of the first heading) is read with each unit under its own
  heading; the reader of AGS files gave each to the heading on its left.
  The dilatometer stage, the only one that reads units, read them from the
  file itself; it now takes them from the reader, which says how many cells
  the file writes in the row, so the stage still refuses a file whose row of
  units has more or fewer cells than its headings. An AGS 4 file with a field
  longer than 131,072 characters is read, where the stage's second reading
  of it refused it. No file of the mirror is read otherwise.
- The rows of data of a group of an AGS file are told from its rows of
  units and of types by what each row is, not by where it stands. A group
  without a row of types (or, in an AGS 3 file, without a row of units)
  lost its first row of data: the first SPT test, soil layer, diameter or
  water reading of a borehole, and the first reading of a CPT, whose units
  were then read from that reading. No file of the mirror has such a
  group.
- `gex extract --workers N` reaches the borehole stage: its miners of AGS
  and of PDF files took one worker process for each processor whatever the
  option said. Without the option each keeps its own number, as before.
- `gex index` refuses a catalog that lists a record twice, a catalog that
  lacks a record of the index it would replace, and a location assignment
  that would change, in one line that starts with `Error:`, as it refuses
  everything else: it showed a traceback. The words are the same.
- The reports of `gex curate` are written in UTF-8, as every other file of
  the package is: they took the encoding of the locale, and a locale of
  plain ASCII could not write a name that is not.
- A time of the catalog in a year below 1000 is stored with the year in four
  digits, not without its zeros, and a time that no time in UTC can be (the
  year 1 east of UTC, the year 9999 west of it) is stored as no time: it
  stopped the build. So the placeholder of a time never set, the first
  moment of the year 1, is stored as `0001-01-01T00:00:00Z` where the
  catalog gives it in UTC, and as no time where it gives it east of UTC, as
  the sync reads both. No time of the catalog is such.
- `gex summary` gives a record whose soundings have no depth (a trace
  without one) no depth, as it gives a record without a sounding: it
  stopped with a `ValueError`. No sounding of a build has no depth.
- The hammer efficiency in the text of an AGS file is looked for where no
  encoding of the file can be detected, in the text as the reader of its
  tables then reads it (UTF-8, a byte that is not replaced): it was not
  looked for, with a warning. An encoding is detected for every AGS file
  of the mirror.
- The hammer efficiency of a PDF log is read from the pages of the log that
  was taken. It was read from any page of the file, the last figure in range
  winning, so in a file of several boreholes' logs a record could get
  another borehole's figure (record 128009 got 64% where its log and its
  AGS file give 61%; 237978 88.3% where its log gives 84.6%), a later page
  of notes could stand over the log's own figure (178442: 88% where its log
  and its AGS file give 91%), and a file whose logs were all refused stored
  a report of the figure alone (8 records). Now a file's figure is the last
  on the pages of its log. If they give none, it is the last on its pages
  that belong to no log (a cover, a summary, a page of notes, which give
  the figure of the whole job); in a file of several logs such pages count
  only if their figures are all one, since a page of another borehole's
  log on which nothing was read is a page of no log too (59145: 50% on
  such a page, 75% on others; it now has none). A page that the reader put
  in another log is never used, and a file of several logs of which none
  was taken gives no figure. Where the log's own pages give different
  figures, the last of them that the pages of no log that count give too
  is taken, else the last figure of those pages, else the log's own last:
  the figure is read beside its label, and on some pages a comment beside
  the label gives another percentage. 250740, whose own pages give 55% and
  58%, and 250883, whose own pages give 78% and on one page 70%, keep the
  78% that their covers and their AGS files give. The evidence for pages of
  no log is thin: in files of several logs they gave the stored figure of
  55 records and agreed with the record's AGS file in all 29 that have
  one, but in each of those 29 the log printed a figure too (the same one
  in 27), and no record whose log gives none has an AGS file, so the
  fallback itself is checked by no AGS file. On a view of the cleaned
  mirror, 22 of the 3,548 stored efficiencies change or go: 12 change
  (59139, 59140, 59141 and 59143 from 50% to the 75% of their logs), two
  go (128016, from another log only; 59145) and 8 reports of an efficiency
  alone go (four of these records have an AGS file that gives the same
  figure). Where a record's AGS file gives a ratio, the PDF figure
  disagrees with it for 9 boreholes, 11 before. No test, depth or layer
  changes.
- A PDF log whose objects end without `endobj` is read. `pdfminer` read
  such an object on into the next ones and put something else in its
  place; where the objects were the file's fonts, every character had no
  width, no line of text was found and the file gave "no page has a depth
  scale". The copy of record 181666's log that NZGD lists is such a file
  (the old site's re-written copy of it was not): it now gives the nine
  soil layers that copy gave. Of the 41,833 PDFs of the borehole records of
  a view of the cleaned mirror, it is the only one whose reading changes.
- A sheet is matched to its record by the whole of its label. In a workbook
  that holds every sounding of a series, a velocity profile on the sheet
  `SDMT18_103` was taken under the record `SDMT18_101A`, because only the
  first number of a label was compared. Now every number of a label that
  is joined by `_` or `-`, and a one-letter suffix, must agree (`SDMT-211`
  is not `sDMT211A`), and a sheet named with a number alone of three or
  more digits (`1047`, `1079b`) is compared with the numbers of the
  investigation's labels. No profile of the build of 27 November 2026
  changes. The names of two records are compared as before.
- A column headed `Vs Repeatability` or `Var Coeff.` (how well a velocity
  repeats from one shot to the next) is no longer taken as a velocity
  profile.
- A groundwater level whose cell of origin says `Unknown` is not stored
  (`not given`). It was stored as a stated level. The program that writes
  that origin fills the field of the level with the depth of the hole: so
  in all 9 sheets of the source data that hold a level beside it (4.54 m
  in a hole of 4.54 m whose remark says "No water at EOH").

- The workbook of a dilatometer test in a CPT record is not read for the
  values beside the trace. It is known by a sheet whose name starts with
  `DMT` or `SDMT`; its other sheets have the names of those of a sounding
  (`Test Information`), and what they tell is of the dilatometer's hole.
  One record of the source data (251353) held the depth at which that
  hole collapsed, 0.3 m, beside a sounding of 9.98 m.

- A record that NZGD lists with latitude and longitude 0 is placed by its
  northing and easting. NZGD lists the records made since its relaunch of
  November 2024 that way (22,275 of 220,458 on 25 November 2026), with
  their place in `Northings` and `Eastings` only. `gex index` took the
  latitude and longitude alone, so such a record had no region, district,
  city or suburb, no model values, a latitude and longitude of 0 in the
  database, and stood at one point with every other such record when
  duplicates were looked for. The northing and easting are New Zealand
  Transverse Mercator 2000 coordinates whatever system `EpsgCode` names:
  they agree with the latitude and longitude to within 10 m in 198,305 of
  the 198,321 records that give both. A record that gives a latitude and
  longitude keeps it. `gex index` says how many records it placed this
  way, and names the records that have no place either way.
- A record whose location assignment holds no name at all (`unclassified`
  for its region, district, city and suburb) is classified again by
  `gex index`, and the command says which records gained a location. Such
  a row says only that the record had no place when it was classified,
  and it was kept for ever: NZGD has since given the numbers of 16 test
  entries to real investigations, 13 of which stayed without a location.
  A record that has any name keeps its assignment as before.
- A CPT table that gives its depth twice under one name, as a count of
  centimetres and as a depth in metres (`Depth | Depth (m) | Qc | Fs | U2`,
  the text files of one make of logger since 2024), gives a trace, with
  the depth that stands beside the readings. Such a table was refused,
  with the reason that its names had not been seen together, though they
  are listed: of several columns with one name the leftmost was taken, and
  it was not the depth nearest the cone resistance. 3 records of the
  source data gain a trace, each to the depth NZGD lists for it; no other
  trace changes.
- A stage could hang as it finished, until its last worker process was
  killed: `gex build-db` was seen to do so once. `gex` answers the
  termination signal by leaving the interpreter, its worker processes
  inherited that, and a pool that was left while they were alive ended
  them with the same signal, so a worker could wait for ever on a lock of
  a library's thread. The workers of every stage now end at once when
  terminated, and are left to finish by themselves when the work is done.
- An `ISPT_MAIN` of an AGS file that is not the blows of the main drive is
  replaced by the blows that the file gives by increment (`ISPT_INC1` to
  `ISPT_INC6`). Three kinds of file give such totals, 89 of the 6,639
  borehole AGS files of the source data (1,082 tests):
  - 39 give the number of increments driven: `ISPT_SEAT` is 2 and
    `ISPT_MAIN` 4 in every test, whatever the blows (6 in two files). 24 of
    them give no `ISPT_NVAL` either, so the 4 was the only count stored.
  - 2 give the lengths of the drives in millimetres (150 and 300).
  - 48 give the blows by 150 mm, and as `ISPT_MAIN` the blows of the first
    half of the main drive alone; their `ISPT_NVAL` is right.

  The PDF logs of the same boreholes bear the increments out: of the 630
  tests of the first and third kinds that have a PDF test at their depth,
  611 have the blows of the increments there and one the total of the
  file. An `ISPT_NVAL` that the file gives is kept, and a total that is
  replaced is left empty where the increments cannot be read (9 tests).
  Totals that differ from their increments in any other way are stored as
  the file gives them, since 8 files have wrong increments and right
  totals. Blows given by 150 mm in the first, third and fifth columns are
  now read, so 37 more tests without totals get the blows of their main
  drive (two records had no SPT rows before).
  `results/spt/ags_spt_increments.csv` gains the columns `reason`,
  `ISPT_MAIN_in_file` and `ISPT_NVAL_in_file`, and its `outcome` now says
  what the increments show rather than what is stored.
- An `ISPT_MAIN` of 0 in an AGS file is no longer stored for a test that was
  refused. 1,754 tests of the source data give 0 as the blows of their main
  drive. Most are a sampler that sank, but in 270 tests of 72 files the
  ground stopped the sampler in the seating drive and no main drive was
  driven; 190 of them give no `ISPT_NVAL`, so the 0 was the only number
  stored for very hard ground. A refusal is told by the file's own cells:
  an `ISPT_NVAL` of 50 or more (80 tests); or, where the file gives none, a
  reported result of 50 or more (`N* = 50+`) or increments that show at
  least ten blows and no main drive. The PDF logs of the same boreholes
  bear this out: all 238 of these tests that have a PDF test at their depth
  have a count of 50 or more there. Every other 0 is stored as before.
  `ISPT_NVAL` and `ISPT_REP` are kept as the file gives them, and
  `results/spt/ags_spt_increments.csv` lists each such test with the reason
  `ISPT_MAIN of the file is 0 for a test that was refused`. A borehole whose
  every test was refused keeps its tests, without numbers.
- A workbook of the 1990s formats written without its container (a bare
  stream, as some sounding software writes `.xls` files) is read as a
  workbook by the search for velocity profiles. It was read as text and gave
  nothing.
- Of two copies of a sounding, deduplication keeps the one with more
  measured channels. Two copies are compared on the channels both hold, so
  a copy whose pore pressure is empty matches one that has it; the copy
  kept was then the one with the wider depth range or the smaller ID, and
  the pore pressure could be lost.
- A CPT AGS file whose `SCPT` table holds the rows of several soundings is
  no longer read as one trace (the failure `ags_several_soundings`). Such a
  file is a project's, attached to each of its records; its rows were
  stored together as the trace of every one of them. 37 files of the source
  data.
- A hammer efficiency is stored only if it lies within
  `hammer_efficiency_bounds_percent` (a new borehole parameter, 20 to 150
  per cent by default). A PDF log could give a figure of a few per cent,
  taken from a percentage beside some other "ratio" on the page; and a
  later label without a figure could erase an efficiency found before it.
- A percentage is taken as a hammer efficiency only where the text says it
  is the hammer's: the word "ratio" counts only with "energy", "hammer" or
  "efficiency" near it. Before, any "ratio" would do, so a PDF log could
  give its sampler's area ratio and an AGS file a percentage from a soil
  description ("SANDSTONE (65%)", after "high ratio of broken faces"). In the
  text of an AGS file the figure must also stand within 200 characters of
  its label.
- A CPT column is no longer lost because a column to its left has a name
  that is known not to be it. `Depth` after `Target depth`, or `u` after
  another rejected name, was thrown out with it; the pore pressure was then
  taken from an unrelated column (often `Bq`) chosen by its values.
- A supplemental value written without its leading zero is read whole:
  `SWL .98` is a groundwater level of 0.98 m, not 98 m.
- A remark that a sounding stopped short of its target depth, or before
  it, is no longer read as "target depth reached".
- The header rows of a CPT text file are joined the way those of a sheet
  are. A name over its unit (`u` over `MPa`) is now found, where the two
  joined with an underscore were not. In a whitespace-delimited file a unit
  goes with the name it stands under, so a file with right-aligned columns
  no longer has every name one column to the right of its values. Where the
  values have a column that no name stands over (a row number or a time on
  the left), each name goes over its own values.
- A CPT text file that holds another table after its trace (a table of soil
  layers, say) is extracted. Before, the words of that table made every
  number of the file read as text, the trace was taken to end at its first
  row, and the file failed with all four columns missing.
- A CPT text file (`.csv` or `.txt`) that has only the four columns of a
  trace (depth, cone resistance, sleeve friction, pore pressure) is
  extracted. Before, such a file always failed with
  `unable_to_load_csv_or_txt`, because the loader needed a fifth column.
- The values found in a CPT sheet whose name has a hyphen (its termination
  reason, groundwater level, tip net area ratio and predrill depth) now
  reach the CPT of that sheet. Before, the trace was stored under the name
  with an underscore and the values under the name with the hyphen, so the
  two never met in the database built by `gex build-db`.
- SPT readings and soil layers of boreholes read from PDF logs are stored
  once. Before, almost every such borehole had each of them twice, because
  a record's folder holds its log under the name NZGD gives it now and under
  the name it had before NZGD renamed its files, and both were mined into
  one report. Now one file supplies the record's report (the one with the
  most SPT readings), and a reading that a log prints twice is stored once
  (which files are mined: see the first entry under Changed, on every PDF
  file of a borehole record). A log that is split over several files, each
  with its own range of depths, is put together, and the report's source
  file then names them all (separated by `; `). A file whose depths start
  below the depth at which the index says the borehole ends is not taken as
  a part of its log. A report without a hammer efficiency takes that of
  another part, or of a page of the record that gives nothing else. A file
  that is left out although it holds readings or soil layers that the
  stored report does not is named in a warning.
- A borehole record whose AGS file logs several boreholes is matched to the
  borehole its investigation name gives in full. Before, a borehole whose
  name is the start of another's could be taken instead: a record named
  `BH-t10` or `BH-t12` was given the data of `BH-t1`.
- One AGS file is mined for a borehole record: the one named for the record.
  Before, a stray copy of another record's file in the record's folder was
  mined too, its rows went under the same report, and which file's values
  were stored depended on the order of the folder. A warning names each AGS
  file that is left out.

### Added

- `gex extract WORKSPACE --record ID ... --to FOLDER` extracts only the
  chosen records, into `results/` of a folder of their own, so that a
  change of the code or of the settings can be tried on a few records in
  minutes, where the whole extraction of the real data takes about 2
  hours. `gex compare WORKSPACE FOLDER` then compares them with the
  workspace's results: only their files and their rows (a row whose
  `nzgd_id`, as text, is a chosen id), of the kinds extracted. A line
  names what it leaves out: the files that are not one record's, or that
  count over all the records of a run, such as `supplemental_unread.csv`,
  whose own copy in the folder counts the chosen records only. Two folders
  of the same chosen records are compared in those files too. Each record
  gives there the results that the whole
  extraction gives it. The folder holds the rows of the chosen records of
  the workspace's index, the results of each kind of extraction asked for
  (`--only`), and `results/chosen_records.json`, which names the records,
  the kinds, the workspace (its whole path), its index and the code; it
  holds no statement, no database and no `config.toml`, so no build takes
  it: the whole `gex extract` is still run before `gex build-db`. Nothing
  of the workspace is written. Everything in `FOLDER/results` is removed
  first; a name directly in it that the command never writes there is
  refused, and then nothing is removed. A folder that is
  the workspace or lies in its `results/`, in the folder of the source
  files or under `root`; a folder that holds the workspace, the folder of
  the source files, the folder `root` names or the registry of ids; a
  folder that holds anything that the command did not write, also a name
  in its `results/`; a record not in the index or without a folder of
  source files; and an index that `gex extract` refuses, are each refused
  in one line before anything is removed or written. While it runs, the
  note of the sync's lock names it with its `--record` and `--to`. The
  README says how, in [Trying a change on a few
  records](README.md#trying-a-change-on-a-few-records). Nothing that the
  package stores changes.
- A researcher under an account of their own can now read a sync's data
  folder that another account owns, and may not write in. `gex index` and
  `gex extract` hold the sync's lock shared with the lock file open to read
  only, and with no note where none can be written (a note that cannot be
  written for another cause, such as a full disk, is said as a warning);
  and they read the sync's store as `gex sync status` does, writing
  nothing beside it.
  Before, both ended with `[Errno 13] Permission denied` on `state/lock`,
  or could not read the store (`attempt to write a readonly database`). A
  `gex sync run` is still refused while such a reader holds the lock: its
  refusal names a process that left no note, and `gex sync status` does not
  list the reader among `readers`. A lock file that is not there and that
  this account cannot make, and a store with changes that a command cut off
  left and that this account cannot take in, are each refused in one line,
  which says what the owner does. Such a researcher builds in a workspace
  of their own, with a copy of the registry of ids: the new recipe
  [A workspace of your own on the shared data](docs/tasks/a-workspace-of-your-own.md)
  shows how. Their builds give every test that the shared registry knows
  the id of the shared build; the ids they give to other tests are
  provisional, so their databases are for checking a change, never to hand
  over. Nothing that the package stores changes.
- `gex build-db` removes what a build killed outright left of its own two
  databases under their temporary names (`as_extracted.db.<16 hex>.part`,
  `site_context.db.<16 hex>.part` and their journals), as `gex curate`
  already did for its own. It removes them once the results, the rasters
  and the place of the registry of ids have passed its checks, and before
  it reads the registry: so a build that the registry then refuses (none
  there, one there with `--first-build`, one behind or one that
  disagrees, or a mass retirement) has removed them too. Nothing removed
  them before, and on the real data they are gigabytes. No other file is
  removed, and no folder of such a name.
- `gex compare BEFORE AFTER` compares two folders of results (or folders
  that hold `results/`) and says what differs: for each kind of result, the
  files that differ and those on one side only, the records whose results
  differ, and the first values that changed. A statement is compared as
  JSON without its times, commit and version, and a `.gz` file
  decompressed. It writes nothing. The exit status is 0 if the two are
  equal, 1 if they differ and 2 if they cannot be compared: what it cannot
  read or did not compare is never `Equal.`, such as a folder it cannot
  read, a link to a folder, the same folder twice, or a folder of chosen
  records of other kinds. With `--no-values` it prints no value taken from
  a file, for what will leave the computer or be read by an assistant: a
  column of a CSV file is named there only if the package writes that name
  (the new list `result_files.CSV_COLUMNS`, which a test holds complete),
  else by its place, since a file without its header line has values where
  its names should be. The
  recipe Add a column name or a layout shows that nothing
  else changed with it, in place of `diff -rq`. Nothing that a build stores
  changes.
- `gex compare A.db B.db` compares two databases and says what differs: the
  schema, by the names of what differs; the tables on one side only; and
  for each table that differs, its rows paired by their primary key (the
  keys only in A, only in B and whose rows changed, the first 20 of each,
  or 5 for a key of several columns, and the columns changed with their
  counts), or in their stored order where the table has no key of its own.
  It leaves out the columns that say when and by which build a row was made
  (`compare_outputs.BUILD_COLUMNS`, which a test holds to the databases of
  a build), and says which it left out. When both hold `id_registry`, a
  line `ids of A that B does not keep: <n> of <n>` counts the ids of A that
  B does not give to the same record of the same source by the same build;
  an id that B lists as retired counts as kept. Any number but 0 makes the
  two different. With `--ids-only` it compares that alone, in seconds. It
  opens each database read-only and writes nothing anywhere, so it needs
  no right to write in the folder of either: a researcher compares their
  build with the last shared build, which another account owns. It reads
  both tables side by side, 10,000 rows at a time, never by a query that
  copies a table. For the package's databases SQLite reads each key in
  order from an index, so the memory does not grow with the table; a table
  of another program whose key compares text otherwise (such as `COLLATE
  NOCASE`) is sorted in memory, which took 1.7 GB for a made-up table of
  ten million rows. On the real databases of December 2026, two builds of
  the same data were `Equal.` in 187 s for `curated.db` (68 million rows)
  and 211 s for `as_extracted.db` (78 million), with at most 152 MB of
  memory; `--ids-only` took 1.5 s. With `--no-values` it prints no key
  that holds anything but whole numbers. What it cannot compare ends with
  the exit status 2, never `Equal.`: a file that is not a database, or is
  cut short; the same database twice; a database and a folder; a log with
  changes beside a database; a table that cannot be read; or a table whose
  keys do not rise in the order the comparison needs (text stored in
  UTF-16, or a key that is NULL or given twice). The words of an error of
  SQLite are never printed, as they can quote a value of a row. `Equal.`
  speaks of the schema and the rows, not of whether a file is sound: a
  damaged file can still give `Equal.`, or wrong counts; check 5 of Run a
  sync and a build runs `PRAGMA quick_check` on the databases handed over.
  The recipes no longer have their readers save and edit the scripts
  `compare_databases.py` and `kept_ids.py`: Add a column name or a layout,
  Run a sync and a build, and A workspace of your own on the shared data
  give the command instead, with what it prints on the practice workspace.
  Nothing that a build stores changes.
- `python -m geotech_extract`, and `python -m geotech_extract.cli`, run
  `gex` where the command `gex` is not found:
  `python -m geotech_extract index my-workspace` does what
  `gex index my-workspace` does. Importing either module runs nothing.
- `python -m tests.synthetic_workspace FOLDER`, given in the folder of the
  repository, makes the practice workspace of the guides in a new or empty
  folder: nine made-up records with files of every kind that the package
  reads (the records of the tests, and a ninth CPT record whose sheet gives
  no trace), and the inputs that its configuration names. It refuses a
  folder that is a file or that holds something, and then writes nothing.
  Getting started builds it.
- A practice data folder: a data folder whose `<root>/nzgd/` holds the file
  `practice-folder.txt` is a made-up sync, for practice. `gex sync run` and
  `gex sync verify` never read the API key for it: where they would read
  it, they are refused, in one line that says so and names the practice
  command, before any run is begun or taken up, so nothing is asked of
  NZGD. On every other folder they do what they did. `gex sync status`
  says whether the data folder is one: the key `practice` of its JSON, and
  a line after `Data folder:`. The practice command of the tests,
  `python -m tests.sync.practice`, makes such a folder in a chosen state,
  and gives the steps that ask NZGD on it against the made-up NZGD of the
  tests, for the guides.
- `gex sync status` says how the sync stands, and what the next
  `gex sync run` will do: the last run, its phase, whether it ended, stopped
  or was interrupted and why, where its report, plan and log are, and the
  configured `types` beside those of the last run that ended as done, with
  the records listed of each. It asks NZGD nothing, needs no key and never
  changes the store. The sync stands in one of nine states: `no_run_yet`,
  `working`, `done`, `planned`, `ended_stopped`, `waits_for_a_person`,
  `next_run_takes_it_up`, `next_run_ends_it` and `half_applied`; a line
  `Do:` says what a person does in each, and says so where no person is
  needed but 3 runs or more in a row have not ended as done. With `--json`
  it prints one JSON
  object for a program (the README lists its keys, among them `readers`,
  the commands that read the mirror now, and `mirror`, by which a program
  tells that a build is due), and, when the state cannot be read, one
  object that says why; the exit status is 0 whenever the state was read.
- `gex sync status` says when the run that has not ended carries out a
  plan that `--allow-large-plan` let through. A line `Let through:` names
  the safeguards, and `Do:` says to read the plan first: the next
  `gex sync run` carries it out as it stands, with the types the run began
  with, whatever `types` says now. Before the run's apply, `Do:` names
  `gex sync run --abandon`, which ends the run with nothing in the mirror
  moved; from its apply on, it says that the run can only be finished. The
  line `Read:` names the recover recipe, which has an entry for this case,
  and the JSON has the key `run.safeguards_let_through`. Before, status
  said "no person is needed" and "give gex sync run when you choose", also
  after `types` was fixed. A run with no plan let through prints what it
  printed.
- Each stage of `gex extract` states, when it ends, what its results were
  made from, in `results/statements/<stage>.json`: when it began and ended,
  the SHA-256 of the record index it read, the sync's last run that moved a
  file of its mirror (archived, renamed or fetched one in; or an adoption)
  where the files are a sync's mirror, the settings it was run with
  (its sections of `[parameters]`), the version and commit of the package,
  and, for `cpt-supplemental`, the SHA-256 of the `results/cpt_sheets.csv`
  it read. A stage removes its statement when it begins and writes it last,
  so a stage that stops leaves none. A stage whose record index changed
  while it ran fails and states nothing. Nothing else that a stage writes
  changes.
- `gex index` states beside the index, in `results/statements/index.json`,
  what the index was made from: the catalog's name and SHA-256, with the
  sync's last run that moved a file of its mirror where it is a sync's
  catalog; each
  boundary file, with the files of its name beside it, and each model's
  raster, by name and SHA-256; the SHA-256 of the index it wrote; when it
  began and ended, and the version and commit of the package. An index
  whose making stopped, or was refused for its catalog, has none.
- `gex vs30 <workspace>`, an optional step, estimates Vs30 for every
  sounding of `curated.db` and every borehole with SPT tests: by seven
  published correlations of CPT to Vs and two of SPT to Vs (those of
  `vs_calc`, of the Vs30 project, rewritten), each with three published
  ways of making Vs30 of a profile of Vs. Each correlation and way was
  checked against its paper, McGann et al. (2015) against its authors'
  report; the unit weight of a CPT reading (Robertson and Cabal 2010) and
  the soil behaviour type index of Robertson and Wride (1998) against
  secondary sources only. The estimates are not
  part of the published database: they go to a file of their own,
  `databases/vs30_estimates.db`, of the build of `curated.db`, which says of
  every estimate which correlation and way of making Vs30 gave it
  (`vs30_method`, with the citation and what it was checked against), what
  was assumed and where it came from (`vs30_input`), and, where there is no
  estimate, why (`vs30_estimate.outcome` and `reason`). Its settings are
  under `[parameters.vs30]`. `gex combine --with-vs30` puts the estimates
  in one file with the tests, `databases/combined_with_vs30.db` (role
  `combined with vs30 estimates`), which `read.open_database` opens as a
  combined file; it refuses estimates of another build, of another
  curation of the build (`vs30_run.curation_started_at`: after
  `gex curate`, run `gex vs30` again) or of another version of their
  shape, and an `--output` named `combined.db`. Without `--with-vs30`,
  `gex combine` makes the file it made before, and refuses an `--output`
  named `combined_with_vs30.db`.
  - An estimate whose profile starts below 3 m (`max_profile_start_m`), or
    has a gap of more than 5 m within the depth it averages to
    (`max_profile_gap_m`), is `not eligible`, the limit named in its
    `reason`: it would rest on velocities held over several metres. `inf`
    lifts a limit; the run says how many it withheld and how to raise them,
    and `vs30_run` records the limits it used.
  - An SPT test with an N of 0 takes the model of Kwak et al. (2015) for a
    sampler that sank with no blow only where the soil that stands for it is
    sand, silt, clay, ash, peat or topsoil, or the borehole has no log; in
    gravel, cobbles, boulders, sandstone, siltstone, basalt, asphalt or
    concrete it is taken as no count and the test is left out
    (`vs30_input.tests_with_n_zero_not_used`).
  - A sounding's readings at a depth less than its predrill depth
    (`cpt.predrill_depth_m`, where it is a number above 0) are left out, as
    the curated database states the depth, without judging it against the
    trace; a reading at the predrill depth is kept, the two depths compared
    to the nearest millimetre, so that a reading stored a hair above it
    (1.599999 m for 1.6 m) counts as at it. A profile can then begin no
    higher than the first reading at or below the predrill depth (a
    correlation that has no velocity at that reading begins below it);
    where that reading lies below the limit on a profile's start (3 m by
    default; `max_profile_start_m`), the estimates are withheld. A predrill
    depth below the whole trace leaves no reading and no estimate.
    `vs30_input.readings_above_predrill` counts the readings so left out,
    which `readings_left_out` counts too, and the run says in how many
    soundings it left some out. The file of estimates is of version 2
    of its shape; `gex combine --with-vs30` refuses one of version 1 (run
    `gex vs30` again).
- `gex sync baseline <workspace> --mirror <folder> [--other-names <file>]
  [--earlier-catalog <file>] [--apply]` adopts, once, a folder of files held
  before the sync as the mirror, for a sync store that knows no record yet.
  Without `--apply` it is a dry run: it lists NZGD as a run does, asks for
  each record of the earlier catalog that is `Published` there and that the
  listing lacks, matches each file of the folder to a listed file within
  its record's folder (by the listed name or an other name; the newest copy
  kept), and writes a plan and a report into `state/runs/<run>/`: the table
  of what adopting the folder would do with its total, the records no
  longer listed whose folder holds files, the first 20 lines of each kind
  of action as `from → to`, and what is left to fetch. Nothing in the
  folder or the mirror changes. The folder must be given by its own path
  (not a symbolic link), outside the source's folder and on its filesystem.
  The baseline is left unfinished at its plan and taken up whatever its
  age, so its listing is asked for once; a second dry run asks nothing, and
  the key is read only when a request must be made. The dry run ends by
  looking at its plan as `--apply` will carry it out, the folder standing
  for the mirror, and stops, naming the entry, at a folder that cannot be
  adopted as it is (a named pipe; a folder named `_loose` or `manifest.tsv`
  directly in the folder, in any case, names the archive keeps for its own);
  and it puts the rows the store is to learn to the store's own checks,
  keeping none, and stops, naming the record, at a row the store would
  refuse. A `CreatedOn` of a year before 1000 (`0001-01-01T00:00:00`, what
  a .NET service gives for a date never set), and a held file's time of a
  year before 1000, are kept with the four digits of their year. With
  `--apply`, given the dry run's inputs, every call until the folder has
  moved makes the plan again and has it looked at, by the engine and by the
  store's checks, and stops before anything moves if the folder changed or
  a row would be refused; else it moves the folder in as
  `<root>/nzgd/mirror` by one rename, renames the files it keeps, takes the
  others to `archive/<run>/` with a line each in its `manifest.tsv`,
  removes the empty folders, writes every record and file into the store,
  hashes every held file (SHA-256), writes the catalog of records to
  `state/investigation_catalog.csv.gz`, and adds what it did to the report.
  It makes no request, deletes and overwrites nothing, and an apply that
  stops is taken up where it stopped by the next. Once the apply has begun,
  and after it, a dry run is refused with where the baseline is, whatever
  `--mirror` names. `gex sync baseline <workspace> --abandon` gives up the
  baseline that has not ended, unapplied, while its folder has not moved
  (its dry run stopped or made its plan, or its apply stopped before the
  move with nothing done and the mirror still empty): it is ended as
  stopped, nothing is read, asked or moved, and `--mirror` is not needed;
  the next dry run lists again.
  The refusal of `gex sync run` while a baseline waits names `--apply` and
  `--abandon`. The README says what to do before the first `--apply` (stop
  whatever reads or writes the folder; there is no undo; a large folder
  takes hours) and after it (`files_dir` and `investigation_catalog` name
  the mirror and the new catalog). See "Adopting files you already hold" in
  the README.
- `gex sync run <workspace>` carries its plan out: it fetches each file to
  fetch from NZGD's file store into `staging/` (a download cut short goes
  on by range; its length and, where the file store gives one, its MD5
  checked; a link run out asked for again), moves it into the mirror,
  takes what left NZGD or changed there to `archive/<run>/` with a line in
  its `manifest.tsv`, renames what NZGD renamed, writes each record's rows
  in the store in the one transaction that marks its actions done, writes
  the catalog `state/investigation_catalog.csv.gz`, drops the listings of
  earlier runs from the store, and writes the run's report: how it ended
  and what the next run does, the counts, the plan with what of it was
  carried out, the safeguards let through, "What left NZGD" (records no
  longer listed, first missed, that answer but are not listed, that left
  the configured types, listed again; each file archived as no longer
  listed or flagged deleted, with its place in the archive), the files
  fetched, not fetched (and why) and checked against the file store, the
  catalog, and every event. One line says the files fetched, archived and
  renamed. A held file never checked whose record is asked for its links
  is checked against its blob, and one that differs is marked for the next
  run to archive and fetch. A file that cannot be had, or a record whose
  rows the store refuses or whose moves the folder no longer allows (a
  file to archive taken away by hand), is passed by or held back, the run
  ends as done, and the command succeeds: the line and the report say how
  many, and the next run plans them again. A plan that trips a safeguard
  stops the run at its plan before anything is fetched; its one line names
  the findings, the plan and the report, and until when the flag is taken
  (24 hours after the run began). `gex sync run --allow-large-plan` carries
  out only a plan an earlier call wrote: taking up a run waiting at its
  plan within those 24 hours, it makes the plan again from the same
  listing, without listing again, and carries it out if it is the plan
  written before, action for action; another plan is written in its place
  and the run stops again. Given when no run waits at its plan (none, one
  still listing, one too old, or one `--plan-only` ended), the flag is
  refused, asking nothing and changing no run; with `--plan-only`, or for
  a run past its plan, it changes nothing. A plan the apply would refuse
  stops the run at its plan too, and neither the flag nor `--abandon` gets
  past it: a new run lists again and stops in the same way; the folder is
  mended, and the next `gex sync run` goes on. A known record that the listing
  lacks and that NZGD still gives is kept as known, and the plan's
  safeguards name it (a plan-only run lists it and ends); the run is no
  longer ended for it. A run that stops (a signal, a closed terminal, a full
  disk) is taken up where it stopped, its report saying where and why (a
  run cut off by a crash or a kill leaves its report saying it is under way
  at its phase, written at the start of every call but a plan-only one, so
  while it lists and plans too; only a plan-only run's report says `plan
  only`); a closed terminal (SIGHUP) now ends any `gex` command as
  SIGTERM does, unless SIGHUP was ignored when the command started (as
  `nohup` leaves it: the command then outlives its terminal): a file in
  staging is not
  fetched again, and nothing is moved twice or left under two names; once
  its plan is final (from the fetch on) a run is taken up whatever its age
  and with the types it began with, `--plan-only` is refused for it, and
  in its apply or catalog it needs no key and asks nothing. `staging/` is
  emptied, at the start of every call but a plan-only one, of all but the
  files the run fetched. `gex sync run <workspace> --abandon` ends the
  unfinished run before its apply (when its listing may be wrong: known
  records missing from it still answer, say), with no key and no request;
  the next run lists again and empties
  staging; while only a baseline waits, `--abandon` points to
  `gex sync baseline --abandon`. A request the standard library cannot send
  (an address of a proxy in the environment it cannot read) stops a
  command of the sync with one line, as other stops do, where it ended in a
  traceback. See "Keeping a mirror of NZGD" in the README.
- Every `gex sync` command refuses, in one line and before its lock, a
  source's folder (`<root>/nzgd` and its `state/`, `state/runs/`,
  `mirror/`, `archive/`, `staging/`) that another account owns or that its
  group or others can write, naming its owner and mode and the mend
  (`chmod -R g-w,o-w` by its owner); it makes what it makes under a umask
  of 027 (folders 750, files 640); and it opens no run's log, lock or run's
  folder through a symbolic link.
- A file whose blob is longer than the disk of `staging/` has free, less a
  reserve of 1 GiB, is not fetched (that file's failure, nothing written);
  nor is one whose link names the API's own host: no request goes there
  uncounted by the client's limit. A number of more than 20 digits in a
  header, and a redirect whatever its `Location`, is an answer not expected,
  in its usual words. The client's limit keeps a margin of 2 s past its
  window of 300 s.
- Any `gex sync` command of this version, a refused one and `--abandon`
  among them, brings a store of schema version 1 to version 2, one way;
  the refusals say that no run was changed, no longer that nothing was.
- A listed name the rule of names cannot store (nothing left, more than 239
  bytes, ending `.part`) no longer stops every run: the file is stored under
  its id, with the listed extension (`<id>.pdf`). Every name that could be
  stored before is stored as before; a baseline still stops at such a name.
- `gex sync verify <workspace> [--records N] [--replace-uploads]` checks
  each held file never checked (those a baseline adopted) against its blob
  in NZGD's file store: one pass, in order of id, over the listed records
  of the configured types that hold one, a request to the API for each
  record's links (within the client's limit) and a HEAD for each such file
  (its length, and its MD5 where the file store gives one). A file the same
  is noted as checked, with the blob's ETag; a PDF of the listed size whose
  blob is of another length (the upload as it was) is passed by and noted,
  or with `--replace-uploads` marked as one that differs; one that differs
  is only marked, its copy left where it is, and the next `gex sync run`
  takes it to the archive and fetches it anew. It changes nothing in the
  mirror, the archive or `staging/`. A verify is taken up where it stopped,
  whatever its age, after the last record checked; `--records N` ends a
  call after N records. It writes its report and log into
  `state/runs/<verify>/` and prints one line, which says what is left
  unchecked; the report counts the records checked, the files found the
  same and the uploads passed by, each once, and lists the other events.
  It is refused while a run or a baseline has not ended; a run does not
  wait for it. A record whose requests fail for good (ten failures in a
  row, or no answer) stops a verify, and a run in its fetch, once: the stop
  is noted at the record, and the next call passes the record by and goes
  on (its files stay unchecked, or to fetch). That stop alone: a request
  to slow down that stops the client (the third 429, or one that asks for
  more than an hour), a request that cannot be sent, and the key refused
  for everything stop every call at the same record, and pass nothing by.
  A record whose links NZGD refuses (401, 403) while it still answers the
  count is a record whose links were not had, and no stop. A verify not
  ended is taken up only under the types it began with: from a workspace
  of other `types` it is refused, asking nothing, in one line that names
  its types, how far it is and the ways on; `gex sync verify <workspace>
  --abandon` (alone) ends it as stopped, with no key and no request, what
  it marked staying marked, and the next verify begins a new pass. Its one
  line names the types of its records. See
  "Checking held files against NZGD's file store" in the README.
- `gex sync run <workspace> --plan-only` lists every record of NZGD with
  its files through NZGD's API, compares the listing with the sync's store
  and the mirror under `source.root`, and writes a plan (`plan.tsv`), a
  report for a person (`report.txt`) and the run's log (`run.log`) into
  `state/runs/<run>/` under the source's folder. It changes nothing in the
  mirror, the archive or `staging/`. The key is read from `NZGD_API_KEY`; the client asks at
  most 250 requests in any 300 s, one at a time, and the wait NZGD asks
  for with a 429 is kept for a run begun after a stop. A run that stops is taken
  up where it stopped by the next, if it began less than 24 hours before
  and keeps the files of the types configured now. More known records
  missing from the listing than `max_records_gone` stop the run before
  any is asked for and end it, so that the next lists the source again
  (raising `max_records_gone` has them all asked for); one that NZGD still
  gives is kept as known and named among the plan's safeguards. The
  report names the safeguards the plan trips, whose limits
  `[source.sync]` sets, among them a configured type of which NZGD lists
  no record. A held file that NZGD changed is planned to the archive and
  fetched again, whether or not its name changed. A file that NZGD lists
  under two records is planned for each, a copy in each record's folder.
  See "Keeping a mirror of NZGD" in the README.
- `gex extract --only dilatometer`: the flat dilatometer tests of the
  records of type `DMT` are read from their workbooks into
  `results/dilatometer/`: the tests, their readings (depth, the readings A,
  B and C, the corrected pressures p0, p1 and p2), the water level and
  predrill depth found beside a test, a file of what the tables report
  beside each reading (the indices and the interpreted soil properties, as
  written), and a report of every sheet. Three layouts are read, each by
  its exact row of names; any other table is refused and reported. `gex
  extract` without `--only` runs this kind too, after the others.
  - Where no workbook of a record gives a test, the groups `DMTG` and
    `DMTT` of its AGS file are read, and such a test is marked
    (`source_kind` `AGS file`). Readings that a file heads bar are stored
    only where its own corrected pressures show which unit they hold (p1 =
    B − ΔB under exactly one of kPa and bar); otherwise A, B and C are left
    empty.
  - A test with two readings at one depth is taken, both readings in the
    order of the file; only a depth that is less than the one before
    refuses a test.
  - The membrane calibrations of a file that states no unit for them are
    stored where the readings show the unit, as those of a stated unit are.
  - A test whose readings stand under the headings of the corrected
    pressures and the other way round (as headed, p1 is above B in every
    reading, which the membrane does not allow) is stored under what its
    values are where, so read, they keep the equations of the membrane with
    one pair of calibrations through the test, and its `notes` say so; a
    test whose values keep them neither way is refused. A p1 above B in
    some readings is counted in the `notes`.
  - A corrected pressure p1 of 0 is left empty wherever it stands, also in
    a table that does not give the B reading beside it.
  - A table that names both corrected pressures (p0 and p1) and is no
    listed row of names is refused and reported, as one that names the
    indices is.
- The shear wave velocities of the AGS file of a seismic dilatometer record
  (`DMTT_SWV`) are read by `gex extract --only velocity` where none of the
  record's spreadsheets gives a shear wave profile: one profile for each
  test of the file. `velocity_columns.csv` has the new columns
  `source_kind` (`file of the investigation` or `AGS file`), `location` and
  `test`, and `velocity_measurements.csv` the new columns `location` and
  `test`; a profile of an AGS file has no column number or header row. The
  stage reads the record's type from the index (`Type`).
- `gex build-db` puts the dilatometer tests into `as_extracted.db`: the
  tables `dilatometer` (a row a test, with the membrane calibrations, the
  comment of its file and the water level, collapse depth and predrill
  depth found beside it) and `dilatometer_reading` (depth, A, B, C, p0, p1,
  p2). A test has an id from 50,000,001 that it keeps from one build to
  the next, and the values beside it are findings (`finding.test_kind`
  `dilatometer`) linked by `value_source`. `velocity_profile` has the new
  columns `source_kind` (`file of the investigation` or `AGS file`) and
  `source_location` (the location and test of an AGS file).
  - `dilatometer.reader_marks` holds what the stage remarked of a test or
    did to its values (the `notes` of `dilatometer_tests.csv`): placeholders
    left empty, a unit other than headed, values stored under other
    headings than the file's.
  - Of several findings for one column of a dilatometer test a measured
    level holds before a derived and a stated one, and an estimated before
    an assumed one; among findings of one kind the first.
  - The shape of the databases is now version 3
    (`build_info.schema_version`). `gex curate`, `gex combine` and
    `geotech_extract.read` refuse a database of version 2 and say what to
    do with it (read it with the gex that made it, named by `git_commit` in
    its `build_info`, or with SQL, or build it again); a
    build with the registry of a build of version 2 gives every record,
    sounding, borehole and velocity profile the id it had.
  - A workspace that was extracted by an earlier version is refused by
    `gex build-db` before a database is begun, with what to run: `gex
    extract --only dilatometer` (it has no dilatometer results) and `gex
    extract --only velocity` (its velocity results lack the new columns).
- `gex curate` carries the dilatometer tests into `curated.db`, and `gex
  combine` into the combined file: each test once, under the record that
  stands, with its readings and the links of its values to their findings.
  The same test in two files of a record, or in a record and one merged
  into it, is one test (`merged_test`, with the new rule `same dilatometer
  test in one record`); a test read from a file of the investigation stands
  before one read from an AGS file, and the same now holds for a velocity
  profile that a workbook and an AGS file both give. No dilatometer test is
  left out for its data, no records are merged for their dilatometer tests,
  and a record whose only sounding is left out keeps its row if it holds a
  dilatometer test.
  - `reports/curation/not_merged.csv` now also lists the velocity profiles
    and the dilatometer tests that two records hold with the same readings
    (kind `velocity_profile` or `dilatometer`, reason `records are not
    merged for this kind of test`): both stand, and a count takes such a
    one twice.
- `reports/record_summary.csv` has the new column `dilatometer_test_count`
  (after `vp_profile_count`); the files of a record's dilatometer tests are
  among its `source_files`.
- `geotech_extract.read`: the databases as pandas tables, following merged
  records and folded copies to the row that holds the data. For the
  dilatometer tests: `read.dilatometer_tests`, `read.dilatometer_readings`,
  `read.findings(con, dilatometer_id=...)` and `read.resolve(con,
  "dilatometer", id)`.
- `gex combine`: the curated database and the site context in one file.
- `gex restore-registry`: the registry of ids made again from the
  as-extracted database.
- CPT files whose depth is a count of centimetres (1, 2, 3, ...) are read:
  a column of whole numbers that go up from row to row is taken as the depth
  when the file names no other, and its unit is judged from its step.
  Before, such a column was refused as a row number, even under a header
  that says `Depth (cm)`: 47 of the 3,270 CPT records of the sample had no
  trace for that reason. Semicolon-separated files that write their numbers
  with decimal commas are read too.

- An SPT that an AGS file gives only as blows by increment (`ISPT_INC1` to
  `ISPT_INC6`, without `ISPT_MAIN` or `ISPT_NVAL`) is read. The seating
  drive is the first 150 mm of penetration (`ISPT_PEN1` and on; 75 mm an
  increment where a test of six gives none) and the main drive the next
  300 mm. The blows of the main drive are stored as `ISPT_MAIN` and, if it
  went the whole 300 mm, as `ISPT_NVAL`; a test stopped in the seating drive
  gets no number. Before, such a test had no count, and a file with no other
  kind of test had no SPT rows at all. The new report
  `results/spt/ags_spt_increments.csv` lists each test read this way.

- More water readings are read from AGS borehole files: the start-of-shift
  and end-of-shift water depths (`PTIM_WAT1`, `PTIM_WAT2`) and the water
  depths read in an installed standpipe (`MOND_RDNG` of type `WDEP`, in
  metres). They
  are in the readings report. The shift readings take part in the choice of
  a borehole's groundwater depth like the others; a standpipe reading is
  adopted only when drilling left no usable reading.

- Velocity profiles: `gex extract` (kind `velocity`) reads measured shear and
  pressure wave velocity profiles from the spreadsheets of every record
  (seismic CPTs, and crosshole and downhole tests filed as boreholes).
  `gex build-db` loads them into the new tables `velocityprofile` and
  `velocitymeasurements`. Estimates from CPT correlations and the cone's push
  speed are not taken as profiles. Each profile carries the comment its
  workbook gives about its test (`source_note`), which for a crosshole test
  says whether its paths cross improved ground.
  `results/velocity/velocity_columns.csv`
  lists every velocity column found with the decision made about it, and
  `reports/dedup/velocity_profile_report.csv` every profile that
  deduplication moved or removed.
- `results/spt/ags_groundwater_readings.csv`: every water reading of each
  borehole mined from an AGS file, with whether it was adopted or why it was
  not.

### Removed

- `gex sync baseline`, by the decision of the package's owner, with its
  modules `geotech_extract.sync.adopt` and `geotech_extract.sync.baseline`.
  It adopted, once, a folder of files held before the sync as the mirror;
  that adoption has been carried out, and a new mirror is made by
  `gex sync run`, which fetches every file. The last version that had the
  command is the tag `last-with-sync-baseline` of the repository (today
  commit `ee3c5f4`, for as long as the history that holds it is kept): a
  store with an adoption not ended is finished, or abandoned, with that
  version. A sync store whose run of kind `baseline` has ended is read and
  used as before. One whose baseline has not ended is refused, as before,
  by `gex sync run`, `gex sync run --abandon`, `gex sync verify` and
  `gex extract`; their words now say that the store holds an unfinished
  adoption begun by the version its run records, that the command has been
  removed, and what that version's `--apply` and `--abandon` do, where they
  told to run `gex sync baseline`. `gex sync verify` with no store says
  that `gex sync run` makes one.
- The old database shape and everything that wrote it: the ORM tables, the
  loaders, `geotech_extract.dedup`, the reference tooling under `tools/`,
  and the dependency on `peewee` (and `pyyaml`).
