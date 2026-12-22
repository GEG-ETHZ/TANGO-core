# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A session's template: named relative to the module's template folder, and found only inside it."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from tango_module_sdk.contract.envelope import ModelConfigurationError
from tango_module_sdk.contract.subsurface_loop import LoopGeometry, LoopSetup
from tango_module_sdk.contract.surface_plant import PlantSetup
from tango_module_sdk.templates import template_file

GEOMETRY = LoopGeometry(
    injection_length=8000.0,
    horizontal_length=4000.0,
    production_length=8000.0,
    diameter=0.311,
    pipe_roughness=5.5e-5,
)
"""A loop's well, for the loop's setup."""


def write_template(folder: Path, name: str) -> Path:
    """Write a template ``name`` under ``folder`` and return its path."""
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("template\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("name", ["raft.yaml", "designs/two_stage.yaml"])
def test_a_name_in_the_template_folder_is_accepted_by_both_contracts(name: str) -> None:
    """A file name, or a path inside the folder with ``/``, is a template name."""
    assert LoopSetup(template=name, geometry=GEOMETRY).template == name
    assert PlantSetup(template=name, fluid="H2O").template == name


@pytest.mark.parametrize(
    "name",
    ["", "/etc/hosts", "../secret.yaml", "designs/../../secret.yaml", "designs\\a.yaml"],
)
def test_a_name_that_is_empty_absolute_climbs_or_uses_a_backslash_is_refused(name: str) -> None:
    """The contract refuses a name that could leave the folder before a module sees it."""
    with pytest.raises(ValidationError):
        LoopSetup(template=name, geometry=GEOMETRY)
    with pytest.raises(ValidationError):
        PlantSetup(template=name, fluid="H2O")


def test_a_template_in_the_folder_is_found(tmp_path: Path) -> None:
    """``template_file`` returns the file the name gives, in a subfolder too."""
    path = write_template(tmp_path, "designs/two_stage.yaml")

    assert template_file(tmp_path, "designs/two_stage.yaml") == path.resolve()


def test_a_missing_template_is_refused_without_the_folder(tmp_path: Path) -> None:
    """A template that is not there is a configuration error naming it, not the server's folder."""
    with pytest.raises(ModelConfigurationError, match="no template 'absent.yaml'") as raised:
        template_file(tmp_path, "absent.yaml")

    assert str(tmp_path) not in str(raised.value)


def test_a_folder_is_not_a_template(tmp_path: Path) -> None:
    """A name that gives a folder is no template."""
    (tmp_path / "designs").mkdir()

    with pytest.raises(ModelConfigurationError, match="no template"):
        template_file(tmp_path, "designs")


def test_a_link_leading_out_of_the_folder_is_refused(tmp_path: Path) -> None:
    """A link in the template folder pointing outside it is refused, without naming either folder."""
    outside = write_template(tmp_path / "outside", "secret.yaml")
    folder = tmp_path / "templates"
    folder.mkdir()
    (folder / "linked.yaml").symlink_to(outside)

    with pytest.raises(ModelConfigurationError, match="leads out of") as raised:
        template_file(folder, "linked.yaml")

    assert str(tmp_path) not in str(raised.value)
