"""The links to a record's files: the API's answer read, and each link kept secret.

This file holds two things:

1. :func:`parse_linked_files` reads the API's answer that gives a record's
   files with their signed links, and gives a :class:`LinkedFile` for each
   file. ``NzgdApi.files`` (``sync/client.py``) asks for that answer and
   calls it. Change it when NZGD changes the shape of that answer: the
   recipe ``docs/tasks/adapt-to-an-api-change.md`` says how. An answer of
   another shape is :class:`UnexpectedAnswer`: the fetch of a run, or
   ``gex sync verify``, then notes the event ``links not had`` for the
   record, and goes on.
2. :class:`SignedLink` keeps one link. The API gives each file of a record
   a signed link to its blob in Azure's storage: the blob's URL with a
   signature in its query (``sig=``), good for a few minutes, that lets
   whoever holds it read the blob. It is a secret: it lives in a
   :class:`SignedLink`, which shows nothing of it, and is read
   (:meth:`SignedLink.reveal`) only to ask for its blob (``sync/blobs.py``).
   :meth:`SignedLink.askable` tells whether a link can be asked for at all,
   and :meth:`SignedLink.host` names its host, and nothing else of it, for
   the words of an error or a log line.

Be careful: keep the special methods of :class:`SignedLink` (``__repr__``,
``__reduce__``, ``__copy__`` and the others) as they are. They keep a link
from being printed, logged, or written out by ``pickle``. Tests in
``tests/sync/test_links.py`` and ``tests/sync/test_blobs.py`` hold them.
"""

import re
from dataclasses import dataclass
from typing import Any, NoReturn, Self, SupportsIndex
from urllib.parse import urlsplit

from geotech_extract.sync.errors import UnexpectedAnswer

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_NETLOC = re.compile(
    rf"(?P<host>{_LABEL}(?:\.{_LABEL})*|\[[0-9A-Fa-f:.]+\])(?::(?P<port>[0-9]{{1,5}}))?"
)
"""A host name or an IPv6 address in brackets, and a port of digits if any."""
_LONGEST_HOST_NAME = 253
"""The most characters of a host name: 253, the most that the rules of DNS
allow."""
_LAST_PORT = 65535
"""The highest port: 65535, the highest number that a port can have."""
_NOT_REDUCED = "a signed link is neither pickled nor copied by reduction"
"""The words of the refusal to pickle a link, which would write it out."""


@dataclass(frozen=True)
class LinkedFile:
    """A file of a record, with the signed link to its blob.

    Attributes
    ----------
    file_id : str
        The file's id.
    name : str
        Its name, as NZGD gives it.
    link : SignedLink
        The link to its blob.
    """

    file_id: str
    name: str
    link: "SignedLink"


def parse_linked_files(request: str, record_id: int, entries: Any) -> list[LinkedFile]:
    """Read the API's answer that gives a record's files with their links.

    The answer is a list of objects whose fields are in lower camel case:
    each must have ``fileId``, a text of at least one character,
    ``fileName``, a text, and ``sasUri``, a text that begins ``https://``;
    their other fields are not read. A file id named twice gives one file,
    its first entry's.

    Parameters
    ----------
    request : str
        The request, as ``transport.where`` names it, for the words of an
        error.
    record_id : int
        The record's id.
    entries : Any
        The answer, as JSON gives it.

    Returns
    -------
    list[LinkedFile]
        The record's files, in the order of the answer; empty for a record
        without files.

    Raises
    ------
    UnexpectedAnswer
        If the answer is of another shape, naming the record, the entry
        (from 0) and the field, and nothing of the answer.
    """
    if not isinstance(entries, list):
        raise UnexpectedAnswer(
            f"{request}: 200, but the files of record {record_id} are not a list"
        )
    linked: dict[str, LinkedFile] = {}
    for position, entry in enumerate(entries):
        place = f"{request}: 200, but entry {position} of record {record_id}'s files"
        if not isinstance(entry, dict):
            raise UnexpectedAnswer(f"{place} is not an object")
        file_id = entry.get("fileId")
        name = entry.get("fileName")
        url = entry.get("sasUri")
        if not isinstance(file_id, str) or not file_id:
            raise UnexpectedAnswer(
                f"{place} has no fileId that is a text of at least one character"
            )
        if not isinstance(name, str):
            raise UnexpectedAnswer(f"{place} has no fileName that is a text")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise UnexpectedAnswer(
                f"{place} has no sasUri that is a text beginning https://"
            )
        if file_id not in linked:
            linked[file_id] = LinkedFile(file_id, name, SignedLink(url))
    return list(linked.values())


