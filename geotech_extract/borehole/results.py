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
"""

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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

_TEXT_COLUMNS = (
    "main_as_written",
    "nval_as_written",
    "reported_as_written",
    "increment_blows",
    "increment_penetrations_mm",
    "outcome",
)
_NUMBER_COLUMNS = ("main_drive_penetration_mm", "energy_ratio_percent")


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


def _number(cell: object) -> float | None:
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


def _text(cell: object) -> str | None:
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
        that is no finite number, as :func:`_number` gives none for it.
    """
    if not _given(cell):
        return None
    if isinstance(cell, float) and not math.isfinite(cell):
        return None
    if isinstance(cell, float) and cell == int(cell):
        return str(int(cell))
    return str(cell).strip()


def _tests(report: Any) -> list[dict[str, Any]]:
    """Gather the tests of a report.

    Parameters
    ----------
    report : SPTReport
        A report of either miner. The PDF miner gives each test a count
        (``N``), and the count as the log writes it where the log says that
        the test was refused (``refusal_as_written``); the AGS miner the
        totals of the file and what it keeps of the test as written.

    Returns
    -------
    list[dict[str, Any]]
        A row for each test, with the columns ``TEST_COLUMNS``.
    """
    rows = []
    for _, test in report.spt_measurements.iterrows():
        row: dict[str, Any] = dict.fromkeys(TEST_COLUMNS)
        row["depth_m"] = _number(test.get("Depth"))
        row["main"] = _text(test.get("N") if "N" in test else test.get("ISPT_MAIN"))
        row["nval"] = _text(test.get("ISPT_NVAL"))
        row["reported"] = _text(test.get("ISPT_REP"))
        refused = _text(test.get("refusal_as_written"))
        if "N" in test and refused is not None:
            # A test that a PDF log says was refused.
            row["main"], row["reported"] = refused, REFUSED
        for column in _TEXT_COLUMNS:
            row[column] = _text(test.get(column))
        for column in _NUMBER_COLUMNS:
            row[column] = _number(test.get(column))
        blows = _number(test.get("main_drive_blows"))
        row["main_drive_blows"] = None if blows is None else int(blows)
        rows.append(row)
    return rows


def _soil_layers(report: Any, keep_layers_without_types: bool) -> list[dict[str, Any]]:
    """Gather the soil layers of a report.

    Parameters
    ----------
    report : SPTReport
        A report of either miner.
    keep_layers_without_types : bool
        Whether a layer in which no soil type was read is a layer still.

    Returns
    -------
    list[dict[str, Any]]
        A row for each layer, with the columns ``SOIL_LAYER_COLUMNS``; of
        the soil types only the known ones, each once and in alphabetical
        order, so that the same report always gives the same rows.
    """
    rows = []
    for _, layer in report.soil_measurements.iterrows():
        named = layer.get("soil_types")
        named = [] if named is None or isinstance(named, float) else list(named)
        if not named and not keep_layers_without_types:
            continue
        rows.append(
            {
                "top_depth_m": _number(layer.get("top_depth")),
                "bottom_depth_m": _number(layer.get("bottom_depth")),
                "soil_types": sorted(set(named) & SOIL_TYPES),
            }
        )
    return rows


def _density_layers(report: Any) -> list[dict[str, Any]]:
    """Gather the stretches of a report that have a term of density.

    Parameters
    ----------
    report : SPTReport
        A report of either miner.

    Returns
    -------
    list[dict[str, Any]]
        A row for each stretch that has a top depth, with the columns
        ``DENSITY_LAYER_COLUMNS``.
    """
    rows = []
    for _, stretch in report.density_measurements.iterrows():
        top = _number(stretch.get("top_depth_m"))
        if top is None:
            continue
        rows.append(
            {
                "top_depth_m": top,
                "bottom_depth_m": _number(stretch.get("bottom_depth_m")),
                "density_term": _text(stretch.get("density_description")),
            }
        )
    return rows


def _folder_of(folder: Path, kind: str) -> Path:
    if kind not in KINDS:
        raise ValueError(
            f"unknown kind {kind!r} of a borehole report; expected one of "
            f"{', '.join(KINDS)}"
        )
    return folder / kind.lower()


def write(report: Any, kind: str, folder: Path) -> Path:
    """Write the result of one report, whole or not at all.

    What is written is what the miners stored before in their databases:
    of an AGS report the layers in which a soil type was read, of a PDF
    report every layer; of the soil types the known ones; of the terms of
    density those with a top depth.

    Parameters
    ----------
    report : SPTReport
        The report of a miner.
    kind : str
        The kind of file it was read from, from ``KINDS``.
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
    path = _folder_of(folder, kind) / f"{report.nzgd_id}.json"
    result = {
        "record": int(report.nzgd_id),
        "kind": kind,
        "source_file": Path(report.source_file).name,
        "hammer_efficiency_percent": _number(report.efficiency),
        "measured_gwl_m": _number(report.extracted_gwl),
        "borehole_diameter_mm": _number(report.extracted_diameter),
        "casing_diameter_mm": _number(report.extracted_casing_diameter),
        "tests": _tests(report),
        "soil_layers": _soil_layers(report, keep_layers_without_types=kind == "PDF"),
        "density_layers": _density_layers(report),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_path(path) as temporary, temporary.open("w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, allow_nan=False)
    return path


def _frame(rows: list[dict[str, Any]], columns: tuple[str, ...]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=pd.Index(columns), dtype=object)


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
        of this stage.
    """
    of_kind = _folder_of(folder, kind)
    if not of_kind.is_dir():
        return
    for path in sorted(of_kind.glob("*.json"), key=lambda found: int(found.stem)):
        try:
            with path.open(encoding="utf-8") as file:
                result = json.load(file)
            layers = [
                {**layer, "soil_types": tuple(layer["soil_types"])}
                for layer in result["soil_layers"]
            ]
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
