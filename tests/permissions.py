"""Folders made read-only for a test: how the tests stand in for another account.

A researcher under an account of their own may read the folder of a sync
that another account owns, and may not write in it. A test cannot run as
another account. So it takes the write permission off the folder for its
own account, which binds it as it would bind another. Root is not bound by
permissions: the tests that need them are skipped as root
(:data:`needs_permissions`).
"""

import contextlib
import os
from collections.abc import Generator
from pathlib import Path

import pytest

needs_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="a folder's permissions do not bind root"
)
"""The mark of a test that needs a folder's permissions to bind it."""


@contextlib.contextmanager
def read_only(folder: Path) -> Generator[None]:
    """Take the write permission off a folder and everything under it, for a block.

    The modes are put back after the block, however it ends. A symbolic link
    is passed over.

    Parameters
    ----------
    folder : Path
        The folder.

    Yields
    ------
    None
        Control, while nothing under the folder may be written.
    """
    modes = {
        each: each.stat().st_mode
        for each in [folder, *folder.rglob("*")]
        if not each.is_symlink()
    }
    for each, mode in modes.items():
        each.chmod(mode & ~0o222)
    try:
        yield
    finally:
        for each, mode in modes.items():
            each.chmod(mode)


def tree(folder: Path) -> dict[str, bytes | None]:
    """Give every name under a folder, with the bytes of each file.

    Parameters
    ----------
    folder : Path
        The folder.

    Returns
    -------
    dict[str, bytes | None]
        Each path from the folder, with the bytes of its file, or None for a
        folder.
    """
    found: dict[str, bytes | None] = {}
    for each in sorted(folder.rglob("*")):
        name = each.relative_to(folder).as_posix()
        found[name] = None if each.is_dir() else each.read_bytes()
    return found
