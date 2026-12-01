# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The interface through which components report their costs and output to the economic component."""

from __future__ import annotations

import pytest

from tango_core.components.surface.base import SurfaceComponent
from tango_core.core.stream import Stream
from tango_core.core.time_stepping import TimeStep


class _SurfaceWithoutNetOutput(SurfaceComponent):
    """A surface that solves but does not say what it delivers."""

    def init(self) -> None:
        """Nothing to set up."""

    def solve(self, inlet: Stream, step: TimeStep) -> Stream:  # noqa: ARG002
        """Pass the stream through."""
        return inlet


def test_surface_without_net_output_cannot_be_built() -> None:
    """A surface class that does not implement ``net_output`` fails when built, not at the end of the run."""
    with pytest.raises(TypeError, match="net_output"):
        _SurfaceWithoutNetOutput.model_construct()
