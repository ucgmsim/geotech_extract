"""Secrets read from the environment, and their removal from text."""

import os
import re

_MASK = "***"
_SIGNATURE = re.compile(r"(?i)([?&]sig=)[^&\s\"'<>]+")
_registered_secrets: set[str] = set()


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
    _registered_secrets.add(value)
    return value


def redact(text: str) -> str:
    """Remove secrets from text that is about to be shown or stored.

    Parameters
    ----------
    text : str
        Any text, for example a log line or an error message.

    Returns
    -------
    str
        The text with every secret returned by `get_secret`, and the value of
        every ``sig=`` URL query parameter, replaced by ``***``.
    """
    for secret in sorted(_registered_secrets, key=len, reverse=True):
        text = text.replace(secret, _MASK)
    return _SIGNATURE.sub(rf"\g<1>{_MASK}", text)
