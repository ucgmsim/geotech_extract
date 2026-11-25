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
that has names in that file keeps them; only new records, and records that
the file holds with no name at all, are classified from the boundary files. A workspace therefore has to be told where its
assignments come from before its first `gex index`: either copy the file of
an earlier workspace into the new one, or run
`gex index my-workspace --new-location-assignments` to classify every record
afresh. Without one or the other the command stops and says so.

A record's place is the latitude and longitude that the catalog lists. Where
the catalog gives 0 for both, as NZGD does for the records made since
November 2024, the record is placed by its `Northings` and `Eastings`, read
as New Zealand Transverse Mercator 2000, and the index holds the latitude
and longitude worked out from them. `gex index` says how many records it
placed this way and names any record that has no place either way.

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

Beside its trace, a CPT file states the groundwater level, the depth that
was predrilled, the area ratio of the cone and why the sounding ended. These
values are read from every sheet of the workbooks and text files of a CPT
record (not from its AGS files), by label and layout. A value is taken only
where it stands with a label that is listed for its quantity (`water
level`, `SWL`, `predrill depth`, `cone area ratio`, `termination reason`,
...) and is the whole of its cell, apart from its case and a closing colon,
and in the place that goes with a label: the next filled cell to its right,
the cell under it, or after it in its own cell (`Predrill: 1.2 m`). Free
text is read only under a label of remarks (`comments`, `remarks`, `notes`,
...). There a number is a groundwater level only where it follows a word
for the water directly, or with a joining word between (`SWL 1.3 m`, `GWL
dipped at 2.1 m`, `water level @ 0.9 m`), in the same sentence, and the
sentence does not say that no level was got (`not measured`, `unable to
dip`); a collapse depth, a predrill depth and the reason the sounding ended
are read from listed wordings in the same way (`hole collapsed at 1.8 m`,
`predrilled to 0.5 m`, `effective refusal, tip`). The labels and the
wordings are the tables of `geotech_extract/cpt/supplemental_labels.py`. A
cell that holds a word of these values and is not understood (a label that
is not listed, a value that makes no sense under its label) is not guessed
at: it is reported, so that what the tables lack can be added to them. A
sheet named for another test (a DPSH, a Scala penetrometer) is not read,
and in a sheet named for an analysis or its parameters the groundwater
level is not read: it is what the analysis was given.

Every value found says what kind of figure it is. A groundwater level is
one of:

- `measured`: the sheet says the level was dipped or measured in the hole
  (a label such as `dipped GWL`, a cell of origin that says `measured`, the
  words of a remark);
- `derived`: the level stands under a label that says it was derived
  (`derived GWL`), as from the pore pressures;
- `stated`: the level stands under a plain label (`water level`, `GWL`),
  with no word on where it is from;
- `estimated` or `assumed`: the investigator's own figure, under a label or
  an origin that says so (`assumed GWL`, an origin of `Estimated below`),
  and the level a logging program was given for the line of hydrostatic
  pressure it draws (`hydrostatic line`).

A cell of origin is read by the words in it, and belongs to the level that
stands in the same place from its own label: beside the levels of two
pushes stand two origins. An origin of `unknown` leaves the level `stated`;
a level whose origin is not understood is refused.

Where a sheet gives no level, the finding says why: `not given` (the field
is empty, or says `not measured`, or holds what a logging program left in
it), `not encountered` (the hole was dry to the depth dipped, or had
collapsed) or `refused` (a value that cannot be what its label says). A
value is refused, and so not stored, where:

- it is deeper than 100 m (a level, a predrill or a collapse depth);
- the next cell of its row holds another number that differs (the values
  of two soundings or two pushes side by side), or the rows under its label
  hold the differing values of several soundings;
- it is a level under `Waterlevel:` of a logger's text file that is not
  less than 95% of the end of a trace of the same file (at the end, just
  above it, or deeper than the sounding): that field often holds the depth
  of the test (about one level in seven there lies at the end of its
  sounding or within 5% above it, against fewer than one in a hundred
  under the other common labels);
- it is a predrill depth of more than 5 m that is not less than 95% of the
  end of the deepest trace of the same file: a sounding starts at its
  predrill. A predrill of 5 m or less is read whatever the trace, since a
  sounding may refuse at the base of the hole that was predrilled; where
  it reaches 95% of that end its finding says so in its note;
- it is a negative number under a label whose sheets do not write depths
  as heights, or an area ratio outside 0.3 to 1.

