"""The name a listed file is stored under in its record's folder of the mirror.

The rule is the old downloader's, kept so that the names we hold stay as they
are: a listed name keeps its letters and digits (``str.isalnum``), spaces,
``-``, ``_`` and ``.``, and loses everything else, then the spaces at its
end. A name the rule leaves empty, ``.`` or ``..``, ending in ``.part``
(the mark of a file being written), or longer than 239 bytes in UTF-8 (a
filesystem's 255, less the 16 of the ``.<8 hex>.moving`` a file is given
while it is set aside to break a ring of renames) cannot be stored.

Within one record's folder two names that are equal when case-folded
(``str.casefold``) are one name, since the mirror is copied to a store that
does not tell case apart. A held file keeps the name it has while that name
is, but for case, its cleaned listed name; the other files are named in
listed order, each by its cleaned name, or, if that is taken, by the name
with the first eight characters of its id before its suffix
(``log.pdf`` -> ``log.0000000b.pdf``).
"""

import os
from collections.abc import Mapping, Sequence

from geotech_extract.sync.errors import UnstorableName
from geotech_extract.sync.model import ListedFile

_KEPT = frozenset(" -_.")
"""The characters the rule keeps besides letters and digits."""
_ID_CHARACTERS = 8
"""How many characters of its id a second file with a taken name gets."""
_WRITING_SUFFIX = ".part"
"""The suffix of a file being written, which no stored name may end in."""
MOST_NAME_BYTES = 239
"""The longest a stored name may be, in bytes of UTF-8: with the 16 bytes of the
``.<8 hex>.moving`` of a file set aside, a filesystem's 255."""


def _utf_8_bytes(name: str) -> int:
    """Count the bytes of a name in UTF-8.

    Parameters
    ----------
    name : str
        The name.

    Returns
    -------
    int
        Its length in UTF-8; a lone surrogate counts as the three bytes it
        would take.
    """
    return len(name.encode("utf-8", "surrogatepass"))


def _storable(name: str) -> bool:
    """Tell whether a name may be stored.

    Parameters
    ----------
    name : str
        A name the rule gave.

    Returns
    -------
    bool
        False if it is empty, ``.`` or ``..``, ends in ``.part``, or is
        longer than :data:`MOST_NAME_BYTES` in UTF-8.
    """
    return (
        name not in ("", ".", "..")
        and not name.endswith(_WRITING_SUFFIX)
        and _utf_8_bytes(name) <= MOST_NAME_BYTES
    )


def cleaned(name: str) -> str:
    """Clean a listed name by the rule.

    Parameters
    ----------
    name : str
        The file's name, as listed.

    Returns
    -------
    str
        Its letters, digits, spaces, ``-``, ``_`` and ``.``, without the
        spaces at its end.

    Raises
    ------
    UnstorableName
        If what is left is empty, ``.`` or ``..``, ends in ``.part``, or is
        longer than :data:`MOST_NAME_BYTES` (239) in UTF-8.
    """
    kept = "".join(
        character for character in name if character.isalnum() or character in _KEPT
    ).rstrip()
    size = _utf_8_bytes(kept)
    if size > MOST_NAME_BYTES:
        raise UnstorableName(
            f"the listed name {name!r} cannot be stored: the rule makes it"
            f" {kept!r}, of {size} bytes in UTF-8, more than {MOST_NAME_BYTES}"
        )
    if not _storable(kept):
        raise UnstorableName(
            f"the listed name {name!r} cannot be stored: the rule makes it {kept!r}"
        )
    return kept


def _with_id(name: str, file_id: str) -> str:
    """Put the first characters of a file's id before a name's suffix.

    Parameters
    ----------
    name : str
        A cleaned name.
    file_id : str
        The file's id.

    Returns
    -------
    str
        ``<stem>.<first 8 characters of the id><suffix>``, the stem and
        suffix as ``os.path.splitext`` splits them.

    Raises
    ------
    UnstorableName
        If the result is not one the rule would keep as it is.
    """
    stem, suffix = os.path.splitext(name)
    named = f"{stem}.{file_id[:_ID_CHARACTERS]}{suffix}"
    if not _storable(named) or any(
        not (character.isalnum() or character in _KEPT) for character in named
    ):
        raise UnstorableName(
            f"file {file_id} cannot be stored: its name {name!r} is taken, and its"
            f" id makes it {named!r}, which the rule would not keep"
        )
    return named


def stored_names(
    files: Sequence[ListedFile], taken: Mapping[str, str]
) -> dict[str, str]:
    """Name a record's listed files in its folder.

    Parameters
    ----------
    files : Sequence[ListedFile]
        The record's files, in listed order. An id listed twice is named
        once, by its first entry.
    taken : Mapping[str, str]
        For each held file of the record, by id, the name it is stored
        under. A held file among ``files`` keeps that name while the name
        is, but for case, its cleaned listed name, and is a name the rule
        could give; of two held files claiming one name, the first listed
        keeps it. An id not among ``files`` takes no name.

    Returns
    -------
    dict[str, str]
        File id to stored name, in listed order. No two names are equal
        when case-folded.

    Raises
    ------
    UnstorableName
        If a listed name cannot be stored by the rule, or a file whose
        cleaned name is taken cannot be named with its id either.
    """
    first: dict[str, ListedFile] = {}
    for listed in files:
        first.setdefault(listed.file_id, listed)
    wanted: dict[str, str] = {}
    for file_id, listed in first.items():
        try:
            wanted[file_id] = cleaned(listed.name)
        except UnstorableName as error:
            raise UnstorableName(f"file {file_id}: {error}") from error
    names: dict[str, str] = {}
    used: set[str] = set()
    for file_id, name in wanted.items():
        held = taken.get(file_id)
        if (
            held is not None
            and held.casefold() == name.casefold()
            and _storable(held)
            and held.casefold() not in used
        ):
            names[file_id] = held
            used.add(held.casefold())
    for file_id, name in wanted.items():
        if file_id in names:
            continue
        if name.casefold() in used:
            name = _with_id(name, file_id)
            if name.casefold() in used:
                raise UnstorableName(
                    f"file {file_id} cannot be stored: both its cleaned name and"
                    f" {name!r}, its name with its id, are taken"
                )
        names[file_id] = name
        used.add(name.casefold())
    return {file_id: names[file_id] for file_id in wanted}
