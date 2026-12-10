"""A run's plan: the safeguards it may trip, its file ``plan.tsv``, and its summary.

A plan is the list of actions that :func:`~geotech_extract.sync.compare.compare`
gives: files to fetch, to rename and to take to the archive, and records to
mark. In phase ``PLAN``, ``sync/run.py`` calls :func:`findings` to check the
plan against the safeguards, :func:`write_plan` (through
``common.write_plan_and_report``) to write ``plan.tsv``, and :func:`read_plan`
to read the plan an earlier call wrote. ``sync/report.py`` calls
:func:`summary`.

**The safeguards.** Before a run carries out a plan, :func:`findings` tells
whether it looks wrong: one line for each safeguard it trips, in a fixed
order, each giving the number found and the limit, or the configured type of
which no record is listed. The code calls these lines *findings*. They are
not the findings of the glossary, which are values read in a source file. A
run that carries its plan out stops at such a plan, for a person to look;
``--allow-large-plan``, given to a later call, carries out the plan that an
earlier call wrote and stopped at (``sync/take_up.py``). A plan-only run is
not stopped: its report names the safeguards tripped. The limits that can
be set are under ``[source.sync]`` in the configuration (:func:`limits_of`);
the others allow none.

**The plan's file** is UTF-8 text, one line an action, its fields separated
by tabs, under the header ``seq kind record file_id from to reason``; a field
that is None is empty. :func:`write_plan` writes it whole or not at all, and
:func:`read_plan` reads it back.

**When you would change this file:** to add a safeguard, or a field of the
plan. A new safeguard also needs its words in the README and a heading in
section 2 of ``docs/tasks/recover-a-stopped-sync.md``; a new limit that can
be set also goes into ``_SYNC_LIMITS`` of ``config.py``, which checks the
configuration. **Be careful:** :func:`read_plan` must read back exactly what
:func:`write_plan` wrote, action for action, because ``--allow-large-plan``
compares the two. The words of the safeguards are stored, in ``report.txt``
and in the store's events: do not change them. The tests are in
``tests/sync/test_plan.py``.
"""

import dataclasses
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from geotech_extract.config import RunConfig
from geotech_extract.fileio import atomic_path
from geotech_extract.sync import compare, folder, model
from geotech_extract.sync.model import Action

_log = logging.getLogger(__name__)

_HEADER = "seq\tkind\trecord\tfile_id\tfrom\tto\treason"
"""The first line of a plan's file."""
_FIELDS = 7
"""How many fields a line of a plan's file has."""
_REASON_ORDER = {reason: position for position, reason in enumerate(compare.REASONS)}


@dataclass(frozen=True)
class Limits:
    """How much a plan may do before a run stops at it.

    A limit of 0 allows none. Each limit can be set under ``[source.sync]``
    in the configuration.

    Where the defaults come from: they were chosen by hand when the sync
    was designed (100 and 20 on 30 November 2026, 1000 on 1 December 2026,
    New Zealand time), as numbers far above what a week of NZGD's changes
    brings, and far below a change of the whole source. No study is
    recorded. The first run on the real data (3 December 2026) planned less
    than every default; it was given a limit of 0 files to fetch, so that it
    stopped at its plan, and a person read the plan before it was carried
    out. Only the alignment of the mirror before it (2 December 2026, 96,401
    files archived) was far above them. It was made once, by a command of
    its own, and these limits did not apply to it.

    Attributes
    ----------
    max_archived_files : int
        The most files a plan may take to the archive.
    max_records_gone : int
        The most records a plan may mark as no longer listed. It is checked
        first in phase ``COMPARE``: if more known records are missing from
        the listing than this, none is asked for, the listing is in doubt,
        and the run is ended (``run.py::_Running._ask_for_the_missing``,
        :class:`~geotech_extract.sync.errors.ListingInDoubt`). The records a
        plan marks as no longer listed are among those missing ones, so in
        the plain case the run is ended there, and the plan's safeguard does
        not trip. It trips only if the limit was lowered after the run's
        compare, between two calls of the run (for example, set back while
        the run waited at its plan for another safeguard).
    max_fetched_files : int
        The most files a plan may fetch; so that a full download is never
        begun by accident.
    """

    max_archived_files: int = 100
    max_records_gone: int = 20
    max_fetched_files: int = 1000


def limits_of(config: RunConfig) -> Limits:
    """Read the limits of a plan from the configuration.

    Parameters
    ----------
    config : RunConfig
        The run configuration; ``source.sync``, if set, is a table of whole
        numbers of 0 or more under the names of :class:`Limits`' fields
        (``load_config`` has checked it).

    Returns
    -------
    Limits
        The limits it sets, and the defaults for those it does not.
    """
    table = config.source_options.get("sync") or {}
    names = {field.name for field in dataclasses.fields(Limits)}
    return Limits(**{name: value for name, value in table.items() if name in names})


