# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``tango_core init`` copies a runnable project: the templates, and the RAFT example's module files.

The files ship in the wheel only (``force-include`` in ``pyproject.toml``); an editable install
has none, so these tests run where tango-core is installed as users get it (CI's plain install).
"""

from __future__ import annotations

import importlib.resources
from pathlib import Path

import pytest
import yaml

from tango_core.cli import _build_parser, _cmd_init
from tango_core.external.modules_file import InProcessModule, ModulesFile

RAFT_EXAMPLE = "AGS_ORC_electric_raft.yml"
"""The RAFT example's scenario."""

pytestmark = pytest.mark.skipif(
    not (importlib.resources.files("tango_core") / "templates").is_dir(),
    reason="an editable install ships no templates; the plain-install tests run this",
)


def init(dest: Path) -> int:
    """Run ``tango_core init dest --no-apps`` and return its exit code."""
    return _cmd_init(_build_parser().parse_args(["init", str(dest), "--no-apps"]), "WARNING")


def test_init_copies_a_runnable_raft_case(tmp_path: Path) -> None:
    """The RAFT example's scenario, its modules file, and RAFT's template and mesh arrive together."""
    assert init(tmp_path) == 0

    scenario = yaml.safe_load((tmp_path / "templates" / RAFT_EXAMPLE).read_text(encoding="utf-8"))
    loop = scenario["components"]["grouped_subsurface"]
    run = ModulesFile.from_file(tmp_path / "modules" / "modules.yml").run_of(loop["module"])
    assert isinstance(run, InProcessModule)
    template_path = tmp_path / run.template_dir / loop["template"]
    template = yaml.safe_load(template_path.read_text(encoding="utf-8"))
    assert (template_path.parent / template["mesh"]["file"]).is_file()


def test_init_leaves_existing_module_files_as_they_are(tmp_path: Path) -> None:
    """A project's own modules folder is never overwritten."""
    modules = tmp_path / "modules"
    modules.mkdir()
    (modules / "modules.yml").write_text("mine\n", encoding="utf-8")

    assert init(tmp_path) == 0

    assert (modules / "modules.yml").read_text(encoding="utf-8") == "mine\n"
