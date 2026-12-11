"""Mining borehole logs from PDF files.

A PDF log is read page by page with ``pdfminer``: the lines of text of each
page, with their places, go to :mod:`geotech_extract.borehole.pdf_log`,
which finds the depth scale of the page and reads the SPT results and the
soil descriptions against it. The hammer efficiency is read from the text
alone. Of the PDF files of one borehole, one supplies its report (see
:func:`reports_to_store`), and each report is written to a file of its own
(see :mod:`geotech_extract.borehole.results`).

Where it sits in a run: in the ``spt`` stage of ``gex extract``,
``run.mine_boreholes`` calls :func:`mine_borehole_log` with every PDF file of
the borehole records. Each file is mined in a worker process
(:func:`process_borehole`), which calls ``pdf_log.read_log``, and
``text.hammer_label`` and ``text.nearest_percentage`` for the hammer
efficiency. :func:`reports_to_store` then puts one report together for each
borehole, ``results.write`` writes it, and :func:`write_pages_report` writes
``results/spt/pdf_pages.csv``.

When you would change it: when the pages of a PDF file give no lines of
text (``_ParserOfUnendedObjects`` mends one such fault of the files), or to
change how the reports of several files of one borehole are put together.
How a page of a log is read is in ``pdf_log.py``.

Be careful: ``pdf_pages.csv`` is read by others, so a note of an error names
the file by its name, not by its path (``process_borehole_no_exceptions``).
"""

import csv
import dataclasses
import functools
import math
import os
import re
import warnings
from collections.abc import Callable, Generator, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import (
    LAParams,
    LTFigure,
    LTTextBoxHorizontal,
    LTTextBoxVertical,
    LTTextLine,
)
from pdfminer.pdfdocument import PDFDocument
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage, PDFTextExtractionNotAllowed
from pdfminer.pdfparser import PDFParser
from pdfminer.psparser import KWD, PSKeyword

from geotech_extract.borehole import pdf_log, results
from geotech_extract.borehole.text import hammer_label, nearest_percentage
from geotech_extract.fileio import writing_text
from geotech_extract.parameters import BoreholeParameters
from geotech_extract.pools import imap_with_progress


@dataclasses.dataclass
class TextObject:
    """Represents a text object with positional and textual data.

    Attributes
    ----------
    y0 : float
        The lower y-coordinate of the text object.
    y1 : float
        The upper y-coordinate of the text object.
    x0 : float
        The left x-coordinate of the text object.
    x1 : float
        The right x-coordinate of the text object.
    text : str
        The textual content of the object.

    """

    y0: float
    y1: float
    x0: float
    x1: float
    text: str


def text_lines(
    blocks: Iterable[LTTextBoxHorizontal | LTTextBoxVertical],
) -> list[pdf_log.TextLine]:
    """List the lines of text of a PDF page.

    Parameters
    ----------
    blocks : Iterable[LTTextBoxHorizontal | LTTextBoxVertical]
        The blocks of text of one page (see :func:`_blocks`).

    Returns
    -------
    list[pdf_log.TextLine]
        Each line of each block of text set across the page, also of those
        inside figures, with the number of its block. A block of text set
        up the page (the heading of a narrow column) is given as one line,
        marked as not reading across the page.

    """
    lines = []
    for number, block in enumerate(blocks):
        if isinstance(block, LTTextBoxVertical):
            lines.append(
                pdf_log.TextLine(
                    block.x0,
                    block.y0,
                    block.x1,
                    block.y1,
                    block.get_text(),
                    number,
                    False,
                )
            )
            continue
        lines.extend(
            pdf_log.TextLine(
                line.x0, line.y0, line.x1, line.y1, line.get_text(), number
            )
            for line in block
            if isinstance(line, LTTextLine)
        )
    return lines


def _blocks(
    lt_objs: list[Any],
) -> Generator[LTTextBoxHorizontal | LTTextBoxVertical, None, None]:
    """Find the blocks of text of a PDF page.

    Parameters
    ----------
    lt_objs : list[Any]
        Layout objects of one page.

    Yields
    ------
    LTTextBoxHorizontal or LTTextBoxVertical
        Each block of text of the page, also of those inside figures.

    """
    for obj in lt_objs:
        if isinstance(obj, (LTTextBoxHorizontal, LTTextBoxVertical)):
            yield obj
        elif isinstance(obj, LTFigure):
            yield from _blocks(obj._objs)


_KEYWORD_OBJ = KWD(b"obj")


