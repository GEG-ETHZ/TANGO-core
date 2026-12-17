# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""``RaftBackend``: RAFT, a wellbore and rock simulator, behind the subsurface-loop contract.

RAFT (GEG-ETHZ/RAFT, this package's ``raft`` extra) solves flow and heat in a well embedded in a
3D finite-element model of the surrounding rock. Its coupling API (``geg_raft.api.RaftModel``)
advances a *trial* state from the last accepted state, as often as needed, until the caller
accepts it: the repeatable model of the subsurface-loop contract
(``tango_module_sdk.contract.subsurface_loop``). ``RaftBackend`` reads RAFT's template and reports
its settings (``describe``), starts ``RaftModel`` on the first trial (``start``), runs a trial from
RAFT's accepted state (``trial``), keeps it (``commit``), and reports RAFT's profile along the well
and its timestep counts (``diagnostics``). Only this module imports RAFT, and only when a run starts.

Boundary conditions: RAFT gets the loop's inlet mass flow and temperature (a flux and a temperature
condition on the well's inlet group) and its outlet pressure (a pressure condition on the outlet
group), and returns the inlet pressure, the outlet temperature and the outlet mass flow. This is how
RAFT's own template sets the well up, and it keeps the injected mass rate under TANGO's control if
RAFT later loses fluid to storage or leak-off: a loss then shows up as a lower outlet flow.

