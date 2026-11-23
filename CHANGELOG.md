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

### Added

- `results/spt/ags_groundwater_readings.csv`: every water reading of each
  borehole mined from an AGS file, with whether it was adopted or why it was
  not.
