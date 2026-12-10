"""The results of the borehole stage: one file for each report of a record.

A report is what one kind of file (AGS or PDF) gives for the borehole of a
record. Each is written to a file of its own, whole or not at all, as the
CPT stage writes one file of traces for each record: a run that stops
leaves no half-written result, and the databases are built from these
files without reading a source file again.

A result holds what the borehole tables of the database need and no more
than the miners know: the tests with their totals as the miner holds them
and as the file writes them, the layers of the log, and the values of the
borehole as a whole.

Where it sits in a run: in the ``spt`` stage, ``ags_miner.mine_borehole_log``
and ``miner.mine_borehole_log`` call :func:`write` for each report; it
writes ``results/spt/records/ags/<NZGD id>.json`` or
``results/spt/records/pdf/<NZGD id>.json``. In ``gex build-db``,
``db/boreholes.py`` reads them back with :func:`read`.

When you would change it: when the database needs a value of a borehole
that the results do not hold yet. The miners, :func:`write`, :func:`read`
and ``db/boreholes.py`` then change together.

Be careful: the database side imports this file (``tests/db/test_layers.py``
allows it), so it must not import a miner. :func:`read` does not check that
a result holds every field. A result written before a field was added stops
the build with a ``KeyError`` if the field is of the result as a whole. If
the field is a column of a test or of a layer, the value is read as empty,
with no word. Only a file cut short, or one without its soil layers or
their soil types, gives the advice to run ``gex extract --only spt`` again.
After adding a field, run that stage again before the next build.
"""

import json
import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import pandas as pd

from geotech_extract.borehole.text import SOIL_TYPES
from geotech_extract.fileio import atomic_path
from geotech_extract.inputs import InputError

KINDS = ("AGS", "PDF")
"""The kinds of file a report is read from."""

TEST_COLUMNS = (
    "depth_m",
    "main",
    "nval",
    "reported",
    "main_as_written",
    "nval_as_written",
    "reported_as_written",
    "increment_blows",
    "increment_penetrations_mm",
    "main_drive_blows",
    "main_drive_penetration_mm",
    "outcome",
    "energy_ratio_percent",
)
"""The columns of the tests of a result. ``main``, ``nval`` and ``reported``
are the totals and the words as the miner holds them (``ISPT_MAIN``,
``ISPT_NVAL``, ``ISPT_REP`` after its corrections, ``reported`` being
``REFUSED`` where the miner took an ``ISPT_MAIN`` of 0 for the main drive
of a refused test; for a PDF the count read is ``main``, and where the log
says that the test was refused, ``main`` is the count as the log writes it
and ``reported`` is ``REFUSED``), as text;
the rest are the columns the AGS miner keeps of a test as its file writes
it, empty for a PDF."""

REFUSED = "refused"
"""What a result of a PDF log reports of a test that the log says was
refused (see :func:`geotech_extract.borehole.pdf_log.read_log`): the word
that tells a refusal where the count of the log may not (``N=50/75``, or a
count whose refusal another line of its test tells). And what a result of
an AGS file reports of a test whose ``ISPT_MAIN`` of 0 the miner took for
the main drive of a refused test (see
:func:`geotech_extract.borehole.increments.is_zero_for_a_refusal`), where
its ``ISPT_NVAL`` alone would read as a complete N value."""

SOIL_LAYER_COLUMNS = ("top_depth_m", "bottom_depth_m", "soil_types")
DENSITY_LAYER_COLUMNS = ("top_depth_m", "bottom_depth_m", "density_term")

RESULT_FIELDS = (
    "record",
    "kind",
    "source_file",
    "hammer_efficiency_percent",
    "measured_gwl_m",
    "borehole_diameter_mm",
    "casing_diameter_mm",
    "tests",
    "soil_layers",
    "density_layers",
)
"""The fields of a result, in the order :func:`write` writes them."""

_COLUMNS_OF_ROWS = {
    "tests": TEST_COLUMNS,
    "soil_layers": SOIL_LAYER_COLUMNS,
    "density_layers": DENSITY_LAYER_COLUMNS,
}
"""The fields of a result that hold rows, and the columns of each row.

:func:`read` asks a row for every column that the stage writes, also for
``increment_blows`` and ``increment_penetrations_mm``, which no build
stores. So a column that a build comes to read later is asked for without a
change here."""


class SptTest(NamedTuple):
    """A test of a report, as its result holds it: the columns ``TEST_COLUMNS``.

    The totals and the words are text, the depth and the lengths numbers,
    each None where the report gives none (see :func:`text` and
    :func:`number`).
    """

    depth_m: float | None
    main: str | None
    nval: str | None = None
    reported: str | None = None
    main_as_written: str | None = None
    nval_as_written: str | None = None
    reported_as_written: str | None = None
    increment_blows: str | None = None
    increment_penetrations_mm: str | None = None
    main_drive_blows: int | None = None
    main_drive_penetration_mm: float | None = None
    outcome: str | None = None
    energy_ratio_percent: float | None = None


