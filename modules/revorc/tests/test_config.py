# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""The template: read by name from the template folder only, and checked key by key."""

from __future__ import annotations

from pathlib import Path

import pytest
from points import TEMPLATE, TEMPLATE_DIR

from tango_module_sdk.contract.envelope import ModelConfigurationError
from tango_revorc_module.config import RevOrcConfig, read_config

VALID = "backend: joblib\ndesign_expander_stage_count: 2\n"


def write_template(folder: Path, name: str, content: str) -> Path:
    """Write ``content`` to ``folder / name`` and return the folder."""
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(content, encoding="utf-8")
    return folder


def test_shipped_template_is_read() -> None:
    """The template the server ships reads as the one-stage design on RevORC's scikit-learn bundles."""
    assert read_config(TEMPLATE_DIR, TEMPLATE) == RevOrcConfig(
        backend="joblib",
        design_expander_stage_count=1,
    )


def test_template_in_another_folder_is_read(tmp_path: Path) -> None:
    """A template is read from whichever folder the server was started with, with either YAML ending."""
    folder = write_template(tmp_path / "templates", "two_stage.yml", VALID)

    assert read_config(folder, "two_stage.yml").design_expander_stage_count == 2


def test_template_in_a_subfolder_is_read(tmp_path: Path) -> None:
    """A template may sit in a subfolder of the template folder."""
    write_template(tmp_path / "designs", "two_stage.yaml", VALID)

    assert read_config(tmp_path, "designs/two_stage.yaml").design_expander_stage_count == 2


@pytest.mark.parametrize("name", ["revorc_module.txt", ".", "/etc/hosts"])
def test_name_without_a_yaml_ending_is_refused(name: str) -> None:
    """A name with another ending never reaches the file system."""
    with pytest.raises(ModelConfigurationError, match="must end in"):
        read_config(TEMPLATE_DIR, name)


def test_name_leading_out_of_the_folder_is_refused() -> None:
    """A name climbing out of the template folder is refused, even when the file it reaches exists."""
    with pytest.raises(ModelConfigurationError, match="leads out of"):
        read_config(TEMPLATE_DIR / "nested", "../revorc_module.yaml")


def test_missing_template_is_refused_without_the_folder_path(tmp_path: Path) -> None:
    """A missing template is a configuration error whose message does not reveal the server's folder."""
    with pytest.raises(ModelConfigurationError, match="no template 'absent.yaml'") as raised:
        read_config(tmp_path, "absent.yaml")

    assert str(tmp_path) not in str(raised.value)


def test_link_leading_out_of_the_folder_is_refused(tmp_path: Path) -> None:
    """A link in the template folder pointing outside it is refused, without revealing either folder."""
    outside = write_template(tmp_path / "outside", "secret.yaml", VALID)
    folder = tmp_path / "templates"
    folder.mkdir()
    (folder / "linked.yaml").symlink_to(outside / "secret.yaml")

    with pytest.raises(ModelConfigurationError, match="leads out of") as raised:
        read_config(folder, "linked.yaml")

    assert str(tmp_path) not in str(raised.value)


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
def test_invalid_template_is_refused(tmp_path: Path, content: str, message: str) -> None:
    """A template that is not YAML, not a mapping, lacks a key, has an unknown key or a bad value is refused."""
    folder = write_template(tmp_path, "module.yaml", content)

    with pytest.raises(ModelConfigurationError, match=message):
        read_config(folder, "module.yaml")
