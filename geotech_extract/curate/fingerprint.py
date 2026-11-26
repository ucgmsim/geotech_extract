"""The fingerprint of a trace: the same for two traces only if every value is."""

import hashlib
import math
import struct
from collections.abc import Iterable, Sequence

# Fixed 8-byte sentinel for NULL/NaN values. Distinct from any IEEE 754 double
# representation by construction (the leading 4 bytes are zero, the trailing
# 4 are ASCII 'NaN_').
_NULL_SENTINEL = b"\x00\x00\x00\x00NaN_"

# Type discriminator bytes — prefixed before each encoded value so that a
# string representation of a number never collides with the numeric encoding,
# and NULL/NaN never collides with either.
_TYPE_NULL = b"\x00"
_TYPE_NUMERIC = b"\x01"
_TYPE_STRING = b"\x02"


def _encode_value(v: object) -> bytes:
    """Write a value so that nothing, a number and words never look alike.

    Parameters
    ----------
    v : object
        A value of a row.

    Returns
    -------
    bytes
        A byte that says which of the three it is, then the value.
    """
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return _TYPE_NULL + _NULL_SENTINEL
    if isinstance(v, (int, float)) and math.isfinite(float(v)):
        return _TYPE_NUMERIC + struct.pack("<d", float(v))
    encoded = str(v).encode("utf-8")
    return _TYPE_STRING + struct.pack("<I", len(encoded)) + encoded


def compute_trace_hash(rows: Iterable[Sequence[object]]) -> bytes:
    """Make the fingerprint of the rows of a trace.

    Parameters
    ----------
    rows : Iterable[Sequence[object]]
        The rows in the order they are to be compared in (by depth), each
        with its values in one order of columns. A value is a number,
        nothing, or words (a blow count reported as ``N=50+``).

    Returns
    -------
    bytes
        A digest of 16 bytes. Two traces share it only if they have the
        same rows in the same order: nothing and not-a-number are one;
        numbers are compared as doubles, unrounded (so the count 12 is
        the number 12.0); words are compared as written, and never equal
        a number.
    """
    h = hashlib.blake2b(digest_size=16)
    for row in rows:
        for v in row:
            h.update(_encode_value(v))
    return h.digest()
