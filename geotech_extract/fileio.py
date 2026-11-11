"""Safe file writes and file hashing."""

import hashlib
import os
import secrets
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

_CHUNK_BYTES = 1 << 20


@contextmanager
def atomic_path(final_path: Path) -> Generator[Path, None, None]:
    """Write a file so that readers only ever see it complete.

    The caller writes to the yielded temporary path. On a clean exit the
    temporary file is flushed to disk and renamed onto ``final_path``. If the
    block raises, the temporary file is removed and any existing
    ``final_path`` is left untouched.

    Parameters
    ----------
    final_path : Path
        Where the finished file must end up.

    Yields
    ------
    Path
        A temporary path in the same directory as ``final_path``, whose name
        ends with ``.part``.

    Raises
    ------
    FileNotFoundError
        If the block exits cleanly without having written the temporary file.
    """
    temporary_path = final_path.with_name(
        f"{final_path.name}.{secrets.token_hex(8)}.part"
    )
    try:
        yield temporary_path
        with temporary_path.open("rb+") as written:
            os.fsync(written.fileno())
        os.replace(temporary_path, final_path)
    finally:
        temporary_path.unlink(missing_ok=True)


def sha256_file(path: Path) -> str:
    """Compute the SHA-256 digest of a file without loading it whole.

    Parameters
    ----------
    path : Path
        The file to hash.

    Returns
    -------
    str
        The digest as lowercase hexadecimal.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()