class _ParserOfUnendedObjects(PDFParser):
    """A parser of PDF files that ends an object where the next one begins.

    An object of a PDF file ends with ``endobj``. Some files leave it out
    (record 181666: the objects of its fonts). ``pdfminer`` then reads the
    object on into the next ones and gives something else in its place: a
    font so lost gives every character no width, and no line of text is
    found on the page. This parser ends such an object where the next one
    begins, with its number, its generation and ``obj``.
    """

    def do_keyword(self, pos: int, token: PSKeyword) -> None:
        """Handle a keyword, and end an object that the next one follows.

        Parameters
        ----------
        pos : int
            Where the keyword stands in the file.
        token : PSKeyword
            The keyword.
        """
        if token is _KEYWORD_OBJ and not self.context and len(self.curstack) > 2:
            *read, (_, number), (_, generation) = self.curstack
            if isinstance(number, int) and isinstance(generation, int):
                self.curstack = []
                self.add_results(*read)
                return
        super().do_keyword(pos, token)


@dataclasses.dataclass(frozen=True)
class PdfReport:
    """What a PDF file gives of the borehole of a record, or the files of one log.

    Attributes
    ----------
    record : int
        The record.
    file_name : str
        The name of the file; of a report put together from several files
        (see :func:`reports_to_store`), their names in alphabetical order,
        joined by ``"; "``.
    efficiency : float or None
        The hammer efficiency, in per cent.
    tests : tuple[pdf_log.PdfTest, ...]
        The SPT results of the log, in the order the reader gives them.
    layers : tuple[pdf_log.SoilLayer, ...]
        The soil descriptions of the log, in order of depth.
    pages : tuple[pdf_log.PageNote, ...]
        What became of each page of the file.
    note : str
        How the log was read, or why the file could not be.
    """

    record: int
    file_name: str
    efficiency: float | None
    tests: tuple[pdf_log.PdfTest, ...] = ()
    layers: tuple[pdf_log.SoilLayer, ...] = ()
    pages: tuple[pdf_log.PageNote, ...] = ()
    note: str = ""


def _missing(value: object) -> bool:
    """Say whether a value is missing: None, or a float that is not a number."""
    return value is None or (isinstance(value, float) and math.isnan(value))


def process_borehole(
    report: Path,
    borehole_id: int,
    efficiency_bounds: tuple[float, float],
    name: str | None = None,
    final_depth: float | None = None,
) -> PdfReport:
    """Process a borehole report to extract SPT values and soil types.

    Parameters
    ----------
    report : Path
        The path to the borehole report PDF.
    borehole_id : int
        The borehole ID to use instead of extracting from filename.
    efficiency_bounds : tuple[float, float]
        The smallest and the largest hammer efficiency, in per cent, taken
        as a real value.
    name : str or None
        The name of the borehole, if the record gives one: it tells the
        borehole's log from the others in a file that holds several.
    final_depth : float or None
        The depth at which the borehole ends, in metres, if the record
        gives it.

    Returns
    -------
    PdfReport
        The extracted SPT report.

    Raises
    ------
    PDFTextExtractionNotAllowed
        If text extraction is not permitted for the PDF.

    """
    text_objects = []
    lines = []
    with report.open("rb") as file:
        parser = _ParserOfUnendedObjects(file)
        document = PDFDocument(parser)

        if not document.is_extractable:
            # The message goes into the report of the pages, which others
            # read: it names the file, not where it lies on this machine.
            raise PDFTextExtractionNotAllowed(
                f"Text extraction not allowed in {report.name}",
            )

        rsrcmgr = PDFResourceManager()
        laparams = LAParams(detect_vertical=True)
        device = PDFPageAggregator(rsrcmgr, laparams=laparams)
        interpreter = PDFPageInterpreter(rsrcmgr, device)

        for page in PDFPage.create_pages(document):
            interpreter.process_page(page)
            layout = device.get_result()
            # The blocks of text of the page, each as a text object for the
            # search of the hammer efficiency and as lines for the log.
            blocks = list(_blocks(layout._objs))
            page_text_objects = sorted(
                (
                    TextObject(
                        y0=block.y0,
                        y1=block.y1,
                        x0=block.x0,
                        x1=block.x1,
                        text=block.get_text(),
                    )
                    for block in blocks
                ),
                key=lambda obj: (obj.y0, obj.x0),
            )
            text_objects.append(page_text_objects)
            lines.append(text_lines(blocks))

    return _analyze_text_objects(
        text_objects, lines, report, borehole_id, efficiency_bounds, name, final_depth
    )


# RATIO_RE allows a single optional space after the decimal point to catch cases like "89. 9%" from NZGD ID 215925
RATIO_RE = re.compile(r"(\d{1,3}(?:\.\s?\d+)?)\s*%")


