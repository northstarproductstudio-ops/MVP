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
