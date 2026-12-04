"""What the results of a step were made from: the statement the step leaves.

``gex index`` and each stage of ``gex extract`` write, when they end, one
small JSON file into ``results/statements/`` (``pipeline.Layout.statement``)
that says what their results were made from: the record index (by its
SHA-256), the state of the source where it is a sync's (the sync's last run
that ended done), the settings, and the version and commit of the code. A
stage removes its statement when it begins, so the file's being there means
that the stage ended. ``gex build-db`` reads the statements and refuses
results that were not made together.
"""

import contextlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract import provenance
from geotech_extract.config import RunConfig
from geotech_extract.errors import PipelineError
from geotech_extract.fileio import sha256_file, writing_text
from geotech_extract.source_places import reads_the_mirror, source_files_dir
from geotech_extract.sql import connect_read_only
from geotech_extract.sync import model
from geotech_extract.sync.layout import SourceLayout, source_layout
from geotech_extract.sync.reading import syncs_read
from geotech_extract.workspace import Workspace


def syncs_of_the_files(workspace: Workspace, config: RunConfig) -> list[SourceLayout]:
    """Name the syncs whose mirror the source files of a workspace are.

    They are those whose lock ``gex extract`` holds
    (``sync.reading.holding_the_mirrors_read``): the mirror under
    ``source.root``, and the folder of the files itself where it is a
    sync's mirror.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.

    Returns
    -------
    list[SourceLayout]
        Each sync once; none for a plain folder.

    Raises
    ------
    ConfigError
        If the folder of the files cannot be found, or ``source.root``
        names no folder.
    """
    by_root = (
        source_layout(workspace, config)
        if reads_the_mirror(workspace, config)
        else None
    )
    return syncs_read(source_files_dir(workspace, config), by_root)


def _last_run_done(sync: SourceLayout) -> dict[str, Any] | None:
    """Give the last run of a sync that moved files into its mirror and ended.

    That is the last run of kind ``run`` or ``baseline`` that ended done. A
    run planned only, one stopped before its apply, and a verify move no
    file of the mirror; a run at its apply is refused before any step reads
    the mirror. The store is only read.

    Parameters
    ----------
    sync : SourceLayout
        The sync's folders.

    Returns
    -------
    dict[str, Any] or None
        The run's id, kind, and when it started and ended (UTC); None where
        the sync has no store, or no such run.

    Raises
    ------
    PipelineError
        If the store cannot be read.
    """
    if not sync.store.is_file():
        return None
    try:
        with contextlib.closing(connect_read_only(sync.store, timeout=5)) as store:
            found = store.execute(
                "SELECT run_id, kind, started_at, ended_at FROM run"
                " WHERE kind IN (?, ?) AND phase = ? ORDER BY run_id DESC LIMIT 1",
                (model.KIND_RUN, model.KIND_BASELINE, model.DONE),
            ).fetchone()
    except sqlite3.Error as error:
        raise PipelineError(
            f"the sync's store {sync.store} cannot be read ({error}), so what state"
            " of its mirror the results are of cannot be said"
        ) from None
    if found is None:
        return None
    run_id, kind, started_at, ended_at = found
    return {
        "run_id": run_id,
        "kind": kind,
        "started_at": started_at,
        "ended_at": ended_at,
    }


def source_state(syncs: Sequence[SourceLayout]) -> list[dict[str, Any]]:
    """State what the source a step reads is: the last run of each sync of it.

    Parameters
    ----------
    syncs : Sequence[SourceLayout]
        The syncs whose mirror, or catalog, the step reads.

    Returns
    -------
    list[dict[str, Any]]
        For each sync, its folder (resolved) and its last run that ended
        done (:func:`_last_run_done`); an empty list for a plain folder.
    """
    return [
        {"sync": str(sync.root.resolve()), "last_run": _last_run_done(sync)}
        for sync in syncs
    ]


@dataclass(frozen=True)
class Begun:
    """What a stage read, taken when it began.

    Attributes
    ----------
    started_at : str
        When it began (UTC).
    record_index_sha256 : str
        The SHA-256 of the record index.
    source : list[dict[str, Any]]
        The state of the source (:func:`source_state`).
    read : dict[str, str]
        The SHA-256 of each result of an earlier stage that it reads, by
        the key it is stated under.
    """

    started_at: str
    record_index_sha256: str
    source: list[dict[str, Any]]
    read: dict[str, str]


def begin(
    index: Path, syncs: Sequence[SourceLayout], read: Mapping[str, Path]
) -> Begun:
    """Take what a stage reads, as it begins.

    Parameters
    ----------
    index : Path
        The record index.
    syncs : Sequence[SourceLayout]
        The syncs whose mirror the stage reads.
    read : Mapping[str, Path]
        Each result of an earlier stage that it reads, by the name it is
        stated under (``<name>_sha256``).

    Returns
    -------
    Begun
        The time, and the hash of the index and of each result read.
    """
    return Begun(
        started_at=provenance.utc_now(),
        record_index_sha256=sha256_file(index),
        source=source_state(syncs),
        read={f"{name}_sha256": sha256_file(path) for name, path in read.items()},
    )


def end(
    begun: Begun,
    index: Path,
    place: Path,
    stage: str,
    parameters: Mapping[str, Any],
) -> None:
    """Write the statement of a stage that ended.

    Parameters
    ----------
    begun : Begun
        What it read, taken when it began.
    index : Path
        The record index, whose hash is taken again.
    place : Path
        Where the statement goes; its folder is made if absent.
    stage : str
        The kind of extraction, as ``gex extract --only`` names it.
    parameters : Mapping[str, Any]
        The settings it was run with: its sections of ``config.parameters``.

    Raises
    ------
    PipelineError
        If the record index is another file than when the stage began. No
        statement is written.
    """
    if sha256_file(index) != begun.record_index_sha256:
        raise PipelineError(
            f"the record index at {index} changed while the stage {stage} ran, so"
            " its results are of no one index: run `gex extract` again"
        )
    made = provenance.stamp()
    write(
        place,
        {
            "stage": stage,
            "started_at": begun.started_at,
            "ended_at": made.made_at,
            "record_index_sha256": begun.record_index_sha256,
            "source": begun.source,
            "parameters": dict(parameters),
            "package_version": made.package_version,
            "git_commit": made.git_commit,
            **begun.read,
        },
    )


def write(place: Path, statement: Mapping[str, Any]) -> None:
    """Write a statement, which takes its name only when whole.

    Parameters
    ----------
    place : Path
        Where it goes; its folder is made if absent.
    statement : Mapping[str, Any]
        What it says.
    """
    place.parent.mkdir(parents=True, exist_ok=True)
    with writing_text(place) as stream:
        stream.write(json.dumps(statement, indent=2, sort_keys=True) + "\n")