def get_ratio_near(node: TextObject, page: list[TextObject]) -> float | None:
    """Extract the hammer's energy ratio from the given node or nearby.

    Parameters
    ----------
    node : TextObject
        The reference node.
    page : list[TextObject]
        The page of text objects to search.


    Returns
    -------
    Optional[float]
        The percentage nearest the node's label of a hammer efficiency (see
        :func:`geotech_extract.borehole.text.hammer_label`), or the first
        percentage in the label's row when the node has none. None if the
        node has no such label or no percentage is found.

    """
    label = hammer_label(node.text)
    if label is None:
        return None
    # The figure may hold a space, as "89. 9%" of NZGD ID 215925 does.
    if nearest := nearest_percentage(list(re.finditer(RATIO_RE, node.text)), label):
        return nearest[0]

    efficiency_nodes = [
        other for other in page if not (node.y1 < other.y0 or other.y1 < node.y0)
    ]
    for efficiency_node in efficiency_nodes:
        if efficiency := re.search(RATIO_RE, efficiency_node.text):
            # strip any spaces in the number to handle cases like "89. 9%" from NZGD ID 215925
            return float(efficiency.group(1).replace(" ", ""))

    return None


def _analyze_text_objects(
    text_objects: list[list[TextObject]],
    lines: list[list[pdf_log.TextLine]],
    report: Path,
    borehole_id: int,
    efficiency_bounds: tuple[float, float],
    name: str | None = None,
    final_depth: float | None = None,
) -> PdfReport:
    """Read a borehole's report from the text of the pages of one file.

    Parameters
    ----------
    text_objects : list[list[TextObject]]
        The blocks of text of each page: the hammer efficiency is looked
        for in them.
    lines : list[list[pdf_log.TextLine]]
        The lines of text of each page that read across the page: the log
        is read from them (see :func:`pdf_log.read_log`).
    report : Path
        The path to the borehole report.
    borehole_id : int
        The ID of the borehole.
    efficiency_bounds : tuple[float, float]
        The smallest and the largest hammer efficiency, in per cent, taken
        as a real value.
    name : str or None
        The name of the borehole, if the record gives one.
    final_depth : float or None
        The depth at which the borehole ends, in metres, if the record
        gives it.

    Returns
    -------
    PdfReport
        The report of the file: the SPT results and the soil descriptions
        of the borehole's log, its hammer efficiency (see
        :func:`_hammer_efficiency`), what became of each page and how the
        log was read. A file that gives none of these has a report without
        them (see :func:`gives_nothing`).

    """
    # The figure taken is the percentage nearest the label, or the first in
    # the label's row, so a log can give figures that are not the hammer's.
    # Only a label that is about the hammer counts, only a figure within the
    # bounds is kept, and a label that gives none does not undo one found
    # before it.
    figures = [
        [
            candidate
            for node in page
            if (candidate := get_ratio_near(node, page)) is not None
            and efficiency_bounds[0] <= candidate <= efficiency_bounds[1]
        ]
        for page in text_objects
    ]
    read = pdf_log.read_log(lines, name, final_depth)
    return _report_of(
        report, borehole_id, _hammer_efficiency(figures, read.pages), read
    )


def _hammer_efficiency(
    figures: Sequence[Sequence[float]], pages: Sequence[pdf_log.PageNote]
) -> float | None:
    """Choose the hammer efficiency of a file from the figures of its pages.

    A file that holds the logs of several boreholes may give a figure on
    the pages of each, and a figure on a page of no log (a cover, a summary,
    a page of notes) for the whole job. The record's log speaks for the
    record, and a page of no log may: in a file of several logs a page of
    no log may also be a page of another borehole's log on which nothing
    was read, so there its figures count only if they are all one.

    Parameters
    ----------
    figures : Sequence[Sequence[float]]
        The figures within bounds that each page gives, in the order they
        are met.
    pages : Sequence[pdf_log.PageNote]
        What became of each page: the log it belongs to, if any, and
        whether that log was taken.

    Returns
    -------
    float or None
        The last figure on the pages of the log that was taken; or, if they
        give none, the last figure on the pages of no log, which in a file
        of several logs count only if their figures are all one and the
        same. Where the log's own pages give different figures, one of them
        may be misread: the figure is read beside its label, and a block of
        text that overlaps the label's (a comment that gives a percentage)
        can give another. Then the last of the log's figures that the pages
        of no log that count give too is taken, else the last figure of
        those pages, else the last of the log's own. Never a figure of a
        page that the reader put in another log, and none for a file of
        several logs of which none was taken. None if no page that counts
        gives a figure.
    """
    logs = {page.log for page in pages if page.log is not None}
    if logs and not any(page.taken for page in pages):
        return None
    own = [
        figure for page, given in zip(pages, figures) if page.taken for figure in given
    ]
    of_no_log = [
        figure
        for page, given in zip(pages, figures)
        if page.log is None
        for figure in given
    ]
    if len(logs) > 1 and len(set(of_no_log)) > 1:
        # Pages of no log that disagree may be of other boreholes' logs, and
        # their figures of other hammers.
        of_no_log = []
    if len(set(own)) > 1:
        shared = [figure for figure in own if figure in of_no_log]
        chosen = shared or of_no_log or own
    else:
        chosen = own or of_no_log
    return chosen[-1] if chosen else None


