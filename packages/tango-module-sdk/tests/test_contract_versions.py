# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""A contract's version is MAJOR.MINOR, and a client accepts a server of its major and no newer minor."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tango_module_sdk.contract.envelope import ContractVersion, ServiceInfo, TrialMode
from tango_module_sdk.contract.subsurface_loop import SUBSURFACE_LOOP
from tango_module_sdk.contract.surface_plant import SURFACE_PLANT


def test_a_version_reads_and_writes_as_major_dot_minor() -> None:
    """``"2.1"`` is major 2, minor 1, and is written back the same."""
    version = ContractVersion.parse("2.1")

    assert (version.major, version.minor) == (2, 1)
    assert str(version) == "2.1"


@pytest.mark.parametrize("text", ["2", "2.0.1", "two.zero", "", "-1.0", "2.x", " 2.0"])
def test_a_version_that_is_not_major_dot_minor_is_refused(text: str) -> None:
    """Anything but two whole numbers joined by a dot is refused."""
    with pytest.raises(ValueError, match="MAJOR.MINOR"):
        ContractVersion.parse(text)


@pytest.mark.parametrize(
    ("served", "accepted"),
    [("2.3", True), ("2.0", True), ("2.4", False), ("1.3", False), ("3.0", False)],
)
def test_a_client_accepts_its_major_and_no_newer_minor(served: str, accepted: bool) -> None:
    """A client of 2.3 accepts servers of 2.0 to 2.3: an older minor only lacks optional answer fields."""
    assert ContractVersion.parse("2.3").accepts(ContractVersion.parse(served)) is accepted


def test_every_contract_has_a_major_dot_minor_version() -> None:
    """The contracts carry their version as MAJOR.MINOR."""
    assert isinstance(SUBSURFACE_LOOP.version, ContractVersion)
    assert isinstance(SURFACE_PLANT.version, ContractVersion)


def test_a_server_info_with_a_version_that_is_not_major_dot_minor_is_refused() -> None:
    """The info answer carries the version as text, in the same MAJOR.MINOR form."""
    with pytest.raises(ValidationError, match="contract_version"):
        ServiceInfo(
            contract="subsurface-loop",
            contract_version="2",
            model="RAFT",
            trial_mode=TrialMode.REPEATABLE,
        )
