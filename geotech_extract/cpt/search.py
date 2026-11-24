import pandas as pd

from geotech_extract import constants
from geotech_extract.cpt import data_structures
from geotech_extract.parameters import CptParameters


def find_cell_with_exact_match_in_line(
    line: list[str] | pd.Series | pd.Index,
    search_character: str,
) -> data_structures.SearchForColResults | None:
    """Find the first index in a delimited line that exactly matches a given character.

    This function iterates through a list of cells and returns the index of the first
    cell that exactly matches the specified character, ignoring case.

    Parameters
    ----------
    line : list[str] | pd.Series | pd.Index
        The line of cells to search through.
    search_character : str
        The character to match exactly.

    Returns
    -------
    int
        The first index in the delimited line that exactly matches a given character,
        or None if no match is found.

    """
    for i, cell_content in enumerate(line):
        if isinstance(cell_content, str) and cell_content.lower() == search_character:
            return data_structures.SearchForColResults(
                i,
                search_character,
                cell_content,
            )

    return None


def find_cells_in_line_that_contains_string(
    line: list[str] | pd.Series | pd.Index,
    search_string: str,
) -> list[data_structures.SearchForColResults]:
    """Find the indices in a delimited line that contain the search search_string.

    This function iterates through a list of cells and returns the indices of all cells
    that contain the specified search_string, ignoring case.

    Parameters
    ----------
    line : list[str] | pd.Series | pd.Index
        The line of cells to search through.
    search_string : str
        The search_string to search for within the cells.

    Returns
    -------
    list[data_structures.SearchForColResults]
        A list of indices of cells that contain the given search_string.

    """
    searches_results_to_return = []
    for i, cell_content in enumerate(line):
        if isinstance(cell_content, str) and search_string in cell_content.lower():
            searches_results_to_return.append(
                data_structures.SearchForColResults(i, search_string, cell_content),
            )
    return searches_results_to_return


def find_all_matching_cells_in_line(
    line: list[str | float] | pd.Series | pd.Index,
    characters: tuple[str],
    substrings: tuple[str],
) -> list[data_structures.SearchForColResults]:
    """Search for cells in a line that match given characters or substrings.

    This function searches through the cells in a line and finds the indices of cells
    that either exactly match any of the given characters or contain any of the given
    substrings.

    Parameters
    ----------
    line : list[str] | pd.Series | pd.Index
        The line of cells to search through.
    characters : list[str]
        A list of characters to match exactly against cell contents.
    substrings : list[str]
        A list of substrings to search for within cell contents.

    Returns
    -------
    list[data_structures.SearchForColResults]
        A list of search results containing information about matching cells,
        sorted by column index position.

    """
    # Get exact matches
    char_matches = [
        find_cell_with_exact_match_in_line(line, char) for char in characters
    ]

    # Get substring matches
    substring_matches = [
        match
        for substring in substrings
        for match in find_cells_in_line_that_contains_string(line, substring)
    ]

    # Combine, filter None values, and sort by position
    return sorted(
        {match for match in char_matches + substring_matches if match is not None},
        key=lambda x: x.col_index_in_line,
    )


def remove_repeated_finds_of_same_column_per_param(
    search_results: list[data_structures.SearchForColResults],
) -> list[data_structures.SearchForColResults]:
    """Remove repeated finds of the same column from search results.

    This function takes a list of SearchForColResults and removes any repeated finds
    of the same column, keeping only the first occurrence. For example, often the
    "depth" search term and the "h " search term will both match the same
    "Depth" column, so this function will only keep one.

    Parameters
    ----------
    search_results : list[data_structures.SearchForColResults]
        The list of search results to filter.

    Returns
    -------
    list[data_structures.SearchForColResults]
        A filtered list with repeated finds removed.

    """
    seen_indices = set()
    filtered_results = []
    for result in search_results:
        if result.col_index_in_line not in seen_indices:
            seen_indices.add(result.col_index_in_line)
            filtered_results.append(result)
    return filtered_results


