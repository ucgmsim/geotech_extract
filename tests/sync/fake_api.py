"""A made-up NZGD API, so that no test of the sync touches the network.

:class:`FakeNzgd` is a transport (``geotech_extract.sync.transport.Transport``)
that answers as the API does, from rows a test makes with :func:`record` and
:func:`file_entry`:

- ``GET <base>/Investigation/$count``: 200, the number of rows as a bare JSON
  number.
- ``GET <base>/Investigation?$top=<n>&$orderby=Id asc&$filter=Id gt <id>
  &$expand=Files``: 200, ``{"@odata.context": ..., "value": [...]}``, the
  rows above ``<id>`` by ``Id``, at most ``<n>`` (which must be 1 to 50).
- ``GET <base>/Investigation/<id>``, without parameters: 200, the row's
  fields and ``@odata.context``, without ``Files`` (the route does not expand
  them), or 404 for a record it does not have.
- ``GET <base>/Investigation/<id>/Files``, without parameters: 200, a bare
  JSON list, an object for each entry of the row's ``Files``, its fields in
  lower camel case (``fileId``, ``fileName``, ``extension``, ``fileType``,
  ``fileSize``, ``createdOn``) and ``sasUri``, a signed link to its blob that
  the file store it was given makes (``fake_blobs.FakeBlobs.link``); or 404
  for a record it does not have. Without a file store it raises
  ``AssertionError``.
- A request without the key header, or with another key: 401.

It records every request, and can be told to answer the n-th request (from
1, counting every request it was given) with a status, headers and body of
the test's choosing, or to raise. A request it does not understand (another
method, host or path, or a parameter it does not know) raises
``AssertionError``: that is a mistake of the client, not an answer. So when
the client learns a new parameter or path (``geotech_extract/sync/client.py``),
teach the fake the same, in ``FakeNzgd._answer`` and ``FakeNzgd._page``: until
then, every test that asks for it fails with a bare ``AssertionError``.

:class:`FakeTime` is a clock and a sleep that never sleeps.
"""

import contextlib
import io
import json
import re
import zlib
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Protocol
from urllib.parse import parse_qsl, urlsplit

from geotech_extract.sync.client import NzgdApi
from geotech_extract.sync.limiter import Limiter
from geotech_extract.sync.store import Store
from geotech_extract.sync.transport import (
    BASE_URL,
    KEY_HEADER,
    Response,
    TransportError,
)

KEY = "made-up-key-for-the-tests"
"""The key a FakeNzgd accepts unless it is given another."""

START = 1_764_000_000.0
"""When a FakeTime starts, in seconds since the epoch (late November 2025)."""

_BASE = urlsplit(BASE_URL)
_CONTEXT = f"{BASE_URL}/$metadata#Investigation"
_PAGE_MOST = 50
_AFTER = re.compile(r"Id gt ([0-9]+)")
_RECORD_PATH = re.compile(r"/Investigation/([0-9]+)")
_FILES_PATH = re.compile(r"/Investigation/([0-9]+)/Files")


class Links(Protocol):
    """What makes the signed link of a blob: a made-up file store."""

    def link(self, record_id: int, file_id: str) -> str:
        """Make a signed link to the blob of a record's file."""
        ...


class FakeTime:
    """A clock that moves only when something sleeps, and a sleep that does not.

    Parameters
    ----------
    now : float
        The time it starts at, in seconds since the epoch.
    """

    def __init__(self, now: float = START) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def clock(self) -> float:
        """Tell the time: what ``time.time`` would."""
        return self.now

    def sleep(self, seconds: float) -> None:
        """Note a sleep and move the clock on by it: what ``time.sleep`` would."""
        assert seconds >= 0, f"a sleep of {seconds} s"
        self.sleeps.append(seconds)
        self.now += seconds


class CutOffTime(FakeTime):
    """A clock whose sleep is cut off, as Ctrl-C cuts off a command that waits.

    Parameters
    ----------
    now : float
        The time it starts at, in seconds since the epoch.
    """

    def sleep(self, seconds: float) -> None:
        """Note the sleep asked for, then raise ``KeyboardInterrupt``: no time passes."""
        self.sleeps.append(seconds)
        raise KeyboardInterrupt


def file_id(number: int) -> str:
    """Make up a file id (a GUID) from a number."""
    return f"{number:08x}-0000-4000-8000-{number:012x}"


