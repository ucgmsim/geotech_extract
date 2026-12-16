"""A made-up ``rclone`` for local folders, for the tests of the upload.

A test writes a small executable file that runs :func:`main`, and gives its
path as ``Storage.rclone``. The program knows ``lsf`` (with
``--max-depth 1``), ``copy`` (with ``--exclude NAME``), ``copyto`` and
``check``, and the option ``--config PATH``, which it only notes. A remote
``made-up:some/folder`` stands for ``<FAKE_RCLONE_ROOT>/some/folder``.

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


def _copy(source: Path, target: Path, excluded: list[str]) -> int:
    """Copy the files of a folder into another; never delete."""
    damage = _root() / "damage"
    name = damage.read_text().strip() if damage.exists() else None
    if not source.is_dir():
        print("directory not found", file=sys.stderr)
        return 3
    for path, data in _files(source).items():
        if Path(path).name in excluded:
            continue
        if Path(path).name == name:
            data = _damaged(data)
        (target / path).parent.mkdir(parents=True, exist_ok=True)
        if (target / path).is_file() and (target / path).read_bytes() == data:
            continue
        (target / path).write_bytes(data)
    target.mkdir(parents=True, exist_ok=True)
    return 0


def _check(first: Path, second: Path) -> int:
    """Compare two folders both ways, by content."""
    if not first.is_dir() or not second.is_dir():
        print("directory not found", file=sys.stderr)
        return 3
    one, two = _files(first), _files(second)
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
    positional: list[str] = []
    while rest:
        word = rest.pop(0)
        if word in ("--config", "--max-depth", "--exclude"):
            if not rest:
                return _refuse(word)
            value = rest.pop(0)
            if word == "--exclude":
                options["exclude"].append(value)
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
    if command == "copy":
        return _copy(places[0], places[1], options["exclude"])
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
    return _check(places[0], places[1])


def main() -> None:
    """Run the made-up rclone with the arguments of the command line."""
    sys.exit(run(sys.argv[1:]))
