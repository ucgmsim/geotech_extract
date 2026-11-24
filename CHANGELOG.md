# Changelog

Changes that alter what the package produces or how it is used.

## Unreleased

### Changed

- A borehole's groundwater depth (`sptreport.extracted_gwl_m`) is now read
  from the water strikes (`WSTG_DPTH`) and the drilling-progress water depths
  (`PTIM_WAT`) of its AGS file as well as from `ISPT_WAT`, using only the rows
  of the record's own borehole. Readings that are zero, negative, not a
  number, deeper than the borehole or outside the allowed bounds are not
  used. The earliest dated reading is adopted, and the shallowest when none
  is dated. Before, only the first `ISPT_WAT` value was read, which gave a
  depth for very few boreholes.
- `gex index` stops in a workspace that has no `location_assignments.csv.gz`
  unless it is run with `--new-location-assignments`.
- `gex build-db` needs the outputs of the velocity extraction, and a CPT
  record that has a velocity profile and no CPT trace now has a record row.
- The per-record summary has two more columns, `vs_profile_count` and
  `vp_profile_count`.
- Deduplication merges two borehole records with the same SPT readings only
  if they are within 1 km of each other, share at least two readings and do
  not carry the names of different boreholes (the new settings
  `hash_pass.same_borehole.max_distance_m` and `min_readings`). Before, the
  same readings alone were enough, which merged unrelated boreholes hundreds
  of kilometres apart on a single shared reading, and the boreholes of one
  site. The pairs that are not merged are listed in the new report
  `identical_boreholes_not_merged.csv`. The pass that merges nearly
  identical records keeps boreholes with the names of different boreholes
  apart too.
- A CPT sheet that names its depth, cone resistance and sleeve friction but
  no pore pressure is stored as a trace with an empty pore pressure (a cone
  without a pore pressure sensor). Before, the pore pressure of a
  spreadsheet was then taken from the column with the most negative values,
  which is the cone's inclination or a temperature in such a file (35 of the
  sample's sheets); a text file without a pore pressure column had no trace
  at all. `pwp` is now known as a name of the pore pressure.
- The unit of a CPT's depths is judged from the step between them, not from
  their size: a cone records every centimetre or two, whatever the length
  of the sounding. Depths whose step and greatest depth are not those of a
  sounding in metres are taken to be in centimetres or millimetres,
  whichever makes them so. Before, depths were taken to be in centimetres or
  millimetres if most of them were above 99 or 999, which is right only for
  some lengths of sounding and never applied in practice; and a trace whose
  rows are out of order had its depths multiplied by a "guessed scaling
  factor" (51 traces of the source data are stored ten times too shallow).
  The step is now taken between the distinct depths in order, so the order
  of the rows does not matter. The parameters `cm_threshold`,
  `mm_threshold`, `typical_depth_step_size_m` and
  `smaller_depth_step_size_implies_not_in_m` are replaced by
  `min_depth_step_m`, `max_depth_step_m`, `max_depth_m`,
  `usual_depth_step_m` and `min_distinct_depths`.
- Deduplication no longer discards a CPT report because its pore pressure
  holds one constant value (an unmeasured channel written as zeros): the
  pore pressure of such a report is emptied and the report is kept (the new
  setting `quality_filter.emptied_if_constant`; the report
  `quality_filter_report.csv` lists it with the reason
  `constant_column_emptied`). A constant depth, cone resistance or sleeve
  friction still discards the report. In the sample this keeps 247 reports
  of 205 records.
- A value that a CPT file uses to mean "no measurement" (one of
  `known_missing_value_placeholders`, such as -9999) is stored as an empty
  value. Before, it was stored as written, so it read as a measurement
  (about one sounding in five holds such a value, most often as the sleeve
  friction of its first rows).
- The day an investigation ended is stored in the new column
  `nzgdrecord.investigation_end_date`, and the pass that merges nearly
  identical records applies its date window (`fuzzy_pass.date_window_days`,
  90 days) to it. Before, the window compared the dates on which the records
  were uploaded, in a form it could not read, so it never applied: two
  soundings made months apart at one place could be merged as one.

### Fixed

- A CPT column whose name matches two parameters goes to the one whose
  first choice it is. Before, each parameter in turn kept every column it
  found, so a `Sleeve_Friction_Resistance` was kept by the cone resistance
  as a spare ("resistance") and the sleeve friction was read from the next
  name it knew, the friction ratio. 4 of the 3,666 sheets of the sample
  stored a friction ratio or a friction angle as the sleeve friction.
- A CPT AGS file whose `SCPT` table holds the rows of several soundings is
  no longer read as one trace (the failure `ags_several_soundings`). Such a
  file is a project's, attached to each of its records; its rows were
  stored together as the trace of every one of them. 37 files of the source
  data.
- A hammer efficiency is stored only if it lies within
  `hammer_efficiency_bounds_percent` (a new borehole parameter, 20 to 150
  per cent by default). A PDF log could give a figure of a few per cent,
  taken from a percentage beside some other "ratio" on the page; and a
  later label without a figure could erase an efficiency found before it.
- A percentage is taken as a hammer efficiency only where the text says it
  is the hammer's: the word "ratio" counts only with "energy", "hammer" or
  "efficiency" near it. Before, any "ratio" would do, so a PDF log could
  give its sampler's area ratio and an AGS file a percentage from a soil
  description ("SANDSTONE (65%)", after "high ratio of broken faces"). In the
  text of an AGS file the figure must also stand within 200 characters of
  its label.
