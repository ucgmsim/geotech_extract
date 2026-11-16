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
gex extract my-workspace    # CPT traces, CPT supplemental values, borehole data
gex build-db my-workspace   # assemble the SQLite database
gex dedup my-workspace      # write a deduplicated copy, with its reports
gex summary my-workspace    # one row per record, as CSV
```

`config.toml` names the data source and, under `[source]`, where its files are
(`files_dir`; the workspace's own `files/` folder by default) and its catalog
of records (`investigation_catalog`). Any algorithm parameter can be
overridden under `[parameters]`; the defaults are in
`geotech_extract/resources/defaults.toml`. Secrets never go in this file.

`gex index` also needs the boundary files and model rasters named under
`[context]` (`district_boundaries`, `suburb_boundaries`, and the four rasters
of `[context.models]`), and the optional geospatial dependencies, installed
with the `context` extra.

## Development

```bash
uv sync --all-extras --dev   # create the project environment
uvx lefthook install         # git hooks that mirror the CI checks
```

## Licence

MIT. See [LICENSE](LICENSE).
