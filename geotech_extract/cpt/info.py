import re
from pathlib import Path

import numpy as np
import pandas as pd

from geotech_extract import constants
from geotech_extract.cpt import data_structures


def count_num_str_float(
    extracted_data_df: pd.DataFrame,
) -> data_structures.NumStrAndFloat:
    """Get info about the types of data in the DataFrame.

    Parameters
    ----------
    extracted_data_df : pd.DataFrame
        The DataFrame containing the data.

    Returns
    -------
    NumStrAndFloat
        An object containing information about the type of data in the DataFrame.


    """
    df_for_counting_num_of_str = extracted_data_df.map(
        lambda x: 1.0 if isinstance(x, str) else 0,
    )

    df_nan_to_str = extracted_data_df.infer_objects(copy=False).fillna("nan")
    df_for_counting_num_of_num = df_nan_to_str.map(
        lambda x: 1.0 if isinstance(x, int | float) else 0,
    )

    return data_structures.NumStrAndFloat(
        num_numerical_values_per_row=df_for_counting_num_of_num.sum(axis=1),
        num_numerical_values_per_col=df_for_counting_num_of_num.sum(axis=0),
        numerical_surplus_per_row=df_for_counting_num_of_num.sum(axis=1)
        - df_for_counting_num_of_str.sum(axis=1),
        numerical_surplus_per_col=df_for_counting_num_of_num.sum(axis=0)
        - df_for_counting_num_of_str.sum(axis=0),
        num_numerical_values=df_for_counting_num_of_num.sum().sum(),
    )


def find_encoding(file_path: Path) -> str | None:
    """Determine the encoding of a text file.

    This function attempts to open the file using several possible encodings.
    If the file can be opened without a UnicodeDecodeError, the encoding is returned.

    Parameters
    ----------
    file_path : Path
        The path to the text file whose encoding is to be determined.

    Returns
    -------
    str | None
        The encoding that successfully opens the file without errors or
        None if no encoding works.

    """
    for encoding in constants.ENCODINGS_TO_TRY:
        try:
            # open the text file
            with file_path.open(encoding=encoding) as file:
                # Check that the file can be read with this encoding
                _ = file.readlines()
            return encoding
        except UnicodeDecodeError:
            continue
    return None


def determine_delimiter(file_path: Path, file_encoding: str) -> str:
    r"""Determine the delimiter used in a text file.

    This function reads the content of a text file and counts the occurrences of
    each possible delimiter. It returns the delimiter that appears most frequently in
    the file.

    Parameters
    ----------
    file_path : Path
        The path to the text file.
    file_encoding : str
        The encoding needed to read the file.
    possible_delimiters : list[str], optional
        A list of possible delimiters to check for in the file (excluding white space r"\\s+"). Default is [r",", r";", r"\t"].

    Returns
    -------
    str
        The delimiter that appears most frequently in the file.

    Raises
    ------
    ValueError
        If no delimiter is found in the file.

    """
    possible_delimiters = [r",", r";", r"\t"]

    # Open the file and read its content using the specified encoding
    with Path.open(file_path, encoding=file_encoding) as file:
        content = file.read()

    # Count the occurrences of each possible delimiter in the file content
    num_delimiters = [len(re.findall(delim, content)) for delim in possible_delimiters]

    num_white_space_delimiters = len(re.findall(r"\s+", content)) - len(
        re.findall(r"\t", content),
    )
    # Add white space delimiter at this point to not interfere with the previous count
    possible_delimiters.append(r"\s+")
    num_delimiters.append(num_white_space_delimiters)
    num_delimiters = np.array(num_delimiters)

    # Raise an error if no delimiter is found in the file.
    if np.sum(num_delimiters) == 0:
        error_message = (
            f"no_delimiter_found - Unable to find a delimiter in file {file_path.name}"
        )
        raise ValueError(error_message)

    # Return the delimiter that appears most frequently
    return possible_delimiters[np.argmax(num_delimiters)]
