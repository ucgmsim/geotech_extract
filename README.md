# geotech_extract

Tools for extracting Cone Penetration Test (CPT) traces and borehole/SPT data
from heterogeneous investigation source files (XLS, XLSX, CSV, TXT, AGS and
PDF) into a standardised SQLite database. The package is not tied to one data
provider: the [New Zealand Geotechnical Database](https://www.nzgd.org.nz/)
is one supported data source, and a plain folder of files is another.

## Status

Under active development and not yet released.

## Usage

Everything a run reads and writes lives in a *workspace*: a directory of your
choosing, outside the package.

```bash
gex init my-workspace       # create the directory and a starter config.toml
gex index my-workspace      # build the record index from the source's catalog
gex extract my-workspace    # CPT traces and values, borehole data, velocity profiles
gex build-db my-workspace   # assemble the SQLite database
gex dedup my-workspace      # write a deduplicated copy, with its reports
gex summary my-workspace    # one row per record, as CSV
```

`config.toml` names the data source and, under `[source]`, where its files are
(`files_dir`; the workspace's own `files/` folder by default, with one
sub-folder per record) and its catalog of records (`investigation_catalog`).
Secrets never go in this file.

Any algorithm parameter can be overridden under `[parameters]`; the defaults
are in `geotech_extract/resources/defaults.toml`. An override must replace a
parameter that exists, with a value of the same kind as the default (a whole
number stays a whole number); anything else is reported before a step starts.

`gex index` also needs the boundary files and model rasters named under
`[context]` (`district_boundaries`, `suburb_boundaries`, and the four rasters
of `[context.models]`), and the optional geospatial dependencies, installed
with the `context` extra.

The index build gives each record its region, district, city and suburb, and
keeps them in `location_assignments.csv.gz` in the workspace root. A record
that is already in that file keeps its names; only new records are classified
from the boundary files. A workspace therefore has to be told where its
assignments come from before its first `gex index`: either copy the file of
an earlier workspace into the new one, or run
`gex index my-workspace --new-location-assignments` to classify every record
afresh. Without one or the other the command stops and says so.

A CPT trace is read from every sheet of a CPT record's workbooks and text
files (a logger's own `.cpt` file among them) that holds the table of a
sounding. An AGS file is read only where none of those gives a trace. NZGD
made most of the AGS files of its CPT records itself, by digitising the
other files of the record, and says so in them; such a copy can hold rounded
depths, a pore pressure of zero where the file it was made of has one, or a
value of that file's preamble among the readings. A trace that is from an
AGS file says so in `source_note` (in `results/cpt_sheets.csv` and in the
`cptreport` table of the database): whether NZGD made the file, and whether
the record holds no other file of readings, in which case the readings may
have been read off the plot of a report. A table is known by its
header: a column is taken as the depth, the cone resistance, the sleeve
friction or the pore pressure only if its header, with the unit taken off,
is exactly one of the names listed for it (`qc`, `cone resistance`, `local
friction`, ...). A name is never looked for inside other words, and no
column is chosen by its values, so a friction ratio is not taken for a
sleeve friction nor an inclination for a pore pressure. The names are listed
as the combinations that have been seen together in a header
(`column_name_combinations`); a table whose names are known but not in a
listed combination is not taken, and the report gives its names so that a
combination that is right can be added to the list
(`take_unlisted_column_name_combinations = true` takes such tables and marks
them in the report). A table must name its
depth, cone resistance and sleeve friction; one without a pore pressure is
stored with the pore pressure empty. The pore pressure stored is the one
measured at the cone's shoulder (u2).

`results/cpt_sheets.csv` has a row for every sheet read: the trace's rows
and depth range, the header rows, the column and the header taken for each
quantity, the unit stated and the factor applied, and notes; or why the sheet
gave no trace, with the cells of the row that came nearest to a header. A
sheet that should have given a trace and did not is found there, and a name
that is missing from the list can be added to the parameters. An AGS file
that was not read, because another file of the record gave a trace, has a
row that says so (`not used`).

CPT traces are stored in metres and MPa, in order of depth. A unit that the
header states (m, cm, mm, ft; MPa, kPa, bar, kg/cm2 and others) is applied.
Then, stated or not, the values are checked against what holds for any
soil: the unit of the depths is judged from the step between them (a cone
records every centimetre or two); a cone resistance that is mostly above
100 is in kPa; a sleeve friction whose usual ratio to the cone resistance is
above a quarter, or that is beyond what a sleeve can measure, is in kPa; a
pore pressure that is above the water column
and the cone resistance in more than a quarter of its readings is in kPa. A
single wild value decides nothing. Each trace says what was converted
(`explicit_unit_conversions`, `inferred_unit_conversions`), and the report
says where a header's unit was overruled or a pore pressure's unit is in
doubt. A value that a file uses to mean "no measurement" (such as -9999) is
stored as an empty value. A row is stored if it has a cone resistance or a
sleeve friction; a row that repeats another, rows of zeros under a table and
rows at negative depths among positive ones are left out. Where a table
holds a few soundings at the same depths, one under the other, the longest
is the trace; a table of many soundings in no order, and one whose depths
have been rounded until many rows share each, give no trace.

A borehole's groundwater depth (`extracted_gwl_m`) comes from the water
readings in its AGS file: water strikes, the water depths noted with the
drilling progress, the water depths noted against SPTs and the water depths
read in an installed standpipe. A reading is not
used if it is zero, negative, not a number, deeper than the borehole or
outside the bounds `min_allowed_gwl` and `max_allowed_gwl`. Of the others,
the earliest dated reading is adopted, and the shallowest when none is dated;
a standpipe reading is adopted only when drilling left no usable reading.
`results/spt/ags_groundwater_readings.csv` lists every reading of each
borehole that was mined, with whether it was adopted or why it was not; its
`usable_readings` and `usable_spread_m` columns show which boreholes have
several readings and how far apart they are. One AGS file is mined for a
record, the one named for it; `source_file` in the database says which, and
a warning names each AGS file that was left out.
An SPT that an AGS file gives only as the blows of each increment
(`ISPT_INC1` to `ISPT_INC6`) is given the blows of its main drive
(`ISPT_MAIN`): the seating drive is the first 150 mm of penetration and the
main drive the next 300 mm. It is given an N value (`ISPT_NVAL`) only if the
main drive went its whole 300 mm; the blows of a main drive that was stopped
short are a count over less than that, and a test stopped in the seating
drive gets no number. `results/spt/ags_spt_increments.csv` lists each such
test with its increments and what it was given.
Blows given by 150 mm in the first, third and fifth of those columns, with
the others empty, are read too.
Some AGS files give totals that are not blows, as their own increments
show, and `ISPT_MAIN` is then taken from the increments instead:

- Totals that count increments. Where every `ISPT_MAIN` of a borehole is no
  more than 6 and every `ISPT_SEAT` no more than 2, and in at least half of
  the tests whose increments give the blows of the main drive (and in at
  least two) `ISPT_MAIN` is not those blows but the number of increments
  given (2 of seating and 4 of the main drive, whatever the blows), each
  `ISPT_MAIN` of the borehole is replaced by the blows of its increments.
- Totals that are lengths. Where the `ISPT_SEAT` of every test of a
  borehole is 150, the totals are the lengths of the drives in millimetres,
  and each `ISPT_MAIN` is replaced likewise.
- Half of the main drive. Where a test gives its blows by 150 mm and
  `ISPT_MAIN` is the blows of the first half of the main drive alone, it is
  replaced by the blows of both halves.

An `ISPT_MAIN` of 0 is not stored for a test that was refused. Many files
give 0 there, though no main drive was driven: the ground stopped the
sampler in the seating drive, which is the opposite of the 0 of a sampler
that sank. A refusal is told by the other cells of the test: the file gives
an `ISPT_NVAL` of 50 or more; or it gives none, and either its reported
result (`ISPT_REP`) is 50 or more (`N=50+`) or its increments show at least
ten blows and no main drive. Such a test is stored without an `ISPT_MAIN`,
and without any number if the file gives no `ISPT_NVAL`; its `ISPT_REP` is
kept. A 0 is kept where the increments show a main drive that took no blows,
where the file gives a lower `ISPT_NVAL`, and where nothing in the row
tells.

A replaced total is left empty where the increments cannot be read. An
`ISPT_NVAL` that the file gives is kept as it is; one it does not give is
filled as above. The report lists these tests too, with why each was read
from its increments (`reason`), the totals of the file (`ISPT_MAIN_in_file`,
`ISPT_NVAL_in_file`) and what the increments give. Totals that differ from
their increments in any other way are stored as the file gives them: there
are files whose increments are wrong and whose totals are right.
Boreholes that have only PDF files get no depth. For the PDF logs, only the
files with the record's current NZGD name (`Borehole_<ID>_Raw01.pdf`,
`Borehole_<ID>_Rep01.pdf`) are mined, or all its PDF files if none has that
name, and the one with the most SPT readings supplies the record's report.
A file whose depths lie above or below those already taken is a further part
of the same log and is added to the report, unless it starts below the depth
at which the index says the borehole ends (`FinalDepth`); the report's
`source_file` then names every file it is made of, separated by `; `. A
file that is left out although it holds readings or soil layers the report
does not is named in a warning. The record's PDF files under earlier names
are not mined.

A PDF log is a drawing: the depth of a test or of a layer is where it stands
on its page. Each page is read against its own depth scale: the numbers
that lie on one straight line down the page, column by column, with a
number that is off the line of its column left out. A scale of five labels
or more, or of three or more at even steps, stands by itself. Fewer labels
can be a chance, so they count only if the page before or after is drawn at
the same scale, or if the page has a `Depth` heading, no number of the
column is off the line and no row then falls below the end of the borehole.
A page without a scale gives nothing. An SPT result or a soil description
that stands further beyond the labels of its page than the labels are apart
(a heading, a key, a footer) is left out, and so is one that stands under
the line that tells the end of the borehole (`EOH @ 15.70 m`). A soil
description is placed where its text begins. A description that begins with
the depths of its layer (`0.65m - 0.90m Sandy GRAVEL`) is placed by them,
and the bottom of its layer is stored too.

An SPT result is a blow count: `N = 14`, `N>50`, `N>=50`, `N*=8`, `n = 6`,
and the same with `Nc`, `S` or `Sc`. Its depth is the top of the test,
found in this order:

1. the depth the log prints with the result (`N = 13 (S) 1.40m`,
   `Depth: 1.00m`, `SPT at 3.0m`), if it is within a metre of where the
   test stands;
2. for a test without one, in a log that prints the depth of at least half
   its tests: where the text of the test begins, less the distance that
   the printed depths lie from their tests;
3. where the text of the test begins, moved by one distance for all the
   tests of the log so that they stand on whole half metres, if three or
   more of them and at least 80% then do (a template sets the text a fixed
   distance from the test, and three boreholes in four are tested at 1.5,
   3.0, 4.5 m and so on);
4. where the text of the test begins, as read off the page, to 0.05 m.

The text of a test begins with its blows where they stand above its count,
also where they are set up the page beside the drive.

Pages are put into logs by their labels: a page goes on with the log of the
page before it if its labels begin in the lower half of that page's or
deeper, and begins another log if they start again. A file that holds
several logs gives one of them: the log with the name of the record's
borehole (`InvestigationId`, also without the number of a job before it) on
one of its pages, or else the only log that fits the depth of the borehole
(`FinalDepth`), or else the largest if the others are copies of it. Counts
against depth without a soil description (a plot, a table of results) do
not stand against a log that has descriptions. If the logs are different
and neither the name nor the depth tells which is the record's, the file
gives nothing, since the largest log may be another borehole's.

`results/spt/pdf_pages.csv` has a row for each page with a depth scale of
each PDF file that was mined: the labels of the scale, the log the page
belongs to, whether it was read (`taken`), how many results and
descriptions it gave, how many stand outside its scale or under the end of
the borehole (`left_out`), how many stand more than a metre below the
`FinalDepth` of the record (`below_the_end`; these are kept, since that
depth can be wrong), and in `note` which log was taken and how the depths
of the tests were found. A file that gives nothing, or that cannot be
read, has one row that says why.

A hammer efficiency is stored only where the text says the
figure is the hammer's (an "energy ratio", a "hammer efficiency") and it
lies within `hammer_efficiency_bounds_percent`.

Measured velocity profiles (shear wave velocity against depth, and pressure
wave velocity where a file gives it) are read from the spreadsheets of every
record: the results of seismic CPTs are found in CPT records, and crosshole
and downhole tests are filed as boreholes. A velocity column is found by its
header in any sheet. A column with a value on nearly every row of a CPT trace is an
estimate from a correlation and is not taken as a measured profile; nor is
the cone's push speed. The profiles
are in the tables `velocityprofile` and `velocitymeasurements`, with depths
as the source gives them: the top and bottom of an interval, or one depth.
Depths that a sheet writes as negative numbers (metres below ground level)
are stored as positive depths, and the report's `depths_negated` column says
so.
`results/velocity/velocity_columns.csv` lists every velocity column that
holds a value, with the decision made about it. A sheet named for a different
sounding than the record's (`SCPT7006` in the workbook of `SCPT7007`) is not
taken. Each profile says how sure its ownership is: `matched` when its
sheet's name agrees with the record's investigation name, `only` when the
name says nothing and no other sheet of the file has a profile, and
`unmatched` when the name says nothing and other sheets have profiles too.
Each profile also carries, word for word, the comment its workbook gives
about its test (`source_note`). For a crosshole test it says what the paths
between the boreholes cross: many of these tests were ground improvement
trials, and a velocity measured across or between improvements is not a
velocity of natural ground.
In the deduplicated database a profile follows its
record through merges, and
`reports/dedup/velocity_profile_report.csv` lists each profile that was moved
or removed. Velocities given only in PDF reports are not read.

In the deduplicated database two borehole records are merged as one borehole
when their SPT readings are the same, they are no more than 1 km apart, they
share at least two readings, and their investigation names are not those of
different boreholes (`BH04` and `BH05`). Records with the same readings that
are not merged are listed, with the reason, in
`reports/dedup/identical_boreholes_not_merged.csv`: such a pair is often one
log filed under two records, or one borehole's data extracted for two. CPT
records with the same trace are merged wherever they are. Records
close together whose traces are nearly the same are merged too, unless their
investigations ended more than 90 days apart
(`nzgdrecord.investigation_end_date`). Before the merges, a CPT
report whose depth, cone resistance or sleeve friction is one constant value
is discarded as a broken extraction; a pore pressure that is one constant
value was not measured, so it is emptied and its report kept
(`reports/dedup/quality_filter_report.csv` lists both).

Running a step again replaces what its earlier run left in the workspace. The
databases are in `databases/`, the deduplication reports in `reports/dedup/`
and the summary in `reports/`.

## Development

```bash
uv sync --all-extras --dev   # create the project environment
uvx lefthook install         # git hooks that mirror the CI checks
```

## Licence

MIT. See [LICENSE](LICENSE).
