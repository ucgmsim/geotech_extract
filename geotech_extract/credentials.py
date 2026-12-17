"""Secrets read from the environment, and their removal from text.

The sync reads the API key with :func:`get_secret` (``sync.common.read_key``,
from ``NZGD_API_KEY``), which remembers it. :func:`redact` takes every secret
so read, and the signature of every signed link, out of a text before it is
shown or stored: by ``logs.py``, ``cli.py`` and the sync; ``config.py``
refuses a setting that it would change. Be careful: the API key must never
reach a log, a report or a message (AGENTS.md, rule 2).
``tests/test_credentials.py`` pins each form of a signature that is removed.
"""

import functools
import os
import re

_MASK = "***"
_registered_secrets: set[str] = set()

# A character of a URL, percent-encoded once or more: "%26", "%2526", ...
_ENCODED_AMPERSAND = r"%(?:25)*26"
_ENCODED_QUESTION_MARK = r"%(?:25)*3F"
_ENCODED_EQUALS = r"%(?:25)*3D"
# The signature of a signed link: the name `sig` after a boundary and before
# a separator (the head), then its value. The value is replaced; the head is
# kept. The forms are those of a URL as written, as HTML and JSON escape it,
# percent-encoded as a whole, and as a parsed query is printed ("sig": "v").
_SIGNATURE = re.compile(
    r"(?i)(?P<head>"
    # The boundary: the start of the text, or what may come before a
    # parameter's name.
    r"(?:^|[\s\"'?&;]"
    rf"|{_ENCODED_AMPERSAND}|{_ENCODED_QUESTION_MARK}"
    r"|\\u0026|\\u003F)"
    r"sig"
    # The separator: `=` as written or escaped, or the end of a quoted name
    # followed by the opening quote of its value.
    rf"(?:=|{_ENCODED_EQUALS}|\\u003D"
    # No two runs of white space may meet: their splits are tried one by one.
    r"|\\?[\"']\s*[:,]\s*(?:[\[(]\s*)?\\?[\"'])"
    r")"
    # The value runs to the next delimiter.
    rf"(?:(?!{_ENCODED_AMPERSAND})[^&;\s\"'<>\\])+"
)


class MissingSecretError(RuntimeError):
    """Raised when a required secret is not available in the environment."""


def get_secret(env_var: str) -> str:
    """Read a secret from an environment variable.

    The value is remembered so that `redact` can remove it from any text.

    Parameters
    ----------
    env_var : str
        The name of the environment variable holding the secret.

    Returns
    -------
    str
        The secret, without surrounding whitespace.

    Raises
    ------
    MissingSecretError
        If the variable is unset, empty or only whitespace. The message names
        the variable and never contains a value.
    """
    value = os.environ.get(env_var, "").strip()
    if not value:
        raise MissingSecretError(
            f"environment variable {env_var} is not set or is empty"
        )
    register_secret(value)
    return value


def register_secret(value: str) -> None:
    """Remember a secret that was not read from a variable, so that `redact` removes it.

    The address of the bot's Slack channel is one: it comes from a file.

    Parameters
    ----------
    value : str
        The secret. A value that is empty or only white space is not kept.
    """
    value = value.strip()
    if value:
        _registered_secrets.add(value)


@functools.cache
def _written_forms(secret: str) -> re.Pattern[str]:
    """Make the pattern of a secret as written or percent-encoded.

    Parameters
    ----------
    secret : str
        A secret.

    Returns
    -------
    re.Pattern
        A pattern that matches the secret with each of its characters as it
        is or percent-encoded, in capitals or small letters.
    """
    pieces = []
    for character in secret:
        encoded = "".join(
            "%"
            + "".join(
                f"[{digit}{digit.lower()}]" if digit.isalpha() else digit
                for digit in f"{byte:02X}"
            )
            for byte in character.encode("utf-8")
        )
        pieces.append(f"(?:{re.escape(character)}|{encoded})")
    return re.compile("".join(pieces))


def redact(text: str) -> str:
    """Remove secrets from text that is about to be shown or stored.

    Parameters
    ----------
    text : str
        Any text, for example a log line or an error message.

    Returns
    -------
    str
        The text with every secret returned by `get_secret`, as written or
        percent-encoded, and the value of every signature of a signed link
        (the ``sig`` parameter, however the link is written) replaced by
        ``***``.
    """
    for secret in sorted(_registered_secrets, key=len, reverse=True):
        text = _written_forms(secret).sub(_MASK, text)
    return _SIGNATURE.sub(rf"\g<head>{_MASK}", text)
