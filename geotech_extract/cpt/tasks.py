import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import xlrd

from geotech_extract import constants
from geotech_extract.cpt import (
    errors,
)


def get_xls_sheet_names(
    file_path: Path,
) -> tuple[list[str], constants.ExcelEngine]:
    """Get the sheet names from an Excel file and determine the engine used to read the file.

    This function attempts to read the sheet names from an Excel file using the xlrd and openpyxl engines.
    If the file is not a valid .xls or .xlsx file, it raises a FileProcessingError.

    Parameters
    ----------
    file_path : Path
        The path to the Excel file.

    Returns
    -------
    tuple[list[str], str]
        A tuple containing a list of sheet names and the engine used to read the file.

    Raises
    ------
    FileProcessingError
        If the file is not a valid .xls or .xlsx file.

    """
    if file_path.suffix.lower() == ".xls":
        engine = constants.ExcelEngine.xlrd
    else:
        engine = constants.ExcelEngine.openpyxl

    # Some .xls files are actually xlsx files and need to be opened with openpyxl.
    try:
        with pd.ExcelFile(file_path, engine=engine) as xf:
            sheet_names = xf.sheet_names
        return sheet_names, engine

    except (xlrd.biffh.XLRDError, TypeError):
        if engine == constants.ExcelEngine.xlrd:
            other_engine = constants.ExcelEngine.openpyxl
        else:
            other_engine = constants.ExcelEngine.xlrd

        engine = other_engine
        try:
            with pd.ExcelFile(file_path, engine=engine) as xf:
                sheet_names = xf.sheet_names
        except:
            error_message = (
                f"invalid_excel_file - file {file_path.name} is not a "
                "valid xls or xlsx file"
            )
            raise errors.InvalidExcelFileError(error_message)

        return sheet_names, engine

    except zipfile.BadZipFile:
        error_message = (
            f"invalid_excel_file - file {file_path.name} is not a "
            "valid xls or xlsx file"
        )
        raise errors.InvalidExcelFileError(error_message)

    except xlrd.compdoc.CompDocError:
        error_message = (
            f"invalid_excel_file - file {file_path.name} has MSAT extension corruption"
        )
        raise errors.InvalidExcelFileError(error_message)


# Remove delimiter characters that are between quote characters before splitting
def remove_delimiters_between_quotes(text: str, delimiter: str) -> str:
    """Remove delimiter characters that are between quote characters using regex.

    This function processes text to remove specified delimiter characters that occur
    within quoted strings (both single and double quotes) while preserving the
    quoted strings and their quote characters. Text outside of quotes remains
    unchanged. This is useful for preprocessing delimited text files where
    delimiter characters within quoted fields should not be treated as field
    separators.

    Parameters
    ----------
    text : str
        The input text string to process. May contain quoted and unquoted sections.
    delimiter : str
        The delimiter character(s) to remove from within quoted strings. Can be
        a single character (e.g., ',', ';') or multiple characters (e.g., ', ').

    Returns
    -------
    str
        The processed text with delimiter characters removed from within quoted
        strings. Quote characters and text outside quotes are preserved unchanged.

    """
    # Pattern to match content within quotes (both single and double)
    # This pattern captures quoted strings and preserves them
    quote_pattern = r'("[^"]*"|\'[^\']*\')'

    # Split text into quoted and unquoted parts
    parts = re.split(quote_pattern, text)

    result_parts = []
    for i, part in enumerate(parts):
        # Even indices are unquoted text, odd indices are quoted text
        if i % 2 == 0:
            # Keep unquoted parts as is
            result_parts.append(part)
        # For quoted parts, remove delimiters inside but keep the quotes
        elif part.startswith('"') and part.endswith('"'):
            inner_content = part[1:-1].replace(delimiter, "")
            result_parts.append(f'"{inner_content}"')
        elif part.startswith("'") and part.endswith("'"):
            inner_content = part[1:-1].replace(delimiter, "")
            result_parts.append(f"'{inner_content}'")
        else:
            result_parts.append(part)

    return "".join(result_parts)


def get_csv_or_txt_split_readlines(
    file_path: Path,
    encoding: str,
    delimiter: str,
) -> list[list[str | float]]:
    """Load a CSV or TXT file as a list of lists of strings.

    Each list represents a line in the file. Each item in the
    list represents a cell in the line.

    Parameters
    ----------
    file_path : Path
        The path to the file to be read.
    encoding : str
        The encoding to use when reading the file.
    delimiter : str
        The delimiter to use when reading the file.

    Returns
    -------
    list[list[str]]
        A list of lists containing strings. Each list represents a line in the file. Each item in the list represents a cell in
        the line.

    Raises
    ------
    FileProcessingError
        If the file contains only one line.

    """
    with open(file_path, encoding=encoding) as file:
        lines = file.readlines()

    ## If the delimiter is white space (r"\s+"), special handling is required for cases such as CPT_59209,
    ## which does not give a unit for Depth, so has an empty cell at the start of its second header row, as shown below:
    ## Depth    qc   fs    u2
    ##         [MPa] [MPa] [MPa]
    ## If no special consideration is taken, the [MPa] unit will be associated with the Depth column.
    if delimiter == r"\s+":
        for line_index in range(len(lines)):
            line_string = lines[line_index]
            line_string_white_space_stripped = line_string.strip(" ")
            ## Skip blank lines
            if line_string_white_space_stripped != "\n":
                ## Regex expression to match white space (\s+) at the start of the line (^)
                if re.match(r"^\s+", line_string):
                    lines[line_index] = "placeholder" + line_string

    # Apply delimiter removal to each line before splitting
    processed_lines = [
        remove_delimiters_between_quotes(line, delimiter) for line in lines
    ]

    # Split the processed lines and clean up
    split_lines = [re.split(delimiter, line) for line in processed_lines]

    # Strip newlines and replace empty strings with NaN
    cleaned_lines = [
        [cell.strip("\n\r") if cell.strip("\n\r") != "" else np.nan for cell in line]
        for line in split_lines
    ]

    return cleaned_lines
