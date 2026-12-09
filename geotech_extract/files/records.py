"""The records of the record index, as the stages and the build read them."""

from pathlib import Path

import pandas as pd

DILATOMETER = "DMT"
"""The type the source gives a record of a flat dilatometer test."""


def read_index(
    path: Path, *, empty_only: bool, in_chunks: bool = False
) -> pd.DataFrame:
    """Read the record index.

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

    Returns
    -------
    pd.DataFrame
        Its rows.
    """
    if empty_only:
        return pd.read_csv(
            path, low_memory=in_chunks, keep_default_na=False, na_values=[""]
        )
    return pd.read_csv(path, low_memory=in_chunks)
