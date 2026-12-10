"""What the results of a step were made from: the statement the step leaves.

``gex index`` and each stage of ``gex extract`` write, when they end, one
small JSON file into ``results/statements/`` (``pipeline.Layout.statement``)
that says what their results were made from: the record index (by its
SHA-256), the state of the source where it is a sync's (the sync's last run
that moved a file of its mirror), the settings, and the version and commit
of the code. A stage removes its statement when it begins, so the file's
being there means that the stage ended. ``gex build-db`` reads the
statements and refuses results that were not made together.

Where it sits in a run: :mod:`geotech_extract.pipeline` calls it. ``gex
index`` calls :func:`begin_the_index` and :func:`end_the_index`; each stage
of ``gex extract`` calls :func:`begin` and :func:`end` (through
``pipeline._stating``); ``gex build-db`` calls :func:`read` and
:func:`changed_settings` (through ``pipeline._made_together``). It reads the
store of a sync (:func:`last_run_that_moved`, which ``gex sync status``
calls too), and writes nothing but the statements.

When you would change it: to state one more thing about the results that a
build must check.

Be careful: a statement is a stored file, kept with the results. A key added
to ``OF_THE_INDEX`` or ``OF_A_STAGE`` makes every statement written before
unreadable (:func:`read` gives None for it), so ``gex build-db`` refuses
every workspace extracted before until its steps run again. ``gex compare``
compares the statements of two folders, but for their times, commit and
version.
"""

import contextlib
import glob
import json
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from geotech_extract import provenance
from geotech_extract.config import RunConfig, canonical_json
from geotech_extract.errors import PipelineError
from geotech_extract.fileio import sha256_file, writing_text
from geotech_extract.source_places import reads_the_mirror, source_files_dir
from geotech_extract.sql import cannot_be_read_without_writing, connect_writing_nothing
from geotech_extract.sync import model
from geotech_extract.sync.layout import SourceLayout, has_root, source_layout
from geotech_extract.sync.reading import cut_off_words, syncs_read
from geotech_extract.workspace import Workspace