class SignedLink:
    """A signed link to a blob: a secret, that shows nothing of itself.

    The URL of a file's blob with a signature in its query (``sig=``), good
    for a few minutes: whoever holds it can read the blob. It is kept here
    and nowhere else; ``str``, ``repr`` and formatting give ``<signed
    link>``. :meth:`reveal` gives the URL, only to make a request
    (``sync/blobs.py``).

    Parameters
    ----------
    url : str
        The link.
    """

    __slots__ = ("_url",)

    def __init__(self, url: str) -> None:
        """Keep a link.

        Parameters
        ----------
        url : str
            The link.
        """
        self._url = url

    def reveal(self) -> str:
        """Give the link, to make a request with it.

        Returns
        -------
        str
            The URL, signature and all.
        """
        return self._url

    def askable(self) -> bool:
        """Tell whether the link can be asked for at all.

        Returns
        -------
        bool
            True if it is visible ASCII only (a request line cannot carry
            white space, a control character or other characters), is
            ``https``, and names a plain host: a host name or an address,
            with a port from 1 to 65535 if it names one; no user, no ``%``,
            nothing else.
        """
        return _askable(self._url)

    def on_host(self, host: str) -> bool:
        """Tell whether the link names a host, whatever the case and the port.

        Parameters
        ----------
        host : str
            A host name.

        Returns
        -------
        bool
            True if the link's host, read as the standard library reads it,
            is ``host``, letter case aside.
        """
        try:
            named = urlsplit(self._url).hostname
        except ValueError:
            return False
        return named is not None and named == host.lower()

    def host(self) -> str:
        """Name the link's host, for the words of an error or a log line.

        Returns
        -------
        str
            Its host (with its port, without a user), or ``no host`` if it
            names none that can be read and written as it is.
        """
        return _host_of(self._url)

    def __repr__(self) -> str:
        """Name the link without showing it.

        Returns
        -------
        str
            ``<signed link>``.
        """
        return "<signed link>"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        """Tell whether another is a signed link to the same URL.

        Parameters
        ----------
        other : object
            Anything.

        Returns
        -------
        bool
            True if it is a :class:`SignedLink` of the same URL.
        """
        return isinstance(other, SignedLink) and other._url == self._url

    def __hash__(self) -> int:
        """Hash the link, as equal links hash.

        Returns
        -------
        int
            The hash of its URL.
        """
        return hash(self._url)

    def __reduce__(self) -> NoReturn:
        """Refuse to be pickled: the link would be written out.

        Raises
        ------
        TypeError
            Always; its words hold nothing of the link.
        """
        raise TypeError(_NOT_REDUCED)

    def __reduce_ex__(self, protocol: SupportsIndex, /) -> NoReturn:
        """Refuse to be pickled, by any protocol: the link would be written out.

        Parameters
        ----------
        protocol : SupportsIndex
            The protocol asked for.

        Raises
        ------
        TypeError
            Always; its words hold nothing of the link.
        """
        raise TypeError(_NOT_REDUCED)

    def __copy__(self) -> Self:
        """Copy the link: it never changes, so the copy is the link itself.

        Returns
        -------
        Self
            This link.
        """
        return self

    def __deepcopy__(self, memo: dict[int, object], /) -> Self:
        """Copy the link deeply: the copy is the link itself.

        Parameters
        ----------
        memo : dict[int, object]
            What was copied already.

        Returns
        -------
        Self
            This link.
        """
        return self


def visible_ascii(text: str) -> bool:
    """Tell whether a text holds visible ASCII characters only (``!`` to ``~``).

    Parameters
    ----------
    text : str
        Any text.

    Returns
    -------
    bool
        False if it holds white space, a control character or a character
        that is not ASCII.
    """
    return all("!" <= character <= "~" for character in text)


def _plain_netloc(netloc: str) -> bool:
    """Tell whether a link's netloc is a host and, if any, a port, and nothing else.

    Parameters
    ----------
    netloc : str
        The part of a link between ``//`` and its path.

    Returns
    -------
    bool
        True if it is a host name (labels of letters, digits and hyphens,
        none beginning or ending with a hyphen, at most 253 characters; an
        IPv4 address is one) or an IPv6 address in brackets (``urlsplit``
        refuses one that is not an address), with a port from 1 to 65535 if
        it names one: no user, no ``%``, nothing else.
    """
    match = _NETLOC.fullmatch(netloc)
    if match is None:
        return False
    port = match["port"]
    if port is not None and not 1 <= int(port) <= _LAST_PORT:
        return False
    # An address in brackets is checked by urlsplit, which gave the netloc.
    host = match["host"]
    return host.startswith("[") or len(host) <= _LONGEST_HOST_NAME


def _askable(url: str) -> bool:
    """Tell whether a link can be asked for at all.

    Parameters
    ----------
    url : str
        The link.

    Returns
    -------
    bool
        True if it is visible ASCII only (a request line cannot carry white
        space, a control character or other characters), is ``https``, and
        names a plain host (:func:`_plain_netloc`): the forms the standard
        library would refuse to send, or would send somewhere else, are not.
    """
    if not visible_ascii(url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "https" and _plain_netloc(parts.netloc)


def _host_of(url: str) -> str:
    """Name a link's host, for the words of an error or a log line.

    Parameters
    ----------
    url : str
        The link.

    Returns
    -------
    str
        Its host, with its port if it names one, if they are a plain host
        (:func:`_plain_netloc`); else ``no host``, so that nothing else of
        the link is named.
    """
    try:
        netloc = urlsplit(url).netloc
    except ValueError:
        return "no host"
    return netloc if _plain_netloc(netloc) else "no host"
