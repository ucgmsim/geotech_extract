"""What the bot may say to people: the words of ``gex`` that are safe to show.

When the bot stops for a person, it writes a note with the words that ``gex``
gave. Those words can name a file of the mirror, and the file names of the
mirror can hold names and addresses of people. The note can be read by more
people than the mirror. So a line that names a file under the mirror, the
archive or staging is kept back, and the note says only that a line was kept
back. The log, which fewer people read, keeps the whole text.

What is caught: a path that holds the name of a folder (``mirror``,
``archive`` or ``staging``), then ``/``, then something more.

What is NOT caught: the name of a file with no folder in front of it (for
example ``cannot read CPT 4.pdf``), and a path written with backslashes.
So a caller must give `safe` only the lines that the package itself wrote
for a person (the lines of a step's output that begin ``Error:``). It must
never give the last lines of a step's log: they can hold the warning of a
library with the name of a file.

The check is on the text alone. No file is read, and no path is checked.
A line that names only the sync's own folders (``state``, the lock, the
``report.txt`` of a run, or the mirror folder itself) is kept: a person needs
those words to find the trouble.

When you would change it: a new folder of the sync that holds files of NZGD
is a new name in ``_PATH_OF_THE_MIRROR``.
"""

import re

from geotech_extract.bot.decide import Act, Decision
from geotech_extract.credentials import redact

KEPT_BACK = "(a line that names a file of the mirror is kept back: see the log)"
"""The one line that stands in the place of lines that name files."""

MAX_LINES = 20
"""The most lines of a text, the line about left-out lines included."""

MAX_CHARS = 300
"""The most characters of a line."""

# It matches a path under a folder of the sync that holds files of NZGD: the
# name `mirror`, `archive` or `staging` as a whole name (not the end of
# another name, such as `my_archive`), then `/`, then at least one more
# character that is not a space. The path may be relative or full.
# `mirror/` followed by a space, or at the end of a line, is kept on purpose:
# it names the folder, not a file in it.
_PATH_OF_THE_MIRROR = re.compile(r"(?<![\w.-])(?:mirror|archive|staging)/\S")


def safe(text: str) -> str:
    """Give the words of ``gex`` in a form that people may read.

    Parameters
    ----------
    text : str
        The words that ``gex`` gave. Give only the lines that the package
        wrote for a person (the lines that begin ``Error:``), never the tail
        of a log. They may name files, or hold a secret.

    Returns
    -------
    str
        The text where each line that names a file under the mirror, the
        archive or staging is replaced by `KEPT_BACK` (once for lines in a
        row), where secrets are removed, and that has at most `MAX_LINES`
        lines of at most `MAX_CHARS` characters. If lines are left out, the
        last line says how many. Only a path with a folder name and ``/`` is
        caught. The name of a file with no folder in front of it, and a path
        written with backslashes, pass through.
    """
    lines: list[str] = []
    for line in text.splitlines():
        if _PATH_OF_THE_MIRROR.search(line):
            line = KEPT_BACK
            if lines and lines[-1] == KEPT_BACK:
                continue
        lines.append(line)
    lines = redact("\n".join(lines)).splitlines()
    if len(lines) > MAX_LINES:
        left_out = len(lines) - (MAX_LINES - 1)
        lines = lines[: MAX_LINES - 1]
        lines.append(f"... and {left_out} more lines: see the log")
    return "\n".join(line[:MAX_CHARS] for line in lines)


def line_for(decision: Decision) -> str:
    """Give a decision as one line for people.

    Parameters
    ----------
    decision : Decision
        What the bot decided.

    Returns
    -------
    str
        ``<act>: <why>`` on one line (each run of white space made one
        space), cut to `MAX_CHARS` characters.
    """
    line = " ".join(f"{decision.act.value}: {decision.why}".split())
    return line[:MAX_CHARS]


ACT_WORDS = {
    Act.GIVE_A_RUN: "gave a run",
    Act.TRY_LATER: "tried later",
    Act.END_QUIETLY: "ended quietly",
    Act.WAIT_FOR_NZGD: "waits for NZGD",
    Act.GO_ON: "went on",
    Act.NEEDS_A_PERSON: "a person is needed",
}
"""What each act is called in the lines of ``gex bot status``."""


def plain_did(did: str) -> str:
    """Give the line of a firing with the code name of its act in plain words.

    The firing's line is kept as ``<act>: <why>`` in the memory. A person who
    reads ``gex bot status`` should not have to know the code names.

    Parameters
    ----------
    did : str
        The line that a firing kept.

    Returns
    -------
    str
        The line with a leading ``<act>: `` replaced by the words of
        :data:`ACT_WORDS`; any other line as it is.
    """
    for act, plain in ACT_WORDS.items():
        if did.startswith(f"{act.value}: "):
            return f"{plain}: {did[len(act.value) + 2 :]}"
    return did
