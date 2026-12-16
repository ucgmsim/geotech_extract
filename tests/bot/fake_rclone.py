"""A made-up ``rclone`` for local folders, for the tests of the upload.

A test writes a small executable file that runs :func:`main`, and gives its
path as ``Storage.rclone``. The program knows ``lsf`` (with
``--max-depth 1``), ``copy`` (with ``--exclude NAME``), ``copyto`` and
``check``, and the option ``--config PATH``, which it only notes. ``copy``
and ``check`` also know ``--files-from-raw FILE`` (only the files named in the
file, one a line, are copied or compared; a named file that is not in the
source is passed over, as the real rclone (1.60) does: ``copy`` ends with 0 and
nothing arrives; ``check`` passes over a listed file that is on neither side
and fails for one that is on one side only) and ``--no-traverse`` (noted
only). The file's path, its mode at that moment and the names in it are added
as one JSON line to ``<root>/lists.jsonl``. A remote
``made-up:some/folder`` stands for ``<FAKE_RCLONE_ROOT>/some/folder``.

``copy`` and ``copyto`` know ``--checksum``. As the real rclone does, ``copy``
gives a written file the time of its source; it passes over a file that is on
the target with the same size and the same time, unless ``--checksum`` is
given (then only a file with the same bytes is passed over); and it passes
over a file with the same bytes.

Each call is added as one JSON line to ``<root>/calls.jsonl``. A file
``<root>/fail`` that holds a number ``n`` makes the nth call exit with 1 and
do nothing. A file ``<root>/damage`` that holds a file name makes ``copy``
write that file with one byte changed. Any command or option that it does
not know ends the call with status 2, so that a call the real rclone would
refuse cannot pass a test by accident.
"""

import json
import os
import sys
from pathlib import Path

REMOTE = "made-up:"


def _root() -> Path:
    """Give the folder that stands for the world of the made-up remote."""
    return Path(os.environ["FAKE_RCLONE_ROOT"])


def _place(text: str) -> Path:
    """Turn a remote or a local path into a local path."""
    if text.startswith(REMOTE):
        return _root() / text[len(REMOTE) :]
    return Path(text)


