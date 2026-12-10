# Reading dilatometer tests: why it is the way it is

- **What this page is for:** the reasons for the rules by which the package reads flat
  dilatometer tests: the evidence, what was tried and given up, and who decided.
- **When you need it:** before you change a rule of the dilatometer stage, or write about it.
- **Before you start:** the paragraphs on dilatometer tests in the README's
  [Usage](../../README.md#usage); the glossary's
  [dilatometer test](../glossary.md#dilatometer-test).

The dilatometer stage (`gex extract --only dilatometer`) reads the records of type `DMT`. It finds
a test's table in a workbook by its exact row of names, and reads the AGS file only where no
workbook gives a test. It stores the depth, the readings A, B and C and the corrected pressures
p0, p1 and p2 as the file gives them, and beside a test a few named cells; it computes nothing,
but for the checks and the conversion of units of rules 3 to 5. The README tells how. Counts are
of the build of 27 November 2026 that first held these records (220 records, 449 files), unless
a line says otherwise.

Rules 3 to 5 use the standard equations of the test, with the gauge zero taken as 0:
p0 = 1.05 (A + ΔA) − 0.05 (B − ΔB), p1 = B − ΔB, p2 = C + ΔA, and Ed = 34.7 (p1 − p0) / 1000, in
MPa, the pressures in kPa. No document of the package records their source.

## The rules, and why

1. **The databases hold what was measured, not what was worked out from it.** The indices (Id,
   Kd, Ed, Ud) and the soil properties the files report (K0, OCR, modulus, strength, friction
   angle) go to `dilatometer_as_reported.csv` as written; `gex build-db` does not read it.
   - **Why:** the indices rest on a water level and unit weights the investigator assumed, the
     soil properties on correlations that differ between versions of the software: a value
     worked out wrongly would be a wrong value in the database (the author's reason).
     The readings and corrected pressures need only the instrument's calibration.
   - **Evidence:** 393 cells of the number columns of the reported values hold text (`<0.8` 238
     times, `< 0.3` 130 times, `>99.9` 25 times): the software clips its own OCR, K0 and Kd.
   - **Where:** `geotech_extract/dilatometer/layouts.py::REPORTED_COLUMNS`.
2. **A table is read only under a listed row of names, with a listed row of units under it** (the
   newer template's units are inside the names). Seven rows of three layouts are listed; cells
   are compared in lower case, spaces and subscripts made plain. A row not listed that names Id,
   Kd and Ed, the material index, or both p0 and p1 refuses its sheet (`header not known`);
   units not listed refuse it too (`units not known`).
   - **Why:** the rule of the reader of CPT traces: a table is never read by the place of its
     columns, so nothing is stored whose meaning the sheet does not give.
   - **Evidence:** all 218 sheets that hold a table match a listed row; the workbook tests are
     146 of the two-block layout, 25 of the source's template, 9 of the software output. 40
     two-block sheets have a row of units one cell short from Ud on: it is listed, with the
     layout's units, as the values are of the size of other workbooks'.
   - **Where:** `geotech_extract/dilatometer/layouts.py::read_sheet`.
3. **A 0 that stands for "not measured" is left empty:** C and p2 both 0, B and p1 both 0, and a
   p1 of 0. The test's `reader_marks` counts them.
   - **Why:** the older software and the template write 0 where no reading was taken; the newer
     program leaves the cell empty. A C of 0 cannot give a p2 of 0 (p2 = C + ΔA, ΔA above 0). A
     p1 of 0 is a B that the software did not correct, with no Id or Ed on its row.
   - **Evidence:** C and p2 both 0 in 6,508 readings of 103 tests; B and p1 both 0 in 13 of 11
     tests; p1 of 0 alone in 18 of 15 tests. A reader written apart from the package found each
     empty value of its sample (3,293 values) to be one of the three, in all 51 tests.
   - **Where:** `geotech_extract/dilatometer/layouts.py::Rows.take`.
4. **Readings and corrected pressures under each other's headings are stored as what they are.**
   Where p1 is above B in every reading that has both (three at least), the values are tried the
   other way round, and stored so if B − p1, and ΔA = (p0 + 0.05 p1) / 1.05 − A, each stay within
   1 kPa of their median. C and p2 go with them if p2 − C is that ΔA, else are left empty. If the
   values hold neither way, the test is refused. An AGS test that no exchange explains is refused
   if p1 is above B in every reading that has both, one reading being enough.
   - **Why:** p1 is B less the membrane's stiffness (p1 = B − ΔB, ΔB above 0): a p1 above B
     cannot be. The 1 kPa is the files' own rounding. Three readings, as a constant needs several
     to show.
   - **Evidence:** 14 tests of the template, 470 readings (records 228329 to 245752). As headed,
     p1 is above B in 454 of their 454 readings, and in none of the 8,928 of 137 other tests. The
     file's own modulus, Ed = 34.7 (p1 − p0) / 1000 in MPa, fits within 0.1 MPa in 454 readings as
     stored, in 12 as headed. The 14 were made from September 2024 to June 2025, the 11 right ones
     from June 2021 to July 2023. A reviewer found it by the files' arithmetic; the reader's tests
     could not, as the stored values equal the cells.
   - **Where:** `geotech_extract/dilatometer/layouts.py::under_what_they_are`.
5. **A unit is believed only where the file's own arithmetic bears it out.** Pressures are stored
   in kPa. An AGS test's corrected pressures must be headed kPa, and its depths m (the heading
   `Depth` of the source's own export states no unit and is read as metres). Its readings headed
   bar are stored, as they are or converted, only where p1 = B − ΔB holds within 1 kPa in every
   reading under exactly one of kPa and bar; else A, B and C are left empty. The calibrations are
   stored by the same test, whether the file heads them kPa, bar or nothing.
   - **Why:** files state units that their values contradict; `reader_marks` says where.
   - **Evidence:** 8 AGS tests (records 67002 to 67016) head their readings bar and hold kPa: in
     the 98 readings of record 67004, B − p1 is 21 kPa beside a ΔB of 0.21 bar. 3 workbooks head
     their calibrations kPa and hold bar; 3 AGS tests state no unit, borne out as kPa.
     Calibrations are stored for 31 tests; the reader written apart checked 18 calibration
     values, in 9 tests: all right.
   - **Where:** `geotech_extract/dilatometer/setup.py::calibrations_borne_out`.
6. **A test on a sheet named for another sounding is not taken.** The sheet's name is compared
   with the investigation name by the sounding's code (letters, every number joined by `_` or
   `-`, a one-letter suffix), as for velocity profiles; where it says nothing, the name the sheet
   gives its test; for an AGS file, the location. A conflict refuses the test
   (`another sounding's test`); else it is `matched`, `only` or `unmatched`.
   - **Why:** a workbook often holds every sounding of a programme, and each sounding's record
     has it. The name inside the sheet is asked too, or another sounding's test on a sheet named
     "Sheet1" would be taken as `only`.
   - **Evidence:** 38 sheets in 10 records are refused; five records share one workbook of seven
     sheets, and each keeps its own. Of 193 tests, 138 are `matched`, 51 `only`, 4 `unmatched`.
   - **Where:** `geotech_extract/dilatometer/run.py::_decided`.
7. **An AGS file is read only where no workbook of the record gives a test.** Such a test's
   `source_kind` is `AGS file`; beside a workbook's tests the AGS file is listed as `not read`.
   - **Why:** the rule the author set for CPT traces: the investigator's own file first. It holds
     for the whole record, as an AGS file's location cannot always be told from a workbook's test.
   - **Evidence:** 14 of the 17 AGS files hold the groups of a dilatometer test; 12 records take
     their tests from one (13 tests, 878 readings); for 5 records it is not read.
   - **Where:** `geotech_extract/dilatometer/run.py::record_tests`.
8. **Beside a test, only named cells are read:** the predrill depth, the water level with its
   origin, the calibrations and the comment. A level is sorted by the rules of the values beside a
   CPT trace: assumed apart from measured; a 0 is a level only if the file says it was measured;
   beside a hole that collapsed, the depth is the collapse's, not a level.
   - **Why:** the other fields of these sheets name the operator, the engineer and the client.
     The author asked that an assumed level be kept apart from a measured one.
   - **Evidence:** of the 192 curated tests, 44 have a level the investigator assumed, 7 a
     measured one, 8 one given without saying how, and 133 none. 7 tests give a level of 0 beside
     a hole that collapsed.
   - **Where:** `geotech_extract/dilatometer/setup.py::level_finding`.

## Tried and not kept

- **A script beside the package** that writes one file for the researcher who asked: nothing in
  the databases, nothing kept in step with later downloads. **The reader of CPT traces:** its
  output and its checks are a cone's.
- **For the 14 exchanged tests:** to store them as headed (faithful, and wrong, with nothing to
  warn a user); to leave them out (14 of the latest records lost to a slip in a header); to keep
  them with the six columns empty (nothing left); the file's own Ed as the rule (the stage
  computes no index: Ed only confirmed it).
- **Calibrations as stated, none without a unit:** three workbooks head them kPa and hold bar.
  **A test refused for two readings at one depth** (record 205742): both are kept and counted.

## What it cannot do

- **PDFs are not read.** 31 records have no test: 27 have no workbook or AGS file, 3 a workbook
  without a table, 1 is refused. About 8 of the 27 print the table as text.
- **Record 152579 is refused:** its sheets bear other numbers than its investigation's name, but
  are very probably its own (two tests, about 58 readings). No general rule can tell.
- **A neighbour's test can stand as `unmatched`:** record 100703's PDF shows one of its two
  sheets to be a neighbour's. Record 37392's two `unmatched` sheets are parts of one sounding,
  and the comment of its information sheet reaches neither of its two tests.
- **The same test under two records stands twice:** records 37371 and 43907, 41 m apart, hold
  one test of 49 readings; `reports/curation/not_merged.csv` lists the pair.
- **Near-copies are not told:** records 66983 and 67002 have the same corrected pressures in 77
  of 78 readings, and 66984 and 67003 in 73, though they are listed 200 m and more apart and
  their velocities differ; the investigator's own reports print the same tables.
- **A test with a depth less than the one before is refused whole**
  (`a depth is less than the one before`). **A number under a table,** at a depth not less than
  the last, becomes a reading.
- **An exchange that keeps p1 below B is not seen.** An AGS test headed bar whose columns are
  exchanged is refused, not read (none exists; commit 05aa70f).
- **Odd values are kept as given:** 29 negative C readings, 11 negative p2, one p1 not above p0,
  single-precision depths (0.2 m held as 0.20000000298023224). The test's notes count p1 not
  above p0 (`geotech_extract/dilatometer/setup.py::remarks`); negative C and p2 are counted
  nowhere.
- **The calibrations the equations imply are not stored,** though B − p1 is one constant in a test.
  **Not read:** dissipation tests, G0, density, the total vertical stress of an AGS file, and
  the dilatometer workbooks of CPT records 245704 and 245705.

## Decisions

**Decided by the author:**
- 27 November 2026: the records of type `DMT` join the regular download; the databases hold A,
  B, C, p0, p1 and p2, and the indices and interpreted values go to a separate file, as reported
  (rule 1); the file's water level is kept, an assumed level apart from a measured one; the
  velocities only an AGS file gives are read too; a later, optional step may compute derived
  values.
- 28 November 2026: the 14 exchanged tests stay stored as what their values are; record
  100703's neighbour's sheet stays, marked `unmatched`.

**Decided during the work by the coding assistant, and accepted by the author:**
- 27 November 2026: rules 2, 6, 7 and 8, and AGS readings headed bar stored only where the
  arithmetic proves the unit, proposed by the coding assistant and approved by the author before
  they were built. During the work: the short row of units listed; the name inside the sheet
  asked; the AGS file read for the whole record; two readings at one depth kept; the 1 kPa.
- 5 December 2026: in an AGS file, an exchange is looked for before the unit is judged, and one
  reading of p1 above B refuses a test (commits 05aa70f, fcd1e4a, 81164a9).

**Decided by the coding assistant and weighed by nobody** (each still waits for the author):
- Record 152579 refused; two records with the same test not merged.
- The zeros of rule 3 left empty; calibrations stored where the readings bear them out.
- Curation keeps its own name rule. Whether it should take the whole code waits for the author:
  about 400 of the 22,875 pairs of borehole records within 50 m would turn from agreeing to
  conflicting, and at least one merge of the build of 27 November 2026 would be undone.
