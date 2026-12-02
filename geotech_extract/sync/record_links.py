"""A record's links, as the API last gave them; asked for again when one is refused.

Phase ``FETCH`` of a run (``sync/fetch.py``) and ``gex sync verify``
(``sync/verify.py``) ask for a record's links so: :class:`Links` asks the API
for them (``NzgdApi.files``, through the limiter) and, when the file store
refuses a link, asks again, with the event :data:`EVENT_RENEWED`; the new
answer serves the record's other files too.
"""

from collections.abc import Callable

from geotech_extract.sync.blobs import Renew
from geotech_extract.sync.client import NotFound, NzgdApi
from geotech_extract.sync.errors import UnexpectedAnswer
from geotech_extract.sync.links import SignedLink

EVENT_RENEWED = "links asked again"
"""The kind of the event of a record's links asked for again, a link refused."""

Note = Callable[[str, str, int, str | None], None]
"""Notes an event of the run: its kind, words, record and file (or None)."""


class Links:
    """A record's links, as the API last gave them; asked for again when one is refused.

    Phase ``FETCH`` and ``gex sync verify`` ask for a record's links so.

    Parameters
    ----------
    api : NzgdApi
        The API.
    record_id : int
        The record.
    note : Note
        Notes the event of the links asked for again.
    """

    def __init__(self, api: NzgdApi, record_id: int, note: Note) -> None:
        """Ask for the record's links.

        Parameters
        ----------
        api : NzgdApi
            The API.
        record_id : int
            The record.
        note : Note
            Notes the event of the links asked for again.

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
        """Make what renews a file's link, after the file store refused it.

        Parameters
        ----------
        file_id : str
            The file.

        Returns
        -------
        Renew
            Asks for the record's links again, notes :data:`EVENT_RENEWED`,
            and gives the file's new link: None if the API did not give the
            links (``NotFound``, ``UnexpectedAnswer``) or gave none for it.
            The new answer serves the record's other files too.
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
