# geotech_extract

Tools for extracting Cone Penetration Test (CPT) traces, borehole and SPT
data, measured velocity profiles and flat dilatometer tests from heterogeneous
investigation source files (XLS, XLSX, CSV, TXT, AGS and PDF) into
standardised SQLite databases. The package is not tied to one data
provider: the [New Zealand Geotechnical Database](https://www.nzgd.org.nz/)
is one supported data source, and a plain folder of files is another.

## Status

Under active development and not yet released. The package needs a POSIX
system (Linux or macOS): its locks are `fcntl` locks, and it moves files by
hard links. It is built and tested for one Linux machine and a local
filesystem: the commands that share a mirror or a registry of ids are to run
on that one machine, since a lock names its holder by the process's id there.

## Usage

Everything a run reads and writes lives in a *workspace*: a directory of your
choosing, outside the package.

```bash
gex init my-workspace       # create the directory and a starter config.toml
gex index my-workspace      # build the record index from the source's catalog
gex extract my-workspace    # CPT traces and values, borehole data, velocity profiles, dilatometer tests
gex build-db my-workspace --first-build   # every reading of every file, and the site context
gex curate my-workspace     # one row for each physical test: the database to use
gex vs30 my-workspace       # optional: Vs30 estimates, not part of the published database
gex combine my-workspace    # optional: the curated database and the site context in one file
gex summary my-workspace    # one row per record, as CSV
```

`--first-build` is given once, for the build that begins the registry of
ids; see [Ids](#ids). The databases are described under
[The databases](#the-databases); people who used the earlier, single
database will find what moved where in
[docs/migrating-from-the-old-shape.md](docs/migrating-from-the-old-shape.md).

`config.toml` names the data source and, under `[source]`, where its files are
(`files_dir`, with one sub-folder per record), its catalog of records
(`investigation_catalog`) and its registry of ids (`id_registry`; see
[Ids](#ids)). A relative path is taken from the workspace. What is not named
is found as follows:

| Setting | With `root` set | Without `root` |
| --- | --- | --- |
| `files_dir` | `<root>/<name>/mirror` | the workspace's own `files/` |
| `investigation_catalog` | `<root>/<name>/state/investigation_catalog.csv.gz` | none: it must be named |
| `id_registry` | `<root>/<name>/state/id_registry.db` | the workspace's own `state/id_registry.db` |

`root` is the folder under which `gex sync` keeps the source, `<name>` the
source's `name` (see [Keeping a mirror of NZGD](#keeping-a-mirror-of-nzgd)).
So a build workspace whose `[source]` sets `root` and names none of the three
reads the mirror and the catalog that the sync keeps, and numbers with the
one registry of ids of the source, which every build of the source shares
(see [Ids](#ids)). A build workspace needs only `name` and `root` under
`[source]`: `types` is read by `gex sync` alone. The
known keys of `[source]` are `name`, `root`, `types`, `files_dir`,
`investigation_catalog`, `id_registry` and a `sync` table of limits
(`max_archived_files`, `max_records_gone`, `max_fetched_files`); any other key
is refused, so that a typo cannot send a command to a wrong folder.
Secrets never go in this file.

Any algorithm parameter can be overridden under `[parameters]`; the defaults
are in `geotech_extract/resources/defaults.toml`. An override must replace a
parameter that exists, with a value of the same kind as the default (a whole
number stays a whole number); anything else is reported before a step starts.

`gex index` also needs the boundary files and model rasters named under
`[context]` (`district_boundaries`, `suburb_boundaries`, and the four rasters
of `[context.models]`), and the optional geospatial dependencies, installed
with the `context` extra.

The index build gives each record its region, district, city and suburb,
each name as the boundary file writes it, and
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
AGS file says so in `source_note` of `results/cpt_sheets.csv`: whether NZGD
made the file, and whether the record holds no other file of readings, in
which case the readings may have been read off the plot of a report. In the
database `cpt.trace_origin` says which kind of file a trace is from. A table is known by its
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

In the database a sounding (`cpt`) holds the values of its own file and
sheet: `measured_gwl_m` with its kind in `measured_gwl_kind` (`measured`,
`derived` or `stated`; never an assumed or estimated level); `assumed_gwl_m`
with its kind in `assumed_gwl_kind` (`estimated` or `assumed`);
`collapse_depth_m`; `predrill_depth_m`; `cone_area_ratio`; and the class of
the reason in `termination_class` with its words in
`termination_as_written`. Every finding is a row of `finding`, and
`value_source` says which finding each stored value is.

A borehole's groundwater depth (`borehole.measured_gwl_m`) comes from the water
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
record, the one named for it; the result of the record says which, and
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

In the database an SPT test (`spt_test`) has the count to use in `n_value`:
the blows of a complete main drive of 300 mm where the file gives its blows
by increment, else the total the file gives. It is empty where the file
says or shows that the test was refused, and `refusal` then says where (`in
the seating drive`, `in the main drive`, or `reported` where only the
file's words say so). A total of 50 or more that comes with no word of
refusal is kept as it is written. What the file wrote is beside them
(`main_as_written`, `nval_as_written`, `reported_as_written`), with the
blows and the penetration of the main drive where the increments give them.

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
are in the tables `velocity_profile` and `velocity_reading`, with depths
as the source gives them: the top and bottom of an interval, or one depth.
Depths that a sheet writes as negative numbers (metres below ground level)
are stored as positive depths, and the report's `depths_negated` column says
so.
`results/velocity/velocity_columns.csv` lists every velocity column that
holds a value, with the decision made about it. A sheet named for a different
sounding than the record's (`SCPT7006` in the workbook of `SCPT7007`) is not
taken. The whole of a label is compared: every number joined by `_` or `-`
and a one-letter suffix, so `SDMT18_103` is not `SDMT18_101A`, nor `SDMT-211`
the sounding `sDMT211A`. A sheet named with a number alone of three or more
digits (`1047`) is compared with the numbers of the investigation's labels
(`[sDMT1047]`). Each profile says how sure its ownership is: `matched` when its
sheet's name agrees with the record's investigation name, `only` when the
name says nothing and no other sheet of the file has a profile, and
`unmatched` when the name says nothing and other sheets have profiles too.
Each profile also carries, word for word, the comment its workbook gives
about its test (`velocity_profile.test_comment`). For a crosshole test it says what the paths
between the boreholes cross: many of these tests were ground improvement
trials, and a velocity measured across or between improvements is not a
velocity of natural ground.
The record of a seismic dilatometer (type `DMT`) whose spreadsheets give no
shear wave profile has the velocities of its AGS file read instead (the
heading `DMTT_SWV`, which must state `m/s`): one profile for each test of
the file that has at least two velocities, judged by the same bounds. Such
a row of the report has `source_kind` `AGS file` (a column of a sheet has
`file of the investigation`), the group `DMTT` as its sheet, the `location`
and the `test` of the file, and no column number; the location's name is
compared with the investigation's as a sheet's is. The AGS files of other
records are not opened by this stage. In the databases such a profile has
`velocity_profile.source_kind` `AGS file` (a profile of a sheet has `file
of the investigation`), the group as `source_sheet`, the heading as
`source_column`, and the location and test of the file in
`source_location` (`SDMT-211, test 2`).
Velocities given only in PDF reports are not read.

Flat dilatometer tests are read from the workbooks of the records the source
files as dilatometer tests (type `DMT`; `gex extract --only dilatometer`),
from its workbooks, and from its AGS file where no workbook gives a test.
The table of a test is found by its row of names, which must be one of the
rows the three layouts in use have, with their units: the two-block layout
of the instrument's older software, the newer template with `Test Name` and
`Push` on every row, and the output of the instrument's newer program. A
table whose names are not a listed row (a row that names the indices of the
test, or both corrected pressures p0 and p1) is refused and reported, not
read by the place of its columns. The files are in `results/dilatometer/`:

- `dilatometer_tests.csv` has a row for each test, and
  `dilatometer_readings.csv` its readings: the depth, the readings A, B and
  C and the corrected pressures p0, p1 and p2, as the file gives them. Where
  a reading was not taken the older software and the template write 0 for
  it and for its corrected pressure; these are left empty, as is a p1 of 0
  (a B reading the software did not correct), and the test's `notes` count
  them.
- `dilatometer_findings.csv` has the values that stand beside a test, each
  with the cell it was read from: the predrill depth, and the water level
  with what the file says of it (assumed, measured; beside a hole that
  collapsed the depth is that of the collapse, and a 0 there is no depth).
  Only these cells of a sheet of details are read, and the line of comments
  of the older layout, which says whether the ground was improved; the
  fields that name people are not.
- `dilatometer_as_reported.csv` has what the tables report beside each
  reading and rests on assumptions (unit weight, stresses, the indices Id,
  Kd, Ed and Ud, and the interpreted K0, OCR, modulus, strength and friction
  angle), each cell as written (`<0.8` stays text). No database is built
  from this file.
- `dilatometer_sheets.csv` lists every sheet that was looked at, and every
  record of the type that has no table, with the reason.

A test on a sheet named for another sounding is not taken, by the rule for
velocity profiles; where the sheet's name says nothing (`Sheet1`), the name
the sheet gives its test is compared. The membrane calibrations are stored
only where the readings bear them out (p1 = B − ΔB in every reading, within
1 kPa), in kPa, whatever unit the file states or none: some workbooks head
them kPa and hold bar. A test with a depth that is less than the one before
is refused; two readings at one depth are both kept, in the order of the
file, and the test's `notes` count them.

Some workbooks have the readings under the headings of the corrected
pressures and the other way round. The values show it: p1 is the B reading
less the stiffness of the membrane, so a p1 above its B reading cannot be.
Where it is so in every reading of a test (at least three), the values are
tried the other way round (A with p0, B with p1, C with p2). They are stored
under what they are if they then keep the equations of the membrane with
one pair of calibrations through the test (B − p1, and (p0 + 0.05 p1) / 1.05
− A, each within 1 kPa of its median; C and p2 with them if p2 − C is that
same ΔA, else left empty), and the test's `notes` say so; a test whose
values keep them neither way is refused. A p1 above B in some readings, or
in fewer than three, is counted in the `notes` and nothing is changed.

The AGS files of a record are read only if none of its workbooks gives a
test (the rule for CPT traces), and a test read from one has `source_kind`
`AGS file` and the layout `AGS`; beside a workbook's tests the AGS file is
listed as `not read`. The groups `DMTG` and `DMTT` are read by their
headings, in either set in use (`LOCA_ID`, `DMTG_TESN`, `DMTT_DPTH`, or
`PointID`, `ItemKey`, `Depth`); a group that lacks a heading of the readings
or the corrected pressures is refused. A test is told by its location
(`test_name`) and what the file calls it there (`push`), and its sheet is
`DMTT`. The units decide what is stored:

- The corrected pressures must be headed kPa and the depths m (the heading
  `Depth` states no unit and is in metres), or the test is refused.
- Readings headed kPa are stored. Some files head the readings bar and hold
  kPa: readings headed bar are stored, as they are or converted, only where
  p1 = B − ΔB holds in every reading under exactly one of the two units.
  Otherwise A, B and C are left empty and the corrected pressures stand
  alone; the test's `notes` say which.
- The water level (`DMTG_WAT`) is `stated` where the file gives no origin,
  and what `DMTG_WATA` says where it has that heading; the predrill depth is
  `DMTG_PDRL`. These findings have the group `DMTG` as their sheet and no
  row or column.
- What the file reports beside a reading (`DMTT_EGAM`, `DMTT_ISPP`,
  `DMTT_EEFS`, and the group `DMTP` of the source's export) goes to
  `dilatometer_as_reported.csv` where its heading states the unit of its
  column. The heading of the total vertical stress (`DMTP_ETVS`) is not
  taken: where it is filled it holds what the other values of its row make
  the effective stress.

A test of shear wave velocities alone (`1 VS` beside `2 DMT`) is no
dilatometer test; its velocities are the velocity stage's. The fields of an
AGS file that name the crew or hold remarks are not read.

`gex build-db` puts the tests into `as_extracted.db`: a row of
`dilatometer` for each test and a row of `dilatometer_reading` for each
reading. What the stage remarked of a test or did to its values (the
`notes` of `dilatometer_tests.csv`: placeholders left empty, a unit that
the readings showed to be another than headed, values stored under other
headings than the file's) is the test's `reader_marks`. The values found
beside a test fill its columns (`measured_gwl_m`
or `assumed_gwl_m` with how the file gives the level, `collapse_depth_m`,
`predrill_depth_m`) and are findings like those of a sounding
(`finding.test_kind` is `dilatometer`, and `value_source` names the finding
that gave each value; of several findings for one column a measured level
holds before a derived and a stated one, an estimated before an assumed
one, and among equals the first). What the tables report beside a reading is in no
database. `gex curate` keeps each test once under the record that stands
(see "What curation decides").

## Keeping a mirror of NZGD

`gex sync run` lists every record of NZGD, with its files, through NZGD's
API, and compares the listing with what is held: the sync's own store of
the records and files it knows, and the folder of mirrored files. From the
difference it makes a plan, one line an action: a file to fetch, to
rename or to take to the archive, or a record to mark (new, changed,
missed by the listing, no longer listed). Then it carries the plan out:
it fetches each file to fetch from NZGD's file store into `staging/`,
moves it into the mirror, takes what left NZGD or changed there to the
archive, renames what NZGD renamed, records every move in its store, and
writes the catalog and a report. With `--plan-only` it stops at the plan
and changes nothing in the mirror, the archive or `staging/`:

```bash
export NZGD_API_KEY='<your key>'
gex sync run my-workspace --plan-only   # the plan, for a person to read
gex sync run my-workspace               # the plan, carried out
```

The API key is read from the environment variable `NZGD_API_KEY` and from
nowhere else. It is sent in one request header and is not written to a
file, a log or the store.

The workspace's `config.toml` says where the source's data live and which
of its records to mirror:

```toml
[source]
name = "nzgd"
root = "/srv/geotech_data"
types = ["SCP", "RC", "W", "RO", "SNC", "HVSR", "DMT"]

[source.sync]
max_archived_files = 100
max_records_gone = 20
max_fetched_files = 1000
```

- `root` is the folder that holds a folder for each source; a relative
  path is taken from the workspace. `gex sync` needs it, and has no
  default.
- `types` are the types of record whose files are mirrored. Every record
  is listed and compared, whatever its type, but only the files of records
  of these types are planned.
- `[source.sync]`, which may be left out, sets the limits of the
  safeguards on a plan (the values above are the defaults).

Under the root, the source's folder is laid out as follows; the folders
are made by the first run:

```text
<root>/nzgd/
    mirror/<record id>/<file>    the files, a folder for each record
    archive/<run>/               the files a run took from the mirror, a
                                 folder for each record, and manifest.tsv
    staging/                     files fetched, before they join the mirror
    state/sync.sqlite            the sync's store: records, files, runs, events
    state/investigation_catalog.csv.gz
                                 the catalog of the records the store knows
    state/lock                   the source's lock
    state/id_registry.db         the registry of ids of the source's builds
    state/id_registry.lock       its lock
    state/runs/<run>/            each run's plan.tsv, report.txt and run.log
```

The source's folder must be the own of the account that runs the sync, and
writable by it alone. Every `gex sync` command first refuses, in one line
and before it takes the lock, a `<root>/nzgd/` (or its `state/`,
`state/runs/`, `mirror/`, `archive/` or `staging/`) that another account
owns or that its group or others can write; the line names the folder, its
owner and its mode, and the mend, `chmod -R g-w,o-w <folder>` by its owner.
An account that could write there could put a symbolic link where the sync
is about to write or delete, and have it write or delete files elsewhere:
the check keeps any such account out, so the sync does not also walk its
folders by directory descriptors. A run's log, the source's lock and a
run's folder are never opened through a symbolic link. What a `gex sync`
command makes is writable by the caller alone and readable by its group
only (a umask of 027: folders 750, files 640), since the mirrored reports
hold personal data.

Any `gex sync` command of this version, a refused one and `--abandon`
among them, first brings a store an earlier version wrote (schema version
1) to the version this one reads (2), which an earlier version of gex can no
longer open: one way. Copy `state/sync.sqlite` aside before the first
command of a new version if you may go back. A refusal says that no run
was changed, not that nothing was: the store may have been brought on.

A run carries its plan out in three phases after the plan:

1. **Fetch.** For each record with a file to fetch, one request to the
   API gives the signed links to its files in NZGD's file store; each file
   is then downloaded, one at a time, to `staging/<record>/<name>.part`
   (a download cut short goes on from where it stopped; its length, and
   its MD5 where the file store gives one, are checked), its SHA-256 noted
   in the store, and renamed within staging. A link lives a few minutes: one
   that has run out is asked for again. The same answer gives the links of
   the record's held files never checked against the file store: each is
   checked by its length and MD5, and one that differs is marked, for the
   next run to archive its copy and fetch it (this run's plan is final). A
   file that cannot be had (its blob gone, no link) is noted and passed by;
   it stays to fetch; so does a file whose blob is longer than the disk of
   `staging/` has free, less a reserve of 1 GiB (nothing of it is written),
   and one whose link names the API's own host (no request is made there
   that the client's limit does not count). A record whose links NZGD refuses (401, 403) while
   it still answers the count is not had, the same. A record whose
   requests fail for good (ten failures in a row, or no answer) stops a run
   once: the stop is noted at the record, and the next call passes the
   record by, its files left to fetch (the next run plans them again), and
   goes on. Nothing else is passed by so: a key refused for everything (the
   count too), a request to slow down that stops the client (below), or a
   request that cannot be sent stops every call, at the same record, until
   it is mended or NZGD answers again.
2. **Apply.** First, nothing moving, each file noted as fetched must be in
   staging with the bytes noted, and the rows the store is to learn are put
   to its checks; a record whose rows it refuses, or whose moves the folder
   no longer allows (a file to archive taken away by hand), is held back
   whole, for the next run. Then, record by record, what is replaced or no
   longer listed goes to `archive/<run>/` (with a line in its
   `manifest.tsv`), the fetched files are moved in, and the renames are
   made; nothing is ever written over or deleted; and the store learns the
   record's rows in the one transaction that marks its actions done.
3. **Catalog.** `state/investigation_catalog.csv.gz` is written from the
   store, the listings of earlier runs are dropped from the store, and the
   report is written.

A record's folder holds the files NZGD lists for that record, and the
store knows each by its record and its file id: a file that NZGD lists
under two records is held twice, a copy in each record's folder. A file is
stored under the name NZGD lists, keeping its letters, digits, spaces,
`-`, `_` and `.`; a second file of one name (letter case aside) gets the
first eight characters of its id before its extension. A name that leaves
nothing so, is longer than 239 bytes or ends in `.part` is stored under the
file's id instead, with the listed extension if it is 1 to 10 letters or
digits (`<file id>.pdf`).

A run is named by the time it began and its number
(`20261201T102030Z-3`). It prints one line: the files fetched, archived
and renamed, and its report (with `--plan-only`, its plan and its report).
Files not fetched and records held back do not fail the command: the line
and the report's head say how many, and the next run plans them again.
The report (`report.txt` in the run's folder) has, each part only as far
as the run got: how the run ended (done, or stopped, where and why) and
what the next run does; the counts of records NZGD gave (and of each
configured type); a summary of the plan, with how much of it was carried
out; the safeguards let through; **What left NZGD** (records no longer
listed, first missed, that answer but are not listed, that left the
configured types, listed again; each file archived as no longer listed or
flagged deleted, with its place in the archive; the archive's manifest);
the files fetched, those not fetched and why, and what the checks against
the file store found; the catalog; and every event of the run (a file
found the same as its blob is counted, not listed). A plan-only run's
report has the counts, the plan, the safeguards it would trip, and the
records the listing lacked. A held file that NZGD changed (its time or its
size) is taken to the archive, and its new copy fetched, whether or not
its name changed too. A known record that the
listing lacks is asked for directly: if NZGD does not give it, it is
first missed, and when a run before missed it too, it is no longer
listed. One that NZGD still gives is kept as known (its files as they
are), and the plan's safeguards name it, since the listing may then be
wrong. If more known records are missing from the listing than
`max_records_gone`, the run is ended before it asks for any (the listing
is in doubt): if that many records have truly left NZGD, raise
`max_records_gone` for the next run, which lists again and asks for them
all. The
safeguards are: more files to archive than
`max_archived_files`, more records no longer listed than
`max_records_gone`, a record with files in the mirror that left the
configured types, a configured type of which the listing gives no record
(a typo in `types`, or a type NZGD no longer has), a held file that is to
leave the mirror but is already gone from it, more files to fetch than
`max_fetched_files`, less room
on the disk than twice the bytes to fetch, and known records missing from
the listing that NZGD still gives. A run stops at a plan that trips one,
before anything is fetched or moved, for a person to read `plan.tsv` and
the report; its one line says where they are and until when the flag below
is taken. `gex sync run --allow-large-plan`, within 24 hours of the run's
start, takes the run up and makes its plan again from the same listing
(asking nothing more of the API than the links of the files to fetch):
if that plan is the one written before, action for action, it carries it
out (the report names what it let through); if not (the folder or the
store changed between the two calls), it writes the new plan in its place
and stops again, for it to be read. The flag carries out only a plan an
earlier call wrote: given when no run waits at its plan (none is
unfinished, it is still listing, it began 24 hours ago or more, it was
begun under other `types` than those configured now, or `--plan-only` ended
it), it is refused, asking nothing and changing
no run. Taking up a run past its plan it changes nothing; with
`--plan-only` it changes nothing either. `gex sync run --abandon` drops a
run waiting at its plan. Apart from the safeguards, a plan the apply would
refuse (a folder of the mirror named as the archive's own names, say)
stops the run at its plan too; the flag does not let it through: the
folder is mended, or the run abandoned. A plan-only run is not stopped by
the safeguards; its report lists those its plan trips.

The client asks NZGD's API one request at a time, at most 250 in any
300 seconds and 2 more (a margin: NZGD counts a request when it arrives,
the client when it sends it), so a listing of all of NZGD (some 4,500 pages of 50
records) takes about 90 minutes; the run's log says how far it has come
every 100 pages. The times of recent requests are kept in the store, so
that the limit holds across a restart. A refused key (401, 403) stops the
run; a request to slow down (429) waits 300 seconds, or longer if NZGD
asks, and the third stops the run, as does one that asks for more than
an hour. That wait is kept in the store too, so a run begun right after
a stop waits it out (an hour at most) before it asks. A server error or
no answer is asked again after 2, 4, 8, ... seconds, up to 300, and the
tenth in a row stops the run. An answer the
sync was not built for (a redirect, whatever it points to; a number of more
than 20 digits in a header) stops it too; and a listing with fewer records
than NZGD counted both before and after it ends it (below).

A run that stops (a signal, a closed terminal, a full disk, a refusal) is
left unfinished, its report saying where and why; one cut off without a
word (a crash, a kill) leaves its report saying it is under way at its
phase: a run that is not plan-only writes that report at the start of
every call, so it is there while the run lists and plans too, and the
report of its plan says the same (only a plan-only run's report says
`plan only`). The next `gex sync run` takes it up where it stopped: a listing
goes on after the last record it stored, a file already in staging is not
fetched again, and no file is moved twice or left under two names. Two
stops end the run instead, because what is in doubt is its
listing, which taking it up would only use again: a listing with fewer
records than NZGD counted both before and after it, and more known records
missing from the listing than `max_records_gone`. The next `gex sync run` then
begins a new run that lists the source again, and its report says which
run was ended and why. An unfinished run that began 24 hours or more
before is ended as abandoned, and a new one is begun, as is one begun
under other `types`; but once its plan is final (from the fetch on), a
run is taken up whatever its age, with the types it began with (the
next run keeps the configured ones), and `--plan-only` is refused for it.
The API key is needed only until the apply: a run stopped in its apply or
its catalog is taken up without it, and asks nothing. At the start of
every call but a plan-only one, `staging/` is emptied of all but the
files the run has fetched and noted.

A run whose plan no longer fits the folder (stopped by a plan the apply
would refuse, say) can be given up before its apply:

```bash
gex sync run my-workspace --abandon
```

ends it as stopped (`abandoned by hand`), with no key and no request,
moving nothing; the next run lists again and empties `staging/`. A run
in its apply or its catalog is not abandoned: its plan is half carried
out, and the next `gex sync run` finishes it. A run holds the source's lock
alone for its whole length; `gex extract` holds it shared while it reads
a sync's mirror, so the two never run at once, and a second
`gex sync run` is refused with the name of the one that holds the lock.
The files of a workspace are a sync's mirror when they are the mirror
under its `source.root`, or when their folder is named `mirror` and has a
`state/lock` beside it, whatever `root`, the source's name and `files_dir`
say: a workspace that names the mirror in `files_dir` alone holds its lock
too. And `gex extract` is refused, in one line, while a `gex sync run` or
a `gex sync baseline` of that mirror has not ended and is at its apply or
its catalog (the mirror half applied, its catalog old): finish it with its
command first. To tell, it only reads the sync's store, and makes or
changes none.

### Adopting files you already hold

`gex sync baseline` plans, once, how a folder of NZGD's files gathered
before the sync becomes the mirror, so that what is held need not be
fetched again. It is for a sync store that knows no record yet:

```bash
export NZGD_API_KEY='<your key>'
gex sync baseline my-workspace --mirror /srv/old_downloads \
    --other-names other_names.tsv --earlier-catalog earlier_catalog.csv.gz
```

It lists every record of NZGD as a run does, matches each file of the
folder to a file NZGD lists, and writes a plan (`plan.tsv`) and a report
(`report.txt`) into `state/runs/<run>/`. This is a dry run: nothing in the
folder or the mirror is changed. Once the report has been read, the same
command with `--apply` carries the plan out (see "Carrying the plan out"
below).

Its inputs:

- `--mirror` (required, but with `--abandon`): the folder of files held, a
  folder for each record named by its id, with files only in it. Give the
  folder itself, not a symbolic link to it: `--apply` moves that folder. It
  must be outside the source's folder (`<root>/nzgd/`) and must not hold
  it, and it must be on the same filesystem, since the plan is carried out
  by renames.
- `--other-names` (optional): other names files were held under, for a
  copy kept under a name NZGD does not list. UTF-8 text, tab-separated,
  the header `record`, `file_id`, `name`, then a line a name:

  ```text
  record	file_id	name
  1234	0a1b2c3d-0000-4000-8000-000000000001	an older name.pdf
  ```

- `--earlier-catalog` (optional): an earlier catalog of the records:
  gzipped CSV, its header the 26 fields of the catalog, `Id` first, one
  row a record. It gives the records NZGD no longer lists, whose files go
  to the archive. Each record that is `Published` there and that the listing
  lacks is asked for directly: one that NZGD still gives stops the
  baseline, for a person to look, and if there are more of them than
  `max_records_gone` it stops before any is asked (a baseline has no
  `--allow-large-plan`: raise the limit in `config.toml` to let them all be
  asked for). Either way the baseline can be abandoned, and the next dry
  run lists again.

A file is matched within its record's folder, by the name NZGD lists for
it or one of its other names. Of several copies of a file the newest is
kept, under the name NZGD lists (renamed if it has another), and the
others go to the archive; so do an empty copy of a file that is not
empty, a file that answers to two listed files, a file its record does
not list, every file of a record no longer listed, and every file of a
folder of no record known (or directly in the folder). A listed file of
which no copy is kept is left to fetch: the next `gex sync run` fetches
it. The folder is checked before anything is asked: a folder
inside a record's folder, or a name a plan cannot hold, stops the command.
Once the plan is made, it is looked at as `--apply` will carry it out, the
folder standing for the mirror: a folder that cannot be adopted as it is
stops the dry run, which names the entry (an entry that is neither a file
nor a symbolic link, such as a named pipe; a folder named `_loose` or
`manifest.tsv` directly in the folder, in any case, names the archive keeps
for its own, which must be renamed). The rows the store is to learn, a
record and its files, are put to the store's own checks too, and none is
kept: a row the store would refuse stops the dry run, naming the record.
The plan is left in `plan.tsv` for a person to read; once the folder is
mended, the next dry run makes it again, asking nothing.

The report is for the person who decides on the plan. It names the
baseline and when its listing was made, the folder and the two files, the
counts of records NZGD gave, and a table of what adopting the folder would
do (files that stay, files renamed, files to the archive by reason, files
to fetch) with its total; then the records no longer listed whose folder
holds files, the first 20 lines of each kind of action and reason as
`from → to`, what it would cost on disk (nothing: renames on one
filesystem) and what is left to fetch, with its size as listed.

The baseline is left unfinished at its plan. Another `gex sync baseline`
takes it up whatever its age, since its listing is asked for once: when
the listing is complete and the records it had to ask for were asked, it
asks nothing and needs no key, and makes the plan again from the folder as
it is then. When a listing is still to be made or gone on with, the key is
needed first: without it nothing is begun, and a baseline stopped in its
listing is left as it is. It may be given another folder or other files; the report's
events say so. A baseline begun under other `types` is not taken up: it
stops the command until `types` is set back. A listing short of NZGD's
counts ends the baseline, and the next lists again. While a baseline is
unfinished, `gex sync run` is refused, and the other way round: `--apply`
carries the baseline out, and `--abandon` gives it up (see "Abandoning a
baseline" below). Once `--apply` has begun, and after it, a dry run is
refused with the words of where the baseline is (being applied, or
applied), whatever `--mirror` names: the folder has gone into the mirror.

#### Carrying the plan out

Before the first `--apply`:

- **Stop everything that reads or writes the folder**, and start nothing
  that does until the apply has ended. `--apply` moves the folder, and the
  source's lock does not guard it: the lock is held by the `gex sync`
  commands and by a `gex extract` that reads the mirror under `source.root`,
  but a workspace that reads the folder through `files_dir` holds nothing,
  and its `gex extract` would have the folder moved under it.
- **There is no undo.** Nothing is deleted, and nothing is put back:
  `plan.tsv` (beside the report: every rename and archive, from where to
  where) and the archive's `manifest.tsv` (where each archived file was)
  are the record a person would undo the apply by, by hand.
- **On a large folder the apply takes hours**: each file moved flushes two
  folders to disk, and then every held file is read whole to be hashed.
  Run it where closing the terminal does not end it (in `tmux` or
  `screen`, or under `nohup`). An apply that stops, for whatever reason,
  is taken up by the same command.

```bash
gex sync baseline my-workspace --mirror /srv/old_downloads \
    --other-names other_names.tsv --earlier-catalog earlier_catalog.csv.gz \
    --apply
```

`--apply` makes no request and needs no key. It takes the inputs of the
dry run that made the plan, and is refused with others, since every
`--apply` until the folder has moved makes the plan again from them and
the folder as it is, and has it looked at as the dry run did (by the
engine, and by the store's checks): if the folder changed after the dry
run (a file added, removed or renamed, a copy made newer), the plan comes
out other, and the apply stops before anything is moved. If the first
`--apply` stops so, make the dry run again: it makes the plan anew from the
folder as it is, for a person to read before `--apply` is given again. Once
an `--apply` has begun to carry the plan out (one stopped before the folder
moved: a rename refused, say), the plan is no longer made anew: the folder
must be put back as the plan has it and `--apply` given again, or the
baseline abandoned (below) and a new dry run made. It is refused, too,
while a record of the earlier catalog that the listing lacks answered when
it was asked for. Then, in order:

1. The folder itself becomes `<root>/nzgd/mirror`, by one rename, onto a
   mirror that is absent or empty; no link is left at its old path, so that
   anything that still reads it there fails rather than read a changed
   mirror.
2. Each file to rename is renamed within its record's folder, and each file
   that leaves goes to `archive/<run>/`, under its record's folder
   (`_loose/` for a file that was directly in the folder), with a line in
   `archive/<run>/manifest.tsv`: its place in the archive, where it was, why
   it went, its file id and its length. Then every empty folder of the
   mirror is removed.
3. The store learns every record and every file, held or to fetch, once
   each held file is checked to be where the plan puts it, of the length
   the apply's own matching saw, made last before the folder moved.
4. Every held file is hashed (SHA-256) into the store, one at a time; the
   run's log says how far it is every 5,000 files.
5. The catalog of the records the store knows,
   `state/investigation_catalog.csv.gz`, is written (it is what `gex index`
   reads, and what `--earlier-catalog` takes), and the report is written
   again with a part "What was done": the files moved, the archive and its
   manifest, the files hashed and their bytes, the catalog's records, when
   the apply began and ended.

Nothing is deleted and nothing is overwritten: a file leaves the mirror
only for the archive, which only a person deletes. An apply that is
stopped (a crash, a signal, a closed terminal, a full disk) is left where
it stopped, and the same command goes on from there: no file is moved
twice, none is left under two names, and the store ends as it would have.
Once applied, the baseline is done: another `gex sync baseline` is
refused, and the files to fetch are left to fetch (the next
`gex sync run` fetches them).

After the apply the folder is gone from its old path: it is the mirror,
`<root>/nzgd/mirror`, and whatever still reads the old path fails. A
workspace whose `[source]` sets `root` finds the mirror and the catalog
there by itself, where it does not name others: a workspace that read the
folder takes its `files_dir` and `investigation_catalog` out of its
`config.toml`, and then needs only

```toml
[source]
name = "nzgd"
root = "/srv/geotech_data"
```

(`types` is read by `gex sync` alone, not by a build.) Such a workspace
numbers with the source's registry of ids,
`<root>/nzgd/state/id_registry.db`, too (see [Ids](#ids)). Nothing puts a
registry there: move the registry of the last build there, once, before the
next `gex build-db` (if a registry is there already, the one the builds of
the source number with, move the workspace's out of its `state/` instead).
While the workspace's own `state/id_registry.db` is there, every
`gex build-db` is refused, with or without `--first-build`, and nothing is
numbered afresh or with another registry.

#### Abandoning a baseline

```bash
gex sync baseline my-workspace --abandon
```

gives up the baseline that has not ended, without applying it: one whose
dry run stopped or made its plan, or whose `--apply` stopped before the
folder moved, with nothing of the plan done and the mirror still empty. It
needs no `--mirror`, reads no key, neither the folder nor the input files,
asks nothing and moves nothing; it is not given with `--apply`. The
baseline ends as stopped, its note and its events saying it was abandoned,
and its plan, report and log stay in `state/runs/<run>/`.
Then `gex sync run` is no longer refused, and the next dry run begins a
new baseline, which lists NZGD again. Once the folder has moved, a baseline
is not abandoned: what was moved stays moved, and `--apply` takes the
baseline up. Nor is it while the mirror holds entries: an `--apply` stopped
between the folder's move and its record leaves the folder in the mirror,
and something that made the folder's old name again since must be moved
elsewhere for `--apply` to go on.

### Checking held files against NZGD's file store

A file the baseline adopted was never checked against the copy NZGD's
file store serves (a file a run fetches is checked as it comes).
`gex sync verify` checks them:

```bash
gex sync verify my-workspace                  # the whole pass
gex sync verify my-workspace --records 2000   # at most 2,000 records in this call
```

It makes one pass, in order of id, over the listed records of the
configured `types` that hold a file never checked: one request to the API
for each record's links, and a `HEAD` for each such file, which gives the
blob's length and, for most data files but not for PDFs, its MD5. A file
of the blob's length and MD5 is the same: the store notes when it was
checked, and the blob's ETag. A PDF of the size NZGD lists whose blob is
of another length is the report as it was uploaded (NZGD wrote its PDFs
anew in November 2024): it is passed by, and noted. Any other file
differs, and is only marked: its copy stays where it is, and the next
`gex sync run` takes it to the archive and fetches the file anew.
`--replace-uploads` marks the uploads as they were too, asking again for
the records of those passed by before, so that the next run replaces them
with NZGD's own; it holds from where the pass stands, so a verify taken up
with it reaches the uploads passed by earlier in that pass only in the next
pass. A record whose links NZGD does not give, or a file whose
blob it does not give or whose copy is missing, is noted and passed by: it
stays unchecked, for the next pass; so is a record whose links NZGD
refuses while it answers the count. A record whose requests fail for good
(ten failures in a row, or no answer) stops a verify once: the next call
passes it by, and its files stay unchecked, for the next pass. A key
refused for everything, a request to slow down that stops the client, or a
request that cannot be sent stops every call until it is mended or NZGD
answers again. A verify changes nothing in the mirror, the archive or
`staging/`.

All of NZGD is some 100,000 records: about 33 hours of requests at the
API's limit (the file store's HEADs are not counted). A verify can be
stopped anywhere: the next `gex sync verify` takes it up, whatever its
age, and goes on after the last record checked (a record stopped in the
middle is asked for again, but not its files already checked);
`--records N` ends a call after N records. Once no record is left the
verify ends as done, and the next one begins a new pass. A verify is taken
up only under the types it began with: given from a workspace of other
`types`, `gex sync verify` is refused, asking nothing, in one line that
names the verify's types, how far it is (the records checked, the last
one) and the two ways on: the command given from a workspace of its types,
or

```bash
gex sync verify my-workspace --abandon
```

which ends the verify as stopped (`abandoned by hand`), with no key and no
request, at any point (a verify moves nothing): what it marked to fetch
stays marked, and the next `gex sync verify` begins a new pass, of the
configured types. `--abandon` is given alone. A verify prints one
line: the records and files checked, what was found, what is left
unchecked (the files not had, and those of the records whose links were
not had), the types of its records, and its report,
`state/runs/<verify>/report.txt`: how the verify
stands and what the next does; the records checked and those whose links
were not had; the files gone through, the same, the uploads passed by,
those marked to fetch and those not had, each counted once however often a
stop had it asked again; and every event (the records checked, the files
found the same and the uploads passed by are counted, not listed). Its log
is `run.log` beside it.

A verify holds the source's lock alone, as a run does. It is refused while
a `gex sync run` or a `gex sync baseline` has not ended, at whatever
phase; a run is not held back by a verify that has not ended, and the
verify goes on after it.

## The databases

`gex build-db` and `gex curate` write three SQLite files into `databases/`.
They are of one build: `build_info.build_id` is the same in each.

- `curated.db` has one row for each physical test: a sounding (`cpt`, with
  its readings in `cpt_reading`), a borehole (`borehole`, with `spt_test`,
  `soil_layer`, `soil_layer_type` and `density_layer`), a measured
  velocity profile (`velocity_profile`, `velocity_reading`) and a flat
  dilatometer test (`dilatometer`, `dilatometer_reading`), each under its
  record (`record`). This is the database to use.
- `as_extracted.db` holds every reading of every file, before anything was
  merged or left out, under the same ids. It is there to check a decision.
- `site_context.db` holds the names of each record's place
  (`record_place_name`) and the value of each model at it (`model`,
  `record_model_value`, and the view `record_model_values` with a column for
  each model). It joins to the others by `record_id`.

`gex combine` makes one file of the curated database and the site context
(`databases/combined.db`, or the file given with `--output`), for handing
on; it never writes over a file.

Each file describes itself. `data_dictionary` has the unit and a sentence
for every column, `vocabulary` lists every word that a column of words can
hold with its meaning, and `build_info` says which build the file is of and
with which settings it was made:

```sql
SELECT column_name, unit, description
FROM data_dictionary
WHERE table_name = 'spt_test';
```

A missing value is an empty cell; no number or word stands for it. Depths
are metres below the ground. A record is known by its `source` and its
number there (`source_record_id`, as text).

### Ids

Every record, sounding, borehole reading, velocity profile and dilatometer
test has an id that it keeps from one build to the next, in both databases:
records from 10,000,001, soundings from 20,000,001, boreholes from
30,000,001, velocity profiles from 40,000,001 and dilatometer tests from
50,000,001. The ids are kept in a registry, which each build reads and
extends: the workspace's own `state/id_registry.db`, or, in a workspace
whose `[source]` sets `root`, the source's `<root>/<name>/state/id_registry.db`
(`id_registry` names another). Every build of a source shares the root's
registry. So a build of only a part of the source (some types, some
records) must name a registry of its own in `id_registry`: once the shared
registry holds the ids of the rest of the source, such a build is refused
for retiring them (more than one in twenty of the ids of a kind), and, were
that let through, it would mark the rest of the source's ids as retired.

Every registry, wherever it is and however it is named, is held by one
command at a time: while `gex build-db` or `gex restore-registry` holds its
lock (the file beside it of its name with `.lock`: `state/id_registry.lock`
beside `state/id_registry.db`), another is refused with the name of the one
that holds it, and writes nothing; one that is refused for what needs no
lock (below) is refused before it, in words of its own, whoever holds it.
So two workspaces that reach one
registry (through a root, by naming it, or one keeping it in its own
`state/`) refuse each other. A place of the registry that holds a folder,
or a file that is not a registry, is refused in one line that names the
setting and the path. A build refused for what needs no lock (no registry
without `--first-build`, one with it, such a place, or the workspace's own
registry passed by) makes nothing, not the lock nor its folder.

- The first build, which begins the registry, is told that it is the first:
  `gex build-db my-workspace --first-build`. Every later build needs the
  registry of the build before it and is refused without it, because it
  would give every reading another id. Every build, a first one or not, is
  refused while the workspace's own `state/id_registry.db` is there and
  another registry is in use (under the root, or named): move the
  workspace's registry to the place in use if none is there and its ids are
  to go on, or out of its `state/` if the one there is the one to number
  with.
- A copy of the registry is in `as_extracted.db` and in `curated.db`
  (`id_registry`). A registry that was lost is made again from the first
  with `gex restore-registry`, which names the registry it made by its full
  path; it is refused, as every `gex build-db` is, while the workspace's
  own `state/id_registry.db` is there and another registry is in use.
- An id whose reading a build no longer has is retired (`retired_id`, with
  the reason) and never given again. A build that would retire more than
  one in twenty of the ids of a kind is refused, since so many readings gone
  at once mean extraction results that are not whole;
  `--allow-mass-retirement` lets it through.

### What curation decides

`gex curate` makes `curated.db` of `as_extracted.db` and records every
decision in a table, so each can be looked up by the id it concerns. Run it
again after every `gex build-db`: the commands refuse to put together
databases of two builds.

- A sounding whose depth, cone resistance or sleeve friction is one constant
  value is left out as a broken extraction (`rejected_test`, and
  `rejected_record` for a record that then has nothing). A pore pressure
  that is one constant value was not measured: it is emptied and the
  sounding kept (`emptied_channel`).
- The sheets and files of one record that hold the same sounding are one
  sounding (`merged_test`, rule `same sounding in one record`). The values
  read beside the trace are chosen among them as they are chosen among the
  findings of a record: by kind, then the sheet that holds the trace, then
  the value most sheets hold. A sounding that states none of a value takes
  the one of its record, where the sheets of the record do not disagree;
  `reports/curation/value_conflicts.csv` lists where they do.
- The AGS file and the PDF log of a borehole record are two readings of one
  borehole (`merged_test`, rule `AGS and PDF of one borehole`). The borehole
  takes its tests, its soil layers and each of its other parts from the
  first reading that has them, the AGS file before the PDF;
  `spt_source_file` and `soil_source_file` say which.
  `reports/curation/borehole_readings_apart.csv` lists the boreholes whose
  two readings give tests more than 0.5 m apart.
- Two records that hold the same test are one investigation: one of them
  stands and the other keeps its row and points at it
  (`record.merged_into_record_id`, and `merged_record` with the rule and the
  distance between the two). CPT records with the same trace are merged
  wherever they are. Two borehole records are merged when their SPT readings
  are the same, they are no more than 1 km apart, they share at least two
  readings, and their names are not those of different boreholes (`BH04` and
  `BH05`); pairs with the same readings that are not merged are listed, with
  the reason, in `reports/curation/not_merged.csv`. Records close together
  whose traces are nearly the same are merged too (rule `near-identical
  readings`), unless their investigations ended more than 90 days apart.
- A velocity profile follows its record through a merge, and a copy of a
  profile is folded like a copy of a sounding. Of a profile that a workbook
  and an AGS file both give, the workbook's stands.
- A dilatometer test follows its record through a merge too. The same test
  in two files of a record, or in a record and one merged into it, is one
  test (`merged_test`, rule `same dilatometer test in one record` or `same
  test in a merged record`): two tests are the same if every reading of
  them is (depth, A, B, C, p0, p1, p2), and the one read from a file of the
  investigation stands before one read from an AGS file. No dilatometer
  test is left out for its data, and no two records are merged because
  their dilatometer tests are alike. A record that holds nothing but a
  dilatometer test or a velocity profile is a record with data.
- Where two records hold the same velocity profile or the same dilatometer
  test, both stand, since no record is merged for these kinds of test: a
  count of the profiles or tests of the database takes such a one twice.
  Each pair is listed in `reports/curation/not_merged.csv` (kind
  `velocity_profile` or `dilatometer`, reason `records are not merged for
  this kind of test`).

The thresholds are under `[parameters.curation]` and are recorded with each
run in `curation_run`.

### Reading the databases

The read module returns pandas tables under the names of the database, and
follows a merged record or a folded copy to the row that holds the data:

```python
from geotech_extract import read

con = read.open_database("databases/curated.db", "databases/site_context.db")
read.soundings(con)  # every sounding with its record
read.cpt_readings(con, source_record_id=1)  # the readings of a record's soundings
read.spt_tests(con, source_record_id=3)
read.findings(
    con, cpt_id=20000001
)  # what was read beside a sounding, and what was chosen
read.velocity_profiles(con)  # every velocity profile with its record
read.velocity_readings(con, source_record_id=6)
read.dilatometer_tests(con)  # every dilatometer test with its record
read.dilatometer_readings(con, source_record_id=7)  # depth, A, B, C, p0, p1, p2
read.findings(con, dilatometer_id=50000001)  # the water level and predrill beside it
read.resolve(con, "cpt", 20000002)  # what became of an id
read.place_names(con)
read.model_values(con)
```

In SQL a merged record is followed through
`COALESCE(merged_into_record_id, record_id)`:

```sql
SELECT c.cpt_id, m.depth_m, m.qc_mpa, m.fs_mpa, m.u2_mpa
FROM record r
JOIN cpt c ON c.record_id = COALESCE(r.merged_into_record_id, r.record_id)
JOIN cpt_reading m ON m.cpt_id = c.cpt_id
WHERE r.source_record_id = '1'
ORDER BY c.cpt_id, m.reading_number;
```

### Vs30 estimates (optional)

`gex vs30` estimates Vs30, the time-averaged shear-wave velocity of the top
30 m, for every sounding of `curated.db` and every borehole with SPT tests:
by seven published correlations of CPT to Vs and two of SPT to Vs, each with
three published ways of making Vs30 of a profile of Vs. Each of the nine
correlations and the three ways was checked against its paper, or, for
McGann et al. (2015), against its authors' own report. The unit weight of a
CPT reading, from which the stresses that four of the CPT correlations take
are made, follows Robertson and Cabal (2010) and was checked against
secondary sources only, as was the soil behaviour type index of Robertson
and Wride (1998) that Andrus et al. (2007) take: neither paper was seen.
The estimates are not part of the published database. They go to a file of
their own, `databases/vs30_estimates.db`, of the build of `curated.db`;
`gex combine --with-vs30` puts them in one file with the tests,
`databases/combined_with_vs30.db` (never under the name `combined.db`),
which `read.open_database` opens as it opens a combined file. The estimates
are of the curated database as it was when they were made: after
`gex curate` is run again, `gex combine --with-vs30` refuses them until
`gex vs30` is run again.

```bash
gex vs30 my-workspace                  # databases/vs30_estimates.db
gex combine my-workspace --with-vs30   # databases/combined_with_vs30.db
```

The estimates of one sounding or borehole are not interchangeable, and they
are not blended into one. Two of the seven CPT correlations were fitted to
ground unlike most of New Zealand's, McGann et al. (2018) to the loess of
Banks Peninsula and the Tertiary equation of Andrus et al. (2007) to the
Cooper Marl of South Carolina, and are computed for every sounding all the
same. In a trial run on the curated database of a build of the NZGD
(December 2026), the largest of a sounding's seven estimates by Boore (2004)
was, at the median, 2.9 times its smallest, and 1.5 times without those two.
No one estimate is recommended: choosing among them is the user's.

The file tells three things of every estimate:

- which correlation and which way of making Vs30 gave it: `vs30_method`
  has each, with its citation, what it was checked against, the data it was
  fitted to, and what the package does with it;
- what was assumed: `vs30_input` has, for each sounding and borehole, the
  depth of the groundwater, the net area ratio of the cone or the energy
  ratio of the hammer and the diameter of the borehole that were taken, each
  with where it came from, and the readings or tests used and left out;
- why there is none where there is none: `vs30_estimate` has a row for
  every correlation and way of making Vs30 of each sounding and borehole,
  with its `outcome`, and the estimate and the standard deviation of its
  logarithm, or the `reason` there is none; and where its profile of Vs
  starts and its largest gap, since the first reading's velocity is held
  from the surface and each reading's to the midpoints with its neighbours.

An estimate whose profile starts below 3 m (`max_profile_start_m`), or has a
gap of more than 5 m between two readings or tests within the depth it
averages to (`max_profile_gap_m`; 30 m for a direct Vs30, the whole metres of
the profile's depth for Boore's), is `not eligible`: the first reading's
velocity is held from the surface down to it, and each reading's halfway to
its neighbours, so it would rest on an assumption over several metres. A
value at a limit is within it. Every run over many boreholes withholds some;
the run says how many after its list of reasons. To compute them all the
same, raise the two settings under `[parameters.vs30]` in `config.toml`
(`inf` for no limit). They will be less reliable; each carries
`profile_top_m` and `largest_gap_m` so that it can be told apart, and a run
whose limits are above the defaults says how many of its estimates lie
outside them.

```toml
[parameters.vs30]
max_profile_start_m = inf   # every profile, wherever it starts
max_profile_gap_m = 10.0
```

An SPT test with an N of 0, whose sampler sank under its own weight with no
blow, takes the model of Kwak et al. (2015) for that case where the soil
that stands for the test (the layer it lies in, as for every other rule of
the step) is sand, silt, clay, ash, peat or topsoil, or where the borehole
has no log (its tests are taken as clay); Brandenberg et al. (2010) have no
value for it. Through gravel, cobbles, boulders, sandstone, siltstone,
basalt, asphalt or concrete no sampler sinks under its own weight: there
the zero is taken as no count, and the test is left out of both
correlations and of the tests used. `vs30_input` counts such tests in
`tests_with_n_zero_not_used`, and every test with an N of 0 in
`tests_with_n_zero`.

The settings are under `[parameters.vs30]`; `vs30_run` records those of the
run, and the two limits it used in columns of their own (empty for no
limit).

### The summary and the reports

`gex summary` writes `reports/record_summary.csv`: one row for each record
of the source's catalog, with or without data. `availability` says whether
the database holds data of the record (`has data`), holds it under another
record (`merged`, with that record's number), left out every test of it
(`rejected`) or has none (`no data`); `source_status` says whether the
source lists the record still. The row also has what the record holds
(`sounding_count`, `borehole_count`, `vs_profile_count`, `vp_profile_count`,
`dilatometer_test_count`), the values chosen for its soundings, its place
names and model values, and the columns of the catalog. A record that holds
nothing but a dilatometer test `has data`; the water level and the predrill
depth of a dilatometer test are on its row of `dilatometer`, not in the
summary. The reports of curation are in `reports/curation/`.

### Earlier versions

Running a step again replaces what its earlier run left in the workspace.
What an earlier version wrote is refused with a message that says what to
run: `gex build-db` stops on a `cpt_supplemental_values.csv` that lacks a
column it reads (run `gex extract --only cpt-supplemental` again), and
`gex curate`, `gex combine` and `gex summary` stop on a database of another
version of the shape. A `config.toml` that still has a `parameters.dedup`
table is refused with what to put under `parameters.curation` instead;
`parameters.supplemental` and `parameters.cpt.search_patterns` are no
longer parameters and are refused: delete them.

## Development

```bash
uv sync --all-extras --dev   # create the project environment
uvx lefthook install         # git hooks that mirror the CI checks
```

## Licence

MIT. See [LICENSE](LICENSE).
