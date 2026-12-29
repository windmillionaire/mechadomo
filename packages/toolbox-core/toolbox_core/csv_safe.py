"""CSV formula-injection neutralization helpers for Personal Toolbox exports."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

_FORMULA_PREFIX_CHARS = frozenset({"=", "+", "-", "@", "\t", "\r"})


def sanitize_csv_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula triggers in exported CSV string cells.

    Leaves ``None``, numbers, and booleans intact so numeric values remain unquoted
    when serialized by ``csv.writer``. Any string whose first character (or first
    non-space character) is one of ``=``, ``+``, ``-``, ``@``, ``\\t``, or ``\\r``
    is prefixed with a single quote ``'``.
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = str(value)
    if not text:
        return text
    stripped = text.lstrip(" ")
    if text[0] in _FORMULA_PREFIX_CHARS or (stripped and stripped[0] in _FORMULA_PREFIX_CHARS):
        return f"'{text}"
    return text


def sanitize_csv_row(row: Sequence[Any]) -> list[Any]:
    """Return a copy of ``row`` with all cells neutralized against CSV formula injection."""
    return [sanitize_csv_cell(cell) for cell in row]


def sanitize_csv_dict(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return a dict copy with all values neutralized for ``csv.DictWriter``."""
    return {k: sanitize_csv_cell(v) for k, v in row.items()}


__all__ = [
    "sanitize_csv_cell",
    "sanitize_csv_dict",
    "sanitize_csv_row",
]