class SoilLayer(NamedTuple):
    """A layer of a report, as its result holds it: the columns ``SOIL_LAYER_COLUMNS``."""

    top_depth_m: float | None
    bottom_depth_m: float | None
    soil_types: tuple[str, ...]
    """The known types named in the layer (see :func:`known_soil_types`)."""


class DensityLayer(NamedTuple):
    """A stretch of a report with a term of density: the columns ``DENSITY_LAYER_COLUMNS``."""

    top_depth_m: float
    bottom_depth_m: float | None
    density_term: str | None


@dataclass(frozen=True)
class Report:
    """What one kind of file gives for the borehole of a record, to be written.

    Its values and its rows are those its result holds (see :func:`write`);
    :class:`BoreholeResult` is a result read back.

    Attributes
    ----------
    record : int
        The record's number in its source.
    kind : str
        The kind of file, from ``KINDS``.
    source_file : str
        The name of the file; of a PDF report that was put together from
        several files, their names joined by ``"; "``.
    hammer_efficiency_percent : float or None
        The energy ratio of the hammer for the borehole.
    measured_gwl_m : float or None
        The depth of the groundwater adopted for the borehole.
    borehole_diameter_mm : float or None
        The diameter of the borehole.
    casing_diameter_mm : float or None
        The diameter of the casing.
    tests : tuple[SptTest, ...]
        The tests, in their order.
    soil_layers : tuple[SoilLayer, ...]
        The layers of the log, in their order.
    density_layers : tuple[DensityLayer, ...]
        The stretches of the log with a term of density, in their order.
    """

    record: int
    kind: str
    source_file: str
    hammer_efficiency_percent: float | None
    measured_gwl_m: float | None
    borehole_diameter_mm: float | None
    casing_diameter_mm: float | None
    tests: tuple[SptTest, ...] = ()
    soil_layers: tuple[SoilLayer, ...] = ()
    density_layers: tuple[DensityLayer, ...] = ()


@dataclass(frozen=True)
class BoreholeResult:
    """What one kind of file gives for the borehole of a record.

    Attributes
    ----------
    record : int
        The record's number in its source.
    kind : str
        The kind of file, from ``KINDS``.
    source_file : str
        The name of the file; of a PDF report that was put together from
        several files, their names joined by ``"; "``.
    hammer_efficiency_percent : float or None
        The energy ratio of the hammer for the borehole.
    measured_gwl_m : float or None
        The depth of the groundwater adopted for the borehole.
    borehole_diameter_mm : float or None
        The diameter of the borehole.
    casing_diameter_mm : float or None
        The diameter of the casing.
    tests : pd.DataFrame
        The tests, with the columns ``TEST_COLUMNS``.
    soil_layers : pd.DataFrame
        The layers of the log, with the columns ``SOIL_LAYER_COLUMNS``;
        ``soil_types`` is a tuple of the types named in the layer.
    density_layers : pd.DataFrame
        The stretches of the log with a term of density, with the columns
        ``DENSITY_LAYER_COLUMNS``.
    """

    record: int
    kind: str
    source_file: str
    hammer_efficiency_percent: float | None
    measured_gwl_m: float | None
    borehole_diameter_mm: float | None
    casing_diameter_mm: float | None
    tests: pd.DataFrame
    soil_layers: pd.DataFrame
    density_layers: pd.DataFrame


def _given(cell: object) -> bool:
    """Say whether a cell holds anything.

    Parameters
    ----------
    cell : object
        A cell of a table of a report.

    Returns
    -------
    bool
        False for a missing value and for empty text.
    """
    if cell is None or cell is pd.NA:
        return False
    if isinstance(cell, float) and math.isnan(cell):
        return False
    return not (isinstance(cell, str) and not cell.strip())


def number(cell: object) -> float | None:
    """Read a cell as a number.

    Parameters
    ----------
    cell : object
        A cell of a table of a report.

    Returns
    -------
    float or None
        The number; None for an empty cell and for one that is no finite
        number.
    """
    if not _given(cell):
        return None
    try:
        number = float(str(cell))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def text(cell: object) -> str | None:
    """Read a cell as text.

    Parameters
    ----------
    cell : object
        A cell of a table of a report.

    Returns
    -------
    str or None
        The text without the spaces around it, a whole number without a
        fraction (``12`` for 12.0); None for an empty cell, and for a float
        that is no finite number, as :func:`number` gives none for it.
    """
    if not _given(cell):
        return None
    if isinstance(cell, float) and not math.isfinite(cell):
        return None
    if isinstance(cell, float) and cell == int(cell):
        return str(int(cell))
    return str(cell).strip()


def known_soil_types(named: Iterable[str]) -> tuple[str, ...]:
    """Give the soil types of a layer as its result holds them.

    Parameters
    ----------
    named : Iterable[str]
        The soil types read in the layer.

    Returns
    -------
    tuple[str, ...]
        Of the types named, the known ones, each once and in alphabetical
        order, so that the same report always gives the same rows.
    """
    return tuple(sorted(set(named) & SOIL_TYPES))


