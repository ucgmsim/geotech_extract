"""The ``gex`` command."""

import re
from pathlib import Path
from typing import Annotated

import typer

import geotech_extract
from geotech_extract.fileio import atomic_path
from geotech_extract.workspace import Workspace

_SUMMARY = "Extract, standardise and curate geotechnical investigation data."
_SOURCE_NAME = re.compile(r"[A-Za-z0-9_.-]+")
_STARTER_CONFIG = """\
# geotech_extract run configuration.
#
# Secrets never go in this file. The NZGD source reads its API key from the
# NZGD_API_KEY environment variable.

[source]
name = "{source}"
"""

app = typer.Typer(no_args_is_help=True, add_completion=False, help=_SUMMARY)


def _print_version(requested: bool) -> None:
    """Print the package version and stop, if the option was given.

    Parameters
    ----------
    requested : bool
        Whether ``--version`` was passed.

    Raises
    ------
    typer.Exit
        After printing the version.
    """
    if requested:
        typer.echo(geotech_extract.__version__)
        raise typer.Exit


def _check_source_name(source: str) -> str:
    """Refuse a data source name that could not be written to a TOML file.

    Parameters
    ----------
    source : str
        The name given on the command line.

    Returns
    -------
    str
        The name, unchanged.

    Raises
    ------
    typer.BadParameter
        If the name has characters other than letters, digits, ``_``, ``.``
        and ``-``.
    """
    if not _SOURCE_NAME.fullmatch(source):
        raise typer.BadParameter(
            "a source name may only contain letters, digits, '_', '.' and '-'"
        )
    return source


@app.callback(help=_SUMMARY)
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Handle the options that apply to every sub-command.

    Parameters
    ----------
    version : bool
        Print the package version and exit.
    """


@app.command(
    help="Create a workspace directory and, if it has none, a starter configuration."
)
def init(
    workspace: Annotated[
        Path, typer.Argument(help="The workspace directory to create or complete.")
    ],
    source: Annotated[
        str,
        typer.Option(
            "--source",
            callback=_check_source_name,
            help="The data source to name in a new configuration file.",
        ),
    ] = "local",
) -> None:
    """Create a workspace directory and, if it has none, a starter configuration.

    An existing configuration file is never modified.

    Parameters
    ----------
    workspace : Path
        The workspace directory to create or complete.
    source : str
        The data source to name in a new configuration file.
    """
    target = Workspace(workspace)
    target.create()
    if target.config_path.exists():
        typer.echo(f"Kept the existing configuration at {target.config_path}")
        return
    with atomic_path(target.config_path) as temporary_path:
        temporary_path.write_text(
            _STARTER_CONFIG.format(source=source), encoding="utf-8"
        )
    typer.echo(f"Wrote a starter configuration to {target.config_path}")
