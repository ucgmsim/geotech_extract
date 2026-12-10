# Reading a CPT trace: why it is the way it is

- **What this page is for:** why the stage `cpt` reads the readings of a sounding as it does, what
  each rule rests on, what was tried and given up, and who decided.
- **When you need it:** before you change how a trace is read, or when you write about the method.
- **Before you start:** the paragraphs on the CPT traces in the README's section
  [Usage](../../README.md#usage), and the [glossary](../glossary.md).

The stage `cpt` of `gex extract` reads each sheet of a CPT record's workbooks and text files as a
grid of cells. It finds the table of a sounding by the exact names of its columns (depth, cone
resistance, sleeve friction, pore pressure), brings the values to metres and MPa, and writes in
`results/cpt_sheets.csv` why each sheet gave a trace or none. To teach the package a new name,
follow [Add a column name or a layout](../tasks/add-a-column-name-or-layout.md).

## The rules, and why

Unless a line says otherwise, the coding assistant made the counts on this page, and tried the
rules that were given up.

1. **A column is taken only for what its header names.** With its unit, a column number and a
   symbol in brackets taken off, the header cell must be exactly a listed name. A name is never
   looked for inside other words, and no column is chosen by its values.
   - **Why:** the older code found columns by fragments of names and by their values. It stored a
     friction ratio as the sleeve friction and the cone's inclination as the pore pressure. Two days
     of fixing defects in it found some twenty faults that stored wrong data or lost data.
   - **Evidence:** on a sample of 3,270 CPT records kept for comparisons (the reference sample),
     16 traces no longer hold a friction ratio as their sleeve friction and 38 no longer hold an
     inclination as their pore pressure (commit 6851766, 24 November 2026). Over all 55,894 CPT
     records, 721 traces no longer hold another channel as their pore pressure and 352 take
     another sleeve friction column (commit 8f81766 and the CHANGELOG, 24 November 2026).
   - **Where:** `geotech_extract/cpt/names.py::read_cell`; the units are `_UNITS` of that file.
2. **Names are listed as combinations seen together; an unseen combination is refused.** A table
   whose names are each known, but not listed together, gives no trace, and its row of the report
   gives the names.
   - **Why:** an unseen combination is sometimes the mark of a sheet whose columns are mislabelled.
   - **Evidence:** on the reference sample, 3,254 tables named the three quantities by exact names,
     in 26 combinations, 5 of them seen once. The first run over the mirror took such tables and
     marked them: 90 sheets of 58 records, in 10 combinations. Nine were right and were listed; one
     was wrong (record 72690: its column named for the sleeve friction is a difference of gauge
     readings). In each later run of November 2026, that sheet alone was refused for this.
   - **Where:** `geotech_extract/cpt/tables.py::_chosen_columns`; the setting
     `take_unlisted_column_name_combinations`.
3. **Of two combinations that one header holds, the first listed is taken.** The list puts the
   "clean" readings before those as logged, a depth before a length along the rods, and `u`
   before `u2`. A workspace's combinations come after the package's (commit ca09fa2).
   - **Why:** a clean sleeve friction is set at the depth of the sleeve; a length along the rods is
     not corrected for the inclination of the cone; a table with both `u` and `u2` is the output
     of an interpretation program, whose `u2` is a normalised value.
   - **Evidence:** in record 88182 the clean sleeve friction is the logged one moved up 0.08 m. On
     the reference sample, 40 traces take the depth where the older code took the length (they
     differ by millimetres), and the 6 sheets that hold both `u` and `u2` are all of that program.
   - **Where:** `geotech_extract/cpt/tables.py::_listed_columns`; `column_name_combinations`.
4. **A trace needs a depth, a cone resistance and a sleeve friction.** A table without a column
   of pore pressure gives a trace with the pore pressure empty. Only names of the pore pressure at
   the cone's shoulder (u2) are listed; why no other place is taken is not recorded.
   - **Why:** where no name was found, the older code chose a pore pressure by the values alone.
     On the reference sample it did so in 62 sheets of 61 records: the column was the inclination
     in 34, another quantity in 7, and a real pore pressure in 21 (November 2026).
   - **Where:** `geotech_extract/cpt/tables.py::_listed_columns`.
5. **A unit that a header states is applied; then the values are checked against what holds in
   any soil:** the cone resistance by its size, the sleeve friction by its ratio to it, the pore
   pressure by the water column and the cone resistance. One wild value decides nothing. Each
   judgement is written in `judged_conversions` or `reader_marks`.
   - **Why:** the older limits of size divided a right column by 1000 for one wild value, and
     missed a pore pressure in kPa under a header that says MPa.
   - **Evidence:** on the 5,000 traces of the reference sample that state their units, the older
     limits changed a stated unit in 30 columns, 7 of them wrongly; the new rules make every right
     change and none of the 7. Read blind, they know 373 of 374 sleeve frictions and 359 of 363
     pore pressures that state kPa (commit 20a3443). A pore pressure with no unit beside a sleeve
     friction in kPa (not in an AGS file) is in kPa too: 20 soundings had stored it a thousand
     times too large (commit 5bd2ac8, 5 December 2026).
   - **Where:** `geotech_extract/cpt/trace.py::_in_megapascals`; `[parameters.cpt.unit_judgement]`.
6. **The unit of the depths is judged from the median step between the distinct depths**, which
   overrules a header that says metres.
   - **Why:** a cone records every centimetre or two, whatever the length of the sounding. Size
     does not tell: a count of centimetres to 45 m reads as millimetres.
   - **Evidence:** over the 83,589 traces of the older extraction of the mirror, the rule leaves
     83,535 as stored, reads in metres the 51 that an older rule made ten times too shallow, and
     reads one count of centimetres as 14.68 m (commit 820cdcd). Record 219611 has a header of
     metres over a count of centimetres.
   - **Where:** `geotech_extract/cpt/depth_scale.py::depth_factor`; `[parameters.cpt.depth_scale]`.
7. **A placeholder is stored as an empty value.** Each form that files write is listed, and is
   matched as written or in single precision. Five forms are placeholders only as numbers of MPa.
   - **Why:** stored as written, a placeholder such as -9999 reads as a measurement.
   - **Evidence:** 615 of the 3,270 records of the reference sample held one, most often as the
     sleeve friction of the first rows (November 2026). The list came from the older code;
     commit c540ddc added four forms that 4 + 3 soundings had stored as readings.
   - **Where:** `geotech_extract/cpt/trace.py::_rows_without_placeholders`; the setting
     `known_missing_value_placeholders`.
8. **Rows are put in order of depth, and several soundings are not stored as one.** Where, put
   in order, more than a tenth of the rows meet a depth that another part of the table had, the
   parts are soundings of their own: of at most five, the longest is the trace; a table of more
   gives none, as does one whose depths are so rounded that more than six rows share each depth
   on average. A row needs a cone resistance or a sleeve friction.
   - **Why:** some files sort their depths as text; some AGS files hold depths divided by 100 and
     rounded; a push through a predrilled hole logs rows with placeholders for cone and sleeve.
   - **Evidence:** on the reference sample, 131 traces had been stored in the order of the file. A
     review of a run over the mirror found 124 AGS traces of rounded depths (November 2026).
     Three records had stored two soundings as one; one record kept 27 of its readings and
     dropped 937 (commit 5221da0).
   - **Where:** `geotech_extract/cpt/trace.py::read_trace`.
9. **An AGS file is read only where no workbook and no text file of the record gives a trace, and
   such a trace says so** (`cpt.trace_origin`; `source_note` in the report of the sheets).
   - **Why:** NZGD made most AGS files of its CPT records itself, from the record's other files, and
     says so in them. Beside the file it was made from, such a copy adds nothing and can be wrong.
   - **Evidence:** over the 55,894 CPT records, 24,224 of the 31,256 AGS files say NZGD made them.
     Beside their originals the copies hold a pore pressure of zero in every row (2,091 records), or
     a sleeve friction and a pore pressure divided by 1000 twice (10). After the change, 27,914 AGS
     files that gave a trace are not read, and 2,985 traces still come from AGS files, unchanged
     (commit 2456ad6). Of the 278 from files that NZGD made, 143 are in records with no other file
     of readings; a quarter of their readings lie on straight lines between their neighbours, as
     readings taken off a plot do (CHANGELOG).
   - **Where:** `geotech_extract/cpt/record.py::read_record`.

## Tried and not kept

- **A list of whole known header rows** (measured and not chosen): the reference sample has 185,
  77 of them seen once; the 50 commonest reach 91% of the tables and leave 237 of 2,780 records
  without one.
- **Guards against cases seen only on made-up sheets.** Three broke real files and were undone:
  one took the names away from the headers of four records (commit d90f9a8); one cut a real
  sounding in half, and one stopped a header with a word for every column being read in order
  (both commit 5221da0). None of these cases had an instance in the mirror.
- **A unit that a logger's file states, over the unit of the logger's format:** five such files
  state MPa over values in kPa. The friction ratio of the values decides instead (commit 0fac1cd).
- **The package's tolerant reader for the AGS files of CPT records:** 10 records would gain a
  sounding, one plainly wrong and nine that nothing can check (measured in December 2026).

## What it cannot do

- Not read (November 2026): about 50 GEF files (2 records have no other trace), 62 `.cpt` files of
  bare columns (16 records have no trace), 4 `.cpt` files of another logger, 6 `.xls` workbooks that
  the reader cannot open, and AGS files of several locations (31 records had such a trace before).
- A mislabelled column under a listed combination is not caught: record 72689, the twin of 72690,
  is stored as written and marked in doubt.
- A unit in doubt is stored as the header says, marked in `reader_marks`. A run over the mirror in
  November 2026, while AGS files were still read beside the others, so marked 361 pore pressures
  and 62 sleeve frictions. No count after the change of rule 9 is recorded.
- The sleeve friction is stored as logged, not moved to the depth of the sleeve, unless a file
  gives "clean" columns. Two source columns that change unit partway down are not mended.
- Two pushes that meet few depths again are put in order as one: record 156765 holds two pushes
  interleaved in one trace, and three records each hold one stray row (4 December 2026).
- Four sheets lose 4 to 24 rows of real readings at depths just below zero, where the zero was
  set late (November 2026).
- A placeholder is matched exactly, so a variant is stored as a reading: record 214705 holds three
  sleeve frictions near, but not equal to, listed values (5 December 2026).
- Some pore pressures cannot be told right or wrong: in 66 soundings u2 rises 30 to 120 times
  faster with depth than a water column, and 64 AGS traces of one family leave the unit blank
  (4 December 2026).

## Decisions

**Decided by the author:**
- 24 November 2026: the older code is rewritten; names only in combinations seen together, an
  unseen one first taken and marked, then, once the coding assistant had told the author of
  record 72690, refused by default; AGS files only as a fallback, each such trace marked, and the
  traces of digitised files kept.
- 9 December 2026: the reading of AGS files stays as it is, without the tolerant reader.

**Decided during the work by the coding assistant, and accepted by the author:**
- 24 and 25 November 2026: exact at the level of a column name, not of a whole sheet; the depth
  unit from the step, even over a stated metre; placeholders stored empty; a trace without a pore
  pressure kept; the order of the list (rule 3); units judged by relations; the longest of a few
  soundings; a row needs a cone resistance or a sleeve friction; a table goes on after a break of
  up to six rows if its depths go on; the guards of made-up cases removed; the fallback by record.
- 5 December 2026: a workspace's combinations after the package's; a pore pressure with no unit
  beside a sleeve friction in kPa is in kPa; a logger's units judged by the friction ratio.
- Up to 5 December 2026: each limit that a comment says was set by hand (no study of its value).

**Decided by the coding assistant and weighed by nobody:**
- A name listed for two quantities stops `gex extract` before it reads a record (commit 946c934,
  10 December 2026).
- A unit in doubt is stored, not emptied; record 72689 is kept. Both are questions to the author.

**Carried over from the earlier code** (the author wrote that code before this package; nobody
weighed the rule again when this package was made; the author asked on 24 November 2026 that the
earlier code be overhauled wherever it was found wanting, so a maintainer may change these with less
fear), all from 901eba4:
- The list of placeholders (commit c540ddc added four forms) and `min_num_data_points_per_column`
  (3): no reason recorded. `qc_kpa_threshold` (100) and its share of three quarters: the comment
  only restates the rule. `max_plausible_fs_mpa` (5): a sleeve friction rarely exceeds 2 MPa, its
  comment says. The two records of `known_special_cases`: its entries call each file corrupt.