def syncs_of_the_files(workspace: Workspace, config: RunConfig) -> list[SourceLayout]:
    """Give the folders of each sync whose mirror holds the source files of a workspace.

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
    # The same lines open sync.reading.holding_the_mirrors_read, which holds
    # the locks of these syncs: a change here goes there too, or a statement
    # names other syncs than those locked (tests/sync/test_reading.py checks
    # that the two agree).
    by_root = (
        source_layout(workspace, config)
        if reads_the_mirror(workspace, config)
        else None
    )
    return syncs_read(source_files_dir(workspace, config), by_root)


def syncs_of_the_catalog(workspace: Workspace, config: RunConfig) -> list[SourceLayout]:
    """Name the syncs whose catalog of records ``gex index`` reads.

    Parameters
    ----------
    workspace : Workspace
        The workspace.
    config : RunConfig
        Its configuration.

    Returns
    -------
    list[SourceLayout]
        The source under ``source.root`` where the catalog is the one the
        sync writes there (``source.investigation_catalog`` not set);
        else the sync whose catalog the file named is, by the file itself:
        resolved, it is ``state/investigation_catalog.csv.gz`` with a
        ``state/lock`` beside it. None where the catalog is no sync's, or
        no catalog is named (the step says so). A sync with no ``state``
        folder has no catalog, and is not named.

    Raises
    ------
    ConfigError
        If the catalog is the one under ``source.root`` and the root names
        no folder.
    """
    options = config.source_options
    if "investigation_catalog" not in options:
        found = [source_layout(workspace, config)] if has_root(config) else []
    else:
        named = options["investigation_catalog"]
        found = []
        if isinstance(named, str) and named:
            catalog = (workspace.root / named).resolve()
            # A sync keeps its catalog at state/investigation_catalog.csv.gz
            # in its own folder: the folder two up from the catalog is the
            # sync's, if the file is a sync's catalog at all (checked next).
            sync = SourceLayout(catalog.parent.parent)
            if catalog == sync.catalog and sync.lock.exists():
                found = [sync]
    return [sync for sync in found if sync.state.is_dir()]


# Each name is the word itself, as the store writes it (model.ARCHIVE is
# "archive"). The values come from the sync's model, not written out here,
# so that the query asks for the very words the sync writes.
_MOVING_ACTIONS = {
    "archive": model.ARCHIVE,
    "rename": model.RENAME,
    "fetch": model.FETCH,
}
"""The kinds of action that move a file of the mirror when carried out, by
the name each has in the query of :func:`last_run_that_moved`: a file taken
to the archive, renamed, or moved in from staging. A ``mark`` changes only
what the store knows."""


def last_run_that_moved(store: sqlite3.Connection) -> dict[str, Any] | None:
    """Give the last run of a sync that moved a file of its mirror, from its store.

    That is the last run of kind ``run`` or ``baseline`` that ended with an
    action of its plan of kind ``archive``, ``rename`` or ``fetch`` carried
    out (``action.done_at`` set, which only its apply sets), or a
    ``baseline`` that ended done, whatever its rows (an adoption made by an
    earlier version, taken to have moved files). A run that planned nothing
    or marks only, a run planned only, one stopped before its apply, and a
    verify move no file of the mirror; a run at its apply or catalog is
    refused before any step reads the mirror, and a run whose apply stopped
    is taken up and finished as the same run. ``gex sync status`` gives it
    too, from its own connection, so that a program can tell that a build
    is due.

    Parameters
    ----------
    store : sqlite3.Connection
        The sync's store, open; it is only read.

    Returns
    -------
    dict[str, Any] or None
        The run's id, kind, and when it started and ended (UTC); None where
        there is no such run.

    Raises
    ------
    sqlite3.Error
        If the store cannot be read.
    """
    found = store.execute(
        "SELECT run_id, kind, started_at, ended_at FROM run"
        " WHERE ended_at IS NOT NULL AND kind IN (:run, :baseline)"
        " AND ((kind = :baseline AND phase = :done) OR EXISTS ("
        "SELECT 1 FROM action WHERE action.run_id = run.run_id"
        " AND action.done_at IS NOT NULL"
        " AND action.kind IN (:archive, :rename, :fetch)))"
        " ORDER BY run_id DESC LIMIT 1",
        {
            "run": model.KIND_RUN,
            "baseline": model.KIND_BASELINE,
            "done": model.DONE,
            **_MOVING_ACTIONS,
        },
    ).fetchone()
    if found is None:
        return None
    run_id, kind, started_at, ended_at = found
    return {
        "run_id": run_id,
        "kind": kind,
        "started_at": started_at,
        "ended_at": ended_at,
    }


def _last_run_that_moved(sync: SourceLayout) -> dict[str, Any] | None:
    """Give the last run of a sync that moved a file of its mirror.

    The rule is :func:`last_run_that_moved`'s; the store is only read, and
    nothing is written beside it (``sql.connect_writing_nothing``), so a
    folder this account cannot write in is read. The step holds the sync's
    lock shared.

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
        If the store cannot be read: where a command cut off left changes
        beside it that this account cannot take in, in the words of
        ``sync.reading.cut_off_words``.
    """
    if not sync.store.is_file():
        return None
    try:
        # The step holds the sync's lock shared, so no gex sync command writes
        # the store while it is read: it may be read as a file that does not
        # change, and nothing is written beside it.
        with contextlib.closing(
            connect_writing_nothing(sync.store, timeout=5)
        ) as store:
            return last_run_that_moved(store)
    except sqlite3.Error as error:
        if cannot_be_read_without_writing(sync.store, error):
            raise PipelineError(cut_off_words(sync.store, error)) from None
        raise PipelineError(
            f"the sync's store {sync.store} cannot be read ({error}), so what state"
            " of its mirror the results are of cannot be said"
        ) from None


def source_state(syncs: Sequence[SourceLayout]) -> list[dict[str, Any]]:
    """Give the state of the source a step reads: each sync's folder and its last run that moved a file.

    Parameters
    ----------
    syncs : Sequence[SourceLayout]
        The syncs whose mirror, or catalog, the step reads.

    Returns
    -------
    list[dict[str, Any]]
        For each sync, its folder (resolved) and its last run that moved a
        file of its mirror (:func:`_last_run_that_moved`); an empty list for
        a plain folder.
    """
    return [
        {"sync": str(sync.root.resolve()), "last_run": _last_run_that_moved(sync)}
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
    """

    started_at: str
    record_index_sha256: str
    source: list[dict[str, Any]]


