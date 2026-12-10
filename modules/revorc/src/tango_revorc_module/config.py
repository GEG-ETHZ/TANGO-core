# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The RevORC module's template: TANGO names it, the server reads it from its template folder.

TANGO sends only the template's name. The server reads it from the one folder it was started
with (``--template-dir``); the SDK's ``template_file`` refuses any name that leads outside it,
so a client cannot make the server read an arbitrary file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from tango_module_sdk.contract.envelope import ModelConfigurationError
from tango_module_sdk.templates import template_file

TEMPLATE_SUFFIXES = (".yaml", ".yml")
"""The file name endings a RevORC template may have."""

RevOrcBackend = Literal["joblib", "portable"]
"""RevORC's model files: its scikit-learn bundles (``joblib``) or its exported models (``portable``)."""
ExpanderStageCount = Literal[1, 2]
"""The ORC's design: a one-stage or a two-stage expander."""


class RevOrcConfig(BaseModel):
    """What a RevORC template sets; every key is required."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    backend: RevOrcBackend
    """Which of RevORC's model files to evaluate."""
    design_expander_stage_count: ExpanderStageCount
    """The ORC's design, which also selects the ORC's validity ranges."""


def read_config(template_dir: Path, template: str) -> RevOrcConfig:
    """Read and check the template ``template`` from ``template_dir``.

    Raises:
        ModelConfigurationError: the name has no YAML ending, the file is not in the folder,
            is not YAML, or does not set exactly the keys of ``RevOrcConfig`` with allowed values.
    """
    if not template.endswith(TEMPLATE_SUFFIXES):
        raise ModelConfigurationError(
            f"The template {template!r} must end in {' or '.join(TEMPLATE_SUFFIXES)}.",
        )
    path = template_file(template_dir, template)
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ModelConfigurationError(f"The template {template!r} is not valid YAML: {error}") from error
    if not isinstance(content, dict):
        raise ModelConfigurationError(f"The template {template!r} must hold a mapping of keys to values.")
    try:
        return RevOrcConfig.model_validate(content)
    except ValidationError as error:
        raise ModelConfigurationError(f"The template {template!r} is invalid: {error}") from error
