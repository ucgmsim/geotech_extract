# Reading velocity profiles: why it is the way it is

- **What this page is for:** the reasons for the rules by which the package reads measured
  velocity profiles: the evidence, what was tried and given up, and who decided.
- **When you need it:** before you change a rule of the velocity stage, or write about it.
- **Before you start:** the paragraphs on velocity profiles in the README's
  [Usage](../../README.md#usage); the glossary's [velocity profile](../glossary.md#velocity-profile)
  and [sounding match](../glossary.md#sounding-match).

The velocity stage (`gex extract --only velocity`) searches every spreadsheet and text file of
every record for columns of shear wave (Vs) and pressure wave (Vp) velocity. It keeps a column as
a measured profile only if it is not an estimate worked out from a CPT, and only if its sheet is
not named for another sounding. The curated database of the build of 3 December 2026 held 485
profiles. The README tells how the stage works; this page tells why.

## The rules, and why

1. **A velocity column is found by its header, in any sheet of any record.** The header is a
   cell and up to three text cells under it. It names a wave by its symbol, or in words beside
   "velocity" or m/s. A unit of mm/s or cm/s, a modulus, a strength, a source, an offset, a
   density, a time, a ratio, a stress unit, a voltage or a figure of repeatability makes it the
   header of something else.
   - **Why:** a reader for each known layout, chosen by sheet name, would miss each new one.
     NZGD files crosshole and downhole tests as boreholes, not as CPTs.
   - **Evidence:** on 23 November 2026, 99 CPT records of the mirror had a measured Vs profile in
     a spreadsheet, in four layouts of header; about 1,900 sheets had the cone's push speed.
   - **Where:** `geotech_extract/velocity/profiles.py::_wave_type`.
2. **An estimate is never stored as a measurement.** A column is rejected, in this order, for:
   no depth column (`no depth column`); fewer than two readings (`fewer than two readings`); a
   header that numbers the quantity or calls it extrapolated, correlated, estimated or predicted
   (`named as an estimate`); readings closer, in the median, than `min_reading_spacing_m` (0.1 m),
   or closer than 0.3 m with a value on half the rows or more of a cone trace of 10 rows or more.
   - **Why:** a measured profile is the check of the CPT-to-Vs correlations. The rule rests on
     how tests are made: an electric cone gives a row every 1 to 2 cm, a mechanical cone every
     20 cm (not counted in these files), a seismic CPT a velocity every 0.5 m or more, a
     crosshole test every 15 to 20 cm.
   - **Evidence:** on 23 November 2026, 340 CPT records held Vs worked out from the CPT, a value
     on every row; the first run over CPT records rejected 899 columns as named estimates and 143
     as a value on nearly every row, and its 100 profiles were all 0.5 m apart or more. The 10
     rows, the half and the 0.3 m were set by hand: no count is recorded for them.
   - **Where:** `geotech_extract/velocity/profiles.py::_rejection_reason`; the setting
     `min_reading_spacing_m` under `[parameters.velocity]`.
3. **The depths are those of the nearest depth columns; values are kept as given.** A top and a
   bottom side by side give an `interval` profile, one depth column a `point` profile. A header
   with a word not on a short list of depth words ("depth to water") is no depth. Lower and upper
   bounds go with the velocity column beside them. Depths none of which is above 0, and at least
   one below 0, are stored positive (`depths_negated`).
   - **Why:** the first version took the first depth-like column; a review found it could give a
     velocity another column's depth (commit 6461d7d). The Vs30 step expects metres below ground.
   - **Evidence:** record 110010, a downhole test to 112.5 m written as -1, -1.5, ..., gives 76
     readings since 23 November 2026. A reader written apart from the package compared 81 of the
     324 profiles of 27 November 2026 with their workbooks: all readings were equal.
   - **Where:** `geotech_extract/velocity/profiles.py::_depth_columns`.
4. **Readings end where the depths turn back; a velocity outside its bounds is not used.** What
   follows a step against the direction of the first step that changes the depth is counted in
   `ignored_below`; a velocity outside 10 to 5,000 m/s (shear) or 100 to 10,000 m/s (pressure)
   in `out_of_bounds`.
   - **Why:** below the turn is another table; a depth written twice must not end a profile, and
     a profile may be listed upwards. The bounds catch other units, and zeros for no reading.
   - **Evidence:** on 23 November 2026, an end at the first depth that did not increase changed
     the reason of 185 columns, as CPT files repeat the depth 0.0. The files of 41 profiles of
     seismic dilatometers, checked on 27 November 2026, held 16 velocities of 0, none stored. No
     count is recorded for the bounds: they were set by hand.
   - **Where:** `geotech_extract/velocity/profiles.py::_down_to_the_turn`; the settings
     `s_wave_bounds_m_per_s` and `p_wave_bounds_m_per_s`.
5. **A sheet named for another sounding is not taken.** Its name is compared with the
   investigation name by the sounding's code: letters, every number joined by `_` or `-`, a
   one-letter suffix; a name of three digits or more alone is compared with the code's numbers.
   A conflict rejects the sheet, even with the file's only profile; else the profile is
   `matched` (the names agree), `only` (no other sheet of the file has a profile) or `unmatched`.
   - **Why:** a project's workbook often holds a sheet for each sounding and is filed under every
     sounding's record: read naively, each record would hold every sounding's profile.
   - **Evidence:** a review of 23 November 2026 found record 104388 given another sounding's
     sheet; a check of all 100 profiles found no other. Over the 220 dilatometer records
     (27 November 2026), the first number of a code alone took 185 profiles, 30 wrong (25 sheets
     of other soundings, 4 named by a number alone, a column of repeatability); the whole code
     takes 155, of the same 152 records. No sheet of the build of 27 November 2026 changes its
     relation by it (commit 08efc0f).
   - **Where:** `geotech_extract/sounding_names.py::sheet_relation`.
6. **Every profile carries its workbook's comment, word for word.** It is the first cell with
   words to the right of a cell that reads `Comments:` or `Comment:`, in the first 100 rows of
   the file's sheets (`velocity_profile.test_comment`). The colon is required.
   - **Why:** most crosshole tests were trials of ground improvement; a velocity measured across
     or between improvements is not one of natural ground. It is not parsed: the paths' names in
     the headers and in the comment do not always line up.
   - **Evidence:** on 23 November 2026, 69 of the 72 crosshole workbooks had a comment. Of the 218
     crosshole profiles, 110 were in or beside improved ground (48 across, 40 between, 8 through,
     10 after a grout trial, 4 unclear), 90 in unimproved ground, 18 not said. Without a colon,
     the word headed a column in 48 seismic CPT sheets.
   - **Where:** `geotech_extract/velocity/profiles.py::comment`.
7. **An AGS file's velocities are read only for a dilatometer record with no other profile.**
   For a record of type `DMT` whose spreadsheets give no shear wave profile, the heading
   `DMTT_SWV` of its AGS files, headed m/s, gives a `point` profile for each test, judged as a
   column is (`source_kind` is `AGS file`). Other records' AGS files are not opened.
   - **Why:** the author asked for the velocities that only an AGS file gives; the record's
     workbook comes first, as for CPT traces.
   - **Evidence:** on 23 November 2026, 13,627 AGS files of CPT records had the two velocity
     headings and every cell empty. In the build of 27 November 2026, 7 profiles of 6 records
     came from AGS files (160 readings); for 6 other records the workbook's profile was taken.
   - **Where:** `geotech_extract/velocity/run.py::record_profiles`.

## Tried and not kept

- **A reader for each known layout:** exact for the 99 records, silent on a new one. **The reader
  of CPT traces of that time:** it kept a sheet only with a cone's channels. **CPT records
  only:** it missed the 72 crosshole tests (commit fa34b39).
- **A spacing limit of 0.25 m,** set in a review to catch an estimate on a mechanical cone's rows;
  withdrawn the same day for the cone trace rule, as crosshole readings are 0.15 to 0.2 m apart.
  Cost if wrong: an estimate 0.1 to 0.25 m apart, in a table with no cone channel, is taken.
- **An end at the first depth that does not increase,** then **at a depth less than the one
  before:** the first cut a profile at a depth written twice, the second lost record 110010.
- **The first number of a code alone, and a letter after the number ignored** (23 November 2026):
  a wrong `matched` was judged a smaller harm than a record's own profile rejected. Replaced on
  27 November 2026 by rule 5, so that a sounding with a letter after its number is told from the
  one without. The cost is under "What it cannot do".
- **A ground condition parsed from the comment:** wrong where the paths' names do not line up.
- **Reading each workbook once for the velocity and dilatometer stages** would save under one
  second.
  **Taking the CPT workbooks from the CPT stage's pass** would save about 17 minutes of an
  extraction, but the velocity results would come in part from another stage. Neither is done.

## What it cannot do

- **PDFs and raw waveforms are not read.** Of 561 records with files named as seismic CPTs, 56
  more give velocities only in a PDF, 61 only in words (23 November 2026). Density, shear
  modulus, the source of the wave and its offset are not stored; no reason is recorded.
- **A profile in a neighbour's workbook is lost,** also where that sounding has no workbook:
  three, of records 156308, 156310 and 104387, are in no record (check of 27 November 2026).
- **A record's own sheet with a letter or a date after its number is rejected** by rule 5; none
  was in the build of 27 November 2026 (commit 08efc0f).
- **The same profile under two records stands twice** (records 35232 and 35251, a copy in the
  source); `reports/curation/not_merged.csv` lists such pairs. **`only` also covers a name the
  rule cannot read** (record 234403).
- **The depth of a point is the file's:** a seismic CPT's is probably the end of a 0.5 m
  interval; a seismic dilatometer's files do not say which point between two receivers it is.
- **Layers are refused as `no depth column`** (26 November 2026): rightly, for a wrong reason,
  for 11 records from 253517 on, which hold a model from 0 to 30 m; wrongly for records 235125
  and 235126, which hold real interval velocities.
- **A measured column that numbers its quantity,** or one repeated on every CPT row, is taken
  for an estimate. **The AGS fallback is for the whole record:** 13 velocities of record 67016's
  AGS file, below its workbook's profile (to 23.0 m), are not taken.
- **Known faults, not reached or small:** a sheet whose rows name their tests gives every record
  that holds it the first test's velocities (a fix by test name would refuse the profiles that belong to
  records 195931 to 195938); a profile takes its file's first comment (242 come from another
  sheet, on purpose); the cone trace rule counts rows to the sheet's end; a cell with a mark
  (`>450`) is dropped, counted nowhere; two readings at each depth are taken for an estimate; a
  header cell over 60 characters, or below row 100, is missed; a column headed `Z` that holds
  levels, not depths, is stored as depths (no count is recorded).