def _files(folder: Path) -> dict[str, bytes]:
    """Read every file of a folder, by its path inside the folder."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def _refuse(words: str) -> int:
    """Say what is not known and give the status 2."""
    print(f"fake rclone does not know: {words}", file=sys.stderr)
    return 2


def _damaged(data: bytes) -> bytes:
    """Change one byte of the data, or add one to empty data."""
    if not data:
        return b"x"
    return bytes([data[0] ^ 1]) + data[1:]


def _only(files: dict[str, bytes], names: list[str] | None) -> dict[str, bytes]:
    """Keep the files that a list names; all of them where there is no list."""
    if names is None:
        return files
    return {path: data for path, data in files.items() if path in names}


def _alike(source: Path, target: Path, data: bytes, checksum: bool) -> bool:
    """Say whether the real rclone would pass over a file that is on the target."""
    if not target.is_file():
        return False
    if target.read_bytes() == data:
        return True
    if checksum:
        return False
    seen, there = source.stat(), target.stat()
    return seen.st_size == there.st_size and seen.st_mtime_ns == there.st_mtime_ns


def _copy(
    source: Path,
    target: Path,
    excluded: list[str],
    names: list[str] | None = None,
    checksum: bool = False,
) -> int:
    """Copy the files of a folder into another; never delete."""
    damage = _root() / "damage"
    name = damage.read_text().strip() if damage.exists() else None
    if not source.is_dir():
        print("directory not found", file=sys.stderr)
        return 3
    for path, data in _only(_files(source), names).items():
        if Path(path).name in excluded:
            continue
        if Path(path).name == name:
            data = _damaged(data)
        (target / path).parent.mkdir(parents=True, exist_ok=True)
        if _alike(source / path, target / path, data, checksum):
            continue
        (target / path).write_bytes(data)
        seen = (source / path).stat()
        os.utime(target / path, ns=(seen.st_atime_ns, seen.st_mtime_ns))
    target.mkdir(parents=True, exist_ok=True)
    return 0


def _check(first: Path, second: Path, names: list[str] | None = None) -> int:
    """Compare two folders both ways, by content."""
    if not first.is_dir() or not second.is_dir():
        print("directory not found", file=sys.stderr)
        return 3
    one, two = _only(_files(first), names), _only(_files(second), names)
    for path in sorted(one.keys() | two.keys()):
        if one.get(path) != two.get(path):
            print(f"ERROR : {path}: differs or is missing", file=sys.stderr)
    return 0 if one == two else 1


def _lsf(folder: Path) -> int:
    """List the entries of a folder; a folder has a ``/`` at its end."""
    if not folder.is_dir():
        print("directory not found", file=sys.stderr)
        return 3
    for entry in sorted(folder.iterdir()):
        print(entry.name + ("/" if entry.is_dir() else ""))
    return 0


def run(arguments: list[str]) -> int:
    """Do one call of the made-up rclone.

    Parameters
    ----------
    arguments : list[str]
        What follows the program's name.

    Returns
    -------
    int
        The exit status.
    """
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    calls = root / "calls.jsonl"
    with calls.open("a") as handle:
        handle.write(json.dumps(arguments) + "\n")
    count = len(calls.read_text().splitlines())
    fail = root / "fail"
    if fail.exists() and int(fail.read_text().strip()) == count:
        return 1
    rest = list(arguments)
    options: dict[str, list[str]] = {"exclude": []}
    names: list[str] | None = None
    positional: list[str] = []
    while rest:
        word = rest.pop(0)
        if word in ("--no-traverse", "--checksum"):
            options[word] = []
        elif word in ("--config", "--max-depth", "--exclude", "--files-from-raw"):
            if not rest:
                return _refuse(word)
            value = rest.pop(0)
            if word == "--exclude":
                options["exclude"].append(value)
            elif word == "--files-from-raw":
                listed = Path(value)
                with (root / "lists.jsonl").open("a") as handle:
                    mode = listed.stat().st_mode & 0o777
                    names = listed.read_text(encoding="utf-8").splitlines()
                    line = {"list": value, "mode": mode, "names": names}
                    handle.write(json.dumps(line) + "\n")
                options[word] = [value]
            else:
                options[word] = [value]
        elif word.startswith("-"):
            return _refuse(word)
        else:
            positional.append(word)
    if not positional:
        return _refuse("no command")
    command, places = positional[0], [_place(p) for p in positional[1:]]
    if command not in ("lsf", "copy", "copyto", "check"):
        return _refuse(command)
    if command not in ("copy", "check") and (
        "--files-from-raw" in options or "--no-traverse" in options
    ):
        return _refuse(f"{command} with a list of files")
    if command == "lsf":
        if len(places) != 1 or options.get("--max-depth") != ["1"]:
            return _refuse("lsf needs --max-depth 1 and one folder")
        if options["exclude"]:
            return _refuse("lsf --exclude")
        return _lsf(places[0])
    if len(places) != 2:
        return _refuse(f"{command} needs two places")
    if command != "copy" and options["exclude"]:
        return _refuse(f"{command} --exclude")
    if "--max-depth" in options:
        return _refuse(f"{command} --max-depth")
    if "--checksum" in options and command not in ("copy", "copyto"):
        return _refuse(f"{command} --checksum")
    if command == "copy":
        return _copy(
            places[0],
            places[1],
            options["exclude"],
            names,
            checksum="--checksum" in options,
        )
    if command == "copyto":
        if not places[0].is_file():
            print("file not found", file=sys.stderr)
            return 3
        places[1].parent.mkdir(parents=True, exist_ok=True)
        data = places[0].read_bytes()
        damage = _root() / "damage"
        if damage.exists() and damage.read_text().strip() == places[0].name:
            data = _damaged(data)
        places[1].write_bytes(data)
        return 0
    return _check(places[0], places[1], names)


def main() -> None:
    """Run the made-up rclone with the arguments of the command line."""
    sys.exit(run(sys.argv[1:]))