def begin(index: Path, syncs: Sequence[SourceLayout]) -> Begun:
    """Record the time, the SHA-256 of the record index and the state of the source as a stage begins.

    Parameters
    ----------
    index : Path
        The record index.
    syncs : Sequence[SourceLayout]
        The syncs whose mirror the stage reads.

    Returns
    -------
    Begun
        The time, the hash of the index and the state of the source.
    """
    return Begun(
        started_at=provenance.utc_now(),
        record_index_sha256=sha256_file(index),
        source=source_state(syncs),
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
        },
    )


INDEX = "index"
"""The step whose statement is that of the record index (``gex index``)."""


def _with_the_files_of_its_name(path: Path) -> dict[str, str]:
    """Give the SHA-256 of a file and of each file beside it of its name.

    A shapefile is read with the files of its name that have another
    suffix (``.dbf``, which holds the names; ``.shx``, ``.prj``, ...).

    Parameters
    ----------
    path : Path
        The file named.

    Returns
    -------
    dict[str, str]
        Each file's SHA-256, by its name, in order of name: the file named,
        and each of its folder named as it is with another suffix.
    """
    stem = path.stem
    # What follows the stem and its dot is the suffix: a name with one more
    # dot there (such as a .shp.xml beside a .shp) is not a file of this
    # name.
    return {
        each.name: sha256_file(each)
        for each in sorted(path.parent.glob(f"{glob.escape(stem)}.*"))
        if each.is_file() and "." not in each.name[len(stem) + 1 :]
    }


def begin_the_index(
    catalog: Path,
    syncs: Sequence[SourceLayout],
    boundaries: Mapping[str, Path],
    rasters: Mapping[str, Path],
) -> dict[str, Any]:
    """Record what ``gex index`` reads as it begins: the state of the source, and the SHA-256 of each file.

    Parameters
    ----------
    catalog : Path
        The catalog of records.
    syncs : Sequence[SourceLayout]
        The syncs whose catalog it is (:func:`syncs_of_the_catalog`).
    boundaries : Mapping[str, Path]
        Each boundary file, by its setting under ``[context]``.
    rasters : Mapping[str, Path]
        Each model's raster, by its setting under ``[context.models]``.

    Returns
    -------
    dict[str, Any]
        When it began; the catalog's name and SHA-256, and the state of
        the syncs of it (:func:`source_state`); each boundary file with the
        files of its name (:func:`_with_the_files_of_its_name`); and each
        raster's name and SHA-256.
    """
    return {
        "started_at": provenance.utc_now(),
        "catalog": {"file": catalog.name, "sha256": sha256_file(catalog)},
        "source": source_state(syncs),
        "boundaries": {
            key: _with_the_files_of_its_name(path) for key, path in boundaries.items()
        },
        "rasters": {
            key: {"file": path.name, "sha256": sha256_file(path)}
            for key, path in rasters.items()
        },
    }


def end_the_index(begun: Mapping[str, Any], index: Path, place: Path) -> None:
    """Write the statement of a ``gex index`` that ended.

    Parameters
    ----------
    begun : Mapping[str, Any]
        What it read, taken when it began (:func:`begin_the_index`).
    index : Path
        The record index it wrote, whose SHA-256 ties the statement to it.
    place : Path
        Where the statement goes; its folder is made if absent.
    """
    made = provenance.stamp()
    write(
        place,
        {
            "stage": INDEX,
            **begun,
            "ended_at": made.made_at,
            "record_index_sha256": sha256_file(index),
            "package_version": made.package_version,
            "git_commit": made.git_commit,
        },
    )


