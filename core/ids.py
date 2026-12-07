"""Deterministic row ids.

A resolved fact row is derived data: the same raw row, rebuilt, must come out the same.
With a random primary key it never can, so the key is derived from what the row *is* —
the import it arrived in, the table it lands in and its row number within the import.
Rebuild twice and you get the same ids, which is what lets the phase-2 acceptance compare
the two results byte for byte instead of ignoring the columns that moved.
"""

from __future__ import annotations

import uuid

# Fixed namespace. Changing it changes every derived id, so it never changes.
FACT_NAMESPACE = uuid.UUID("6f1b7e0c-2a2f-5c4e-9a1b-3d5f8c0e7a42")


def fact_id(import_id: str, table: str, row_no: int) -> uuid.UUID:
    return uuid.uuid5(FACT_NAMESPACE, f"{import_id}|{table}|{row_no}")


def extra_id(import_id: str, row_no: int, variable: str) -> uuid.UUID:
    """Id for a core.extra_value row.

    extra_value holds one row per (source row, variable), so the row number alone does
    not identify a row: a source row carrying three tier-2 values would derive the same
    id three times and the insert would collide with itself. The variable completes it.
    """
    return uuid.uuid5(FACT_NAMESPACE, f"{import_id}|extra_value|{row_no}|{variable}")
