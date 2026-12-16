# The sync's safeguards: why they are the way they are

- **What this page is for:** it tells why `gex sync run` keeps the mirror of NZGD as it does: its
  pace, its plan, its safeguards, its archive, and how it goes on after a stop; with the evidence,
  what was tried and given up, and who decided.
- **When you need it:** before you change a limit under `[source.sync]` or the code under
  `geotech_extract/sync/`, or when you wonder whether a rule of the sync is still needed.
- **Before you start:** read [How the sync works](../how-the-sync-works.md): it tells how, at
  length. The README's [Keeping a mirror of NZGD](../../README.md#keeping-a-mirror-of-nzgd) is the
  reference for each option. The [glossary](../glossary.md) explains the words.

A run lists every record of NZGD with its files, compares, plans, checks the plan against the
safeguards, then fetches and moves ([The phases](../how-the-sync-works.md#2-the-phases)).
Most counts below are of NZGD's listing of 30 November 2026, of the mirror on 1 December and when
it was first brought into line with the listing (2 December), and of the first real run
(3 December). Dates are New Zealand time.

## The rules, and why

1. **One client asks NZGD, one request at a time, at most 250 in any 300 s and 2 s more. The
   times of the requests, and a wait NZGD asked for, are kept in the store.**
   - **Why:** it is the rule the group keeps towards NZGD: never two clients, never faster. Kept
     in the store, the count holds across a restart. The margin of 2 s is there because the
     client times a request when it sends it, and NZGD when it arrives.
   - **Evidence:** the pace worked for about 104,600 requests to NZGD in November 2026. At it, a
     listing of 220,640 records is about 4,400 requests and 90 minutes (30 November); the first
     real run listed 220,760 records, compared and planned in 88 minutes.
   - **Where:** `geotech_extract/sync/limiter.py::Limiter`; no setting.
2. **Every run lists every record with its files, by pages of 50 in order of id, each page after
   the last id, and compares all of it with the store, which knows a file by its record and its
   file id.** A listing shorter than NZGD's count, asked before and after, ends the run.
   - **Why:** no change at NZGD may pass unnoticed, and a renamed file must be told from a new
     one. The group's earlier lister paged by an offset, skipped the first record, and dropped a
     page that failed.
   - **Evidence:** on 1 December 2026, 84,847 PDFs of the mirror were held under another name than
     the one NZGD lists for their file id: a comparison by names would have fetched them again.
     8 file ids are listed under two records each (2 December): each record holds its own copy.
   - **Where:** `geotech_extract/sync/listing.py::list_all`;
     `geotech_extract/sync/compare.py::REASONS`.
3. **The plan comes before anything moves. A plan that trips a safeguard stops the run, for a
   person to read. `--allow-large-plan` carries out only a plan that an earlier call wrote, and
   only if the plan made again from the same listing is the same, action for action.**
   - **Why:** a typo in the configuration must never start a full download, and nothing may leave
     the mirror unread. No plan that trips a safeguard is carried out by the call that wrote it,
     and the flag never causes a listing.
   - **Evidence:** the first real run was given a limit of 0 files to fetch, so that it stopped at
     its plan: 204 actions (115 files left to fetch, 3 new files of 2 new records, 86 new records;
     nothing to archive or rename). It was read by the coding assistant, with the author's leave to
     go on if it held only what was expected, then carried out with the flag: 118 files fetched
     (108.8 MB). After it, all 210,853 files the store knows were in the mirror at their place
     and length, and a second comparison planned nothing.
   - **Where:** `geotech_extract/sync/plan.py::findings`; see [Carrying out a plan that a
     safeguard stopped](../how-the-sync-works.md#carrying-out-a-plan-that-a-safeguard-stopped).
4. **Each safeguard has a limit.** Settable under `[source.sync]`: 100 files to archive
   (`max_archived_files`), 20 records no longer listed (`max_records_gone`), 1000 files to fetch
   (`max_fetched_files`). Fixed: 0 records that left the configured types, a configured type with
   no record, 0 held files lost, 0 known records that answer but are not listed, and twice the
   bytes to fetch free on the disk.
   - **Why:** each stops one harm: many files leaving the mirror at once; a broken listing taking
     records away; a full download begun by accident; a typo in `types` sending a whole type's
     files to the archive, or passing in silence; a file lost with no copy, which must be seen
     once and then let the run go on; a listing that may be wrong; too little room on the disk
     (no reason for the factor 2 is recorded).
   - **Evidence:** the three settable limits were chosen by hand, far above a week of NZGD's
     changes and far below a change of the whole source. No study is recorded, and no week of
     changes was counted. What was counted: on 30 November, 43 records modified since 27 November
     and 110 new since 25 November; the first real run, about a day after the listing that
     brought the mirror into line, met 86 new records and 3 new files, and nothing to archive.
   - **Where:** `geotech_extract/sync/plan.py::Limits`; the table of [How the plan is made, and the
     safeguards](../how-the-sync-works.md#how-the-plan-is-made-and-the-safeguards).
5. **A file leaves the mirror only into the archive, with a line of `manifest.tsv` that says
   why. The sync deletes no file of the mirror or the archive; it removes only empty folders, and
   what the sweep clears from staging.**
   - **Why:** the author's rules: nothing of the mirror is replaced or removed unless a copy is
     kept first; and the databases hold only what NZGD lists now. So a file NZGD no longer lists
     leaves the mirror, which feeds the builds, and the archive keeps it.
   - **Evidence:** bringing the mirror into line (2 December 2026) archived 96,401 files:
     89,190 not listed for their record, 7,020 second copies of a file id, 157 of records gone or
     in no catalog, 28 of one file for two file ids, 6 empty. Of them, 92,126 (73.6 GB) hold bytes
     that the mirror has nowhere; 4,275 (2.3 GB) are byte for byte a held file (3 December).
   - **Where:** `geotech_extract/fileio.py::move_new`; [What the sync
     promises](../how-the-sync-works.md#what-the-sync-promises-and-the-tests-that-hold-it-to-it).
6. **A known record that the listing lacks is asked for directly. If it does not answer, it is
   first missed, and only when the next run misses it too is it no longer listed. If it answers,
   it is kept and stops the run at its plan. More missing than `max_records_gone` ends the run.
   A record NZGD refuses (401 or 403, the key accepted) is kept, and trips nothing.**
   - **Why:** a record is taken as gone only after two listings miss it and a direct request
     confirms: the rule the author followed by hand. A record that answers but is not listed means
     the listing may be wrong; a person reads the plan before the listing is accepted.
   - **Evidence:** 35 records with a test in the build of 27 November 2026 had left NZGD by
     1 December. No count is recorded of a record that was missed once and listed again.
   - **Where:** `geotech_extract/sync/run.py::_Running._ask_for_the_missing`; the glossary's
     [no longer listed](../glossary.md#no-longer-listed).
7. **A record whose requests fail ten times in a row stops a run once; in a later call it is
   passed by. One file whose requests fail five times in a row in one call is given up.**
   - **Why:** in one call the sync cannot tell NZGD down from one broken record; over two calls it
     can. With NZGD down each call passes one record by and stops at the next, so nothing is lost
     and every run still ends. Without the rule, one broken record would stop every call.
   - **Evidence:** tests on made-up data (3 December 2026) tried 12 kinds of failure in a run and
     a verify: only failures in a row passed a record by. No count from a real run is recorded.
   - **Where:** `geotech_extract/sync/stops.py::once`, `geotech_extract/sync/blobs.py::_MOST_TRIES`;
     [A record stops a run once](../how-the-sync-works.md#a-record-stops-a-run-once).
8. **A run that stops is taken up where it stopped: before its fetch only within 24 hours of its
   start and under the same `types`; from its fetch on whatever its age, as its plan is final.**
   - **Why:** a run must stop anywhere and go on with no loss and nothing done twice. A listing
     older than a day may no longer describe NZGD. Other `types` mean a person fixed a typo: the
     run lists again. A plan half carried out can only be finished.
   - **Evidence:** in tests on made-up data (3 December 2026), with a kill at each of 258 points,
     the run fetched what was left, wrote only the records its plan named, and lost and doubled
     nothing.
   - **Where:** `geotech_extract/sync/take_up.py::current_run`,
     `geotech_extract/sync/model.py::TAKEN_UP_WITHIN`.
9. **`gex sync run` and `gex sync verify` refuse the source's folders (`<root>/nzgd/` and its
   `state/`, `mirror/`, `archive/`, `staging/` and `state/runs/`) if another account owns one or
   its group or others can write it. What they make, they make under a umask of 027.**
   - **Why:** an account that could write there could put a symbolic link where the sync is
     about to write or delete, and have it write or delete files elsewhere.
   - **Evidence:** on 3 December 2026, before the first real run, 490,276 entries under the real
     `root` could be written by their group; none could after. No harm is recorded.
   - **What it does not do:** it does not check `root` itself or the folders above it. An account
     that can write there can put another folder in the place of `<root>/nzgd/`. Whoever sets the
     sync up checks that only the account that runs the sync, and the administrators of the
     computer, can. The sync sets its umask of 027 whatever the umask of the shell, so the group
     that its files get can read what it makes. It does not look at access control lists: under a
     folder that has a default list, Linux gives new files their modes from that list and not
     from the umask, so more accounts may read or write them. Step 1 of [Part 1 of Run a sync and a
     build](../tasks/run-a-sync-and-a-build.md#part-1-bring-the-mirror-up-to-date) gives the
     commands that show the folders above, the lists and the group.
   - **Where:** `geotech_extract/sync/layout.py::refuse_others`,
     `geotech_extract/sync/layout.py::UMASK`.
10. **The sync asks a file only of a host of the form of Azure Blob Storage's standard address,
    `<account>.blob.core.windows.net`, with port 443 or none. A link to another host, or to another
    port of such a host, stops the run before any request to it. A link that cannot be asked for
    at all, or that names the API's own host, is the failure of that file alone: it is passed by,
    no request is sent for it, and the run goes on.**
    - **Why:** the API gives each link, and the link names the host this computer then asks. A wrong
      or hostile answer of the API could send this computer to any host, also one inside the
      group's network. The stop is a plain stop for a person, not a file given up: if NZGD moved
      its file store, every link would fail, and giving up thousands of files one by one would hide
      it. The run is left unfinished, and every next call stops at the same link until the cause
      is mended.
    - **Evidence:** on 12 December 2026 the files of 109 records were asked of NZGD, of all 35
      record types, from the oldest to the newest of each. Their 159 links named one host, of this
      form, with no port.
    - **What it does not do:** any storage account of Azure fits the form, so the check does not
      prove that a file is NZGD's. It limits where this computer sends a request.
    - **Where:** `geotech_extract/sync/blobs.py::_FILE_STORE`;
      [Adapt to an API change](../tasks/adapt-to-an-api-change.md).

## Tried and not kept

- **No store, a comparison of names with the folders** (the group's earlier downloader): it cannot
  tell a renamed file from a new one, nor a file listed twice (the 84,847 PDFs of rule 2).
- **Each record's files asked for apart, a slice of the records a day** (planned 11 November
  2026): each record checked once in 30 to 90 days, 33 hours for all. The listing gives the files.
- **A known record that answers ending the run** (2 December 2026): one such record would have
  ended every run. It stops the run at its plan instead.
- **A held file found to differ during the fetch, fetched at once:** it is marked, and the next
  run archives it and fetches it, so that the plan stays final from the fetch on.

## What it cannot do

- **It counts only its own requests.** The count and the lock are kept under `root`: a sync
  under a second `root`, or any other program that asks NZGD, is a second client whose requests
  it does not see. Never two clients at once (rule 1 of AGENTS.md) is a rule of people, not of
  the code. Downloads from NZGD's file store are not counted by the limit.
- **The limits rest on no study.** A limit too low stops a run for a person; one too high lets
  a plan pass unread. The room on the disk is judged by the sizes the listing gives.
- **A known record that answers but is not listed stops each run at its plan** until a person
  reads the plan and gives the flag; a run left unattended waits.
- **The third request to slow down stops one process, not a run:** something that restarted the
  sync by itself could meet three in each process, again and again. Nothing should restart it
  after a stop.
- **A wait of more than an hour is kept for an hour only.** Where NZGD asks for more, the run
  stops, the store holds back for an hour, and `needs_a_person` stays false, since the next run
  can go on with no person. The stop's words give the seconds, and `gex sync status` names the
  time the wait ends. A person, or the program that runs the sync, must let that time pass. The
  same holds for a verify, and its wait counts for the next run too: no run waits for a verify.
  The lines of status read the wait only from the stop that ended the last call: an end by hand,
  or a command given too early and cut off while it holds back, takes the wait out of those
  lines, and the wait still holds. The key `nzgd_wait_until` of `gex sync status --json` is read
  from every stop since the last run that ended as done, and keeps it.
- **The archive only grows.** What it keeps, and for how long, is the work of people.

## Decisions

- **Decided by the author:** one client at 250 requests in five minutes, never two, never faster;
  the key never written; nothing of the mirror replaced or removed unless a copy is kept first
  (before 30 November 2026); a record gone only after two listings miss it (11 November 2026);
  the databases only from what NZGD lists now; a file known by NZGD's file id, names taken by
  renaming (30 November 2026); the design of the sync (1 December 2026); the files NZGD no
  longer lists kept (3 December 2026).
- **Decided during the work by the coding assistant, and accepted by the author:** a full listing
  with files every run, a store, a plan before the fetch; the limits 100 and 20, 0 for records
  that left the types, twice the bytes (30 November 2026); the 24 hours, `max_fetched_files`
  (1 December); a type with no record; 0 held files lost; the wait kept across a restart; the
  third 429 per process; a run under other `types` ended; a file known by its record and its file
  id; the plan final from the fetch on; the first real run stopped at its plan for the coding
  assistant to read (2 December); the flag only for an earlier call's plan; a record that
  answers a safeguard; a record stops a run once; a file given up at its fifth failure; the
  margin of 2 s; rule 9, and the real root's permissions tightened before the first real run
  (3 December 2026).
- **Decided by the coding assistant and weighed by nobody:** the reasons written beside the
  constants of the client and the take-up, and beside `Limits` (10 and 11 December 2026); no
  request and no key for a practice data folder (10 December 2026).
- **Carried over from the earlier code** (the author wrote that code before this package; nobody
  weighed the rule again when this package was made; the author asked on 24 November 2026 that the
  earlier code be overhauled wherever it was found wanting, so a maintainer may change them with
  less fear): pages of 50 records, a wait of 300 s after a request to slow down, and a timeout of
  120 s for a request to the API. `geotech_extract/sync/client.py` records for each that the group's
  earlier downloader did the same (for 50, that it called 50 the most that the API gives).