A template is a RAFT config file in the module's template folder (``modules/raft/templates/``),
made by hand together with its mesh (meshes are never generated here); TANGO names it in
``LoopSetup.template``. The template's well groups must already give the inlet group a flux and a
temperature condition and the outlet group a pressure condition, all with ``function: external``
(RAFT's own example template does); this module never switches them (``check_coupling_groups``).
``describe`` then writes the well diameter and roughness TANGO owns into the template.

RAFT's own output files (VTKs, flow logs) are kept only in the output folder ``start`` is given:
RAFT then writes them there, at the template's ``output_vtk`` and ``output_frequency``, once per
trial kept. Otherwise RAFT writes no VTKs, and its run directory is temporary.

RAFT's console output follows this package's logger (``tango_raft_module``): DEBUG gives RAFT's
verbosity ``full``, INFO ``lite``, anything higher ``quiet``.

Failures are the SDK's: ``ModelConfigurationError`` for a template or setup RAFT cannot run,
``ModelConvergenceError`` for a trial RAFT did not solve.
"""

from __future__ import annotations

import copy
import logging
import math
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import ValidationError

from tango_module_sdk.contract.envelope import ModelConfigurationError, ModelConvergenceError
from tango_module_sdk.contract.subsurface_loop import (
    LoopSettings,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialResult,
    LoopWellProfile,
    ModelStatistic,
    SiteSetting,
    WellheadCondition,
    WellheadValues,
)
from tango_module_sdk.templates import template_file

RaftVerbosity = Literal["quiet", "lite", "full"]
"""RAFT's own console output."""

logger = logging.getLogger(__name__)

RAFT_FLUID_TYPES: dict[str, str] = {"H2O": "Water"}
"""TANGO's fluid name -> RAFT's ``material.fluid.fluid_type``, for the fluids this module supports."""

RAFT_SETTING_SOURCES: dict[SiteSetting, str] = {
    SiteSetting.FLUID: "material.fluid.fluid_type",
    SiteSetting.ROCK_DENSITY: "material.solid.density",
    SiteSetting.ROCK_SPECIFIC_HEAT: "material.solid.specific_heat",
    SiteSetting.ROCK_THERMAL_CONDUCTIVITY: "material.solid.therm_cond",
    SiteSetting.SURFACE_TEMPERATURE: "initial_conditions.T_ini",
    SiteSetting.THERMAL_GRADIENT: "initial_conditions.T_grad",
}
"""Each site setting -> the RAFT template key it comes from, so a mismatch names the key to change."""

MASS_RATE_REL_TOL = 1e-3
"""How closely RAFT conserves mass: its production (outlet) flow counts as the loop's mass rate,
which TANGO sets at the inlet, within this relative tolerance.

With no leak-off (``perforation_conductance: 0``) the two agree up to RAFT's solver tolerance
(context: RAFT's finite element solution conserves mass over the whole well, not element by
element, and its template's ``NR_tol`` sets how closely, so a smaller ``NR_tol`` tightens it; see
RAFT's theory.md). Fluid actually lost to the rock would show up as far more than this."""

REL_TOL = 1e-9
"""Relative tolerance for the values a template gives per rock region to count as one value."""

COUNT_UNIT = "-"
"""The unit of each of RAFT's statistics: they are counts of its internal timesteps."""

CONDITION_OF_GROUP_FIELD: dict[tuple[str, str], WellheadCondition] = {
    ("hydraulics", "flux"): WellheadCondition.MASS_RATE,
    ("thermal", "temperature"): WellheadCondition.TEMPERATURE,
    ("hydraulics", "pressure"): WellheadCondition.PRESSURE,
}
"""A RAFT boundary-condition field and type set by the coupling (``function: external``) -> what it fixes."""


def raft_verbosity() -> RaftVerbosity:
    """Return RAFT's verbosity for this package's log level: DEBUG ``full``, INFO ``lite``, higher ``quiet``."""
    level = logger.getEffectiveLevel()
    if level <= logging.DEBUG:
        return "full"
    if level <= logging.INFO:
        return "lite"
    return "quiet"


def raft_model_class() -> Any:
    """Return ``geg_raft.api.RaftModel``, importing RAFT only when a RAFT run actually starts.

    Raises:
        ModelConfigurationError: RAFT is not installed.
    """
    try:
        from geg_raft.api import RaftModel  # optional dependency
    except ImportError as exc:
        raise ModelConfigurationError(
            "The RAFT module needs RAFT itself, its `raft` extra: in TANGO's repository, run "
            "`just setup-raft` (or `uv sync --group raft`).",
        ) from exc
    return RaftModel


def raft_timestep_error() -> type[Exception]:
    """Return ``geg_raft.subsurface.TimestepError`` (RAFT failed to converge at its minimum timestep)."""
    from geg_raft.subsurface import TimestepError  # optional dependency

    error: type[Exception] = TimestepError  # typed here: without RAFT installed, mypy sees Any
    return error


class RaftBackend:
    """Reaches RAFT in process with the subsurface loop's messages; implements ``LoopModelBackend``."""

    def __init__(self, template_dir: Path) -> None:
        """Hold RAFT's template folder; nothing is read until ``describe``."""
        self.template_dir = template_dir
        """The folder of the RAFT config templates TANGO may name."""
        # The template TANGO named, as named (for messages); set by describe().
        self._template = Path()
        # The template with what TANGO owns written into it (well size); set by describe().
        self._config: dict[str, Any] | None = None
        # The template's mesh file, resolved relative to the template; set by describe().
        self._mesh_path: Path | None = None
        # Labels of the template's boundary-condition groups at the well inlet and outlet.
        self._inlet_label = ""
        self._outlet_label = ""
        # The running RaftModel; None until start().
        self._model: Any = None

    @staticmethod
    def settings_from_template(config: dict[str, Any], template: Path) -> LoopSettings:
        """Return the loop settings a RAFT template describes.

        Raises:
            ModelConfigurationError: The template has not one well with three segments, gives
                several values for a site value the coupling needs as one, or its
                well groups are not set up for the coupling.
            KeyError: The template lacks an entry the coupling reads.
        """
        material = config["material"]
        solid = material["solid"]
        initial = config["initial_conditions"]
        inlet_bc, outlet_bc = well_end_groups(config, template)
        check_coupling_groups(inlet_bc, outlet_bc, template)
        return LoopSettings(
            fluid=tango_fluid_name(str(material["fluid"]["fluid_type"]), template),
            rock_density=single_value(
                solid["density"],
                RAFT_SETTING_SOURCES[SiteSetting.ROCK_DENSITY],
                template,
            ),
            rock_specific_heat=single_value(
                solid["specific_heat"],
                RAFT_SETTING_SOURCES[SiteSetting.ROCK_SPECIFIC_HEAT],
                template,
            ),
            rock_thermal_conductivity=single_value(
                solid["therm_cond"],
                RAFT_SETTING_SOURCES[SiteSetting.ROCK_THERMAL_CONDUCTIVITY],
                template,
            ),
            surface_temperature=single_value(
                initial["T_ini"],
                RAFT_SETTING_SOURCES[SiteSetting.SURFACE_TEMPERATURE],
                template,
            ),
            thermal_gradient=single_value(
                initial["T_grad"],
                RAFT_SETTING_SOURCES[SiteSetting.THERMAL_GRADIENT],
                template,
            ),
            segment_lengths=template_segment_lengths(config, template),
            injection_wellhead_conditions=group_conditions(inlet_bc),
            production_wellhead_conditions=group_conditions(outlet_bc),
            mass_rate_rel_tol=MASS_RATE_REL_TOL,
            liquid_only=True,  # RAFT's model is single-phase, and this module supports liquid water only
            setting_sources=RAFT_SETTING_SOURCES,
        )

    def describe(self, setup: LoopSetup) -> LoopSettings:
        """Read the template ``setup`` names, write the well size TANGO owns into it, report its settings.

        Starts nothing.

        Raises:
            ModelConfigurationError: The template is not in the template folder or is malformed,
                or its well groups aren't set up for the coupling (see ``check_coupling_groups``).
        """
        template_path = template_file(self.template_dir, setup.template)
        template = Path(setup.template)
        config: dict[str, Any] = yaml.safe_load(template_path.read_text(encoding="utf-8"))
        try:
            settings = self.settings_from_template(config, template)
            mesh_path = (template_path.parent / config["mesh"]["file"]).resolve()
            wells = config["material"]["wells"]
            inlet_bc, outlet_bc = well_end_groups(config, template)
        except KeyError as exc:
            raise ModelConfigurationError(f"RAFT template {setup.template!r} has no {exc} entry.") from exc
        wells["diameter"] = [setup.geometry.diameter]
        wells["roughness"] = [setup.geometry.pipe_roughness]
        self._template = template
        self._config = config
        self._mesh_path = mesh_path
        self._inlet_label = inlet_bc["label"]
        self._outlet_label = outlet_bc["label"]
        return settings

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Write RAFT's config into ``run_dir`` and start ``RaftModel`` from it.

        RAFT keeps its own output in ``output_dir`` if one is given; otherwise it
        writes no VTKs and its output stays in ``run_dir``, which is temporary.

        Raises:
            RuntimeError: ``describe`` has not run.
            ModelConfigurationError: The template's mesh file is missing (a mesh stored
                with DVC needs ``dvc pull``), or RAFT is not installed.
        """
        if self._config is None or self._mesh_path is None:
            raise RuntimeError("RaftBackend.start() called before describe().")
        if not self._mesh_path.is_file():
            raise ModelConfigurationError(
                f"RAFT mesh {self._mesh_path} (from RAFT template {str(self._template)!r}) not found. If it's "
                "stored with DVC, run `dvc pull <mesh>.dvc`.",
            )
        config = copy.deepcopy(self._config)
        config["mesh"]["file"] = str(self._mesh_path)
        if output_dir is None:
            config_name = "raft.yaml"
            config["simulation"]["output_directory"] = str(run_dir / "output")
            config["simulation"]["output_vtk"] = 0
        else:
            config_name = f"{output_dir.name}.yaml"
            config["simulation"]["output_directory"] = str(output_dir.parent)
        (run_dir / config_name).write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        self._model = raft_model_class()(config_name, 0.0, config_dir=run_dir, verbosity=raft_verbosity())

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run one RAFT trial from its accepted state at ``t_start`` to ``t_end`` (s).

        RAFT gets the inlet's mass rate and temperature and the outlet pressure,
        and solves for the inlet pressure (see the module docstring's "Boundary
        conditions").

        Raises:
            ModelConvergenceError: RAFT failed to converge at its minimum timestep,
                accepted a step at its minimum timestep whose temperature
                extrapolation error was above its tolerance, or returned values
                that are not finite.
            ModelConfigurationError: RAFT switched a well boundary condition's mode.
        """
        model = self._started_model()
        injection = inputs.injection_wellhead
        P_outlet = inputs.production_wellhead.pressure
        # RAFT's API takes p, T and q for every external group and uses the
        # fields its condition type needs: q and T at the inlet, p at the outlet.
        bcs = {
            self._inlet_label: {"p": P_outlet, "T": injection.temperature, "q": injection.mass_rate},
            self._outlet_label: {"p": P_outlet, "T": injection.temperature, "q": -injection.mass_rate},
        }
        try:
            result = model.solve(t_start, t_end, bcs)
        except raft_timestep_error() as exc:
            raise ModelConvergenceError(
                f"RAFT failed to converge between t = {t_start:.6g} s and {t_end:.6g} s with inlet "
                f"T = {injection.temperature:.6g} K and mass rate {injection.mass_rate:.6g} kg/s and outlet "
                f"P = {P_outlet:.6g} Pa: {exc}",
            ) from exc
        check_dt_min_proceeds(model.solve_stats, self._config, t_start, t_end)
        inlet_result, outlet_result = result[self._inlet_label], result[self._outlet_label]
        check_modes(inlet_result, outlet_result)
        try:
            return LoopTrialResult(
                injection_wellhead=WellheadValues(
                    pressure=float(inlet_result["p"]),
                    temperature=float(inlet_result["T"]),
                    mass_rate=float(inlet_result["q"]),
                ),
                production_wellhead=WellheadValues(
                    pressure=float(outlet_result["p"]),
                    temperature=float(outlet_result["T"]),
                    mass_rate=-float(outlet_result["q"]),
                ),
            )
        except ValidationError as exc:
            raise ModelConvergenceError(
                f"Between t = {t_start:.6g} s and {t_end:.6g} s, RAFT returned well values "
                f"the subsurface-loop contract does not allow: {exc}",
            ) from exc

    def commit(self) -> None:
        """Keep RAFT's last trial as its accepted state."""
        self._started_model().get_fresh()

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Return RAFT's profile along the well and its timestep counts for its last trial.

        Raises:
            ModelConvergenceError: RAFT reported values that are not finite.
        """
        model = self._started_model()
        stats = model.solve_stats
        (profile,) = model.well_profiles()  # describe() checked the template has one well
        counts = {
            # Internal timesteps RAFT took in the trial.
            "accepted_steps": stats.accepted_steps,
            # Internal timestep solves in the trial, rejected ones included.
            "attempts": stats.attempts,
            # Internal timesteps RAFT rejected for temperature extrapolation error.
            "cut_extrapolation": stats.cut_extrapolation,
            # Internal timesteps RAFT rejected because Newton-Raphson failed.
            "cut_newton": stats.cut_newton,
            # Extra solves after a wellbore constraint switched.
            "constraint_switches": stats.constraint_switches,
            # Internal timesteps RAFT accepted at ``timestep_min`` with an error above its tolerance.
            "dt_min_proceeds": stats.dt_min_proceeds,
        }
        try:
            return LoopTrialDiagnostics(
                well_profile=LoopWellProfile(
                    distance=tuple(float(x) for x in profile.s),
                    pressure=tuple(float(p) for p in profile.p),
                    temperature=tuple(float(T) for T in profile.T),
                ),
                statistics={
                    name: ModelStatistic(value=count, unit=COUNT_UNIT) for name, count in counts.items()
                },
            )
        except ValidationError as exc:
            raise ModelConvergenceError(
                f"RAFT reported diagnostics the subsurface-loop contract does not allow: {exc}",
            ) from exc

    def _started_model(self) -> Any:
        """Return the running ``RaftModel``.

        Raises:
            RuntimeError: RAFT has not started.
        """
        if self._model is None:
            raise RuntimeError("RAFT has not started: RaftBackend.start() runs on the first trial.")
        return self._model


# ----------------------------------------------------------------------
# Template checks
# ----------------------------------------------------------------------


def tango_fluid_name(fluid_type: str, template: Path) -> str:
    """Return TANGO's name for RAFT's ``fluid_type``.

    Raises:
        ModelConfigurationError: This module supports no fluid of that type.
    """
    for tango_name, raft_name in RAFT_FLUID_TYPES.items():
        if raft_name.lower() == fluid_type.lower():
            return tango_name
    raise ModelConfigurationError(
        f"RAFT template {str(template)!r} sets {RAFT_SETTING_SOURCES[SiteSetting.FLUID]} = {fluid_type!r}; the RAFT module "
        f"supports {sorted(RAFT_FLUID_TYPES.values())}.",
    )


def single_value(given: Any, key: str, template: Path) -> float:
    """Return the one value a template gives for ``key``, one per rock region in a list.

    Raises:
        ModelConfigurationError: The regions disagree; the coupling needs one value for the whole site.
    """
    values = given if isinstance(given, list) else [given]
    first = float(values[0])
    if not all(math.isclose(float(v), first, rel_tol=REL_TOL) for v in values):
        raise ModelConfigurationError(
            f"RAFT template {str(template)!r} gives {key} = {given}, which differs between regions; the coupling "
            "needs one value for the whole site.",
        )
    return first


def template_segment_lengths(config: dict[str, Any], template: Path) -> tuple[float, float, float]:
    """Return the lengths (m) of the template's well segments: injection, horizontal, production.

    Raises:
        ModelConfigurationError: The template does not have one well with three alignment segments.
    """
    wells = config["mesh"]["wells"]
    if len(wells) != 1 or len(wells[0]["alignment"]) != 3:
        raise ModelConfigurationError(
            f"RAFT template {str(template)!r} must have one well with three alignment segments "
            "(injection, horizontal, production).",
        )
    injection, horizontal, production = (math.dist(start, end) for start, end in wells[0]["alignment"])
    return (injection, horizontal, production)


COUPLING_GROUPS: dict[str, dict[str, Any]] = {
    "inlet": {
        "hydraulics": {"type": "flux", "function": "external"},
        "thermal": {"type": "temperature", "function": "external"},
    },
    "outlet": {
        "hydraulics": {"type": "pressure", "function": "external"},
        "thermal": None,
    },
}
"""What the coupling needs on the well's two boundary groups: mass flow and temperature in at the
inlet, pressure at the outlet (see the module docstring's "Boundary conditions"). ``None``: the
group must not set that condition (a fixed temperature where fluid flows out)."""


def check_coupling_groups(inlet_bc: dict[str, Any], outlet_bc: dict[str, Any], template: Path) -> None:
    """Raise unless the template's well inlet and outlet groups are set up as the coupling needs.

    TANGO only supplies the values of these conditions; which condition each
    end gets is the template's (RAFT's) setup, so a template set up
    differently is reported, never switched.
    """
    mismatches = []
    for end, group in (("inlet", inlet_bc), ("outlet", outlet_bc)):
        if "label" not in group:
            mismatches.append(f"the {end} group has no label")
        for field_name, expected in COUPLING_GROUPS[end].items():
            given = group.get(field_name)
            if expected is None and given is not None:
                mismatches.append(
                    f"the {end} group sets {field_name} {given!r}, which the coupling doesn't allow",
                )
            elif expected is not None and (
                given is None or any(given.get(key) != value for key, value in expected.items())
            ):
                mismatches.append(f"the {end} group's {field_name} is {given!r}, expected {expected!r}")
    if mismatches:
        raise ModelConfigurationError(
            f"RAFT template {str(template)!r} isn't set up for the TANGO coupling: {'; '.join(mismatches)}. "
            "The coupling sets mass flow and temperature at the well inlet and pressure at the outlet; "
            "TANGO doesn't change the template's boundary conditions, so set them in the template.",
        )


def group_conditions(group: dict[str, Any]) -> frozenset[WellheadCondition]:
    """Return what a template's boundary-condition group holds fixed with values the coupling sets."""
    conditions = set()
    for (field_name, condition_type), condition in CONDITION_OF_GROUP_FIELD.items():
        spec = group.get(field_name)
        if spec is not None and spec.get("type") == condition_type and spec.get("function") == "external":
            conditions.add(condition)
    return frozenset(conditions)


