r"""CLI entry point for cross-record CPT/SPT deduplication.

Copies a source NZGD SQLite DB to a target path, then applies the deduplication
passes to the copy: within-record consolidation (Pass 0), bit-exact hash
matching (Pass 1), and metadata-blocked fuzzy matching (Pass 2), followed by
supplemental consolidation. The deduped DB and CSV reports are written to the
target's directory. The source DB is never modified.

Run as a module from the repository root, using the project virtualenv.

Examples
--------
Deduplicate a database, writing the result to ``<source>_deduped.db`` next to
the source::

    python -m geotech_extract.legacy_scripts.deduplicate \
        --source /path/to/source.db

Write the deduped DB to an explicit path::

    python -m geotech_extract.legacy_scripts.deduplicate \
        --source /path/to/source.db \
        --target /path/to/output_deduped.db

Deduplicate only CPT records, skipping SPT/borehole records::

    python -m geotech_extract.legacy_scripts.deduplicate \
        --source /path/to/source.db --skip-spt
"""

from pathlib import Path

import typer

from geotech_extract.config import load_defaults
from geotech_extract.dedup.run import DedupError, deduplicate
from geotech_extract.parameters import dedup_parameters

app = typer.Typer(help=__doc__)


@app.command()
def main(
    source: Path = typer.Option(..., "--source", help="Source SQLite DB (read-only)."),
    target: Path = typer.Option(
        None,
        "--target",
        help="Target deduped DB path. Defaults to '<source>_deduped.db'.",
    ),
    skip_cpt: bool = typer.Option(False, "--skip-cpt", help="Skip CPT deduplication."),
    skip_spt: bool = typer.Option(False, "--skip-spt", help="Skip SPT deduplication."),
    skip_quality_filter: bool = typer.Option(
        False, "--skip-quality-filter", help="Skip the constant-column quality filter."
    ),
) -> None:
    """Run the dedup pipeline against ``source``, producing a deduped DB at ``target``.

    Copies ``source`` to ``target`` and applies, to the copy, the constant-column
    quality filter followed by the deduplication passes (quality filter,
    within-record consolidation, hash matching, fuzzy matching, then supplemental
    consolidation), writing the deduped DB and CSV reports to the target's
    directory. A read-only post-run check confirms no cross-record SPT merge
    dropped the only copy of an AGS/PDF format. The source DB is never modified.

    Parameters
    ----------
    source
        Path to the source NZGD SQLite DB. Opened read-only; never modified.
    target
        Path for the deduped output DB. Defaults to ``<source>_deduped.db``
        next to the source. Refuses to overwrite an existing file.
    skip_cpt
        If True, skip deduplication of CPT records.
    skip_spt
        If True, skip deduplication of SPT (borehole) records.
    skip_quality_filter
        If True, skip the constant-column quality filter for all record types.
    """
    settings = dedup_parameters(load_defaults()["parameters"])
    if target is None:
        suffix = settings["output"]["deduped_db_suffix"]
        target = source.with_name(source.stem + suffix + ".db")
    try:
        deduplicate(
            source,
            target,
            target.parent,
            settings,
            skip_cpt=skip_cpt,
            skip_spt=skip_spt,
            skip_quality_filter=skip_quality_filter,
        )
    except DedupError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error


if __name__ == "__main__":
    app()