def _report_of(
    report: Path,
    borehole_id: int,
    hammer_efficiency: float | None,
    read: pdf_log.LogReading,
) -> PdfReport:
    """Make the report of a PDF file from what was read of it.

    Parameters
    ----------
    report : Path
        The path of the file.
    borehole_id : int
        The ID of the borehole.
    hammer_efficiency : float or None
        The hammer efficiency found in the file, in per cent, if any.
    read : pdf_log.LogReading
        The log read from the pages of the file.

    Returns
    -------
    PdfReport
        The report of the file.

    """
    return PdfReport(
        record=borehole_id,
        file_name=report.name,
        efficiency=hammer_efficiency,
        tests=tuple(read.tests),
        layers=tuple(read.layers),
        pages=tuple(read.pages),
        note=read.note,
    )


def gives_nothing(report: PdfReport) -> bool:
    """Say whether the report of a PDF file holds nothing to store.

    Parameters
    ----------
    report : PdfReport
        The report of one file.

    Returns
    -------
    bool
        True if it has no SPT result, no soil description and no hammer
        efficiency: the file is not a log, or its logs could not be told
        apart (such a file gives no efficiency either, see
        :func:`_hammer_efficiency`). Such a report is kept for the report of
        the pages and is not stored. A file of no log that gives a hammer
        efficiency (a page of notes) gives something: its figure goes to the
        log of another file of the borehole that has none, or stands alone.
    """
    return not report.tests and not report.layers and _missing(report.efficiency)


def process_borehole_no_exceptions(
    borehole_file: tuple[int, Path, str | None, float | None],
    efficiency_bounds: tuple[float, float],
) -> PdfReport:
    """Process a borehole report while suppressing exceptions.

    Parameters
    ----------
    borehole_file : tuple[int, Path, str | None, float | None]
        The ID of the borehole, the path of the file, and the name and the
        final depth of the borehole where the record gives them.
    efficiency_bounds : tuple[float, float]
        The smallest and the largest hammer efficiency, in per cent, taken
        as a real value.

    Returns
    -------
    PdfReport
        The report of the file. If the file cannot be read, a report that
        gives nothing (see :func:`gives_nothing`), whose note says why, so
        that the file is in the report of the pages.

    """
    borehole_id, report, name, final_depth = borehole_file
    try:
        return process_borehole(
            report, borehole_id, efficiency_bounds, name, final_depth
        )
    except Exception as e:
        # The line printed names the record, not the file: a file's name can
        # hold a person's name or an address. An error of the system that
        # names a file writes it with escapes (a quote, a tab, a byte that is
        # not UTF-8), so only its own words are printed; another error's
        # words can give the file's path or its name.
        if isinstance(e, OSError) and e.filename is not None:
            printed = e.strerror or type(e).__name__
        else:
            printed = str(e).replace(str(report), "the file")
            printed = printed.replace(report.name, "the file")
        warnings.warn(
            f"record {borehole_id}: a PDF log could not be read ({printed}); the"
            " report of the pages, pdf_pages.csv, names the file"
        )
        # The note goes into the report of the pages, which others read:
        # an error that gives the path of the file is noted with its name.
        why = str(e).replace(str(report), report.name)
        return _report_of(
            report,
            borehole_id,
            None,
            pdf_log.LogReading([], [], [], f"the file could not be read: {why}"),
        )


def _without_repeated_rows(report: PdfReport) -> PdfReport:
    """Drop the rows of a report that repeat an earlier row of it.

    A log may print a reading twice, in its column and again in a summary.
    An SPT at one depth with one blow count is one test, refused if one of
    its rows says so, and a soil layer at one depth with one description is
    one layer.

    Parameters
    ----------
    report : PdfReport
        The report mined from one file.

    Returns
    -------
    PdfReport
        The report with each distinct SPT reading and each distinct soil
        layer once, in their first order. A reading is its depth and its
        blow count, a layer its top, its bottom and its soil types; depths
        are equal as numbers (``-0.0`` is ``0.0``) and missing values are
        alike. A test takes the refusal of the first of its printings that
        writes one at all (an empty one standing for none); a test without
        a depth or a count takes none.
    """
    refusals: dict[tuple[float, int], str] = {}
    for test in report.tests:
        if not _missing(test.refusal_as_written) and not _a_key_is_missing(test):
            refusals.setdefault((test.depth, test.blows), test.refusal_as_written)
    tests = [
        test._replace(
            refusal_as_written=None
            if _a_key_is_missing(test)
            else refusals.get((test.depth, test.blows))
        )
        for test in _each_once(report.tests, lambda test: (test.depth, test.blows))
    ]
    layers = _each_once(
        report.layers,
        lambda layer: (layer.top, layer.bottom, tuple(sorted(layer.soil_types))),
    )
    return dataclasses.replace(report, tests=tuple(tests), layers=tuple(layers))


