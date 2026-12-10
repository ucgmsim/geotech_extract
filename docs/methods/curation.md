# Curation: why it is the way it is

- **What this page is for:** why a build makes three databases, and why curation leaves out,
  folds, merges and chooses as it does: each rule, its evidence, and who decided.
- **When you need it:** before you change a rule or a setting of curation; or when you want to
  know why a test was merged or a value was kept.
- **Before you start:** read [What curation decides](../../README.md#what-curation-decides) in
  the README. The [glossary](../glossary.md) explains the words.

`gex curate` reads `as_extracted.db` and writes `curated.db`: it leaves out broken traces, folds
the copies of one test in a record, merges records that hold the same test, and chooses one value
of each kind beside a sounding. To follow one decision back, read section 9 of
[Trace a value](../tasks/trace-a-value.md#9-a-decision-of-curation).

## The rules, and why

1. **Three databases, each for one use.** `curated.db` has one row for each physical test: it
   is the one to use. `as_extracted.db` holds every reading of every file, under the same ids.
   `site_context.db` holds the place names and model values of the records.
   - **Why:** a plain query must not count a test twice, nor need a filter; anyone can check a
     decision. Place names and model values come from others' maps: a new map must not force a
     new version of the tests.
   - **Evidence:** in the old layout a row was a reading of a file: 114,707 rows for 64,743
     traces; 6,575 of 18,217 borehole records held two readings (build of 26 November 2026).
   - **Where:** `geotech_extract/curate/run.py::curate`.
2. **A broken trace is left out; a flat pore pressure is emptied.** A sounding whose depth, cone
   resistance or sleeve friction has one value in every reading is rejected. A pore pressure of
   one value is emptied, and the sounding kept.
   - **Why:** a channel that never changes was not read rightly, or not measured.
   - **Evidence:** 11 soundings rejected and 931 pore pressures emptied, the same as the code
     before this package did (build of 26 November 2026).
   - **Where:** `geotech_extract/curate/quality.py::apply`; `[parameters.curation.quality_filter]`.
3. **The same test twice is one test.** In a record, a copy of a sounding is folded only into
   the sounding that stands, where it matches that one itself and its depths lie within that
   one's. Across records, CPT records with identical traces are merged wherever they lie;
   borehole records with identical SPT readings only within `max_distance_m` (1,000 m), with at
   least `min_readings` (2), and if their names are not of two boreholes. Records with nearly
   the same traces are merged within `spatial_radius_m` (50 m), if the days their
   investigations ended are less than `date_window_days` (90) apart.
   - **Why:** a sounding can come as the logger's file and as an export of it, and a test can be
     uploaded twice. A short log, such as two refusals, is alike in unrelated boreholes by
     chance. A copy is often uploaded months later, so the day of the upload is not compared.
   - **Evidence:** the database released in July 2026 held 392 merges of borehole records by
     identical readings, 87 over 100 km apart, 67 of them on one reading. Of its 91 merges by
     near-identical readings, 85 ended within 30 days; half of its 68 of CPT records were
     uploaded over a month apart (counted 23 November 2026). The build of 26 November 2026
     folded 7,522 soundings; the whole build of 6 December 2026 merged 1,141 records.
   - **Where:** `geotech_extract/curate/soundings.py::consolidate`,
     `geotech_extract/curate/identical.py::merge`, `geotech_extract/curate/near.py::merge`. The
     other thresholds of `[parameters.curation.near_identical]` come from the code before this
     package: no count is recorded for them, and they were never tuned.
4. **Of merged records, the most complete copy stands, then one not read from an AGS file.**
   - **Why:** most AGS files of CPT records are copies that the source digitised. With the AGS
     rule first, two copies of one sounding could both stand where the AGS copy was deeper.
   - **Evidence:** 24,224 of 31,256 AGS files of CPT records say they are such a copy (mirror,
     24 November 2026). Another record stands than in the code before in 11 of 1,102 groups of
     merged records, 3 of them for the AGS rule (build of 26 November 2026).
   - **Where:** `geotech_extract/curate/survivor.py::choose`.
5. **A borehole record has one borehole.** Its AGS file and its PDF log are two readings of one
   hole. Each part (tests, layers, density terms, level, diameters, efficiency) comes whole from
   the first reading that has it, the AGS file first.
   - **Why:** the depths of a PDF log are in part read from where words stand on a page.
   - **Evidence:** of 6,575 records read both ways, the readings differ in depth in 2,080; in
     1,911 of these a PDF test lies typically under 0.1 m from an AGS test (build of 26 November
     2026). Of 6,598 folds of a PDF log into an AGS reading, none was a second hole (4 December).
   - **Where:** `geotech_extract/curate/boreholes.py::consolidate`; its `GAP_LIMIT_M` (0.5 m)
     says which boreholes `borehole_readings_apart.csv` lists.
6. **A value beside a sounding is chosen among what the files state, never made.** A
   groundwater level: measured, then derived, then stated. An estimated, then an assumed level
   goes to columns of its own, never to the groundwater level. Among values of one rank, the
   sheet of the trace wins, then the value most sheets state, then the first sheet.
   - **Why:** a plain query must not take a level the investigators assumed for a measured one.
   - **Evidence:** about 7,500 levels stand under a label of an assumed level, a third of them
     exactly 2.0 m (mirror, 25 November 2026).
   - **Where:** `geotech_extract/cpt/supplemental_choice.py::choose`,
     `geotech_extract/curate/values.py::among`.
7. **A sounding takes values only from copies of itself.** It takes the choice among the copies
   folded into it. A copy from a merged record gives it only a value of a kind it states none
   of. A sounding that stands beside copies of itself takes a value it lacks only where they
   agree, never from another sounding. A sheet of values goes to the sounding its name ties it
   to, else to the first standing sounding of its file.
   - **Why:** a level, a predrill depth, a reason, a collapse depth and an area ratio belong to
     one push. Which of two uploads is right is not for a merge to decide.
   - **Evidence:** taking no value from another sounding removed 366 values from 243 soundings
     of the database of 3 December 2026. Of 175 values that sheets of values gave to 102
     soundings, 7 went to a wrong sounding by the sheet's own name (5 December 2026); the rule
     by names changed values on 42 soundings (9 December 2026).
   - **Where:** `geotech_extract/curate/values.py::of_the_cluster`,
     `geotech_extract/curate/values.py::fill_from`, `geotech_extract/curate/values.py::record_wide`,
     `geotech_extract/curate/ties.py::tied_to`.
8. **A predrill depth is judged by the trace.** Of the depths stated for a sounding, curation
   takes a depth the trace does not contradict, then a 0, then a contradicted depth. A trace
   contradicts a depth where at least half its readings more than 0.1 m above it read more than
   1 MPa, or where it ends more than 0.1 m above it.
   - **Why:** the reader of the values has no trace, and takes a depth before a 0; firm ground
     above a depth shows a cone pushed from the surface, not from the bottom of a hole.
   - **Evidence:** of 281 depths taken over a 0 within a record, in 107 the 0 stood in the
     logger's own file; 38 were of 5 to 13.5 m, and above 32 of them the trace read real
     resistance (build of 3 December 2026). Where the logger's file states 0 and an export a
     depth, 82% of the readings above it read over 1 MPa, against 93% in soundings with no
     predrill (5 December 2026). The rule changed 137 soundings.
   - **Where:** `geotech_extract/curate/predrill.py::contradiction`, with the constants
     `ABOVE_M`, `FIRM_MPA` and `FIRM_SHARE` of that file. They are not settings.
9. **Curation changes nothing it reads, and stops on a failure.** It opens `as_extracted.db`
   read-only. A merged record keeps its row; a finding stays under the record it was read
   under; a record's row takes nothing from a record merged into it. A pass that fails leaves
   the database and the reports as they were. The reports in `reports/curation/` hold what no
   table holds: `not_merged.csv`, `borehole_readings_apart.csv`, `value_conflicts.csv` (each
   value that sheets state differently, the value kept and why), and two reports to tune the
   near pass by.
   - **Why:** a decision can be checked against what the files gave. A database with a hole
     where a pass failed is worse than none; the code before skipped such a group.
   - **Evidence:** the code before filled a record's row from a merged record once in 1,148
     merges (build of 26 November 2026). No count is recorded for the stop.
   - **Where:** `geotech_extract/curate/run.py::curate`, `geotech_extract/curate/write.py::write`.

The summary, `reports/record_summary.csv`, chooses a record's values by a rule of its own, which
differs from curation's: see `geotech_extract/summary.py::_chosen`.

## Tried and not kept

- **One file with the copies marked:** a query that forgets the filter counts too much.
- **AGS and PDF readings kept apart where their tests lie over 0.5 m apart:** 36 records had two
  boreholes; 33 were of one project whose PDF logs read refused tests about 0.6 m lower.
- **Borehole readings compared by the totals as written:** files whose main total counts
  increments write 4 in every test, and 83 more pairs of different boreholes looked alike.
- **A merge that gave the standing sounding the choice of the group:** a better-ranked value of
  the copy replaced its own (an assumed level from 1.0 to 1.5 m in 5 soundings).
- **A least size of 0.5 MPa for a pore pressure** in the comparison of copies: fitted to its
  pairs (the last passed by 0.00014), it folded copies it should not (records 5537 and 13818).
- **Soundings joined through a third sheet:** a modified push joined the unmodified one (112050).
- **Borehole logs compared as lines through their tests:** two holes 33.7 m apart were merged
  (records 107970 and 107971). Tests are now paired by depth.
- **For the predrill depth,** "a 0 never yields" (103 changes) and "a contradicted depth is never
  taken" (897 changes, 775 to no value): the second removes values every file agrees on.

## What it cannot do

- CPT records with identical traces are merged however far apart: 96 of 904 such merges were
  over 1 km (build of 26 November 2026). One of each pair is at a wrong place.
- Records 13818 and 5537 each hold a copy that stands twice. Records 37071 and 11772, and 156787
  and 156604, are each one borehole in two versions of its log, left as two records.
- A borehole's tests come whole from one reading: 311 PDF tests in 166 records are unused (4
  December 2026); in 80 boreholes the PDF reading has more tests (26 November 2026).
- About 780 depths that the trace contradicts, with no 0 or other depth beside them, are kept as
  stated (5 December 2026). The rule trusts the unit of the cone resistance as stored.
- No record is merged for a velocity profile or a dilatometer test: one that two records hold
  stands twice, listed in `not_merged.csv`. Why is not recorded.

## Decisions

- **Decided by the author:** three databases (26 November 2026); place names and model values
  apart (11 November); an assumed level never in place of a measured one (25 November); a CPT
  trace from an AGS file only where no other file gives one (24 November); no value from another
  sounding (4 December); the predrill depth by the trace (5 December); a sheet of values goes by
  its name (9 December).
- **Decided during the work by the coding assistant, and accepted by the author:** 1 km, two
  readings and names for boreholes, and the day the investigation ended (24 November 2026); the
  order measured, derived, stated, then the sheet of the trace (25 November); the AGS reading
  first; the copy not from an AGS file first; a failure stops curation (26 November); the
  thresholds of the predrill rule; the rule on rounding; a copy folded only into a sounding it
  matches; logs paired test by test (5 December).
- **Decided by the coding assistant and weighed by nobody:** identical traces far apart are
  merged; a borehole's tests come from the AGS file also where the PDF has more; the two
  readings are always folded, keeping what a folded copy states. These three were put to the
  author on 26 November 2026; no answer is recorded. An estimated level before an assumed one:
  who decided is not recorded. `min_non_null_rows` and the near pass's thresholds: carried over
  from the code before.
