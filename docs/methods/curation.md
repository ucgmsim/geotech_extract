# Curation: why it is the way it is

- **What this page is for:** why a build makes three databases, and why curation leaves out,
  folds, merges and chooses as it does: each rule, its evidence, and who decided.
- **When you need it:** before you change a rule or a setting of curation; or when you want to
  know why a test was merged or a value was kept.
- **Before you start:** read [What curation decides](../../README.md#what-curation-decides) in
  the README. The [glossary](../glossary.md) explains the words.

`gex curate` reads `as_extracted.db` and writes `curated.db`: it leaves out broken traces, folds
copies of one test, merges records that hold the same test, and chooses each value beside a
sounding. [Trace a value](../tasks/trace-a-value.md#9-a-decision-of-curation) follows one back.

## The rules, and why

1. **Three databases, each for one use.** `curated.db` aims at one row for each physical test:
   it is the one to use. Curation does not fold every copy, so some tests stand twice there: a
   copy of a sounding within its record, one borehole in two versions of its log, and a velocity
   profile or a dilatometer test that two records hold (see [What it cannot
   do](#what-it-cannot-do)). `as_extracted.db` holds every reading of every file, under the same
   ids.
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
   - **Why:** the code gives this reason: a channel that never changes was not read rightly, and
     a flat pore pressure was not measured. Nothing measured it.
   - **Evidence:** 11 soundings rejected and 931 pore pressures emptied, the same as the code
     before this package did (build of 26 November 2026).
   - **Where:** `geotech_extract/curate/quality.py::apply`; `[parameters.curation.quality_filter]`.
3. **The same test twice is one test.** In a record, a copy is folded only into the sounding
   that stands, where it matches that one itself and lies within its depths. CPT records with
   identical traces are merged wherever they lie; borehole records with identical SPT readings
   only within `max_distance_m` (1,000 m), with at least `min_readings` (2) tests, and if their
   names are not of two boreholes. Records with nearly the same traces are merged within
   `spatial_radius_m` (50 m), if their investigations ended less than `date_window_days` (90)
   apart. A sleeve friction or pore pressure that differs only by an export's rounding counts
   nothing.
   - **Why:** a sounding can come as the logger's file and as an export of it, and a test can be
     uploaded twice. A short log, such as two refusals, is alike in unrelated boreholes by
     chance. A copy is often uploaded months later, so the day of the upload is not compared.
   - **Evidence:** the database released in July 2026 merged borehole records 392 times by
     identical readings; of the 398 pairs of readings behind them, 85 lay over 100 km apart, 67
     on one reading. Of its 91 merges by near-identical readings, 85 ended within 30 days; half
     of its 68 of CPT records were uploaded over a month apart (counted 23 November 2026). The
     rule on rounding made seven soundings uploaded twice stand once (5 December 2026).
   - **Where:** `geotech_extract/curate/soundings.py::consolidate`,
     `geotech_extract/curate/identical.py::merge`, `geotech_extract/curate/near.py::merge`,
     `geotech_extract/curate/traces.py::CPT_ROUNDED`.
4. **Of merged records, the most complete copy stands, then one not read from an AGS file.**
   - **Why:** most AGS files of CPT records are copies that the source digitised. With the AGS
     rule first, two copies of one sounding could both stand where the AGS copy was deeper.
   - **Evidence:** 24,224 of 31,256 AGS files of CPT records say so (mirror, 24 November 2026).
     In 11 of 1,102 groups of merged records another record stands than in the code before, 3 of
     them for the AGS rule (build of 26 November 2026).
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
7. **A sounding takes no value from another sounding of its record.** It takes the value chosen
   (rule 6) among its own sheet, the sheets of values tied to it (by their name, else to the
   first standing sounding of their file) and its copies folded in; this can replace what its
   own sheet states. A copy folded by a merge gives only a value the sounding holds none of.
   Last, an empty value is filled where the sheets weighed agree: in a record of one sounding,
   all the record's sheets; in a record of several, only copies standing beside it. Each step
   is in [section 9](../tasks/trace-a-value.md#9-a-decision-of-curation).
   - **Why:** a level, a predrill depth, a reason, a collapse depth and an area ratio belong to
     one push. Which of two uploads is right is not for a merge to decide.
   - **Evidence:** taking no value from another sounding removed 366 values from 243 soundings
     (database of 3 December 2026). Of 175 values that sheets gave to the first sounding of a file
     of several soundings (102 soundings), 7 belonged by the sheet's name to another (5 December
     2026); the rule by names changed values on 42 soundings (9 December 2026).
   - **Where:** `geotech_extract/curate/values.py::of_the_cluster`,
     `geotech_extract/curate/values.py::fill_from`, `geotech_extract/curate/values.py::record_wide`,
     `geotech_extract/curate/ties.py::weighed_with`.
8. **A predrill depth is judged by the trace.** Where one sheet, or the sheets of one sounding
   in its record, state more than one predrill depth, curation chooses among them by the trace:
   first a depth that the trace does not contradict, then a 0, last a depth that it
   contradicts. The trace contradicts a depth where its deepest reading does not reach 0.1 m
   below the depth, or where at least half its readings more than 0.1 m above the depth (of those
   with a cone resistance) read more than 1 MPa. Across a merge, rule 7 holds: the sounding keeps
   its own depth, even a 0.
   - **Why:** the reader of the values has no trace, and takes a depth before a 0; firm ground
     above a depth shows a cone pushed from the surface, not from the bottom of a hole.
   - **Evidence:** of 281 depths taken over a 0 within a record, in 107 the 0 stood in the
     logger's file; 38 were of 5 to 13.5 m, 32 of them with real resistance above (build of 3
     December 2026). Where the logger's file states 0 and an export a depth, 82% of the readings
     above it read over 1 MPa, against 93% with no predrill; the rule changed 137 soundings (5
     December 2026). No count is recorded behind 0.1 m, 1 MPa and one half; halved or doubled,
     they find 458 to 1,558 depths with firm ground above and no 0 beside (5 December 2026).
   - **Where:** `geotech_extract/curate/predrill.py::contradiction`, with the constants
     `ABOVE_M`, `FIRM_MPA` and `FIRM_SHARE` of that file. They are not settings.
9. **Curation changes nothing it reads, and stops on a failure.** It opens `as_extracted.db`
   read-only. A merged record keeps its row; a finding stays under the record it was read
   under; a record's row takes nothing from a record merged into it. A pass that fails leaves
   the database and [the reports](../../README.md#the-summary-and-the-reports) as they were.
   - **Why:** a decision can be checked against what the files gave. A database with a hole
     where a pass failed is worse than none; the code before skipped such a group.
   - **Evidence:** the code before filled a record's row from a merged record once in 1,148
     merges (build of 26 November 2026). No count is recorded for the stop.
   - **Where:** `geotech_extract/curate/run.py::curate`, `geotech_extract/curate/write.py::write`.

## Tried and not kept

- **AGS and PDF readings kept apart where their tests lie over 0.5 m apart:** it made two
  boreholes of one in 36 records; in 33 the PDF logs read refused tests about 0.6 m lower.
- **Borehole readings compared by the totals as written:** files whose main total counts
  increments write 4 in every test, and 83 more pairs of different boreholes looked alike.
- **A merge that gave the standing sounding the choice of the group:** a better-ranked value of
  the copy replaced its own (an assumed level from 1.0 to 1.5 m in 5 soundings).
- **A least size of 0.5 MPa for a pore pressure** in the comparison of copies: fitted to its
  pairs (the last passed by 0.00014), it folded the copies in records 5537 and 13818, whose pore
  pressures differ by more than rounding. The rule that was kept leaves such copies apart, since
  curation cannot tell which one is right, so they stand twice
  ([What it cannot do](#what-it-cannot-do)).
- **Soundings joined through a third sheet:** a modified push joined the unmodified one (112050).
- **Borehole logs compared as lines through their tests:** two holes 33.7 m apart were merged
  (records 107970 and 107971). Tests are now paired by depth.
- **For the predrill depth,** "a 0 never yields" (103 changes) and "a contradicted depth is never
  taken" (897 changes, 775 to no value): the second removes values every file agrees on.

## What it cannot do

- CPT records with identical traces are merged however far apart: 96 of 904 such merges were
  over 1 km (build of 26 November 2026): one of each pair is misplaced, or holds the other's file.
- Records 13818 and 5537 each hold a copy that stands twice. Records 37071 and 11772, and 156787
  and 156604, are each one borehole in two versions of its log, left as two records.
- Investigation names of boreholes that differ only in a last letter read as agreeing: only their
  readings keep such holes apart.
- A borehole's tests come whole from one reading: 311 PDF tests in 166 records are unused (4
  December 2026); in 80 boreholes the PDF reading has more tests (26 November 2026).
- About 780 depths that the trace contradicts, with no 0 or other depth beside them, are kept as
  stated (5 December 2026). The rule trusts the unit of the cone resistance as stored.
- At exactly 0.1 m from a stated depth, the computer's rounding decides: a trace that ends at
  0.3 m ends above a stated 0.2 m, and one that ends at 1.6 m does not end above 1.5 m.
- The findings of a rejected record are only in `as_extracted.db`.
- No record is merged for a velocity profile or a dilatometer test: one that two records hold
  stands twice, listed in `not_merged.csv`. Why is not recorded.

## Decisions

- **Decided by the author:** three databases (26 November 2026); place names and model values
  apart (11 November); an assumed level never in place of a measured one (25 November); no
  value from another sounding (4 December); the predrill depth by the trace (5 December); a
  sheet of values goes by its name (9 December).
- **Decided during the work by the coding assistant, and accepted by the author:** 1 km, two
  readings and names for boreholes; the day the investigation ended, with the 90 days of the
  earlier code (24 November 2026); measured, derived, stated, then the sheet of the trace (25
  November); the AGS reading first; the copy not from an AGS file first; a failure stops
  curation (26 November); the predrill rule's thresholds; the rule on rounding; a copy folded
  only into a sounding it matches; logs paired test by test (5 December).
- **Decided by the coding assistant and weighed by nobody:** a borehole's tests come from the AGS
  file also where the PDF has more; the two readings are always folded, giving the one that stands
  what a folded copy states and it lacks (both put to the author on 26 November 2026; no answer is
  recorded). An estimated level before an assumed one (who decided is not recorded). The coding
  assistant wrote the code and its words in one commit (ea45701, 5 December 2026). The code takes
  a trace that does not reach 0.1 m below a depth as ending above it. The words, which the author
  was shown, said "more than 0.1 m above". Which was meant is not recorded. On the build of 10
  December 2026 the trace's end decided the predrill depth of 7 soundings; in 4 of them the rule
  as written would judge the depth set aside otherwise (counted 11 December 2026).
- **Carried over from the earlier code** (the author wrote it before this package; nobody weighed
  these rules again, and the author asked on 24 November 2026 that the earlier code be overhauled
  wherever it was found wanting, so a maintainer may change them with less fear): the quality
  filter, its columns and `min_non_null_rows` (3): the code gives rule 2's reason, none for 3. The
  folding of copies within a record, and the near pass: the code gives the reasons in rule 3's Why.
  `spatial_radius_m` (50 m), `name_similarity_min` (80), `trace_score_max` (0.05, also within a
  record), `trace_resample_step_m` (0.05) and `containment_frac` (0.9): no reason recorded, never
  tuned. Identical CPT traces merged at any distance: the code says they are one investigation
  uploaded twice, wherever listed; put to the author on 26 November 2026, no answer recorded.