def file_entry(file_id: str, name: str, **changes: Any) -> dict[str, Any]:
    """Make an entry of a record's ``Files`` as the API gives it.

    ``changes`` replace fields (``FileSize=None``, ``IsDeleted=True``, ...).
    ``EntityKey`` is left None for :func:`record` to fill in.
    """
    entry: dict[str, Any] = {
        "FileId": file_id,
        "Id": zlib.crc32(f"{file_id}/{name}".encode("utf-8", "surrogatepass")),
        "FileName": name,
        "OriginalFileName": f"original {name}",
        "FileSize": 1234,
        "Extension": PurePosixPath(name).suffix,
        "FileType": "MadeUp",
        "CreatedOn": "2024-11-22T01:02:03.45+13:00",
        "LastModifiedOn": "2025-01-02T03:04:05.6+13:00",
        "IsDeleted": False,
        "EntityKey": None,
        "EntityType": "Investigation",
    }
    entry.update(changes)
    return entry


def record(
    record_id: int,
    record_type: str = "CPT",
    files: Sequence[Mapping[str, Any]] = (),
    **changes: Any,
) -> dict[str, Any]:
    """Make a row of the listing as the API gives it.

    The row has the 26 fields of the catalog, a field the catalog does not
    keep, and ``Files``, copies of ``files`` with ``EntityKey`` set to the
    record's id where it is None. ``changes`` replace fields
    (``Remarks="a, b"``, ``State="Draft"``, ...).
    """
    entries: list[dict[str, Any]] = []
    for entry in files:
        copied = dict(entry)
        if copied.get("EntityKey") is None:
            copied["EntityKey"] = record_id
        entries.append(copied)
    row: dict[str, Any] = {
        "Id": record_id,
        "State": "Published",
        "InvestigationId": f"MADEUP_{record_id}",
        "Type": record_type,
        "TypeDisplay": f"Made-up type {record_type}",
        "Latitude": -43.5 + record_id / 100_000,
        "Longitude": 172.625,
        "Northings": 5_180_000.5,
        "Eastings": 1_570_000.25,
        "EpsgCode": 2193,
        "FinalDepth": 12.5,
        "GroundLevel": None,
        "MethodOfGroundLevel": "MadeUp",
        "MethodOfGroundLevelDisplay": "Made up",
        "HasGroundImprovementConducted": False,
        "HasReportedIssues": False,
        "ElevationDatum": None,
        "ElevationDatumDisplay": None,
        "Remarks": "made up, with a comma",
        "LocationDescription": f"a made-up street {record_id}",
        "MethodOfLocation": "MadeUp",
        "MethodOfLocationDisplay": "Made up",
        "ProjectId": 7,
        "EndDate": "2020-01-02T00:00:00",
        "CreatedOn": "2020-01-03T04:05:06.789+13:00",
        "LastModifiedOn": "2021-02-03T04:05:06.789+13:00",
        "MadeUpExtra": "a field the catalog does not keep",
        "Files": entries,
    }
    row.update(changes)
    return row


@dataclass
class FakeResponse:
    """An answer of the made-up API.

    Parameters
    ----------
    status : int
        Its status.
    headers : Mapping[str, str]
        Its headers, their names in small letters.
    body : bytes
        Its body.
    """

    status: int
    headers: Mapping[str, str]
    body: bytes = b""
    _stream: io.BytesIO = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._stream = io.BytesIO(self.body)

    def read(self, size: int = -1) -> bytes:
        """Read the body, or up to ``size`` bytes more of it."""
        return self._stream.read(size)


@dataclass(frozen=True)
class Request:
    """A request a FakeNzgd was given.

    Parameters
    ----------
    method : str
        Its method.
    url : str
        Its URL, as given.
    headers : dict[str, str]
        Its headers, as given.
    timeout : float
        The time-out it was given, in seconds.
    """

    method: str
    url: str
    headers: dict[str, str]
    timeout: float

    @property
    def path(self) -> str:
        """The URL's path after the API's base path (``/Investigation/$count``)."""
        return urlsplit(self.url).path.removeprefix(_BASE.path)

    @property
    def query(self) -> dict[str, str]:
        """The URL's parameters, decoded (``{"$filter": "Id gt 50", ...}``)."""
        return dict(parse_qsl(urlsplit(self.url).query, keep_blank_values=True))


def _json_answer(status: int, payload: object) -> FakeResponse:
    return FakeResponse(
        status,
        {"content-type": "application/json; charset=utf-8"},
        json.dumps(payload).encode(),
    )


