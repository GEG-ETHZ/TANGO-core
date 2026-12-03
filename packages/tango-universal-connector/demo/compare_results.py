# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Compare two result sets of the same TANGO run, value by value; wall-time fields are skipped.

``tango_core run --save-dir`` writes ``<stem>.results.yml``, ``<stem>.smry.csv`` and
``<stem>.econ.csv``. Two runs of the same computation must agree exactly, so floats are
compared with ``==``: any difference, however small, is reported.

Usage: ``python demo/compare_results.py <dir_a> <dir_b> <stem>``
"""

from __future__ import annotations

import csv
import math
import sys
from collections.abc import Sequence
from pathlib import Path

import yaml

WALL_TIME_MARKER = "solve_seconds"
"""Fields and columns whose name contains this measure wall time, which differs between any two runs."""
RESULT_FILES = ("results.yml", "smry.csv", "econ.csv")
"""The result files of one run, after ``<stem>.``."""
MAX_LISTED = 40
"""How many differences ``main`` lists."""


def is_skipped(key: object, skipped_keys: frozenset[str]) -> bool:
    """Return whether a key is left out of the comparison: wall time, or one of ``skipped_keys``."""
    return WALL_TIME_MARKER in str(key) or key in skipped_keys


def differences(a: object, b: object, path: str, skipped_keys: frozenset[str] = frozenset()) -> list[str]:
    """Return every place where ``a`` and ``b`` differ, exactly; wall time and ``skipped_keys`` excepted."""
    if isinstance(a, dict) and isinstance(b, dict):
        keys_a = {key for key in a if not is_skipped(key, skipped_keys)}
        keys_b = {key for key in b if not is_skipped(key, skipped_keys)}
        found = [f"{path}: keys in only one: {sorted(keys_a ^ keys_b, key=str)}"] if keys_a != keys_b else []
        for key in sorted(keys_a & keys_b, key=str):
            found += differences(a[key], b[key], f"{path}.{key}", skipped_keys)
        return found
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: lengths {len(a)} and {len(b)}"]
        return [
            line
            for i, (x, y) in enumerate(zip(a, b, strict=True))
            for line in differences(x, y, f"{path}[{i}]", skipped_keys)
        ]
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return []
    # Deliberately exact: the same computation must give the same float.
    return [] if a == b else [f"{path}: {a!r} and {b!r}"]


def csv_rows(path: Path) -> list[dict[str, str]]:
    """Read a CSV file, without its wall-time columns."""
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            {column: value for column, value in row.items() if WALL_TIME_MARKER not in column}
            for row in csv.DictReader(handle)
        ]


def read_result(path: Path) -> object:
    """Read one result file: YAML as data, CSV as rows."""
    if path.suffix == ".csv":
        return csv_rows(path)
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def result_differences(
    dir_a: Path,
    dir_b: Path,
    stem: str,
    skipped_keys: frozenset[str] = frozenset(),
) -> list[str]:
    """Return every difference between the result files of two runs of ``stem``, but in ``skipped_keys``.

    Raises:
        FileNotFoundError: A result file is missing from either directory.
    """
    found: list[str] = []
    for suffix in RESULT_FILES:
        name = f"{stem}.{suffix}"
        found += differences(read_result(dir_a / name), read_result(dir_b / name), name, skipped_keys)
    return found


def main(argv: Sequence[str] | None = None) -> int:
    """Compare ``<dir_a>`` and ``<dir_b>``; print the differences, and return 1 if there are any."""
    dir_a, dir_b, stem = (sys.argv[1:] if argv is None else list(argv))[:3]
    found = result_differences(Path(dir_a), Path(dir_b), stem)
    for line in found[:MAX_LISTED]:
        print(line)
    print(f"{len(found)} differences")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
