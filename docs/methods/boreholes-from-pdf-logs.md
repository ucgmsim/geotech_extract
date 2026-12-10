# Boreholes from PDF logs: why it is the way it is

- **What this page is for:** it tells why the package reads a borehole's SPT tests, soil layers
  and hammer efficiency from the text of its PDF logs as it does: the rules, the evidence for
  each, what was tried and not kept, and who decided.
- **When you need it:** before you change `geotech_extract/borehole/pdf_log.py` or
  `geotech_extract/borehole/miner.py`, or when a depth or a count read from a PDF log looks wrong.
- **Before you start:** read [Boreholes from AGS files](boreholes-from-ags-files.md), whose files
  are the measure this reader is checked against, and the glossary's [PDF
  log](../glossary.md#pdf-log) and [soil layer](../glossary.md#soil-layer).

A PDF log is a drawing: the depth of a test or of a layer is where its text stands on the page,
against the numbers of a depth scale. The README tells how the stage `spt` reads it, in its
section [Usage](../../README.md#usage); `results/spt/pdf_pages.csv` says what became of each page.
The reader was measured against the 6,542 boreholes that have an AGS file beside their PDF log
(November 2026): the AGS file gives the true depth and count of each test.

## The rules, and why

1. **Each run reads every PDF again; the package keeps no text of a page.** Changes of the
   reader were measured on a cache of the text of every PDF log, made outside the package in
   November 2026, and on the files themselves.
   - **Why:** no reason is recorded. A kept cache was proposed later and is not built.
   - **Evidence:** reading PDFs is 47% of an extraction; a cache would save about 70 minutes of
     each run after the first. pdfminer is not quite repeatable: of 300 PDFs read twice, 6 to 8
     gave a few lines otherwise, yet two whole readings of all 41,877 PDFs gave the same 18,174
     results to the byte (all three counted in December 2026).
   - **Where:** `geotech_extract/borehole/miner.py::process_borehole`.
2. **A page is read only against its own depth scale:** the numbers that lie on one straight
   line down the page, fitted by least squares; fewer than five count only with other signs
   ([Usage](../../README.md#usage) tells which). A row outside the scale, or under a line that
   ends the borehole, is left out; a row a little above the ground is put at the ground.
   - **Why:** a few numbers of a table can lie on a line by chance. Headings, keys and footers
     stand outside the scale. The reader before fitted one line to every number under the first
     "Depth" heading of a file, so a stray figure moved every depth.
   - **Evidence:** reports with a soil layer above the ground: 176 before, none after; reports
     with a row more than 1 m below the depth at which the record says the hole ends: 511
     before, 78 after (November 2026).
   - **Where:** `geotech_extract/borehole/pdf_log.py::_scale_of_the_page` and
     `geotech_extract/borehole/pdf_log.py::_read_against`.
3. **A blow count is a figure after `N`, `Nc`, `S` or `Sc` and a sign** (`N = 42`, `N>=50`,
   `N*=8`, `n = 6`, `6/7N=22`), with no letter before it. Six increments after `N =` and no
   total give the blows of the main drive.
   - **Why:** these are the forms the logs write; "min = 5" is no count.
   - **Evidence:** this pattern, kept from the reader before, gave the AGS file's count in 97.7%
     of 36,894 paired tests (November 2026). After the whole rework of the reader, 121,671 SPT
     rows were stored, 111,267 before; no count of the new forms alone is recorded. Six
     increments changed five tests (records 141630, 37349; December 2026).
   - **Where:** `geotech_extract/borehole/pdf_log.py::blow_count`.
4. **A test that the log says was refused has no N value:** its `refusal` is `reported` and its
   count as written is kept in `main_as_written`. The line of the count says so by a `>`, a plus
   after a figure, blows for a length other than 300 or 450 mm, a word such as "refusal", or 50
   or more then a slash and a figure below 300. A count of 50 or more with none of these stands.
   - **Why:** before, `N>50` was stored as a complete N value of 50 and `N=25+` as 25. Now it has
     no N value, as a refused AGS test has (a main drive stopped short: see "Decisions").
   - **Evidence:** 23,218 tests of 6,630 boreholes are stored so (December 2026, on the
     November cache and 1,422 records read from the mirror).
   - **Where:** `geotech_extract/borehole/pdf_log.py::_refusal_as_written`.
5. **The depth of a test is the top of the test:** the depth the log prints beside it, if within
   1 m of where the text stands; else, if at least half the tests print a depth and these lie
   one distance from their text, the place of the text less that distance; else the tests of the
   log moved together onto whole half metres, if three or more and at least 80% then stand
   within 0.03 m of one; else where the text begins, to 0.05 m. The text begins with the blows,
   also blows set up the page.
   - **Why:** a page shows where the text stands, not the test. That the distance is the same
     down a log is the coding assistant's assumption; only the gain overall, below, supports it.
     Of the AGS boreholes, 77% are tested on whole half metres (98% of their tests).
   - **Evidence:** tests within 0.03 m of the AGS depth: 31% before, 80% after (November 2026).
     Of 12,151 reports with tests: 1,859 printed all depths, 333 some, 6,799 moved onto half
     metres, 3,160 as read. Blows set up the page put the tests of 1,131 records 0.5 to 0.75 m
     too deep. A share from 0.6 to 0.9 and a tolerance from 0.02 to 0.04 m changed the share
     within 0.03 m by under two points; 80% moves fewer logs than 60% or 70%.
   - **Where:** `geotech_extract/borehole/pdf_log.py::depths_of_tests`.
6. **A soil layer is a block of text that names a soil type, at the depth where the block
   begins;** a block whose lines begin with the depths of their layers gives a layer for each,
   with its bottom. The soil types are names in capitals, as in an AGS file: joined to the next
   word by a sign they are read; in brackets, only as words between spaces, or after words that
   give the layer by reference to the one above or by its kind.
   - **Why:** where the text begins matches the AGS tops better than its middle. A bracket holds
     a note of the log (the unit of a layer, the soil a rock is recovered as).
   - **Evidence:** when the rule was made, the top of a block put 44% of the tops within 0.05 m
     of the AGS top and 72% within 0.15 m; its middle 4% and 27% (November 2026). Lists: 2,401
     layers of 390 reports. Types joined by a sign: 1,036 layers appear and 407 gain a type
     (December 2026).
   - **Where:** `geotech_extract/borehole/text.py::extract_soil_report`.
7. **Pages are put into logs, and the record's log is taken:** the only log with soil
   descriptions; else the only one with the record's name on a page; else the only one that fits
   the depth at which the borehole ends; else the largest of those left, if several logs name the
   record and the rest do not, or if the others left are copies of it or of a part of it; else
   none. A page goes on with the log of the page before where the numbers of its depth scale go
   deeper, or where it is a second sheet of the same depths.
   - **Why:** a file may hold the logs of several boreholes, plots or tables of counts, and
     copies. Before, the rows of every log of a file were stored together.
   - **Evidence:** taken by the name 194 reports, by the depth 82; 72 files gave nothing
     (November 2026). Against the AGS files the name chose right 86 times of 91, the depth 8 of
     10, on the first form of the rule, before the fixes of its review. Second sheets: 101
     boreholes gained the rest of their log (December 2026).
   - **Where:** `geotech_extract/borehole/pdf_log.py::_log_of_the_record`.
8. **Every PDF file of a record is mined; the report with the most tests, then layers, then the
   first name is stored.** Another is added only where its depths lie above or below (crossing
   by 0.1 m at most), as a further part of a split log.
   - **Why:** the form of a file's name tells nothing; storing every file doubles copies and
     mixes logs. Of the pairs of files of one borehole, split logs crossed by 0.04 m at most; the
     next overlap, 0.93 m, was two versions of a log (November 2026).
   - **Evidence:** mining only files named in the old site's form lost the parts of logs of six
     records (21106, 13571, 15333, 15335, 19145, 19146) (December 2026).
   - **Where:** `geotech_extract/borehole/miner.py::reports_to_store`.
9. **The hammer efficiency is the last figure beside a hammer's label on the pages of the log
   taken;** else on pages of no log (a cover), which in a file of several logs count only if their
   figures agree; never another log's page. It must lie within `hammer_efficiency_bounds_percent`.
   - **Why:** a file of several logs gave a record another borehole's figure.
   - **Evidence:** of 3,548 stored efficiencies, 22 changed or went; where the AGS file gives a
     ratio, the PDF figure disagrees for 9 boreholes, 11 before (December 2026). The pages of no
     log are checked by no AGS file: no record whose log gives no figure has one.
   - **Where:** `geotech_extract/borehole/miner.py::_hammer_efficiency`.

## Tried and not kept

- **A row at the middle of its block, and a test rounded to 0.25 m** (the reader before): 31% of
  the tests within 0.03 m of the AGS depth, half 0.25 m too deep; about 8% of the AGS layers had
  a PDF layer within 0.05 m, about 56% after (November 2026).
- **60% for half metres:** 39 of 2,906 logs moved wrongly in the AGS comparison (November 2026).
- **A file fails for an SPT below 70 m or above the ground:** 77 reports so given up are read now.
- **A label of capitals in brackets as a soil type:** 44 of 131 such PDF layers were wrong
  (December 2026), and it was withdrawn.
- **The hammer efficiency of any page of a file, the last winning:** see rule 9.

## What it cannot do

- About 20,500 borehole records give no log (November 2026): 10,964 are scans without text,
  which need OCR; of 6,957 with text and no log, about one in eight write soil names in small
  letters, which are not read.
- A borehole tested at other regular depths can be moved onto half metres by up to 0.25 m: 33
  logs in the AGS comparison (November 2026), and nothing found tells them apart.
- 86 records, most of them tables of water wells, give no report: they need a reader of tables.
  A file that holds one log is taken whatever borehole it belongs to.
- 78 refusals written `N = >50` in 27 records are not read: reading them moves other tests,
  because they change which tests stand on half metres (December 2026). `N=R` (82 records) and a
  count on the line after `N* =` are not read (November 2026).
- Two descriptions in one block of text are one layer, at the place of the first: in at least 94
  of the 4,640 boreholes with an AGS file that were checked (November 2026).
- Where the text of a hammer's label holds no percentage, the first percentage of its row is
  taken, also from a neighbouring block of comments (records 250740, 250883; rule 9 works round
  them). It has not been counted over the 3,548 efficiencies.
- In 33 records (250747 to 250895) and 18291 the PDF reading held only the refused tests, about
  0.6 m below the AGS depths (November 2026).
- No water level is read from a PDF: about 30,600 borehole records with PDF logs alone had none
  (November 2026).

## Decisions

- **Decided by the author:** none is recorded for the reading of PDF logs.
- **Decided during the work by the coding assistant, and accepted by the author:** the forms
  `N`, `Nc`, `S` and `Sc` of a count, from the earlier code, measured and kept (rule 3); the
  scale of each page, rows outside it left out, a layer at the top of its text, the printed depth
  first, the record's log by soils, name and depth (24 and 25 November 2026); every file mined
  and the largest stored with its parts (1 December); the efficiency from the log's pages (2
  December); second sheets, six increments, types joined by a sign (4 December); refusals with
  no N value (5 December 2026).
- **Decided by the coding assistant and weighed by nobody:**
  - The tests moved onto half metres at a share of 80% (33 logs moved wrongly, above).
  - Nothing stored where a file holds several different logs and neither name nor depth tells
    which is the record's (45 records lost a report, November 2026).
  - Rows more than 1 m below the depth at which the record says the hole ends are kept and
    counted, since that depth can be wrong (record 1856: a log of 15 m, 8.38 m in the record).
  - The 86 records of tables lose their report, which put rows at wrong depths.
  - A main drive that the lines show stopped short below 50 blows is a refusal, unlike in an
    AGS file (9 tests, December 2026).
  - Counts above 100 are kept as written and wait for the author: on a build of 26 November
    2026 in the old layout of the releases up to v0.9.0, 27 tests of 17 records, up to 5,050.
  - The tolerances marked "Set by hand" in `geotech_extract/borehole/pdf_log.py`: no study of
    each alone is recorded.
- **Carried over from the earlier code** (the author's, from before this package; weighed again by
  nobody; the author asked on 24 November 2026 that the earlier code be overhauled wherever it was
  found wanting, so change them with less fear):
  - Soil types as names in capitals of a fixed list: the code says a log writes them so.
  - The pattern of a percentage, `RATIO_RE`: the code gives a reason only for the space it
    allows after the decimal point, which one record's file writes.
  - With no reason recorded: the words of a hammer's label ("ratio", "efficiency", "hammer
    energy") and of a depth heading ("Depth", "Length"); the first percentage of the row (above).