def _folder_of(folder: Path, kind: str) -> Path:
    if kind not in KINDS:
        raise ValueError(
            f"unknown kind {kind!r} of a borehole report; expected one of "
            f"{', '.join(KINDS)}"
        )
    return folder / kind.lower()


def write(report: Report, folder: Path) -> Path:
    """Write the result of one report, whole or not at all.

    Parameters
    ----------
    report : Report
        The report of a miner, its values and rows as the result holds them.
    folder : Path
        The folder of the results of the stage. The result goes to a file
        named by the record in a sub-folder named by the kind, and takes
        the place of an earlier result of the record.

    Returns
    -------
    Path
        The file written.

    Raises
    ------
    ValueError
        If the kind is not one of ``KINDS``.
    """
    path = _folder_of(folder, report.kind) / f"{report.record}.json"
    result = {
        "record": report.record,
        "kind": report.kind,
        "source_file": report.source_file,
        "hammer_efficiency_percent": report.hammer_efficiency_percent,
        "measured_gwl_m": report.measured_gwl_m,
        "borehole_diameter_mm": report.borehole_diameter_mm,
        "casing_diameter_mm": report.casing_diameter_mm,
        "tests": [test._asdict() for test in report.tests],
        "soil_layers": [layer._asdict() for layer in report.soil_layers],
        "density_layers": [layer._asdict() for layer in report.density_layers],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(path) as temporary, temporary.open("w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, allow_nan=False)
    return path


def _frame(rows: list[dict[str, Any]], columns: tuple[str, ...]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=pd.Index(columns), dtype=object)


def _refuse_what_it_lacks(path: Path, result: dict[str, Any]) -> None:
    """Refuse a result that lacks a field, or a row that lacks a column.

    :func:`write` writes every field, and every column in every row, with
    null where there is no value. So a result that lacks one was written
    by an earlier version of the stage. Read as it is, the column would be
    empty in the database, with no word.

    Parameters
    ----------
    path : Path
        The file of the result.
    result : dict[str, Any]
        What the file holds.

    Raises
    ------
    InputError
        If the result lacks a field of ``RESULT_FIELDS``, or a row of its
        tests or layers lacks a column of its kind of row.
    """
    advice = (
        ": it was written by an earlier version of gex. "
        "Run `gex extract --only spt` again."
    )
    fields = sorted(field for field in RESULT_FIELDS if field not in result)
    if fields:
        raise InputError(f"{path} lacks the fields {', '.join(fields)}{advice}")
    for field, columns in _COLUMNS_OF_ROWS.items():
        lacking = sorted(
            {column for row in result[field] for column in columns if column not in row}
        )
        if lacking:
            words = field.replace("_", " ")
            raise InputError(
                f"{path} lacks the columns {', '.join(lacking)} in its {words}{advice}"
            )


def read(folder: Path, kind: str) -> Iterator[BoreholeResult]:
    """Read the results of one kind of file, in the order of their records.

    Parameters
    ----------
    folder : Path
        The folder of the results of the stage.
    kind : str
        The kind of file, from ``KINDS``.

    Yields
    ------
    BoreholeResult
        The result of each record that has one. A folder that holds none
        gives none.

    Raises
    ------
    ValueError
        If the kind is not one of ``KINDS``.
    InputError
        If a file is not a whole result: it was cut short, or is not
        of this stage; or it lacks a field, or a row of it lacks a column,
        that the stage writes now: an earlier version wrote it.
    """
    of_kind = _folder_of(folder, kind)
    if not of_kind.is_dir():
        return
    for path in sorted(of_kind.glob("*.json"), key=lambda found: int(found.stem)):
        try:
            with path.open(encoding="utf-8") as file:
                result = json.load(file)
            _refuse_what_it_lacks(path, result)
            layers = [
                {**layer, "soil_types": tuple(layer["soil_types"])}
                for layer in result["soil_layers"]
            ]
        except InputError:
            # An InputError is a ValueError too: the words of
            # _refuse_what_it_lacks go out as they are.
            raise
        except (ValueError, KeyError, TypeError) as error:
            raise InputError(
                f"{path} is not a whole result of the borehole stage ({error!r}). "
                "Run `gex extract --only spt` again."
            ) from error
        yield BoreholeResult(
            record=result["record"],
            kind=result["kind"],
            source_file=result["source_file"],
            hammer_efficiency_percent=result["hammer_efficiency_percent"],
            measured_gwl_m=result["measured_gwl_m"],
            borehole_diameter_mm=result["borehole_diameter_mm"],
            casing_diameter_mm=result["casing_diameter_mm"],
            tests=_frame(result["tests"], TEST_COLUMNS),
            soil_layers=_frame(layers, SOIL_LAYER_COLUMNS),
            density_layers=_frame(result["density_layers"], DENSITY_LAYER_COLUMNS),
        )
