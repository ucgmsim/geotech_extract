# Equivalence tooling

Temporary tooling that proves the code ported into `geotech_extract` produces
the same outputs as the code it came from (`nzgd` at commit `b02fd21`). It is
removed once the port and the defect fixes are finished.

Nothing here contains data. Everything it reads and writes lives outside the
repository, located by three environment variables:

| Variable | Meaning |
|---|---|
| `GEX_REFERENCE_DIR` | The reference workspace; all outputs go under it |
| `NZGD_REPO` | A clone of the old `nzgd` repository (read only) |
| `NZGD_MIRROR` | The folder of downloaded source files, one sub-folder per record (read only) |

## How it works

The old code and the new code each run from a snapshot of their tracked files
(`code/<label>/`), with one shared Python environment (`env/`), so both use
the same interpreter and library versions. The new code's snapshot is
installed into that environment in place and without dependencies, because
the package reads its own version from installed metadata. Each run writes to
`runs/<label>/<mode>/`.

The old code is run as its eleven scripts, pointed at the run folder by its
configuration file. The new code is run with the `gex` commands: its run
folder is a workspace whose `config.toml` names the same inputs, and the
comparison pairs each file of the workspace layout with the old code's name
for it (the table is in `rules.py`).

- Labels: `old-a` and `old-b` are two runs of the old code, compared with each
  other to find output that is not repeatable; `new` is the ported code.
  `new-<suffix>` is a further run of the ported code kept beside `new`, for
  checking a change before it is merged; it needs its own `index` run before
  its `sample` or `full` run.
- Modes: `index` builds the record index; `sample` runs every pipeline step on
  a fixed sample of records; `full` extracts CPT traces for every record.

## Set-up, once

```bash
mkdir -p "$GEX_REFERENCE_DIR"
uv export --all-extras --no-hashes --no-emit-project -o "$GEX_REFERENCE_DIR/requirements.txt"
uv venv --python 3.12 "$GEX_REFERENCE_DIR/env"
uv pip install --python "$GEX_REFERENCE_DIR/env" -r "$GEX_REFERENCE_DIR/requirements.txt"
```

## Running

```bash
python -m tools.reference.run_pipeline --label old-a --mode index
python -m tools.reference.sample \
  --index "$GEX_REFERENCE_DIR/runs/old-a/index/index.csv.gz" \
  --mirror "$NZGD_MIRROR" \
  --old-code "$GEX_REFERENCE_DIR/code/old-a" \
  --out "$GEX_REFERENCE_DIR/inputs/sample_ids.csv"
python -m tools.reference.run_pipeline --label old-a --mode sample
python -m tools.reference.run_pipeline --label old-a --mode full
```

Repeat `index` and `sample` for `old-b`, and all three modes for `new`. The
`new` snapshot is taken from the current commit; pass `--refresh-code` after
committing a change.

## Comparing

```bash
uv run pytest tests/equivalence/test_equivalence.py -q
```

The test is skipped when `GEX_REFERENCE_DIR` is not set. It compares `old-a`
with `new`; set `GEX_NEW_LABEL` to compare with a `new-<suffix>` run instead.

## After the port: checking a change in behaviour

The proof that the ported code matches the old code ends at the local tag
`phase-one-a-equivalent`; the `new` runs were made from that commit. A later
change that is meant to alter the outputs (a defect fix, a new capability)
cannot pass the test above. It is checked by running the changed code under
a `new-<suffix>` label and reading what differs from the `new` runs:

```bash
python -m tools.reference.run_pipeline --label new-fix --mode index
python -m tools.reference.run_pipeline --label new-fix --mode sample
python -m tools.reference.diff_report \
  "$GEX_REFERENCE_DIR/runs/new/sample" "$GEX_REFERENCE_DIR/runs/new-fix/sample"
```

The report lists the files only one run has and, for each database table and
CSV file that differs, how many rows changed in which columns, with examples.
Every listed difference should be one the change intends.
