# Boreholes from AGS files: why it is the way it is

- **What this page is for:** it tells why the package reads a borehole's SPT tests, soil layers,
  diameters, hammer efficiency and water readings from its AGS file as it does: the rules, the
  evidence for each, what was tried and not kept, and who decided.
- **When you need it:** before you change how an AGS file is read, or when a stored value of a
  borehole looks wrong and you want to know whether a rule meant it.
- **Before you start:** read the glossary's [AGS file](../glossary.md#ags-file), [N
  value](../glossary.md#n-value), [refusal](../glossary.md#refusal) and [seating drive, main
  drive and increment](../glossary.md#seating-drive-main-drive-and-increment).

The stage `spt` of `gex extract` mines one AGS file for each borehole record. The README tells
how, in its section [Usage](../../README.md#usage); the headings read are listed at the head of
`geotech_extract/borehole/ags_miner.py`.

## The rules, and why

1. **One AGS file is mined for a record:** of its AGS files whose names hold the record's id as a
   whole number (else of all), the one with the shortest name, then the first by name.
   - **Why:** a folder can hold a stray copy of another record's file. Both were mined, their
     rows went under one report, and the order of the folder decided the values.
   - **Evidence:** on the mirror of November 2026 it changed the rows of records 192161 to 192166.
   - **Where:** `geotech_extract/borehole/run.py::ags_file_to_mine`.
2. **Where the SPT and soil groups of a file name several holes, only the rows of the record's
   own hole are read:** first the hole that the investigation name gives in full; a name found
   anywhere inside comes last. A file whose groups name one hole is read whole.
   - **Why:** a file may log several holes. When a name found anywhere came first, a hole whose
     name is the start of another's was taken for it.
   - **Evidence:** on the 222 files of the mirror that logged several holes (November 2026), the
     change gave eight records their own hole (99139 to 99145, 127874). In December 2026, of 223
     such files 222 stored only the record's hole and one (record 54381) nothing.
   - **Where:** `geotech_extract/borehole/ags_miner.py::_find_matching_loca_from_investigation`
     and `geotech_extract/borehole/ags_miner.py::_filter_by_investigation`.
3. **An SPT row is a test where it gives a total** (`ISPT_MAIN` or `ISPT_NVAL`), the blows of its
   increments or a reported result (`ISPT_REP`). Rows of one hole at one depth are one test where
   one states every value the others state and none states one otherwise.
   - **Why:** a rule a table at a time lost reported results, or kept empty rows; and some files
     write a test twice, as a whole row and a remnant.
   - **Evidence:** on the mirror (4 December 2026), the 42 files whose tables were left out gave
     307 tests in 35 boreholes. On 7,027 AGS files (9 December 2026), 46 tests were remnants.
   - **Where:** `geotech_extract/borehole/ags_miner.py::_spt_table` and
     `geotech_extract/borehole/ags_miner.py::_each_test_once`.
4. **An `ISPT_MAIN` that is not blows is replaced by the blows of the increments:** where a
   borehole's totals are the number of increments driven, lengths (150 and 300), or the blows of
   half a main drive given by 150 mm. Any other difference is stored as written.
   - **Why:** these files show it in their increments; elsewhere a total may be right and its
     increments wrong (see "Tried and not kept").
   - **Evidence:** 89 of the 6,639 borehole AGS files, 1,082 tests (25 November 2026). Of 630 of
     these tests with a PDF test at their depth, 611 have the blows of the increments there.
   - **Where:** `geotech_extract/borehole/increments.py::counts_increments` (commit 1e6f9df).
5. **An `ISPT_MAIN` of 0 is not stored for a refused test:** an `ISPT_NVAL` of 50 or more tells
   it; without one, a reported result written as 50 or more with a plus (`N* = 50+`), or
   increments of at least ten blows and no main drive. Every other 0 is stored.
   - **Why:** nearly always that 0 is the blows of a main drive never driven, and it was read as
     N = 0 in very hard ground. The other zeros are a sampler that sank.
   - **Evidence:** of 1,754 tests with an `ISPT_MAIN` of 0 (25 November 2026), 270 in 72 files
     are such refusals, 190 of them with no `ISPT_NVAL`. The PDF logs give 50 or more at all 238
     that they hold. Ten is from the coding assistant's memory that ASTM D1586 stops a test at
     ten blows without advance, not checked against the standard; 4 to 50 give the same tests.
   - **Where:** `geotech_extract/borehole/increments.py::is_zero_for_a_refusal` (commit 1157fd0).
6. **The N value and the refusal** (`n_value`, `refusal`) are settled from all the cells of a
   test: the blows of a complete main drive where a total agrees or there is none, else the
   total, `ISPT_MAIN` first. [Usage](../../README.md#usage) gives the cases of a refusal.
   - **Why:** totals and increments do not always agree, and files write a refusal in many ways.
   - **Evidence:** all 58,734 tests of the 6,639 files (26 November 2026): 31,838 complete main
     drives by increments, 15,589 totals alone below 50, 5,369 main drives stopped short, 2,784
     seating drives alone, 886 totals of 50 or more alone, 974 with nothing usable.
   - **Where:** `geotech_extract/borehole/counts.py::reconcile`.
7. **A soil layer is a `GEOL` row of the hole that names a soil type; a row with the top, bottom and
   words of another is left out.** The types are names in capitals of `GEOL_DESC` and `GEOL_NAME`,
   by the rule the PDF logs share; the terms of density are words of `density_related_keywords`, as
   words of their own, once a layer. An AGS 3 continuation line joins its row.
   - **Why:** such files hold the log twice; a term inside another word is no term.
   - **Evidence:** on the mirror, twin rows: 73 layers of 13 boreholes (5 December 2026); terms
     named twice: 338 rows of 170 boreholes; continuation lines: 16 layers of 15 boreholes gained
     a type or a term (both 4 December 2026).
   - **Where:** `geotech_extract/borehole/ags_miner.py::_geology` and
     `geotech_extract/borehole/text.py::extract_soil_report`.
8. **The diameters of the hole and of its casing are the first number, not 0, of `HDIA_DIAM` and
   `CDIA_DIAM`.** The hammer efficiency is the first `ISPT_ERAT` that is not 0; else the
   percentage nearest the label of the hammer's efficiency in the text, within 200 characters.
   "Ratio" counts only with a word of the hammer near it. A figure outside the setting
   `hammer_efficiency_bounds_percent` (20 to 150 per cent) is not stored.
   - **Why:** "ratio" alone is also an area ratio; a figure of a few per cent is another one.
   - **Evidence:** before the bounds, 42 PDF logs gave 2 to 8 per cent; the real values ran from
     33.5 to 110.4 (24 November 2026). In the AGS files the figure stood within 40 characters of
     its label, in one file 141.
   - **Where:** `geotech_extract/borehole/ags_miner.py::_hammer_efficiency`.
9. **The groundwater level is the earliest dated usable water reading made during drilling,
   else the shallowest; a standpipe reading only where drilling gave none.** A zero is not used
   ([Usage](../../README.md#usage) lists the rest), and a date in 1900 or before is no date. No
   groundwater model takes part.
   - **Why:** the code says the first reading drilled is the least disturbed by casing, drilling
     fluid and deeper drilling: the coding assistant's reason, from general knowledge; nothing
     measured it. The code takes a zero for a placeholder of the files; no count is recorded.
     Without a model, the levels can be held against one afterwards.
   - **Evidence:** 9 of 6,639 boreholes had a level before 23 November 2026, then 4,326 (19 from
     a standpipe). The date 1900-01-01 stood 114 times; all 661 dates with slashes were day
     first. Of boreholes with one usable reading, 73% lay within 1 m of the NLM 2025 model: a
     check, not a rule.
   - **Where:** `geotech_extract/borehole/groundwater.py::choose_level`; each reading and its
     fate is in `results/spt/ags_groundwater_readings.csv`.
10. **Curation takes each part of a borehole whole from the first reading that has it: the AGS
    file before the PDF log.**
    - **Why:** the two are one hole, and the depths of a PDF log are partly places on a page.
    - **Evidence:** of 6,575 records with both (26 November 2026), tests are in both in 5,498,
      only in the AGS file in 121, only in the PDF in 39. In 1,911 of the 2,080 whose depths
      differ, the typical gap from a PDF test to the nearest AGS test is under 0.1 m.
    - **Where:** `geotech_extract/curate/boreholes.py::consolidate`.

## Tried and not kept

- **The increments always win over `ISPT_MAIN`:** 21 records have wrong increments and right
  totals (counted by the review of that work on 25 November 2026; the CHANGELOG's entry gives
  another count, 8 files, whose origin is not recorded).
- **Only the first `ISPT_WAT`** (the earlier code; see rule 9), and **the water strike nearest a
  groundwater model** (older scripts): a level so chosen cannot be held against that model.
- **The earliest dated reading of any kind:** in three records (67006 to 67008) standpipe readings
  dated a week before drilling took the place of the strikes.

## What it cannot do

- A file whose SPT and soil groups name one hole is read whole, whatever that hole is: record
  142162's file holds two holes under one name, and 19 tests and 18 layers are stored as one
  borehole (5 December 2026).
- A hole drilled with two hammers has one efficiency (record 142461); the text of a file is
  searched as a whole, not for one hole (3 files hold more than one figure). A hole drilled with
  several diameters keeps its first.
- About 20 tests with a mistyped increment stay as written (November 2026). About 2,000 tests
  give increments in layouts not read; it matters for the 34 of them without totals.
- A `GEOL` group without `GEOL_TOP`, `GEOL_BASE` or `GEOL_DESC` drops the whole file. A soil
  name in small letters is not read.

## Decisions

- **Decided by the author:**
  - 25 November 2026: no number for an `ISPT_MAIN` of 0 on a refused test (rule 5).
  - 26 November 2026: a total of 50 or more alone is the N value, with no refusal; where
    `ISPT_MAIN` and `ISPT_NVAL` differ with no sign of refusal (339 tests), `ISPT_MAIN` holds.
  - 9 December 2026: an `ISPT_NVAL` of 50 or 60 beside a larger main-drive total keeps the
    total as the N value (103 tests in 85 boreholes, counted on the last build before).
- **Decided during the work by the coding assistant, and accepted by the author:**
  - 23 November 2026: the water readings (rule 9). A reading made during drilling comes before a
    standpipe reading (23 boreholes have both): asked, the author let it stand without having
    weighed it. This rule and the earliest dated reading still wait to be put to researchers.
  - 23 November 2026: the whole name of a hole; one AGS file a record. A name found anywhere
    inside, from the earlier code, was kept on purpose as the last resort; the three records that
    needed it then (124623 to 124625) are now found by the name that ends where a word ends, and
    no count says whether any record needs it now.
  - 24 to 26 November 2026: the bounds and label of the hammer efficiency (rule 8); totals that
    are not blows (rule 4); ten blows to tell a refusal (rule 5); the AGS file first (rule 10).
  - 4 to 9 December 2026: a row a test, remnants (rule 3); twin layers, terms once, continuation
    lines (rule 7).
- **Decided by the coding assistant and weighed by nobody:**
  - In rule 6 (counted in late November 2026): a main drive stopped short is refused only with
    a sign (254 tests); no refusal for a seating drive beside a total below 50 (34 tests of 28
    records); the total where the increments agree with neither (132 tests of 62 records);
    blows of 0 beside a positive N value give way to the N value (2 tests).
  - The tests are taken whole from the AGS file also where the PDF log has more: on the trial
    build of 26 November 2026 in the present layout, 80 PDF readings had more tests than the AGS
    reading, and 57 reached more than 0.5 m deeper.
  - Counts above 100 are kept as written and wait for the author: on a build of 26 November 2026
    in the old layout of the releases up to v0.9.0, 21 tests of 21 records in `ISPT_MAIN`, up to
    320, and 7 tests of 5 records in `ISPT_NVAL`, up to 1,510.
  - 5 tests whose increment of three figures makes the main-drive total 100 too large stay as
    stored (9 December 2026): the author was asked and did not speak to them.
  - Of the 46 remnants, 3 are left out although their reported text gives other blows than the
    test kept; the N value and the main drive agree (9 December 2026).
- **Carried over from the earlier code** (the author's, from before this package; weighed again by
  nobody; the author asked on 24 November 2026 that the earlier code be overhauled wherever it was
  found wanting, so change them with less fear):
  - The patterns of hole names after the whole name: written, the code says, for seven named
    records, in an order to keep. The first diameter: "a known simplification", the code says.
    Soil types as names in capitals of a fixed list: the code says a log writes them so.
  - With no reason recorded: the first `ISPT_ERAT` that is not 0; the nearest percentage of the
    text (`RATIO_RE`); the words of `density_related_keywords` and `DENSITY_MODIFIERS`; the
    bounds 0 and 1000 of `min_allowed_gwl` and `max_allowed_gwl`; a `GEOL` group without its
    headings dropping the file.