def _a_key_is_missing(test: pdf_log.PdfTest) -> bool:
    """Say whether a test lacks its depth or its blow count."""
    return _missing(test.depth) or _missing(test.blows)


def _each_once[Row](
    rows: Iterable[Row], key: Callable[[Row], tuple[Any, ...]]
) -> list[Row]:
    """Keep the first of the rows that have one key.

    Parameters
    ----------
    rows : Iterable[Row]
        The rows, in their order.
    key : Callable[[Row], tuple[Any, ...]]
        What tells one row from another: rows whose keys are equal, their
        missing values alike (see :func:`_missing`), are one.

    Returns
    -------
    list[Row]
        The first row of each key, in their order.
    """
    seen: set[tuple[Any, ...]] = set()
    kept = []
    for row in rows:
        alike = tuple(None if _missing(value) else value for value in key(row))
        if alike not in seen:
            seen.add(alike)
            kept.append(row)
    return kept


def reports_to_store(
    reports: Iterable[PdfReport],
    final_depths: Mapping[int, float] | None = None,
) -> list[PdfReport]:
    """Choose the report to store for each borehole.

    A borehole has one report among the results. Storing the rows of all its
    files under it doubles the readings when the files are copies of one
    log, and mixes logs when they are versions of one log or logs of
    different boreholes. So one file supplies the report, and another file
    adds to it only when it is a further part of the same log: a log may be
    split over several files, each with its own range of depths.

    Parameters
    ----------
    reports : Iterable[PdfReport]
        The reports mined, one for each file.
    final_depths : Mapping[int, float] or None
        The depth at which each borehole ends, in metres, by borehole ID,
        for the boreholes that have one. A file whose depths start below
        the end of its borehole is not a part of its log.

    Returns
    -------
    list[PdfReport]
        One report for each borehole, in the order of the borehole IDs. It
        is the borehole's report with the most SPT readings, then with the
        most soil layers, then with the first file name, the numbers in the
        names read as numbers, each without its repeated rows (two files of
        one size may be two versions of a log, or the logs of two boreholes
        that one record names, so the one that comes first is taken). The
        borehole's other reports are then taken in the
        same order, and one is added to it if its depths lie above or below
        those of every report taken so far. A report put together from
        several files has the rows of its parts, part after part in the
        order of their depths, the other values of its first-chosen file,
        and all the file names as its source file. A report without a
        hammer efficiency takes that of another part, or of a file of the
        borehole that gives nothing else. The files left out that hold a
        reading or a soil layer the report does not are counted in a warning.
    """
    by_borehole: dict[int, list[PdfReport]] = {}
    for report in reports:
        by_borehole.setdefault(report.record, []).append(report)
    return [
        _one_report_whatever_happens(
            by_borehole[borehole_id], (final_depths or {}).get(borehole_id)
        )
        for borehole_id in sorted(by_borehole)
    ]


def _one_report_whatever_happens(
    reports: list[PdfReport], final_depth: float | None
) -> PdfReport:
    """Make the one report of a borehole, and never fail.

    The reports are written only after every file has been mined (over an
    hour for the whole source), so a fault in choosing among the files of
    one borehole must not stop the others.

    Parameters
    ----------
    reports : list[PdfReport]
        The reports of one borehole, one for each file. There is at least
        one.
    final_depth : float or None
        The depth at which the borehole ends, in metres, if it is known.

    Returns
    -------
    PdfReport
        What :func:`_one_report` gives; if that fails, the report with the
        most SPT readings as it was mined, with a warning.
    """
    try:
        return _one_report(list(map(_without_repeated_rows, reports)), final_depth)
    except Exception as error:
        largest = max(reports, key=lambda report: len(report.tests))
        warnings.warn(
            f"Could not choose among the PDF files of borehole "
            f"{largest.record}; its largest report is kept: {error}"
        )
        return largest


# A part of a log may start this far below the depth at which the index
# says its borehole ends: final depths are rounded, and the depth of a soil
# layer is read from its place on the page.
_PART_MAY_START_BELOW_THE_END_BY_M = 0.5


