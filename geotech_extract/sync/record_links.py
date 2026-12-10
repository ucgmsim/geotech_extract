"""A record's links, as the API last gave them; asked for again when one is refused.

The fetch of a run (``sync/fetch.py``) and ``gex sync verify``
(``sync/verify.py``) make a :class:`Links` for each record whose files they
need. Making it sends a request: it asks the API for the record's links
(``NzgdApi.files``, through the limiter). If the API does not give them
(``NotFound``, ``UnexpectedAnswer``), the caller notes the event
``links not had`` (``fetch.EVENT_NO_LINKS``, in ``sync/fetch.py`` and
``sync/verify.py``), and goes on with the next record.

When the file store refuses a link, most often because its time has run
out, :meth:`Links.renewal` gives a function that asks the API for the
record's links again and notes the event :data:`EVENT_RENEWED`. The new
answer serves the record's other files too. The caller gives the function
that notes an event (:data:`Note`).

Change this file only if the way to get a new link changes. The answer
itself is read in ``sync/links.py`` (``parse_linked_files``).
"""

from collections.abc import Callable

from geotech_extract.sync.blobs import Renew
from geotech_extract.sync.client import NotFound, NzgdApi
from geotech_extract.sync.errors import UnexpectedAnswer
from geotech_extract.sync.links import SignedLink

EVENT_RENEWED = "links asked again"
"""The kind of the event of a record's links asked for again, a link refused."""

Note = Callable[[str, str, int, str | None], None]
"""A function that the caller gives, which notes an event of the run. It
takes the event's kind, its words, the record, and the file (or None)."""


class Links:
    """A record's links, as the API last gave them; asked for again when one is refused.

    The fetch of a run and ``gex sync verify`` make one for each record.
    Making one sends a request to the API.

    Parameters
    ----------
    api : NzgdApi
        The API.
    record_id : int
        The record.
    note : Note
        The caller's function that notes the event of the links asked for
        again.
    """

    def __init__(self, api: NzgdApi, record_id: int, note: Note) -> None:
        """Ask the API for the record's links: this sends a request.

        Parameters
        ----------
        api : NzgdApi
            The API.
        record_id : int
            The record.
        note : Note
            The caller's function that notes the event of the links asked
            for again.

        Raises
        ------
        NotFound
            If the API answers 404.
        UnexpectedAnswer
            If its answer is not one of a record's files.
        SyncStop
            If the client stops the run.
        """
        self._api = api
        self._record_id = record_id
        self._note = note
        self._links = self._ask()

    def _ask(self) -> dict[str, SignedLink]:
        """Ask the API for the record's links.

        Returns
        -------
        dict[str, SignedLink]
            The link of each of its files, by id.
        """
        return {
            linked.file_id: linked.link for linked in self._api.files(self._record_id)
        }

    def link(self, file_id: str) -> SignedLink | None:
        """Give a file's link, as last given.

        Parameters
        ----------
        file_id : str
            The file.

        Returns
        -------
        SignedLink or None
            Its link; None if the last answer gave none.
        """
        return self._links.get(file_id)

    def renewal(self, file_id: str) -> Renew:
        """Give a function that gets a new link for a file whose link was refused.

        Parameters
        ----------
        file_id : str
            The file.

        Returns
        -------
        Renew
            A function. When it is called (``blobs.Blobs`` calls it after a
            403), it asks for the record's links again, notes
            :data:`EVENT_RENEWED`, and gives the file's new link: None if
            the API did not give the links (``NotFound``,
            ``UnexpectedAnswer``) or gave none for it. The new answer serves
            the record's other files too. Nothing is asked before it is
            called.
        """

        def renew() -> SignedLink | None:
            """Ask for the record's links again, and give the file's.

            Returns
            -------
            SignedLink or None
                Its new link, if any.
            """
            words = "asked again after a refused link"
            try:
                self._links = self._ask()
            except (NotFound, UnexpectedAnswer) as error:
                words = f"{words}, and not had: {error}"
                self._note(EVENT_RENEWED, words, self._record_id, file_id)
                return None
            self._note(EVENT_RENEWED, words, self._record_id, file_id)
            return self._links.get(file_id)

        return renew
