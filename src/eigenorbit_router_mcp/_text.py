"""Text for the assistant: amounts, and what other machines wrote."""

from __future__ import annotations

import unicodedata
from decimal import Decimal
from typing import Any


def usd(micro: int) -> str:
    """Exact dollars with at least two decimals: 377400 micro-USD is "0.3774"."""
    whole, _, fraction = f"{Decimal(micro) / 1_000_000:.6f}".partition(".")
    return f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"


def _is_visible(char: str) -> bool:
    """False for controls, format and tag characters, and variation selectors, all of
    which can carry text that a person does not see."""
    return not (
        char.isspace()
        or unicodedata.category(char).startswith("C")
        or "\ufe00" <= char <= "\ufe0f"
        or "\U000e0100" <= char <= "\U000e01ef"
    )


def outside(text: Any, limit: int = 300) -> str:
    """Text that this package did not write: visible, on one line, cut to `limit`."""
    visible = "".join(char if _is_visible(char) else " " for char in str(text))
    return " ".join(visible.split())[:limit]