def _one_report(reports: list[PdfReport], final_depth: float | None) -> PdfReport:
    """Make the one report of a borehole from the reports of its files.

    Parameters
    ----------
    reports : list[PdfReport]
        The reports of one borehole, one for each file, without repeated
        rows. There is at least one.
    final_depth : float or None
        The depth at which the borehole ends, in metres, if it is known.

    Returns
    -------
    PdfReport
        The largest report, with the reports that are further parts of the
        same log added to it (see :func:`reports_to_store`): those whose
        depths are apart from the depths of every part already taken, and
        do not start below the end of the borehole. If the parts cannot be
        joined, the largest report alone, with a warning.
    """
    largest_first = sorted(
        reports,
        key=lambda report: (
            -len(report.tests),
            -len(report.layers),
            _in_the_order_of_names(report.file_name),
        ),
    )
    first = largest_first[0]
    depths_of_first = _depth_range(first)
    parts = [] if depths_of_first is None else [(depths_of_first, first)]
    ends_at = (
        final_depth + _PART_MAY_START_BELOW_THE_END_BY_M
        if final_depth is not None and final_depth > 0
        else float("inf")
    )
    for report in largest_first[1:] if parts else []:
        depths = _depth_range(report)
        if (
            depths is not None
            and depths[0] <= ends_at
            and all(_apart(depths, taken) for taken, _ in parts)
        ):
            parts.append((depths, report))
    stored, members = first, [first]
    if len(parts) > 1:
        in_depth_order = [
            report for _depths, report in sorted(parts, key=lambda p: p[0])
        ]
        try:
            stored = _without_repeated_rows(_joined(first, in_depth_order))
            members = in_depth_order
        except Exception as error:
            # The reports are written only after every file has been mined,
            # so a borehole that cannot be put together must not stop the
            # others.
            warnings.warn(
                f"Could not put together the parts of the log of borehole "
                f"{first.record}; its largest part is kept: {error}"
            )
    if _missing(stored.efficiency):
        stored = _with_the_efficiency_of_another_file(stored, members, largest_first)
    used = set(stored.file_name.split("; "))
    # The files left out that hold rows of their own are counted. The warning
    # goes to the screen and the log: a file's name can hold a person's name
    # or an address, so it names none.
    left_out = [
        report
        for report in largest_first
        if report.file_name not in used and _rows(report) - _rows(stored)
    ]
    if left_out:
        warnings.warn(
            f"record {first.record}: PDF logs of the record that are not stored, "
            "though each holds readings or soil layers that its stored report "
            f"does not: {len(left_out)}; the report of the pages, pdf_pages.csv, "
            "names its PDF files"
        )
    return stored


def _in_the_order_of_names(name: str) -> tuple[tuple[str | int, ...], str]:
    """Give the key that puts file names in order, their numbers read as numbers.

    NZGD names many files by the number the old site gave each document,
    and the old site put the documents of a record in the order of those
    numbers: ``RC_9_58079.pdf`` came before ``RC_9_301833.pdf``, though it
    comes after it letter by letter.

    Parameters
    ----------
    name : str
        The name of a file.

    Returns
    -------
    tuple[tuple[str | int, ...], str]
        The runs of the name, each run of digits as its number, then the
        name itself, so that names whose numbers are equal ("Rep1" and
        "Rep01") still have one order.
    """
    runs = re.split(r"(\d+)", name)
    return (
        tuple(int(run) if place % 2 else run for place, run in enumerate(runs)),
        name,
    )


def _with_the_efficiency_of_another_file(
    stored: PdfReport, members: list[PdfReport], reports: list[PdfReport]
) -> PdfReport:
    """Give a report the hammer efficiency that another file of its borehole has.

    Parameters
    ----------
    stored : PdfReport
        The report of a borehole, without a hammer efficiency.
    members : list[PdfReport]
        The reports of the files it is put together from.
    reports : list[PdfReport]
        The reports of all the files of the borehole, the largest first.

    Returns
    -------
    PdfReport
        The report with the efficiency of the first of its parts that has
        one; or else of the first file of the borehole that gives nothing
        but an efficiency (a page of notes to the log), whose name is then
        added to the source file. Unchanged if neither has one.
    """
    for member in members:
        if not _missing(member.efficiency):
            return dataclasses.replace(stored, efficiency=member.efficiency)
    for report in reports:
        if not _missing(report.efficiency) and not any(_size(report)):
            names = {*stored.file_name.split("; "), report.file_name}
            return dataclasses.replace(
                stored,
                efficiency=report.efficiency,
                file_name="; ".join(sorted(names)),
            )
    return stored


def _rows(report: PdfReport) -> set[tuple[Any, ...]]:
    """List what a report holds, to compare it with another report.

    Parameters
    ----------
    report : PdfReport
        A report.

    Returns
    -------
    set[tuple[Any, ...]]
        Its SPT readings, each as its depth and blow count, and its soil
        layers, each as its top depth to the nearest 0.1 m and its soil
        types: the depth of a layer is read from its place on the page, so
        two copies of a log can differ in it by a little.
    """
    return {
        ("spt", float(test.depth), float(test.blows))
        for test in report.tests
        if not _a_key_is_missing(test)
    } | {
        ("soil", round(float(layer.top), 1), tuple(sorted(map(str, layer.soil_types))))
        for layer in report.layers
        if not _missing(layer.top)
    }


