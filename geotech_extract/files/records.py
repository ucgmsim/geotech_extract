"""The records of the record index, as the stages and the build read them.

:func:`read_index` reads the record index, ``results/record_index.csv.gz``.
Each stage of ``gex extract`` calls it, and so do ``gex index`` (to compare
with the index it replaces), ``gex build-db`` and ``gex summary``.

Be careful: the build and the summary read only an empty cell as missing, so
that an investigation named "NA" keeps its name; the stages read pandas'
words for a missing value as missing too. ``tests/files/test_records.py``
pins both. A damaged index is refused in one line that ends with
:data:`MADE_AGAIN`, but in ``gex index``, which replaces the index and says
its own words (``tests/test_end_to_end.py``).
"""

from collections.abc import Hashable
from pathlib import Path
from typing import Any

import pandas as pd

from geotech_extract.inputs import refusing_a_damaged_file

DILATOMETER = "DMT"
"""The type the source gives a record of a flat dilatometer test."""

NAMES_AS_TEXT = ("Type", "TypeDisplay", "InvestigationId")
"""The columns of the index that are read as text, as they are written: the
type of each record and the name of its investigation, which the stages use
as names. pandas, left to guess, reads a column as numbers when each of its
cells looks like one. So a name such as ``01`` or ``1.50`` would be read as
the number 1 or 1.5 from an index of a few records, and as the text ``01``
from the whole index, where other names are words. A cell that holds a word
for a missing value, such as ``N/A``, is still read as missing: in the catalog
of December 2026, 8 of 220,899 records have an investigation name that is
``N/A`` or ``NA``, each a placeholder for "no name"."""

MADE_AGAIN = (
    "Move it out of the folder results, then run `gex index` again, which "
    "writes it anew. Then run the step that refused again. You need "
    "`gex extract` only if a step then asks for it."
)
"""What to do with a damaged record index, as the steps after ``gex index``
say it. ``gex index`` reads the index it replaces, so it refuses a damaged
one too, in words of its own: once that is moved away, it writes the index
anew from the catalog and the location assignments, and the same inputs
give the same bytes. So the results of ``gex extract`` still hold, and the
steps after it go on. Where the catalog changed in the meantime,
``gex build-db`` and ``gex summary`` refuse the new index, and their words
name ``gex extract`` (``tests/test_end_to_end.py``)."""


def read_index(
    path: Path,
    *,
    empty_only: bool,
    in_chunks: bool = False,
    what_to_do: str = MADE_AGAIN,
) -> pd.DataFrame:
    """Read the record index.

    The columns of :data:`NAMES_AS_TEXT` are read as text; pandas guesses
    the type of each other column from its cells.

    Parameters
    ----------
    path : Path
        The record index.
    empty_only : bool
        True if only an empty cell is missing, so that an investigation
        named "NA" keeps its name: as a build reads the index. False if a
        cell that holds one of pandas' words for a missing value ("NA",
        "N/A", "None", "null" and the others) is missing too: as the
        extraction stages read it.
    in_chunks : bool, optional
        True to read the file in chunks, as the CPT stage does: the type of
        a column is then guessed chunk by chunk, and pandas warns where the
        guesses differ. The file is read whole if not given.
    what_to_do : str, optional
        What the line of a damaged index says to do: :data:`MADE_AGAIN` if
        not given. ``gex index`` gives its own.

    Returns
    -------
    pd.DataFrame
        Its rows.

    Raises
    ------
    InputError
        If the index is empty or damaged
        (:func:`~geotech_extract.inputs.refusing_a_damaged_file`).
    """
    as_text: dict[Hashable, Any] = dict.fromkeys(NAMES_AS_TEXT, str)
    with refusing_a_damaged_file(path, what_to_do):
        if empty_only:
            return pd.read_csv(
                path,
                dtype=as_text,
                low_memory=in_chunks,
                keep_default_na=False,
                na_values=[""],
            )
        return pd.read_csv(path, dtype=as_text, low_memory=in_chunks)
