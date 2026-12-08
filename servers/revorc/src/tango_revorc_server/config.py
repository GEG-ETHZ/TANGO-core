# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The RevORC module's own config file: TANGO names it, the server reads it from its config folder.

TANGO sends only a file name. The server reads that file from the one folder it was started
with and refuses any name that could reach outside it, so a client cannot make the server
read an arbitrary file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from tango_universal_connector.contract.envelope import ModelConfigurationError

CONFIG_SUFFIXES = (".yaml", ".yml")
"""The file name endings a module config may have."""

RevOrcBackend = Literal["joblib", "portable"]
"""RevORC's model files: its scikit-learn bundles (``joblib``) or its exported models (``portable``)."""
ExpanderStageCount = Literal[1, 2]
"""The ORC's design: a one-stage or a two-stage expander."""


class RevOrcConfig(BaseModel):
    """What the module config sets; every key is required."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    backend: RevOrcBackend
    """Which of RevORC's model files to evaluate."""
    design_expander_stage_count: ExpanderStageCount
    """The ORC's design, which also selects the ORC's validity ranges."""


def config_path(config_dir: Path, name: str) -> Path:
    """Return the config file ``name`` in ``config_dir``, refusing any name that is not a file there.

    Raises:
        ModelConfigurationError: ``name`` is not a plain file name with a YAML ending, or no
            such file is in ``config_dir``.
    """
    if Path(name).name != name or not name.endswith(CONFIG_SUFFIXES):
        raise ModelConfigurationError(
            f"The config name {name!r} must be a plain file name ending in {' or '.join(CONFIG_SUFFIXES)}.",
        )
    path = config_dir / name
    if not path.is_file() or path.resolve().parent != config_dir.resolve():
        raise ModelConfigurationError(f"There is no config file {name!r} in RevORC's config folder.")
    return path


def read_config(config_dir: Path, name: str) -> RevOrcConfig:
    """Read and check the module config ``name`` from ``config_dir``.

    Raises:
        ModelConfigurationError: the file is missing, is not YAML, or does not set exactly
            the keys of ``RevOrcConfig`` with allowed values.
    """
    path = config_path(config_dir, name)
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ModelConfigurationError(f"The config file {name!r} is not valid YAML: {error}") from error
    if not isinstance(content, dict):
        raise ModelConfigurationError(f"The config file {name!r} must hold a mapping of keys to values.")
    try:
        return RevOrcConfig.model_validate(content)
    except ValidationError as error:
        raise ModelConfigurationError(f"The config file {name!r} is invalid: {error}") from error