def _count(actions: Sequence[Action], kind: str, reason: str | None = None) -> int:
    """Count the actions of a kind, and of a reason if one is given.

    Parameters
    ----------
    actions : Sequence[Action]
        The plan.
    kind : str
        The kind.
    reason : str or None
        The reason; None for any.

    Returns
    -------
    int
        How many there are.
    """
    return sum(
        1
        for action in actions
        if action.kind == kind and (reason is None or action.reason == reason)
    )


def findings(
    actions: Sequence[Action],
    limits: Limits,
    *,
    bytes_to_fetch: int,
    free_bytes: int,
    listed_of_type: Mapping[str, int],
) -> list[str]:
    """Tell which safeguards a plan trips, one line each (the code's findings).

    Parameters
    ----------
    actions : Sequence[Action]
        The plan.
    limits : Limits
        The limits.
    bytes_to_fetch : int
        How many bytes the plan fetches.
    free_bytes : int
        How many bytes are free where it fetches them to.
    listed_of_type : Mapping[str, int]
        For each configured type, in order, how many records the listing
        gave of it.

    Returns
    -------
    list[str]
        One line for each safeguard tripped, each giving the number found
        and the limit, in this order: more files to archive than
        ``max_archived_files``; more records no longer listed than
        ``max_records_gone``; any record (with files in the mirror) that
        left the configured types; for each configured type of which the
        listing gave no record, ``no record of type <type> is listed`` (a
        typo in ``source.types``, or a type NZGD no longer has); any held
        file lost without a copy; more files to fetch than
        ``max_fetched_files``; fewer bytes free than twice those to fetch.
        Empty if none is tripped.
    """
    archived = _count(actions, model.ARCHIVE)
    gone = _count(actions, model.MARK, compare.RECORD_NO_LONGER_LISTED)
    left = len(
        {
            action.record_id
            for action in actions
            if action.reason == compare.RECORD_LEFT_TYPES
        }
    )
    lost = _count(actions, model.MARK, compare.HELD_FILE_LOST)
    fetched = _count(actions, model.FETCH)
    lines = []
    if archived > limits.max_archived_files:
        lines.append(
            f"files to archive: {archived}, more than the limit of"
            f" {limits.max_archived_files} (source.sync.max_archived_files)"
        )
    if gone > limits.max_records_gone:
        lines.append(
            f"records no longer listed: {gone}, more than the limit of"
            f" {limits.max_records_gone} (source.sync.max_records_gone)"
        )
    # The limit 0 is fixed; the configuration cannot set it. Any record with
    # files in the mirror that left the configured types trips it: the plan
    # would take all its files to the archive, and a typo in source.types is
    # the usual cause. The choice of 0 was set in the design; no study is
    # recorded.
    if left:
        lines.append(
            "records with files in the mirror that left the configured types:"
            f" {left}, more than the limit of 0"
        )
    lines.extend(
        f"no record of type {record_type} is listed"
        for record_type, count in listed_of_type.items()
        if count == 0
    )
    # The limit 0 is fixed here too. Any held file lost without a copy trips
    # it: a held file that the plan would take out of the mirror, but that is
    # not in its folder (compare.HELD_FILE_LOST). The choice of 0 was set in
    # the design; no study is recorded.
    if lost:
        lines.append(
            "held files lost without a copy (not in the mirror and no longer"
            f" wanted): {lost}, more than the limit of 0"
        )
    if fetched > limits.max_fetched_files:
        lines.append(
            f"files to fetch: {fetched}, more than the limit of"
            f" {limits.max_fetched_files} (source.sync.max_fetched_files)"
        )
    # The disk of the source's folder must have at least twice as many bytes
    # free as the plan fetches, by the sizes that the listing gives (a size
    # not given counts 0: run.py::_bytes_to_fetch). The factor 2 was set in
    # the design; no study is recorded.
    if free_bytes < 2 * bytes_to_fetch:
        lines.append(
            f"bytes free: {free_bytes}, fewer than the {2 * bytes_to_fetch} the plan"
            f" needs (twice the {bytes_to_fetch} bytes it fetches)"
        )
    return lines


def _field(seq: int, name: str, value: str | None) -> str:
    """Write a field of an action as a plan's file holds it.

    Parameters
    ----------
    seq : int
        The action's place in the plan, from 1.
    name : str
        The field's name, for the words of an error.
    value : str or None
        The field.

    Returns
    -------
    str
        The field; empty for None.

    Raises
    ------
    ValueError
        If the field is empty (it would be read back as None), or holds a
        tab or a line break.
    """
    if value is None:
        return ""
    if not value:
        raise ValueError(
            f"action {seq}: its {name} is empty; in a plan an empty field stands"
            " for none"
        )
    if not folder.one_field(value):
        raise ValueError(
            f"action {seq}: its {name} {value!r} holds a tab or a line break"
        )
    return value


