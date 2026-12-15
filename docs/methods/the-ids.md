# The ids: why they are the way they are

- **What this page is for:** why every record and test has an id that never changes, how the
  registry of ids keeps it so, and why its safeguards are as they are.
- **When you need it:** before you change what a reading is known by, the registry, or a
  safeguard of `gex build-db`; or when a build refuses for the registry and you want to know why.
- **Before you start:** read [Ids](../../README.md#ids) in the README, and the glossary's
  [registry of ids](../glossary.md#registry-of-ids), [retired id](../glossary.md#retired-id) and
  [mass retirement](../glossary.md#mass-retirement).

Each build numbers what it holds through the registry of ids, one file of every id ever given.
A record or a test the registry knows keeps its id; a new one takes the next id of its kind; one
that a build no longer finds is retired. What to do when a build refuses is in
[Run a sync and a build](../tasks/run-a-sync-and-a-build.md#if-it-refuses).

## The rules, and why

1. **An id names one record or test, in every build, for good.** No id is given to two things.
   - **Why:** researchers cite ids, and keep them in their own files. The ids of the databases
     before this package, cpt_id and spt_id, were given again by every build, so a kept id
     could name another test after the next build.
   - **Evidence:** no count is recorded; it is the aim the author set for the databases.
   - **Where:** `geotech_extract/db/registry.py::Registry.number`.
2. **Each kind has a range of its own, far above the source's numbers.** Records from
   10,000,001, soundings from 20,000,001, boreholes from 30,000,001, velocity profiles from
   40,000,001, dilatometer tests from 50,000,001. A `record_id` is not the record's number in the
   source (`source_record_id`).
   - **Why:** an id looked up by mistake as a number of the source or an old id finds nothing,
     where a low range would give a real row of another test. An id also says its kind. If most
     `record_id` were equal to the source's numbers, people would look records up by them, and
     get wrong answers where a number is used again or another source comes.
   - **Evidence:** the source's numbers reached 256,246, and the old `cpt_id` about 115,000
     (26 November 2026). The cost: one more byte for each id stored, about 70 MB in a file of
     5 GB.
   - **Where:** `geotech_extract/db/shape.py::ID_RANGES`. A kind has `ID_SPAN` ids (ten
     million); a build that would go beyond fails
     (`geotech_extract/db/registry.py::Registry._next_id`).
3. **A record is known by its source, its number there and the time the source says it was
   created.** A source that gives an old number to a new investigation makes a new record, and
   the old record's id is retired as `record superseded at the source`. A time that does not
   say its offset from UTC stops the load.
   - **Why:** a number alone would give the old record's id to another investigation. A guess
     at a time's zone would be a guess at the record.
   - **Evidence:** in the source's catalogs of December 2025 to May 2026, about 197,600 records
     in all of them, no creation time changed (counted 11 November 2026). No time without an
     offset was in the index of 220,596 records (counted November 2026).
   - **Where:** `geotech_extract/db/records.py::utc`, `geotech_extract/db/records.py::load`.
4. **A test is known by its record and a key within it, its reading key.** A trace: its file
   and sheet. A borehole reading: the kind of its file, AGS or PDF. A velocity profile: its
   file, sheet, column and header row (of an AGS file: file, group, location and test). A
   dilatometer test: its file, sheet, name and push.
   - **Why:** a borehole has at most one reading of each kind, and its PDF reading can come from
     several files whose names change. For the other kinds no reason is recorded; for a velocity
     profile of a sheet, the code says only that an earlier build gave its ids by these keys, so
     they must stay (`geotech_extract/db/velocities.py`). That they tell the tests of a record
     apart is the coding assistant's reason, from general knowledge; nothing measured it.
   - **Evidence:** no count is recorded for the choice of the keys.
   - **Where:** `geotech_extract/db/soundings.py::load`, `geotech_extract/db/boreholes.py::load`,
     `geotech_extract/db/velocities.py::load`, `geotech_extract/db/dilatometers.py::load`.
5. **A fingerprint carries an id across a rename, and only there.** The fingerprint is a
   SHA-256 of the readings: of a trace, its depth, cone resistance, sleeve friction and pore
   pressure in order; of a profile or a dilatometer test, its rows. A reading whose key is new
   takes the id of a reading of the same kind and record, with the same fingerprint, that is
   not in this build (of several, the lowest id). A reading whose content changes under the
   same key keeps its id.
   - **Why:** a source renames files, and a renamed file holds the same test. A file replaced
     by a corrected one under the same name is the same test, corrected.
   - **Evidence:** no count is recorded.
   - **Where:** `geotech_extract/db/registry.py::Registry._renamed`,
     `geotech_extract/db/soundings.py::fingerprint`. A borehole reading and a record have no
     fingerprint.
6. **An id that a build does not hold is retired, never deleted.** It stays in the registry
   and is listed in `retired_id` with its `reason`. A test that comes back under the same key,
   or under a new key with the same readings (rule 5), takes its old id again; no other test is
   ever given it.
   - **Why:** an id that someone kept must still say what it was.
   - **Evidence:** a build of 5 December 2026 held again 3 retired ids: a reader, once fixed, read
     their records again. The build of 10 December 2026 took the registry from 166,025 to
     166,057 entries, 32 new and none removed.
   - **Where:** `geotech_extract/db/registry.py::Registry.retired`. A copy of the registry and
     of `retired_id` is in `as_extracted.db` and `curated.db`, so an id that is not a row can be
     looked up in either.
7. **A registry is never begun anew, and is written before the database.** A build with no
   registry is refused. Beside a database it is refused even with `--first-build`, and its words
   say to stop and tell the person who looks after the data, then how the registry is made
   again. Elsewhere `--first-build` begins a new registry: that is right only where no registry
   exists for the data yet, as in the practice workspace. On the real data the refusal means
   that the registry is lost or `root` is wrong: do not give the option, and read [The registry
   of ids is missing](../tasks/run-a-sync-and-a-build.md#the-registry-of-ids-is-missing). A first build
   with a registry is refused. A build beside a database checks that the registry holds what
   that database holds, and refuses one that is behind it or disagrees with it. A registry that
   this account cannot write is refused at once, before any work.
   - **Why:** a new registry gives every record and test a new id, and the ids of every earlier
     database then mean something else. A registry put back from an older copy lacks the ids
     given since, and would give them to other tests. A registry written after the database
     could be left behind it by a failure between the two.
   - **Evidence:** no count is recorded. A review by the coding assistant found that a new
     folder without the registry of the last build would have numbered everything afresh
     without a word: this came with commit 6aa8ccc.
   - **Where:** `geotech_extract/db/assemble.py::refuse_to_number`,
     `geotech_extract/db/registry.py::Registry.standing`. `gex restore-registry` makes a lost
     registry again from the copy in the workspace's `as_extracted.db`, and never writes over a
     registry (`geotech_extract/db/registry.py::Registry.restore`). That is right only where
     that build was the last one made with the registry: the recipe tells how to find out.
8. **A build that would retire more than one in twenty of the ids of a kind is refused,** unless
   it is given `--allow-mass-retirement`. That option is right only when those tests have truly
   left the source: the tests the build does not find leave its databases, and their ids are
   listed as retired. The share is of the ids that the last build held; exactly one in twenty
   passes. The last build is the one the registry knows came last (a build that held an id
   another gave came after it); only between builds whose order it does not know does the time
   in the build id decide.
   - **Why:** so many tests gone at once mean that the results of a stage are not whole, the
     folder of files is wrong, or the code now knows readings by other keys. The clock of a
     computer can be set back.
   - **Evidence:** no count is recorded behind one in twenty: the coding assistant set it by
     hand, and it came with commit 6aa8ccc. A review by the coding assistant found that a clock
     set back let a mass retirement through (5 December 2026).
   - **Where:** `geotech_extract/db/assemble.py::MOST_RETIRED_SHARE` (0.05, not a setting),
     `geotech_extract/db/registry.py::Registry.newly_retired`.

## Tried and not kept

- **Ids given again by every build** (cpt_id and spt_id of the old databases): see rule 1.
- **Ids in low ranges, or equal to the source's numbers:** see rule 2.
- **A time without an offset taken as UTC:** a guess at the record. It stops the load now.
- **The registry written after the database,** and **a build with no registry that numbers
  afresh unasked:** both could give an id twice. Both ended with commit 6aa8ccc.
- **The last build taken by the clock alone:** a build whose clock was set back let the next build
  retire nearly all its ids. Ended with commit 7cf8134. After a build allowed to retire many
  ids, the next was refused for retiring every id of the build before: ended with commit
  2d3d967.
- **A build id of the time to the second and the commit alone:** two builds in two workspaces
  that were stamped in the same second with the same code had one build id, and the reader and
  `gex combine` take two databases with one build id for the databases of one build. Ended on
  13 December 2026: the id now also holds the microseconds and a random number.
- **A way out offered for more registries that disagree with a database:** three reviews each
  found one more state in which it would give an id twice. The refusal now gives a way out only
  in the one case whose mark the code can see, and says the condition that a person must check.

## What it cannot do

- An id follows its key within a record: content that moves to another key keeps that key's
  id, the wrong one. No id of 90,458 changed content between two builds (4 December 2026).
- Two copies of one reading, renamed in one build, can swap ids: the lowest id goes to the first.
- A reading renamed and changed in the same build gets a new id, and its old id is retired.
- A change, in the code, of what a record or a borehole reading is known by retires their ids
  and gives new ones: they have no fingerprint. The safeguard of one in twenty stops such a
  build; never let it through.
- The code cannot tell whether a registry was lost, put back, copied or made again: it compares
  the registry with the database beside it, and refuses what it cannot square.
- A build id made before 13 December 2026 is the time to the second and the commit alone, so two
  builds made in the same second at the same commit had one build id. No such pair is known. An
  id made since also holds the microseconds of the time and a random number
  ([build](../glossary.md#build)). Two builds stamped in the same microsecond with the same
  commit still get one id once in 4,294,967,296 times.
- The microseconds in a build id put the builds of one computer in order. Between two computers
  the order of two ids is the order of their clocks, which can disagree.
- A hyphen in a sheet name is an underscore in a trace's key, as the extraction writes it.
- A workspace of your own numbers with a copy of the registry: the ids it gives are
  [provisional](../glossary.md#provisional-id).

## Four builds named with a commit that the repository no longer holds

A build id ends with the first seven digits of the commit that built it. (A build by an
installed release ends with the whole of `v` and its version instead, such as v1.0.0, the name
of the release's tag. The four builds below are older.) On 11 December 2026
the history of this repository was rewritten, before it was first shared, to take personal
details out of old versions of test files. Every commit but the first few got a new id. The
code of the package is the same in an old commit and in the commit that took its place: only
files of the tests differ.

Four builds had given ids before that day. The registry of ids keeps their build ids for good,
in `first_build_id` and `last_build_id`, and so does the copy of the registry in every
database. The package reads a build id as a name and never asks git for its commit. If you
want the code that made one of these builds, this is the commit that took its place:

| Build id | The commit now |
| --- | --- |
| `2026-11-26T18:21:47Z-4c8dcdc` | b875477 |
| `2026-11-27T09:12:04Z-5d31865` | 744a7ff |
| `2026-12-02T23:17:55Z-ed9d8b6` | 7510a0c |
| `2026-12-09T20:48:05Z-bac1125` | ed33106 |

A database of one of these four builds names the old commit in `git_commit` and in
`package_version` too.

## Decisions

- **Decided by the author:** ids that never change, and the ranges of records, soundings and
  boreholes (26 November 2026).
- **Decided during the work by the coding assistant, and accepted by the author:** a
  `record_id` that is not the source's number, and a record known by its creation time (11
  November 2026); the ranges of velocity profiles (26 November) and of dilatometer tests (27
  November); the reading keys, and a borehole reading known by the kind of its file; the
  fingerprint only across a rename; the records numbered through the same registry; a copy of
  the registry in both databases; a time without an offset stops the load; the registry
  written first, `--first-build` and the share of one in twenty (26 November); the last build
  by the registry's order, and the way out only where the code can tell it is safe (5
  December).
- **Decided by the coding assistant and weighed by nobody:** a registry that this account
  cannot write is refused at once, with the way out (10 December 2026; came with commits
  464180a and cda4c23).