def _a_text(value: object) -> bool:
    """Tell whether a stated value is a text.

    Parameters
    ----------
    value : object
        The value, as read from a statement.

    Returns
    -------
    bool
        True if it is a text.
    """
    return isinstance(value, str)


def _a_table(value: object) -> bool:
    """Tell whether a stated value is a table (a JSON object).

    Parameters
    ----------
    value : object
        The value, as read from a statement.

    Returns
    -------
    bool
        True if it is a table.
    """
    return isinstance(value, dict)


def _a_source(value: object) -> bool:
    """Tell whether a stated value is a state of the source (:func:`source_state`).

    Parameters
    ----------
    value : object
        The value, as read from a statement.

    Returns
    -------
    bool
        True if it is a list of tables, each with the text ``sync`` and, as
        ``last_run``, a table or null.
    """
    return isinstance(value, list) and all(
        isinstance(each, dict)
        and isinstance(each.get("sync"), str)
        and (each.get("last_run") is None or isinstance(each["last_run"], dict))
        for each in value
    )


def _rasters(value: object) -> bool:
    """Tell whether a stated value names rasters, each with a SHA-256.

    Parameters
    ----------
    value : object
        The value, as read from a statement.

    Returns
    -------
    bool
        True if it is a table of tables, each with the text ``sha256``.
    """
    return isinstance(value, dict) and all(
        isinstance(each, dict) and isinstance(each.get("sha256"), str)
        for each in value.values()
    )


# What a step reads of a statement: each key it reads, with the function
# that tells whether a value is of the key's kind. read() calls that function
# on the value of the key; a statement without the key, or with a value of
# another kind, is no statement.
OF_THE_INDEX: Mapping[str, Callable[[object], bool]] = {
    "record_index_sha256": _a_text,
    "source": _a_source,
    "rasters": _rasters,
    "git_commit": _a_text,
}
"""What a build reads of the statement of the index, each with its kind."""
OF_A_STAGE: Mapping[str, Callable[[object], bool]] = {
    "record_index_sha256": _a_text,
    "source": _a_source,
    "parameters": _a_table,
    "git_commit": _a_text,
}
"""What a build reads of the statement of a stage of the extraction, each with
its kind."""


def read(
    place: Path, needed: Mapping[str, Callable[[object], bool]]
) -> dict[str, Any] | None:
    """Read a statement.

    Parameters
    ----------
    place : Path
        Where it is.
    needed : Mapping[str, Callable[[object], bool]]
        What it must say, each with what tells a value of its kind.

    Returns
    -------
    dict[str, Any] or None
        What it says; None where there is none, or none that can be read as
        JSON, or it does not say all that is needed, each of its kind (one
        edited by hand into another is no statement).
    """
    try:
        stated = json.loads(place.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    if not isinstance(stated, dict) or not all(
        key in stated and of_its_kind(stated[key])
        for key, of_its_kind in needed.items()
    ):
        return None
    return stated


def changed_settings(stated: object, now: object, dotted: str) -> list[str]:
    """Name the settings whose value now is not the one stated.

    Parameters
    ----------
    stated : object
        The value stated, as read from a statement.
    now : object
        The value of the configuration now.
    dotted : str
        The dotted name of the value.

    Returns
    -------
    list[str]
        The dotted name of each setting that differs, or that is in one of
        the two and not the other, in order of name; a table is looked into,
        and any other value is compared whole. No value is given.
    """
    if isinstance(stated, Mapping) and isinstance(now, Mapping):
        changed = []
        for key in sorted(set(stated) | set(now)):
            if key in stated and key in now:
                # A table on both sides is looked into, key by key.
                changed.extend(
                    changed_settings(stated[key], now[key], f"{dotted}.{key}")
                )
            else:
                changed.append(f"{dotted}.{key}")
        return changed
    if canonical_json(stated) == canonical_json(now):
        return []
    return [dotted]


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