class FakeNzgd:
    """A transport that answers as NZGD's API does, from made-up rows.

    Parameters
    ----------
    records : list[dict[str, Any]]
        The rows it serves (see :func:`record`), kept as given: a test may
        add, remove or change rows between requests. Each must keep an
        integer ``Id`` for the fake to serve it; a test that wants a row
        without one scripts the answer with :meth:`answer`.
    key : str
        The key it accepts in the key header.
    blobs : Links or None
        The file store whose signed links the route of a record's files
        gives (``fake_blobs.FakeBlobs``); None if no test asks that route.
    """

    def __init__(
        self,
        records: list[dict[str, Any]],
        *,
        key: str = KEY,
        blobs: Links | None = None,
    ) -> None:
        self.records = records
        self.key = key
        self.blobs = blobs
        self.requests: list[Request] = []
        self._scripted: dict[int, FakeResponse | BaseException] = {}

    def answer(
        self,
        n: int,
        status: int,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
    ) -> None:
        """Answer the n-th request (from 1) with this, whatever it asks."""
        lowered = {name.lower(): value for name, value in (headers or {}).items()}
        self._scripted[n] = FakeResponse(status, lowered, body)

    def fail(self, n: int, error: BaseException | None = None) -> None:
        """Raise at the n-th request (from 1); by default a TransportError."""
        self._scripted[n] = error or TransportError("GET made-up: no answer (made up)")

    def pages_asked(self) -> list[int]:
        """The id each page request asked after, in the order asked."""
        return [
            int(request.query["$filter"].removeprefix("Id gt "))
            for request in self.requests
            if request.path == "/Investigation"
        ]

    def open(
        self, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> AbstractContextManager[Response]:
        """Answer a request (``Transport.open``)."""
        self.requests.append(Request(method, url, dict(headers), timeout))
        scripted = self._scripted.pop(len(self.requests), None)
        given = {name.lower(): value for name, value in headers.items()}
        if given.get(KEY_HEADER.lower()) != self.key:
            answer: FakeResponse = _json_answer(
                401, {"statusCode": 401, "message": "made up: no valid key"}
            )
        elif isinstance(scripted, BaseException):
            raise scripted
        elif scripted is not None:
            answer = scripted
        else:
            answer = self._answer(method, url)
        return contextlib.nullcontext(answer)

    def _answer(self, method: str, url: str) -> FakeResponse:
        # A path or a parameter that the fake does not know fails an assert
        # below. When the client learns a new one, teach the fake here too.
        assert method == "GET", f"the made-up API is only read: {method}"
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc) == (_BASE.scheme, _BASE.netloc), url
        assert parts.path.startswith(_BASE.path + "/"), url
        path = parts.path.removeprefix(_BASE.path)
        pairs = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=False)
        query = dict(pairs)
        assert len(query) == len(pairs), f"a parameter given twice: {url}"
        if path == "/Investigation/$count":
            assert not query, url
            return FakeResponse(
                200, {"content-type": "text/plain"}, b"%d" % len(self.records)
            )
        if path == "/Investigation":
            return self._page(query, url)
        files = _FILES_PATH.fullmatch(path)
        match = files or _RECORD_PATH.fullmatch(path)
        assert match is not None, f"the made-up API has no {path}"
        assert not query, url
        record_id = int(match[1])
        row = next((row for row in self.records if row["Id"] == record_id), None)
        if row is None:
            return _json_answer(
                404, {"statusCode": 404, "message": "made up: not found"}
            )
        if files is not None:
            return self._files(record_id, row)
        fields = {name: value for name, value in row.items() if name != "Files"}
        return _json_answer(200, {"@odata.context": _CONTEXT, **fields})

    def _files(self, record_id: int, row: Mapping[str, Any]) -> FakeResponse:
        assert self.blobs is not None, "the made-up API was given no file store"
        return _json_answer(
            200,
            [
                {
                    "fileId": entry.get("FileId"),
                    "fileName": entry.get("FileName"),
                    "extension": entry.get("Extension"),
                    "fileType": entry.get("FileType"),
                    "fileSize": entry.get("FileSize"),
                    "createdOn": entry.get("CreatedOn"),
                    "sasUri": self.blobs.link(record_id, entry["FileId"]),
                }
                for entry in row["Files"]
            ],
        )

    def _page(self, query: Mapping[str, str], url: str) -> FakeResponse:
        # The client must send exactly these four parameters for a page. When
        # it learns another (NzgdApi.page), add it here too, or every test
        # that asks for a page fails with a bare AssertionError.
        assert set(query) == {"$top", "$orderby", "$filter", "$expand"}, url
        top = int(query["$top"])
        assert 1 <= top <= _PAGE_MOST, url
        assert query["$orderby"] == "Id asc", url
        assert query["$expand"] == "Files", url
        after = _AFTER.fullmatch(query["$filter"])
        assert after is not None, url
        rows = sorted(
            (row for row in self.records if row["Id"] > int(after[1])),
            key=lambda row: row["Id"],
        )[:top]
        return _json_answer(
            200, {"@odata.context": f"{_CONTEXT}(Files())", "value": rows}
        )


def make_api(
    fake: FakeNzgd, store: Store, time: FakeTime, *, key: str = KEY
) -> NzgdApi:
    """Make a client of the made-up API whose limiter counts in ``store``."""
    limiter = Limiter(store, clock=time.clock, sleep=time.sleep)
    return NzgdApi(fake, key, limiter, sleep=time.sleep)