def write_plan(path: Path, actions: Sequence[Action]) -> None:
    """Write a plan's file, whole or not at all.

    The columns ``from`` and ``to`` of the file hold the action's ``source``
    and ``target``: paths relative to the source's folder, ``<root>/nzgd/``,
    such as ``mirror/<NZGD id>/<file>``. A field is empty where the action
    has none: ``from`` of a fetch (the file comes from NZGD), ``to`` of an
    archive (the file goes to its place in the archive, which
    ``apply.archive_place`` gives when the plan is carried out), and both of
    a mark. :func:`read_plan` must read back exactly what this writes.

    Parameters
    ----------
    path : Path
        The file; one there is replaced only by a complete one.
    actions : Sequence[Action]
        The plan, in order.

    Raises
    ------
    ValueError
        If an action is of an unknown kind, or a field of it is empty or
        holds a tab or a line break. Nothing is written.
    """
    lines = [_HEADER]
    for seq, action in enumerate(actions, start=1):
        if action.kind not in model.ACTION_KINDS:
            raise ValueError(f"action {seq}: its kind {action.kind!r} is not known")
        lines.append(
            "\t".join(
                (
                    str(seq),
                    action.kind,
                    str(action.record_id),
                    _field(seq, "file_id", action.file_id),
                    _field(seq, "source", action.source),
                    _field(seq, "target", action.target),
                    _field(seq, "reason", action.reason),
                )
            )
        )
    data = ("\n".join(lines) + "\n").encode("utf-8")
    with atomic_path(path) as temporary:
        temporary.write_bytes(data)
    _log.info("wrote a plan of %d actions to %s", len(actions), path)


def read_plan(path: Path) -> list[Action]:
    """Read a plan's file.

    Parameters
    ----------
    path : Path
        The file :func:`write_plan` wrote.

    Returns
    -------
    list[Action]
        The plan, in order.

    Raises
    ------
    ValueError
        If the file is not a plan: another header, a last line without a
        line break, a line without 7 fields, a ``seq`` out of order, an
        unknown kind, a record that is not a whole number, or no reason.
    """
    lines = path.read_bytes().decode("utf-8").split("\n")
    if lines[0] != _HEADER:
        raise ValueError(f"{path} is not a plan: its header is {lines[0]!r}")
    if lines[-1]:
        raise ValueError(f"{path} is not a plan: it does not end with a line break")
    actions = []
    for seq, line in enumerate(lines[1:-1], start=1):
        where = f"{path}, line {seq + 1}"
        fields = line.split("\t")
        if len(fields) != _FIELDS:
            raise ValueError(
                f"{where}: {len(fields)} fields, not the {_FIELDS} fields of a plan"
            )
        number, kind, record, file_id, source, target, reason = fields
        if number != str(seq):
            raise ValueError(f"{where}: seq {number!r}, not {seq}")
        if kind not in model.ACTION_KINDS:
            raise ValueError(f"{where}: the kind {kind!r} is not known")
        if not (record.isascii() and record.isdigit()):
            raise ValueError(f"{where}: the record {record!r} is not a whole number")
        if not reason:
            raise ValueError(f"{where}: the action has no reason")
        actions.append(
            Action(
                kind,
                int(record),
                file_id or None,
                source or None,
                target or None,
                reason,
            )
        )
    return actions


def summary(actions: Sequence[Action]) -> list[str]:
    """Count a plan's actions by kind and reason, for the run's report.

    Parameters
    ----------
    actions : Sequence[Action]
        The plan.

    Returns
    -------
    list[str]
        ``<count> <kind>: <reason>`` for each kind and reason of the plan,
        kinds in the order of ``model.ACTION_KINDS`` and reasons in the
        order of ``compare.REASONS`` (any other after, alphabetically); then
        ``<count> actions in all``. ``["no actions"]`` for an empty plan.
    """
    if not actions:
        return ["no actions"]
    counts = Counter((action.kind, action.reason) for action in actions)
    # Each item is ((kind, reason), count): item[0][0] is the kind and
    # item[0][1] the reason. They are sorted by the kind's place in
    # model.KIND_ORDER, then by the reason's place in compare.REASONS, then by
    # the reason's words; a kind or a reason not known goes last.
    ordered = sorted(
        counts.items(),
        key=lambda item: (
            model.KIND_ORDER.get(item[0][0], len(model.KIND_ORDER)),
            _REASON_ORDER.get(item[0][1], len(_REASON_ORDER)),
            item[0][1],
        ),
    )
    lines = [f"{count} {kind}: {reason}" for (kind, reason), count in ordered]
    lines.append(f"{len(actions)} actions in all")
    return lines
