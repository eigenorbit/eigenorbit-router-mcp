"""Text for the assistant: amounts, and what other machines wrote."""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any


# Whitespace, control characters, and the invisible ones that reorder or hide text.
_NOT_PLAIN = re.compile(
    r"[\s\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]+"
)


def usd(micro: int) -> str:
    """Exact dollars with at least two decimals: 377400 micro-USD is "0.3774"."""
    whole, _, fraction = f"{Decimal(micro) / 1_000_000:.6f}".partition(".")
    return f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"


def outside(text: Any, limit: int = 300) -> str:
    """Text that this package did not write, on one line and cut to `limit`."""
    return _NOT_PLAIN.sub(" ", str(text)).strip()[:limit]