def well_end_groups(config: dict[str, Any], template: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the template's boundary-condition groups at the well's inlet and outlet."""
    ends: dict[str, dict[str, Any]] = {}
    for group in config["boundary_conditions"]:
        well = group.get("well")
        if well is not None and int(well[0]) == 0:
            ends[str(well[1])] = group
    if set(ends) != {"inlet", "outlet"}:
        raise ModelConfigurationError(
            f"RAFT template {str(template)!r} needs boundary-condition groups at the well's inlet and outlet "
            '(`well: [0, "inlet"]` and `well: [0, "outlet"]`).',
        )
    return ends["inlet"], ends["outlet"]


# ----------------------------------------------------------------------
# Result checks
# ----------------------------------------------------------------------


def check_modes(inlet_result: dict[str, Any], outlet_result: dict[str, Any]) -> None:
    """Raise unless RAFT kept the inlet at fixed flow and the outlet at fixed pressure."""
    if inlet_result["mode"] != "flux" or outlet_result["mode"] != "pressure":
        raise ModelConfigurationError(
            f"RAFT switched the well boundary conditions (inlet mode {inlet_result['mode']!r}, outlet "
            f"mode {outlet_result['mode']!r}; expected 'flux' and 'pressure'); remove pressure "
            "constraints from the template's well groups.",
        )


def check_dt_min_proceeds(
    stats: Any,
    raft_config: dict[str, Any] | None,
    t_start: float,
    t_end: float,
) -> None:
    """Raise if RAFT accepted any step at ``timestep_min`` with an extrapolation error above ``rel_error_T``.

    RAFT's linearized solver cuts a step whose temperature extrapolation error
    exceeds ``rel_error_T``, but at ``timestep_min`` it can't cut further and
    accepts the step anyway, printing a note only at ``verbosity: full``. Such
    a step was solved with fluid properties at a temperature off by more than
    the tolerance.
    """
    if stats.dt_min_proceeds == 0:
        return
    controls = raft_config["simulation"] if raft_config is not None else {}
    raise ModelConvergenceError(
        f"Between t = {t_start:.6g} s and {t_end:.6g} s, RAFT accepted {stats.dt_min_proceeds} internal "
        f"timestep(s) at timestep_min = {controls.get('timestep_min')!r} s whose temperature extrapolation "
        f"error was above rel_error_T = {controls.get('rel_error_T')!r}. Set the RAFT module's log level to "
        "DEBUG (RAFT's verbosity 'full'; in TANGO, --module-log-level raft=DEBUG) to see the errors; a smaller timestep_min in the RAFT template lets "
        "RAFT cut further.",
    )