def remove_col_name_false_positives(
    search_results_for_col: list[data_structures.SearchForColResults],
    column_index: int,
) -> list[data_structures.SearchForColResults]:
    """Remove false positives from column name search results.

    This function takes a list of SearchForColResults and removes any results that
    match with known false positives in `constants.header_search_negating_terms`.

    Parameters
    ----------
    search_results_for_col : list[data_structures.SearchForColResults]
        The list of search results for the specific column.
    column_index : int
        The index of the column being processed.
         - depth is 0, qc is 1, fs is 2, and u is 3.

    Returns
    -------
    list[data_structures.SearchForColResults]
        A filtered list with false positives removed.

    """
    header_search_negating_terms = constants.header_search_false_positives[column_index]

    # Each name is judged on its own. (A flag that was set once and never
    # cleared used to reject every name after the first false positive, so
    # "Depth" was lost when "Target depth" stood to its left.)
    return [
        term_search_result
        for term_search_result in search_results_for_col
        if not any(
            negating_term in term_search_result.matched_string.lower()
            for negating_term in header_search_negating_terms
        )
    ]


def search_line_for_all_needed_cells(
    line: list[str | float] | pd.Series | pd.Index,
    parameters: CptParameters,
) -> data_structures.AllCPTColsSearchResults:
    """Search an iterable line for all needed CPT column headers.

    This function searches through the cells in a line and identifies cells that
    match patterns for the four required CPT columns: depth, qc (cone resistance),
    fs (sleeve friction), and u (pore pressure). It returns detailed information
    about all matching cells for each column type.

    Parameters
    ----------
    line : list[str | float] | pd.Series | pd.Index
        The line of cells to search through.
    parameters : CptParameters
        The CPT extraction parameters; their search patterns are used.

    Returns
    -------
    data_structures.AllCPTColsSearchResults
        A named tuple containing search results for each of the four CPT columns.
        Each column result is a list of SearchForColResults objects, where each
        SearchForColResults contains the column index, search term used, and the
        actual matched string from the line. A column for which nothing in the
        line matches has an empty list.

    Notes
    -----
    The function searches for exact character matches and substring matches based
    on the search patterns of `parameters` for each column type.
    All matching cells are returned, not just the first match, allowing the caller
    to choose the most appropriate column if multiple candidates exist.

    """
    characters1 = tuple(parameters.search_patterns["depth"]["characters"])
    substrings1 = tuple(parameters.search_patterns["depth"]["substrings"])

    characters2 = tuple(parameters.search_patterns["qc"]["characters"])
    substrings2 = tuple(parameters.search_patterns["qc"]["substrings"])

    characters3 = tuple(parameters.search_patterns["fs"]["characters"])
    substrings3 = tuple(parameters.search_patterns["fs"]["substrings"])

    characters4 = tuple(parameters.search_patterns["u"]["characters"])
    substrings4 = tuple(parameters.search_patterns["u"]["substrings"])

    col1_search_results = remove_col_name_false_positives(
        remove_repeated_finds_of_same_column_per_param(
            find_all_matching_cells_in_line(
                line,
                characters1,
                substrings1,
            ),
        ),
        0,
    )

    col2_search_results = remove_col_name_false_positives(
        remove_repeated_finds_of_same_column_per_param(
            find_all_matching_cells_in_line(
                line,
                characters2,
                substrings2,
            ),
        ),
        1,
    )
    col3_search_results = remove_col_name_false_positives(
        remove_repeated_finds_of_same_column_per_param(
            find_all_matching_cells_in_line(
                line,
                characters3,
                substrings3,
            ),
        ),
        2,
    )
    col4_search_results = remove_col_name_false_positives(
        remove_repeated_finds_of_same_column_per_param(
            find_all_matching_cells_in_line(
                line,
                characters4,
                substrings4,
            ),
        ),
        3,
    )

    return data_structures.AllCPTColsSearchResults(
        col1_search_result=col1_search_results,
        col2_search_result=col2_search_results,
        col3_search_result=col3_search_results,
        col4_search_result=col4_search_results,
    )
