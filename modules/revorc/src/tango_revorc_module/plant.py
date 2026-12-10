# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""RevORC behind the surface-plant contract: the stateless model the SDK's server serves.

One ``RevOrcPlant`` serves one session. ``describe`` reads the module config TANGO names and
reports RevORC's modes, the inputs each needs and its declared ranges in SI units;
``evaluate`` sends a batch of operating points to RevORC's ``predict_batch`` in one call and
returns one result per point. RevORC keeps nothing between calls, so neither does this.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import revorchp_sm
from revorchp_sm.api import predict_batch, validity_bounds

from tango_module_sdk.contract.envelope import ModelConfigurationError, ModelPhysicsError
from tango_module_sdk.contract.surface_plant import (
    OperatingPoints,
    PlantMode,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_revorc_module.config import RevOrcConfig, read_config
from tango_revorc_module.mapping import REQUIRED_INPUTS, point_result, revorc_row, validity_ranges

MODEL_NAME = "RevORCHP-SM"
"""The model, as the session reports it."""
WATER_NAMES = frozenset({"h2o", "water"})
"""TANGO's names for water, in lower case: RevORC's models are fitted for water as the brine."""
ORC_MODELS: Mapping[int, str] = {1: "orc_one_stage", 2: "orc_two_stage"}
"""RevORC's ORC model for each expander design."""
HP_MODEL = "hp"
"""RevORC's heat-pump model."""
EXPANDER_DESIGNS: Mapping[int, str] = {1: "one-stage", 2: "two-stage"}
"""Each expander design in words."""
MODES = (PlantMode.POWER, PlantMode.HEAT, PlantMode.OFF)
"""Every mode RevORC supports."""


class RevOrcPlant:
    """One session's RevORC module, configured by the module config TANGO names."""

    def __init__(self, config_dir: Path) -> None:
        """Serve the module configs in ``config_dir``."""
        self._config_dir = config_dir
        self._config: RevOrcConfig | None = None

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Read the module config ``setup`` names and report RevORC's modes, inputs and ranges.

        Raises:
            ModelConfigurationError: the brine is not water, or the config is missing or invalid.
        """
        if setup.fluid.lower() not in WATER_NAMES:
            raise ModelConfigurationError(
                f"RevORC's models are fitted for water as the brine; TANGO's brine is {setup.fluid!r}.",
            )
        config = read_config(self._config_dir, setup.config)
        self._config = config
        return plant_settings(config)

    def evaluate(self, points: OperatingPoints) -> PlantResults:
        """Evaluate every point in one call to RevORC and return one result per point, in order.

        Raises:
            ModelConfigurationError: a point lacks an input its mode needs.
            ModelPhysicsError: RevORC refuses a point, for example one whose brine cannot run the ORC.
        """
        if self._config is None:
            raise RuntimeError(
                "RevOrcPlant.evaluate called before describe; the SDK's server describes first.",
            )
        stage_count = self._config.design_expander_stage_count
        rows = [revorc_row(point, position, stage_count) for position, point in enumerate(points.points)]
        try:
            answers = predict_batch(rows, backend=self._config.backend)
        except ValueError as error:
            notes = "; ".join(getattr(error, "__notes__", []))
            raise ModelPhysicsError(
                f"RevORC refused an operating point: {error} ({notes}; rows are the points in order).",
            ) from error
        return PlantResults(
            points=[
                point_result(point, answer) for point, answer in zip(points.points, answers, strict=True)
            ],
        )


def plant_settings(config: RevOrcConfig) -> PlantSettings:
    """Return what a session with ``config`` reports: the model, its modes, inputs and ranges in SI."""
    stage_count = config.design_expander_stage_count
    orc_bounds = validity_bounds(ORC_MODELS[stage_count])["declared_bounds"]
    hp_bounds = validity_bounds(HP_MODEL)["declared_bounds"]
    return PlantSettings(
        model=MODEL_NAME,
        model_version=revorchp_sm.__version__,
        unit=(
            "one nominal RevORC module (reversible ORC and heat pump, 1 MW heat-pump design, "
            f"10 kg/s brine) with the {EXPANDER_DESIGNS[stage_count]} expander design"
        ),
        modes=list(MODES),
        required_inputs={mode: list(REQUIRED_INPUTS[mode]) for mode in MODES},
        validity={
            PlantMode.POWER: validity_ranges(orc_bounds),
            PlantMode.HEAT: validity_ranges(hp_bounds),
            PlantMode.OFF: [],
        },
    )