A logging program's field holds 0, or 30, 60 or 100 m, until something is
entered: under such a label a 0 and a level or a predrill of exactly 30,
60 or 100 m are `not given`; any other number that was typed is read. A
level of 0 is kept only where the cell of origin says it was measured or
words say that the water stands at the surface; a 0 under a label that
says `dipped` or `measured`, and a 0 in a remark, are `not given`. Under
the labels whose sheets write a depth as a height (`water level`, `assumed
GWL`, `predrill`), a negative number is a depth below the ground. In a
remark a dash before a number is not a sign. The depth at which a hole had
collapsed is not a groundwater level; it is kept as a value of its own.

A predrill depth is read in metres, or in centimetres where its label or
the header of the sheet's depths says so; `nil` or `none` is a predrill of
0. An area ratio is read if it lies between 0.3 and 1. The reason a
sounding ended is kept as it is written, and classed: `target depth`, `tip
resistance`, `total load or thrust`, `sleeve friction`, `inclination`,
`anchor or reaction`, `rods`, `refusal` (a refusal whose limit is not
named), `other`, and `target depth not reached` (a `No` beside `Target
Depth`, or words that say the target was not reached and not why). The
cause is taken from the sentence that says the sounding ended, where one
does. Where a log tells of several pushes, the entry of the last push is
the reason; a remark that tells of a pause, or of a sounding taken up
again down the same hole, gives none.

One value of each is chosen for a sheet from its findings, and for a record
from the findings of all its files, by the same rule. The groundwater level
is chosen only among measured, derived and stated levels, in that order; an
estimated or assumed level is never taken for it, and is chosen apart as
the assumed groundwater level (estimated before assumed), so that a record
can hold both. A reason under a label of its own is taken before one in a
remark, and either before `target depth not reached`; an area ratio that a
sheet states by name before the factor of a logging program; a predrill
depth that is not 0 before a 0, and no 0 at all where another number of
the record was refused (a 0 beside a refused `-6.0m` is not the whole
story). Among findings that rank alike, those of the files the trace was
read from are taken, then the value that most files agree on, then the
first.

`gex extract` (kind `cpt-supplemental`, which needs the `cpt_sheets.csv` of
the same workspace) writes four files in `results/supplemental_values/`:

- `cpt_supplemental_values.csv`: for each file and sheet that gives a
  value, the values chosen among its findings. The database is built from
  this file.
- `supplemental_findings.csv`: every finding, with its file, sheet, row and
  column, its kind, the label it stands with, the cell as written, and a
  note where a rule was applied (`was converted from cm to m`, `0 is what
  the field holds before anything is entered`).
- `supplemental_values.csv`: one row for each CPT record with the value
  chosen for it of each quantity, its kind, the file it is from, the cell
  as written and how many distinct values its files hold.
- `supplemental_unread.csv`: the cells that hold a word of these values and
  were not read, with numbers written as `#`, counted by records and with
  examples.

In the database a CPT report (`cptreport`) holds the values of its file and
sheet: `extracted_gwl_m` with its kind in `gwl_method_id` (never an
assumed or estimated level); `assumed_gwl_m` with its kind in
`assumed_gwl_method_id`; `collapse_depth_m`; `predrill_depth_m`;
`tip_net_area_ratio`; and the class of the reason in `termination_reason_id`
with its words in `termination_reason_as_written`. The kinds are the rows
of `cptgroundwaterlevelmethod` (`measured`, `derived`, `stated`,
`estimated`, `assumed`) and the classes those of `terminationreason`.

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
Where the reports of one sounding are joined (the sheets of one file, or
files whose traces match), the values read beside the trace are chosen
among them as they are chosen among the findings of a record: by kind, then
the report that holds the trace, then the value most reports hold; the
report that is kept takes the chosen value, also in place of its own. Where
a record keeps several reports, an empty cell of one is filled from the
others only if they agree on the value; where they state different values
nothing is filled, and `reports/dedup/supplemental_consolidation_report.csv`
lists the disagreement with the cells that were filled. An assumed or
estimated level stays in its own column throughout. The summary gives each
record the value chosen among its reports.

These values are written and stored differently from earlier versions
(the kind `stated`, the columns of the assumed level, the collapse depth
and the reason as written), and what an earlier version wrote is refused
with a message that says what to run. `gex build-db` stops on a
`cpt_supplemental_values.csv` written by an earlier version: run `gex
extract --only cpt-supplemental` again. `gex dedup` and `gex summary` stop
on a database built by an earlier version (its table of the kinds of
groundwater level has no `stated`, or its CPT reports lack the new
columns): run `gex extract --only cpt-supplemental` and `gex build-db`
again. A `config.toml` that still sets `parameters.supplemental`,
`parameters.cpt.search_patterns`, or a range for one of these columns
under `parameters.dedup.field_plausibility_ranges.cptreport`, is refused:
delete the setting.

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
