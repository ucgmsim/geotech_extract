# geotech_extract

Tools for extracting Cone Penetration Test (CPT) traces and borehole/SPT data
from heterogeneous investigation source files (XLS, XLSX, CSV, TXT, AGS and
PDF) into a standardised SQLite database. The package is not tied to one data
provider: the [New Zealand Geotechnical Database](https://www.nzgd.org.nz/)
is one supported data source, and a plain folder of files is another.

## Status

Under active development and not yet released.

## Development

```bash
uv sync --all-extras --dev   # create the project environment
uvx lefthook install         # git hooks that mirror the CI checks
```

## Licence

MIT. See [LICENSE](LICENSE).