## Decisions

**Decided by the author:**
- 23 November 2026: measured profiles into the database, Vs and, where a file gives it apart, Vp;
  start again from nothing; the coding assistant leads and decides the edge cases.
- 24 November 2026: an AGS file is read only where no other file gives the data (CPT traces);
  27 November 2026: read too the shear wave velocities that only an AGS file gives.

**Decided during the work by the coding assistant, and accepted by the author:**
- 23 November 2026: rules 1 to 4 and 6; rule 5 with the first number, a letter after it
  ignored; 0.1 m and the cone trace rule; negative depths stored positive; the trials' profiles
  stored as any other.
- 27 November 2026: the whole code (rule 5), for sheets only. Rule 7 for the record as a whole,
  a profile for each test.
- 9 December 2026: workbooks not read once for two stages.

**Decided by the coding assistant and weighed by nobody:**
- Comments kept word for word where they begin with an address (13 distinct comments, of 30
  profiles): whether they stay in a public release was asked on 26 November 2026, not answered.
- 10 December 2026: the CPT workbooks not taken from the CPT stage's pass.
- Curation keeps its own name rule. Whether it should take the whole code waits for the author:
  about 400 of the 22,875 pairs of borehole records within 50 m would turn from agreeing to
  conflicting, and at least one merge of the build of 27 November 2026 would be undone.
