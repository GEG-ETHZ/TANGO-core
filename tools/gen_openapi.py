# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Write each contract's OpenAPI document to packages/tango-module-sdk/openapi/, one JSON file each.

Run from the repository root after a contract changes:

    uv run python tools/gen_openapi.py

The module SDK's tests (tests/test_openapi_files.py) fail while a file differs from the document
the SDK builds, so a changed contract cannot go unpublished.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from tango_module_sdk.server import CONTRACT_DOCUMENTS, OpenApiDocument

OPENAPI_DIR = Path(__file__).resolve().parents[1] / "packages" / "tango-module-sdk" / "openapi"
"""Where the SDK publishes one OpenAPI file per contract."""
JSON_INDENT = 2
"""Indentation of the written files, so a contract change reads as a small diff."""

logger = logging.getLogger(__name__)


def as_json(document: OpenApiDocument) -> str:
    """Return ``document`` as the file holds it: indented, in FastAPI's order, ending in a newline."""
    return json.dumps(document, indent=JSON_INDENT, ensure_ascii=False) + "\n"


def write_documents(openapi_dir: Path) -> list[Path]:
    """Write each contract's document to ``openapi_dir`` and return the files that changed."""
    openapi_dir.mkdir(parents=True, exist_ok=True)
    changed = []
    for document in CONTRACT_DOCUMENTS:
        path = openapi_dir / document.file_name
        text = as_json(document.build())
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
            changed.append(path)
    return changed


def main() -> None:
    """Write the documents and say which files changed."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    changed = write_documents(OPENAPI_DIR)
    for path in changed:
        logger.info("Wrote %s", path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path)
    if not changed:
        logger.info("Every OpenAPI file is up to date.")


if __name__ == "__main__":
    main()