def _joined(first: PdfReport, in_depth_order: list[PdfReport]) -> PdfReport:
    """Join the parts of a log into one report.

    Parameters
    ----------
    first : PdfReport
        The part whose other values (the hammer efficiency among them) the
        report takes.
    in_depth_order : list[PdfReport]
        All the parts, ``first`` among them, in the order of their depths.

    Returns
    -------
    PdfReport
        A report with the rows of the parts in that order, and all their
        file names as its source file.
    """
    return dataclasses.replace(
        first,
        file_name="; ".join(sorted(part.file_name for part in in_depth_order)),
        tests=tuple(test for part in in_depth_order for test in part.tests),
        layers=tuple(layer for part in in_depth_order for layer in part.layers),
    )


# The depth of a soil layer is read from its place on the page, so the last
# layer of one page of a log and the first of the next can cross by a few
# centimetres. Of all the pairs of files of one borehole in the source data,
# the parts of split logs cross by 0.04 m at most; the next smallest overlap,
# 0.93 m, is of two versions of a log.
_PARTS_MAY_CROSS_BY_M = 0.1


def _apart(depths: tuple[float, float], other: tuple[float, float]) -> bool:
    """Say whether two ranges of depths belong to different parts of a log.

    Parameters
    ----------
    depths : tuple[float, float]
        The least and the greatest depth of one report.
    other : tuple[float, float]
        The least and the greatest depth of another.

    Returns
    -------
    bool
        True if one range lies above the other or below it, crossing it by
        no more than a few centimetres. False if they overlap further, or
        one lies within the other.
    """
    above = depths[0] < other[0] and depths[1] <= other[0] + _PARTS_MAY_CROSS_BY_M
    below = depths[1] > other[1] and depths[0] >= other[1] - _PARTS_MAY_CROSS_BY_M
    return above or below


def _depth_range(report: PdfReport) -> tuple[float, float] | None:
    """Find the range of depths a report covers.

    Parameters
    ----------
    report : PdfReport
        A report.

    Returns
    -------
    tuple[float, float] or None
        The least and the greatest of the depths of its SPT readings and of
        the tops of its soil layers; None if it has no depth.
    """
    depths = [
        float(depth)
        for depth in (
            *(test.depth for test in report.tests),
            *(layer.top for layer in report.layers),
        )
        if not _missing(depth)
    ]
    return (min(depths), max(depths)) if depths else None


def _size(report: PdfReport) -> tuple[int, int]:
    """Say how much a report holds.

    Parameters
    ----------
    report : PdfReport
        A report.

    Returns
    -------
    tuple[int, int]
        Its number of SPT readings, then its number of soil layers.
    """
    return len(report.tests), len(report.layers)


def _mine_files(
    file_tuples: Sequence[tuple[int, Path]],
    efficiency_bounds: tuple[float, float],
    names: Mapping[int, str],
    final_depths: Mapping[int, float],
    workers: int | None = None,
) -> list[PdfReport]:
    """Mine PDF files in worker processes.

    Parameters
    ----------
    file_tuples : Sequence[tuple[int, Path]]
        Tuples of borehole ID and path to a borehole log PDF file.
    efficiency_bounds : tuple[float, float]
        The smallest and the largest hammer efficiency, in per cent, taken
        as a real value.
    names : Mapping[int, str]
        The name of each borehole, by borehole ID, for those that have one.
    final_depths : Mapping[int, float]
        The depth at which each borehole ends, in metres, by borehole ID,
        for those that have one.
    workers : int or None, optional
        The number of worker processes; None for one for each processor.

    Returns
    -------
    list[PdfReport]
        The report of each file, in the order given; one that could not be
        read has a report that gives nothing.
    """
    if not file_tuples:
        return []
    tasks = [
        (borehole_id, path, names.get(borehole_id), final_depths.get(borehole_id))
        for borehole_id, path in file_tuples
    ]
    with imap_with_progress(
        functools.partial(
            process_borehole_no_exceptions, efficiency_bounds=efficiency_bounds
        ),
        tasks,
        processes=os.cpu_count() if workers is None else workers,
        stage="spt (PDF logs)",
    ) as mined:
        return list(mined)


def _result_of(report: PdfReport) -> results.Report:
    """Give the report of a borehole as its result holds it.

    Parameters
    ----------
    report : PdfReport
        The report stored for the borehole.

    Returns
    -------
    results.Report
        Its record, file name and hammer efficiency; each test with its
        depth and its count as text, or, where the log says the test was
        refused, the count as the log writes it and the result
        ``results.REFUSED``; every layer, with its known soil types (see
        :func:`geotech_extract.borehole.results.known_soil_types`). Each
        value read as a number or as text (see
        :func:`geotech_extract.borehole.results.number` and
        :func:`geotech_extract.borehole.results.text`).
    """
    tests = []
    for test in report.tests:
        refused = results.text(test.refusal_as_written)
        tests.append(
            results.SptTest(
                depth_m=results.number(test.depth),
                main=results.text(test.blows) if refused is None else refused,
                reported=None if refused is None else results.REFUSED,
            )
        )
    return results.Report(
        record=int(report.record),
        kind="PDF",
        source_file=report.file_name,
        hammer_efficiency_percent=results.number(report.efficiency),
        measured_gwl_m=None,
        borehole_diameter_mm=None,
        casing_diameter_mm=None,
        tests=tuple(tests),
        soil_layers=tuple(
            results.SoilLayer(
                top_depth_m=results.number(layer.top),
                bottom_depth_m=results.number(layer.bottom),
                soil_types=results.known_soil_types(layer.soil_types),
            )
            for layer in report.layers
        ),
    )


