# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The module config: read by name from the config folder only, and checked key by key."""

from __future__ import annotations

from pathlib import Path

import pytest
from points import CONFIG, CONFIG_DIR

from tango_revorc_server.config import RevOrcConfig, read_config
from tango_universal_connector.contract.envelope import ModelConfigurationError

VALID = "backend: joblib\ndesign_expander_stage_count: 2\n"


def write_config(folder: Path, name: str, content: str) -> Path:
    """Write ``content`` to ``folder / name`` and return the folder."""
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(content, encoding="utf-8")
    return folder


def test_shipped_config_is_read() -> None:
    """The config the server ships reads as the one-stage design on RevORC's scikit-learn bundles."""
    assert read_config(CONFIG_DIR, CONFIG) == RevOrcConfig(backend="joblib", design_expander_stage_count=1)


def test_config_in_another_folder_is_read(tmp_path: Path) -> None:
    """A config is read from whichever folder the server was started with, with either YAML ending."""
    folder = write_config(tmp_path / "configs", "two_stage.yml", VALID)

    assert read_config(folder, "two_stage.yml").design_expander_stage_count == 2


@pytest.mark.parametrize(
    "name",
    ["../revorc_module.yaml", "/etc/hosts", "nested/revorc_module.yaml", "revorc_module.txt", "."],
)
def test_name_that_is_not_a_plain_yaml_file_name_is_refused(name: str) -> None:
    """A name with a folder in it, an absolute path or another ending never reaches the file system."""
    with pytest.raises(ModelConfigurationError, match="plain file name"):
        read_config(CONFIG_DIR, name)


def test_missing_config_is_refused_without_the_folder_path(tmp_path: Path) -> None:
    """A missing config is a configuration error whose message does not reveal the server's folder."""
    with pytest.raises(ModelConfigurationError, match="no config file 'absent.yaml'") as raised:
        read_config(tmp_path, "absent.yaml")

    assert str(tmp_path) not in str(raised.value)


def test_link_leading_out_of_the_folder_is_refused(tmp_path: Path) -> None:
    """A link in the config folder pointing outside it is treated as no file."""
    outside = write_config(tmp_path / "outside", "secret.yaml", VALID)
    folder = tmp_path / "configs"
    folder.mkdir()
    (folder / "linked.yaml").symlink_to(outside / "secret.yaml")

    with pytest.raises(ModelConfigurationError, match="no config file 'linked.yaml'"):
        read_config(folder, "linked.yaml")


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("backend: [joblib\n", "not valid YAML"),
        ("- joblib\n- 1\n", "mapping"),
        ("", "mapping"),
        ("backend: joblib\n", "design_expander_stage_count"),
        ("backend: onnx\ndesign_expander_stage_count: 1\n", "backend"),
        ("backend: joblib\ndesign_expander_stage_count: 3\n", "design_expander_stage_count"),
        (VALID + "variant: inverse_cop\n", "variant"),
    ],
)
def test_invalid_config_is_refused(tmp_path: Path, content: str, message: str) -> None:
    """A config that is not YAML, not a mapping, lacks a key, has an unknown key or a bad value is refused."""
    folder = write_config(tmp_path, "module.yaml", content)

    with pytest.raises(ModelConfigurationError, match=message):
        read_config(folder, "module.yaml")