- A CPT column is no longer lost because a column to its left has a name
  that is known not to be it. `Depth` after `Target depth`, or `u` after
  another rejected name, was thrown out with it; the pore pressure was then
  taken from an unrelated column (often `Bq`) chosen by its values.
- A supplemental value written without its leading zero is read whole:
  `SWL .98` is a groundwater level of 0.98 m, not 98 m.
- A remark that a sounding stopped short of its target depth, or before
  it, is no longer read as "target depth reached".
- The header rows of a CPT text file are joined the way those of a sheet
  are. A name over its unit (`u` over `MPa`) is now found, where the two
  joined with an underscore were not. In a whitespace-delimited file a unit
  goes with the name it stands under, so a file with right-aligned columns
  no longer has every name one column to the right of its values. Where the
  values have a column that no name stands over (a row number or a time on
  the left), each name goes over its own values.
- A CPT text file that holds another table after its trace (a table of soil
  layers, say) is extracted. Before, the words of that table made every
  number of the file read as text, the trace was taken to end at its first
  row, and the file failed with all four columns missing.
- A CPT text file (`.csv` or `.txt`) that has only the four columns of a
  trace (depth, cone resistance, sleeve friction, pore pressure) is
  extracted. Before, such a file always failed with
  `unable_to_load_csv_or_txt`, because the loader needed a fifth column.
- The values found in a CPT sheet whose name has a hyphen (its termination
  reason, groundwater level, tip net area ratio and predrill depth) now
  reach the CPT of that sheet. Before, the trace was stored under the name
  with an underscore and the values under the name with the hyphen, so the
  two never met in the database built by `gex build-db`.
- SPT readings and soil layers of boreholes read from PDF logs are stored
  once. Before, almost every such borehole had each of them twice, because
  a record's folder holds its log under the name NZGD gives it now and under
  the name it had before NZGD renamed its files, and both were mined into
  one report. Now only the PDF files with the record's current name are
  mined (all of them if none has it), one of them supplies the record's
  report (the one with the most SPT readings), and a reading that a log
  prints twice is stored once. A log that is split over several files, each
  with its own range of depths, is put together, and the report's source
  file then names them all (separated by `; `). A file whose depths start
  below the depth at which the index says the borehole ends is not taken as
  a part of its log. A report without a hammer efficiency takes that of
  another part, or of a page of the record that gives nothing else. The
  record's PDF files under earlier names are not mined: where the current
  log gives nothing, they are reports on a whole site, not copies of the
  log. A file that is left out although it holds readings or soil layers
  that the stored report does not is named in a warning.
- A borehole record whose AGS file logs several boreholes is matched to the
  borehole its investigation name gives in full. Before, a borehole whose
  name is the start of another's could be taken instead: a record named
  `BH-t10` or `BH-t12` was given the data of `BH-t1`.
- One AGS file is mined for a borehole record: the one named for the record.
  Before, a stray copy of another record's file in the record's folder was
  mined too, its rows went under the same report, and which file's values
  were stored depended on the order of the folder. A warning names each AGS
  file that is left out.

### Added

- CPT files whose depth is a count of centimetres (1, 2, 3, ...) are read:
  a column of whole numbers that go up from row to row is taken as the depth
  when the file names no other, and its unit is judged from its step.
  Before, such a column was refused as a row number, even under a header
  that says `Depth (cm)`: 47 of the 3,270 CPT records of the sample had no
  trace for that reason. Semicolon-separated files that write their numbers
  with decimal commas are read too.

- An SPT that an AGS file gives only as blows by increment (`ISPT_INC1` to
  `ISPT_INC6`, without `ISPT_MAIN` or `ISPT_NVAL`) is read. The seating
  drive is the first 150 mm of penetration (`ISPT_PEN1` and on; 75 mm an
  increment where a test of six gives none) and the main drive the next
  300 mm. The blows of the main drive are stored as `ISPT_MAIN` and, if it
  went the whole 300 mm, as `ISPT_NVAL`; a test stopped in the seating drive
  gets no number. Before, such a test had no count, and a file with no other
  kind of test had no SPT rows at all. The new report
  `results/spt/ags_spt_increments.csv` lists each test read this way.

- More water readings are read from AGS borehole files: the start-of-shift
  and end-of-shift water depths (`PTIM_WAT1`, `PTIM_WAT2`) and the water
  depths read in an installed standpipe (`MOND_RDNG` of type `WDEP`, in
  metres). They
  are in the readings report. The shift readings take part in the choice of
  a borehole's groundwater depth like the others; a standpipe reading is
  adopted only when drilling left no usable reading.

- Velocity profiles: `gex extract` (kind `velocity`) reads measured shear and
  pressure wave velocity profiles from the spreadsheets of every record
  (seismic CPTs, and crosshole and downhole tests filed as boreholes).
  `gex build-db` loads them into the new tables `velocityprofile` and
  `velocitymeasurements`. Estimates from CPT correlations and the cone's push
  speed are not taken as profiles. Each profile carries the comment its
  workbook gives about its test (`source_note`), which for a crosshole test
  says whether its paths cross improved ground.
  `results/velocity/velocity_columns.csv`
  lists every velocity column found with the decision made about it, and
  `reports/dedup/velocity_profile_report.csv` every profile that
  deduplication moved or removed.
- `results/spt/ags_groundwater_readings.csv`: every water reading of each
  borehole mined from an AGS file, with whether it was adopted or why it was
  not.
