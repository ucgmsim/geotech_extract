"""The file a download writes a blob into, and the hashes of what it holds.

When the fetch downloads a file from NZGD's file store, the bytes go into a
file in staging whose name ends ``.part``. :class:`Part` writes that file,
and takes the SHA-256 and the MD5 of the bytes as they are written, so that
the download can be checked, and can go on from where it broke off.

Where it sits in a run: only ``Blobs.download`` (``sync/blobs.py``) uses
it, in phase ``FETCH``. When you would change it: together with
``sync/blobs.py``, if the file store answers a download in another way.

Be careful: a file is made new, and never written through a symbolic link
at its name; ``tests/sync/test_part.py`` holds this.

The details follow. :class:`Part` is what ``Blobs.download`` (``sync/blobs.py``) writes into: the
blob as the 200 that began it described it (its length, ETag and MD5), the
bytes of it had so far, and their SHA-256 and MD5, taken as they are
written. The file is made new, never written through a link that was at its
name, and once all of the blob is there it is flushed to disk and closed.
"""

import base64
import hashlib
import os
from pathlib import Path
from typing import BinaryIO

from geotech_extract.sync.transport import READ_BYTES, Response


class Part:
    """A blob as a download writes it into ``part``.

    What the 200 that began it said (the blob's length, ETag and MD5) and
    what of it is written, with the hashes of that. While it has an ETag, the
    next request asks for the rest of it; without one, for all of it.

    Parameters
    ----------
    path : Path
        The file it is written into.
    """

    def __init__(self, path: Path) -> None:
        """Name the file; nothing is made yet.

        Parameters
        ----------
        path : Path
            The file it is written into.
        """
        self._path = path
        self._file: BinaryIO | None = None
        self.length = 0
        self.etag: str | None = None
        self.md5: str | None = None
        self.have = 0
        self._reset_hashes()

    def _reset_hashes(self) -> None:
        """Begin the hashes of what is written anew, from nothing."""
        self._sha256 = hashlib.sha256()
        self._md5 = hashlib.md5(usedforsecurity=False)

    @property
    def folder(self) -> Path:
        """The folder of the file it is written into.

        Returns
        -------
        Path
            The file's folder.
        """
        return self._path.parent

    def rest(self) -> dict[str, str]:
        """Give the headers of the next request.

        Returns
        -------
        dict[str, str]
            ``Range`` from what is had and ``If-Match`` the ETag, while there
            is a body to go on with; else none.
        """
        if self.etag is None:
            return {}
        return {"Range": f"bytes={self.have}-", "If-Match": self.etag}

    def content_range(self) -> str:
        """Give the ``Content-Range`` of the rest, as a 206 must name it.

        Returns
        -------
        str
            ``bytes <have>-<length - 1>/<length>``.
        """
        return f"bytes {self.have}-{self.length - 1}/{self.length}"

    def begin(self, length: int, etag: str, md5: str | None) -> None:
        """Begin from nothing: the file made new at the first call, cut after.

        Whatever was at the file's name before (a file, a link) is removed,
        a link never followed, so that nothing else is written through it.

        Parameters
        ----------
        length : int
            The blob's length, as the 200 gives it.
        etag : str
            Its ETag.
        md5 : str or None
            Its MD5, if the 200 gives one.
        """
        if self._file is None:
            self._path.unlink(missing_ok=True)
            self._file = self._path.open("xb")
        else:
            self._file.seek(0)
            self._file.truncate()
        self.length, self.etag, self.md5 = length, etag, md5
        self.have = 0
        self._reset_hashes()

    def take(self, answer: Response) -> bool:
        """Write the body of an answer until the blob's length is had.

        Parameters
        ----------
        answer : Response
            The answer: a 200 or 206 of this body.

        Returns
        -------
        bool
            True if all of the blob is written; False if the body ended
            short of it.

        Raises
        ------
        TransportError
            If the body broke off; what was read before is written.
        """
        assert self._file is not None, "begin() first"
        while self.have < self.length:
            chunk = answer.read(min(READ_BYTES, self.length - self.have))
            if not chunk:
                return False
            self._file.write(chunk)
            self._sha256.update(chunk)
            self._md5.update(chunk)
            self.have += len(chunk)
        return True

    def md5_differs(self) -> bool:
        """Tell whether the blob gave an MD5 that what is written does not have.

        Returns
        -------
        bool
            True if it differs; False if it is the same, or none was given.
        """
        written = base64.b64encode(self._md5.digest()).decode("ascii")
        return self.md5 is not None and written != self.md5

    def finish(self) -> None:
        """Flush the file to disk and close it: all of the blob is written."""
        assert self._file is not None, "begin() first"
        self._file.flush()
        os.fsync(self._file.fileno())
        self._file.close()

    def sha256(self) -> str:
        """Give the SHA-256 of what is written.

        Returns
        -------
        str
            64 small hexadecimal digits.
        """
        return self._sha256.hexdigest()

    def close(self) -> None:
        """Close the file, if it was made."""
        if self._file is not None:
            self._file.close()