PAGES_REPORT_COLUMNS = (
    "nzgd_id",
    "file",
    "in_the_report",
    "page",
    "depth_labels",
    "shallowest_label_m",
    "deepest_label_m",
    "log",
    "taken",
    "spt_results",
    "soil_descriptions",
    "left_out",
    "below_the_end",
    "note",
)


def write_pages_report(
    path: Path, mined: Iterable[PdfReport], stored: Iterable[PdfReport]
) -> None:
    """Write what became of each page of each PDF file that was mined.

    Parameters
    ----------
    path : Path
        The CSV file to write. Its parent folder is created.
    mined : Iterable[PdfReport]
        The report of each file that was mined.
    stored : Iterable[PdfReport]
        The report stored for each borehole.

    Notes
    -----
    One row for each page that has a depth scale, and one row without a
    page for a file none of whose pages has one. ``in_the_report`` says
    whether the file is one the borehole's stored report is made from;
    ``log`` numbers the logs of a file and ``taken`` says whether the page
    is of the log that was read; ``left_out`` counts the SPT results and
    soil descriptions outside the depth scale of the page;
    ``below_the_end`` counts those within it that stand more than a metre
    below the depth at which the record says the borehole ends (they are
    kept; empty where the record gives no depth); ``note`` says which log
    was taken and how the depths of the tests were settled.
    """
    in_the_report = {
        (report.record, name)
        for report in stored
        for name in report.file_name.split("; ")
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with writing_text(path) as stream:
        writer = csv.writer(stream)
        writer.writerow(PAGES_REPORT_COLUMNS)
        for report in sorted(
            mined, key=lambda report: (report.record, report.file_name)
        ):
            file = (
                report.record,
                report.file_name,
                (report.record, report.file_name) in in_the_report,
            )
            with_a_scale = [page for page in report.pages if page.labels]
            if not with_a_scale:
                writer.writerow([*file, *[""] * 10, report.note])
            for page in with_a_scale:
                writer.writerow(
                    [
                        *file,
                        page.number,
                        page.labels,
                        page.shallowest,
                        page.deepest,
                        "" if page.log is None else page.log,
                        page.taken,
                        page.tests,
                        page.layers,
                        page.left_out,
                        "" if page.below_the_end is None else page.below_the_end,
                        report.note,
                    ]
                )


def mine_borehole_log(
    input_file_tuples: Sequence[tuple[int, Path]],
    results_dir: Path,
    parameters: BoreholeParameters,
    final_depths: Mapping[int, float] | None = None,
    names: Mapping[int, str] | None = None,
    pages_report_path: Path | None = None,
    workers: int | None = None,
) -> None:
    """Extract and consolidate borehole log data from a directory of reports.

    Parameters
    ----------
    input_file_tuples : Sequence[tuple[int, Path]]
        Tuples of borehole ID and path to the borehole log PDF files. Of the
        files of one borehole, one supplies its report (see
        :func:`reports_to_store`).
    results_dir : Path
        The folder of the results of the stage, where each report is
        written to a file of its own (see
        :func:`geotech_extract.borehole.results.write`).
    parameters : BoreholeParameters
        The borehole mining parameters; their hammer efficiency bounds are
        used.
    final_depths : Mapping[int, float] or None
        The depth at which each borehole ends, in metres, by borehole ID,
        for the boreholes that have one (see :func:`reports_to_store` and
        :func:`pdf_log.read_log`).
    names : Mapping[int, str] or None
        The name of each borehole, by borehole ID, for the boreholes that
        have one (see :func:`pdf_log.read_log`).
    pages_report_path : Path or None
        Where to write what became of each page of each file (see
        :func:`write_pages_report`); None for no report.
    workers : int or None
        The number of worker processes; None for one for each processor.

    """
    bounds = parameters.hammer_efficiency_bounds_percent
    mined = _mine_files(
        input_file_tuples, bounds, names or {}, final_depths or {}, workers
    )
    reports = reports_to_store(
        [report for report in mined if not gives_nothing(report)], final_depths
    )
    for report in reports:
        results.write(_result_of(report), results_dir)
    if pages_report_path is not None:
        write_pages_report(pages_report_path, mined, reports)
