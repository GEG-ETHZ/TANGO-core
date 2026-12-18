# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The result object a run returns, and the functions that read it (``tango_core.results``)."""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import json
import math
import pickle
import pkgutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from tango_core import __version__, results_export
from tango_core.core import units
from tango_core.core.time_stepping import time_weighted_mean
from tango_core.results import (
    ComponentResult,
    PartKind,
    PartResult,
    Quantity,
    RunResult,
    Series,
    TimeAxis,
    build_result,
    economic_summary,
    final,
    mean,
    operating_fraction,
    outlet,
    summary_table,
    t_end,
    to_config_dict,
    to_plain,
)
from tango_core.workflows.workflow import Workflow

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
_STEPS = 4
_RESULT_KEYS = {"time_history", "sizing", "outlet", "outlet_history", "state", "history"}


def _config(filename: str = "hydro_sf_electric.yml", steps: int | None = _STEPS) -> dict[str, Any]:
    """A template's config, cut to ``steps`` timesteps (``None`` keeps its own length)."""
    config: dict[str, Any] = Workflow.from_file(_TEMPLATES / filename).to_dict()
    if steps is not None:
        config["sim_config"]["num_tsteps"] = steps
    return config


def _run(config: dict[str, Any]) -> tuple[Workflow, RunResult]:
    wf = Workflow(config)
    return wf, wf.run()


@pytest.fixture(scope="module")
def short() -> tuple[Workflow, RunResult]:
    """``hydro_sf_electric`` over four steps: runs to the end."""
    return _run(_config())


@pytest.fixture(scope="module")
def shut_in() -> tuple[Workflow, RunResult]:
    """``hydro_sf_electric`` at its own length: the plant shuts in at the start of year 14 of 20."""
    return _run(_config(steps=None))


# ---------------------------------------------------------------------------
# What a run returns
# ---------------------------------------------------------------------------


def test_a_run_returns_its_result(short: tuple[Workflow, RunResult]) -> None:
    """``run()`` returns a ``RunResult`` that names the version and every component of the circuit."""
    wf, result = short

    assert isinstance(result, RunResult)
    assert result.tango_core_version == __version__
    assert list(result.components) == list(wf._orchestrator.components)
    assert result.period == (0.0, pytest.approx(_STEPS * 365 * 24 * 3600))


def test_a_result_survives_a_second_run() -> None:
    """Running the workflow again leaves the first result as it was."""
    wf, first = _run(_config())
    before = pickle.dumps(to_plain(first))

    second = wf.run()

    assert pickle.dumps(to_plain(first)) == before
    assert second is not first


def test_a_result_can_be_pickled_and_written_as_json(short: tuple[Workflow, RunResult]) -> None:
    """A result crosses a process boundary, and its plain form is JSON."""
    _, result = short

    copy = pickle.loads(pickle.dumps(result))
    assert to_plain(copy) == to_plain(result)
    assert json.loads(json.dumps(to_plain(result)))["tango_core_version"] == __version__


def test_a_result_is_written_as_json_and_read_back(short: tuple[Workflow, RunResult]) -> None:
    """Pydantic writes the plain form, describes it, and reads it back as an equal result."""
    _, result = short

    text = result.model_dump_json()
    assert result.model_dump(mode="json") == json.loads(json.dumps(to_plain(result)))
    assert "ComponentResult" in RunResult.model_json_schema()["$defs"]

    back = RunResult.model_validate_json(text)
    assert back.model_dump_json() == text
    assert (
        back.components["reservoir"].series["T_outlet"] == result.components["reservoir"].series["T_outlet"]
    )
    assert back == result


def test_a_value_that_is_not_a_finite_number_is_null_in_the_json_form(
    short: tuple[Workflow, RunResult],
) -> None:
    """The JSON form is strict JSON: not-a-number and infinity are written as ``null`` and read back as ``None``."""
    _, result = short
    assert result.economics is not None
    undefined = result.model_copy(
        update={
            "economics": {
                **result.economics,
                "LCOE": Quantity(value=math.nan, unit="USD/kWh"),
                "OPEX": Quantity(value=math.inf, unit="USD/yr"),
            },
        },
    )

    def refuse(constant: str) -> None:
        raise AssertionError(f"{constant} is not strict JSON")

    text = undefined.model_dump_json()
    written = json.loads(text, parse_constant=refuse)
    back = RunResult.model_validate_json(text)

    assert written["economics"]["LCOE"] == {"value": None, "unit": "USD/kWh"}
    assert back.economics is not None
    assert back.economics["LCOE"].value is None
    assert back.economics["OPEX"].value is None
    assert back.components == undefined.components
    assert math.isnan(to_plain(undefined)["economics"]["LCOE"]["value"])


def test_a_result_refuses_a_value_of_the_wrong_kind() -> None:
    """A series holds plain values or profiles of them, and a class takes no field it does not declare."""
    with pytest.raises(ValidationError):
        Series(unit="K", values=({"T": 1.0},))  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        TimeAxis(t_start=(0.0,), dt=(1.0,), t_end=(1.0,))  # type: ignore[call-arg]


@pytest.mark.parametrize("part", ["a segment", "equipment"])
def test_a_part_that_recorded_other_steps_than_its_component_is_refused(part: str) -> None:
    """A part shares its component's time axis, so a result is not built when one of its series has another length."""
    if part == "a segment":
        wf, result = _run(_config("AGS_ORC_electric_grouped_subsurface.yml"))
        dump = wf.to_dict()
        segment = dump["components"]["grouped_subsurface"]["injection_well"]
        for values in (*segment["history"].values(), *segment["outlet_history"].values()):
            values.pop()
        where = "grouped_subsurface.injection_well"
    else:
        wf, result = _run(_config())
        dump = wf.to_dict()
        node_history = dump["components"]["surface"]["history"]["node_history"]
        node = next(iter(node_history))
        for values in node_history[node].values():
            values.pop()
        where = f"surface.{node}"

    with pytest.raises(ValueError, match=f"{where}: its recorded fields .* differ in length"):
        build_result(
            dump,
            shut_in=None,
            period=result.period,
            external_outputs={},
            tango_core_version=__version__,
        )


# ---------------------------------------------------------------------------
# Immutable
# ---------------------------------------------------------------------------


def test_fields_and_series_of_a_result_refuse_a_change(short: tuple[Workflow, RunResult]) -> None:
    """A field cannot be assigned to and a series is a tuple; the lookups by name are plain dicts."""
    _, result = short
    reservoir = result.components["reservoir"]

    with pytest.raises(ValidationError):
        result.shut_in = None  # type: ignore[misc]
    with pytest.raises(ValidationError):
        reservoir.time = reservoir.time  # type: ignore[misc]
    with pytest.raises(TypeError):
        reservoir.series["T_outlet"].values[0] = 0.0  # type: ignore[index]
    assert type(result.components) is dict
    assert type(reservoir.series) is dict


# ---------------------------------------------------------------------------
# Config apart from results
# ---------------------------------------------------------------------------


def test_the_config_section_holds_no_result(short: tuple[Workflow, RunResult]) -> None:
    """No state, history, outlet, time axis or sizing block sits in the config, and a workflow builds from it."""
    _, result = short
    config = to_plain(result.config)

    blocks = [*config["components"].values(), config["economic"]]
    assert all(not set(block) & _RESULT_KEYS for block in blocks)
    assert config["components"]["reservoir"]["reservoir_depth"] > 0
    Workflow(config)


def test_the_config_section_holds_derived_values(short: tuple[Workflow, RunResult]) -> None:
    """A well length the template leaves out is in the config, derived from the reservoir depth."""
    _, result = short
    components = result.config["components"]

    assert components["injection_well"]["well_length"] == components["reservoir"]["reservoir_depth"]


# ---------------------------------------------------------------------------
# Series, time axes, parts
# ---------------------------------------------------------------------------


def test_every_series_is_as_long_as_its_time_axis(short: tuple[Workflow, RunResult]) -> None:
    """One entry per recorded step, for scalar series, profiles and the series of every part."""
    _, result = short

    for component in result.components.values():
        assert len(component.time) == _STEPS
        blocks = [component, *component.parts.values()]
        assert all(len(series) == _STEPS for block in blocks for series in block.series.values())


def test_a_numerical_well_has_profile_series(short: tuple[Workflow, RunResult]) -> None:
    """``T_cells`` holds one profile per step; ``T_outlet`` one value per step."""
    _, result = short
    series = result.components["injection_well"].series

    assert series["T_cells"].is_profile
    assert len(series["T_cells"].values[0]) > 1
    assert not series["T_outlet"].is_profile


def test_the_equipment_of_the_surface_plant_is_its_parts(short: tuple[Workflow, RunResult]) -> None:
    """Each node of the plant graph is a part with its own series; a lumped reservoir has none."""
    wf, result = short
    surface = result.components["surface"]
    live = wf._orchestrator.components["surface"].history.node_history  # type: ignore[attr-defined]

    assert list(surface.parts) == list(live)
    assert all(part.kind is PartKind.EQUIPMENT for part in surface.parts.values())
    assert list(surface.parts["turbine"].series["T"].values) == live["turbine"]["T"]
    assert not result.components["reservoir"].parts


def test_an_equipment_part_names_its_fluid() -> None:
    """Each recorded connection state of a binary plant names the geofluid or the working fluid; a segment names none."""
    wf, result = _run(_config("hydro_ORC_electric.yml"))
    surface = result.components["surface"]
    live = wf._orchestrator.components["surface"].node_fluids()  # type: ignore[attr-defined]
    fluids = {name: part.fluid for name, part in surface.parts.items() if part.fluid is not None}

    assert fluids == live
    assert len(set(fluids.values())) == 2
    assert result.config["common"]["fluid_name"] in fluids.values()
    assert surface.parts["outlet"].fluid is None
    _, grouped = _run(_config("AGS_ORC_electric_grouped_subsurface.yml"))
    assert all(part.fluid is None for part in grouped.components["grouped_subsurface"].parts.values())


def test_the_segments_of_a_grouped_subsurface_are_its_parts() -> None:
    """The three wells of the loop are segment parts, each with its own series on the component's time axis."""
    _, result = _run(_config("AGS_ORC_electric_grouped_subsurface.yml"))
    subsurface = result.components["grouped_subsurface"]

    assert list(subsurface.parts) == ["injection_well", "horizontal_well", "production_well"]
    for part in subsurface.parts.values():
        assert part.kind is PartKind.SEGMENT
        assert len(part.series["T_outlet"]) == len(subsurface.time) == _STEPS


def test_an_external_simulator_is_a_part_and_its_folder_is_named(
    fake_raft: object,
    raft_template: Path,
    tmp_path: Path,
) -> None:
    """RAFT's own values are a segment part, and the folder it was told to use is in ``external_outputs``."""
    config = _config("AGS_ORC_electric_raft.yml")
    config["components"]["grouped_subsurface"]["raft"]["template"] = str(raft_template)
    wf = Workflow(config)
    (folder,) = results_export.keep_external_outputs(wf, tmp_path, "run")

    result = wf.run()

    raft = result.components["grouped_subsurface"].parts["raft"]
    assert raft.kind is PartKind.SEGMENT
    assert len(raft.series["T_nodes"]) == _STEPS
    assert dict(result.external_outputs) == {"grouped_subsurface": folder.resolve()}


def test_no_external_output_without_an_external_simulator(short: tuple[Workflow, RunResult]) -> None:
    """A run without RAFT names no folder."""
    assert not short[1].external_outputs


# ---------------------------------------------------------------------------
# Each fact once
# ---------------------------------------------------------------------------


def test_a_component_that_recorded_every_step_stores_no_final_state(
    short: tuple[Workflow, RunResult],
) -> None:
    """With the default ``save_interval`` the final state is the last entry of the series, so none is stored."""
    wf, result = short

    for name, component in result.components.items():
        assert component.unrecorded_final is None
        assert all(part.unrecorded_final is None for part in component.parts.values())
        live = wf._orchestrator.components[name].state  # type: ignore[attr-defined]
        assert final(component)["T_outlet"] == live.T_outlet.get_fresh()


@pytest.mark.parametrize(("save_interval", "recorded"), [(3, 2), (None, 0)])
def test_a_final_state_is_stored_when_the_last_step_was_not_recorded(
    save_interval: int | None,
    recorded: int,
) -> None:
    """Recording every third step of five, or nothing, leaves the state after the last step only in ``unrecorded_final``."""
    config = _config(steps=5)
    for block in config["components"].values():
        block["save_interval"] = save_interval
    wf, result = _run(config)

    for name, component in result.components.items():
        live = wf._orchestrator.components[name].state  # type: ignore[attr-defined]
        assert len(component.time) == recorded
        assert component.unrecorded_final is not None
        assert final(component)["T_outlet"] == live.T_outlet.get_fresh()
    assert to_config_dict(result) == wf.to_dict()


def test_a_final_state_after_a_shut_in_is_the_last_accepted_one() -> None:
    """A plant that shuts in while recording every fifth step keeps its state after the last accepted step."""
    config = _config(steps=None)
    for block in config["components"].values():
        block["save_interval"] = 5
    wf, result = _run(config)

    assert result.shut_in is not None
    for name, component in result.components.items():
        live = wf._orchestrator.components[name].state  # type: ignore[attr-defined]
        assert len(component.time) == 3
        assert component.unrecorded_final is not None
        assert final(component)["T_outlet"] == live.T_outlet.get_fresh()
    assert to_config_dict(result) == wf.to_dict()


def test_the_outlet_is_computed_not_stored(short: tuple[Workflow, RunResult]) -> None:
    """``outlet()`` gives the live component's outlet stream; the result has no second copy of it."""
    wf, result = short

    for name, component in result.components.items():
        live = wf._orchestrator.components[name].outlet
        assert outlet(component) == {
            "mass_rate": live.mass_rate.get_fresh(),
            "P": live.P.get_fresh(),
            "h": live.h.get_fresh(),
        }
        assert not {"outlet", "outlet_history"} & set(to_plain(component))


def test_sizing_totals_do_not_depend_on_what_is_recorded() -> None:
    """The totals the costs are sized on cover every accepted step, whatever ``save_interval`` is."""
    thinned = _config(steps=5)
    for block in thinned["components"].values():
        block["save_interval"] = 3
    _, full = _run(_config(steps=5))
    _, thin = _run(thinned)

    for name, component in full.components.items():
        assert to_plain(component.sizing) == to_plain(thin.components[name].sizing)
        assert component.sizing


# ---------------------------------------------------------------------------
# Economics and shut-in
# ---------------------------------------------------------------------------


def test_the_economics_hold_what_the_model_computed(short: tuple[Workflow, RunResult]) -> None:
    """Every economic value is there except the two that follow from the shut-in."""
    wf, result = short
    assert wf._economic is not None
    assert result.economics is not None
    state = wf._economic.state

    assert set(result.economics) == {f.name for f in dataclasses.fields(state)} - {
        "shut_in_time",
        "operating_fraction",
    }
    assert result.economics["LCOE"].value == state.LCOE.get_fresh()
    assert result.economics["LCOE"].unit == "USD/kWh"


def test_a_run_to_the_end_has_no_shut_in(short: tuple[Workflow, RunResult]) -> None:
    """No shut-in, an operating fraction of 1 and an infinite shut-in time in the economic summary."""
    _, result = short
    summary = economic_summary(result) or {}

    assert result.shut_in is None
    assert operating_fraction(result) == 1.0
    assert summary["shut_in_time"].value == math.inf
    assert summary["shut_in_time"].unit == "s"


def test_a_shut_in_is_recorded(shut_in: tuple[Workflow, RunResult]) -> None:
    """The plant stops at the start of year 14 of 20: 13 recorded steps and an operating fraction of 0.65."""
    wf, result = shut_in
    assert wf._economic is not None
    assert result.shut_in is not None
    summary = {name: quantity.value for name, quantity in (economic_summary(result) or {}).items()}

    assert result.shut_in == wf.shut_in
    assert result.shut_in.reason.startswith("NegativeNetPowerError")
    assert result.shut_in.time == pytest.approx(13 * 365 * 24 * 3600)
    assert all(len(component.time) == 13 for component in result.components.values())
    assert operating_fraction(result) == pytest.approx(0.65)
    assert summary["operating_fraction"] == wf._economic.state.operating_fraction.get_fresh()
    assert summary["shut_in_time"] == wf._economic.state.shut_in_time.get_fresh()


def test_no_economics_without_an_economic_model() -> None:
    """Without an ``economic:`` block the economics are absent."""
    config = _config()
    del config["economic"]
    _, result = _run(config)

    assert result.economics is None
    assert economic_summary(result) is None
    assert "economic" not in result.config


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------


def test_every_series_and_economic_value_carries_its_unit(short: tuple[Workflow, RunResult]) -> None:
    """A series has its unit next to its values, on components and parts alike, and so has an economic value."""
    _, result = short
    reservoir = result.components["reservoir"]
    surface = result.components["surface"]
    equipment = next(part for part in surface.parts.values() if part.kind is PartKind.EQUIPMENT)

    for component in result.components.values():
        for block in (component, *component.parts.values()):
            assert all(series.unit == units.unit_of(name) for name, series in block.series.items())
    assert reservoir.series["T_outlet"].unit == "K"
    assert {equipment.series[q].unit for q in ("T", "p", "m", "h")} == {"K", "Pa", "kg/s", "J/kg"}
    assert result.economics is not None
    assert all(quantity.unit == units.unit_of(name) for name, quantity in result.economics.items())
    assert not hasattr(result, "units")


def test_a_field_that_recorded_nothing_still_has_a_series_with_its_unit() -> None:
    """With ``save_interval: null`` every field has an empty series, so its unit and its final value are both there."""
    config = _config()
    for block in config["components"].values():
        block["save_interval"] = None
    _, result = _run(config)

    for component in result.components.values():
        for block in (component, *component.parts.values()):
            assert all(not series.values and series.unit for series in block.series.values())
            assert set(final(block)) == set(block.series)


def test_every_quantity_of_a_plant_node_has_a_unit() -> None:
    """The quantities ``GraphSurface`` records per node and per connection all have a unit."""
    assert {name: units.unit_of(name) for name in ("P", "Q", "kA", "T", "p", "m", "h")} == {
        "P": "W",
        "Q": "W",
        "kA": "W/K",
        "T": "K",
        "p": "Pa",
        "m": "kg/s",
        "h": "J/kg",
    }


def test_every_field_a_component_can_record_has_a_unit() -> None:
    """Every state and history field of every component class has a unit, so no run can end on a missing one.

    A run fails after its solve when a recorded field has no unit. This
    reads the classes and runs nothing, so it also covers the components
    that no test runs.
    """
    import tango_core.components as components
    from tango_core.external import raft_wrapper

    modules = [raft_wrapper] + [
        importlib.import_module(info.name)
        for info in pkgutil.walk_packages(components.__path__, f"{components.__name__}.")
    ]
    nested = {
        "node_detail",
        "node_history",
    }  # the surface plant's equipment; its quantities are checked above
    without: dict[str, set[str]] = {}
    records = 0
    for module in modules:
        for name, cls in vars(module).items():
            if not (inspect.isclass(cls) and dataclasses.is_dataclass(cls)):
                continue
            if not name.endswith(("State", "History")):
                continue
            records += 1
            for field in dataclasses.fields(cls):
                if field.name not in nested and field.name not in units.FIELD_UNITS:
                    without.setdefault(field.name, set()).add(name)

    assert records > 10
    assert not without, f"add these fields to FIELD_UNITS in tango_core/core/units.py: {without}"


def test_a_field_without_a_unit_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """A recorded field with no entry in ``FIELD_UNITS`` raises, naming the field."""
    without = {name: unit for name, unit in units.FIELD_UNITS.items() if name != "impedance"}
    monkeypatch.setattr(units, "FIELD_UNITS", without)

    with pytest.raises(KeyError, match="No unit is defined for the field 'impedance'"):
        Workflow(_config()).run()


# ---------------------------------------------------------------------------
# Functions over the result
# ---------------------------------------------------------------------------


def test_step_end_times_and_means(short: tuple[Workflow, RunResult]) -> None:
    """``t_end`` and ``mean`` give what the live component's own time axis and history give."""
    wf, result = short
    live = wf._orchestrator.components["surface"]
    surface = result.components["surface"]

    assert list(t_end(surface.time)) == live.time_history.t_end
    expected = time_weighted_mean(live.history.net_power_W, live.time_history.dt)  # type: ignore[attr-defined]
    assert mean(surface, "net_power_W") == expected
    assert mean(surface, "T", part="turbine") == pytest.approx(
        sum(surface.parts["turbine"].series["T"].values) / 4,
    )
    with pytest.raises(TypeError, match="profile per step"):
        mean(result.components["injection_well"], "T_cells")


def test_the_mean_of_an_empty_series_is_nan() -> None:
    """An empty series — on a component or on a part whose component recorded steps — has mean ``nan``."""
    component = ComponentResult(
        time=TimeAxis(t_start=(0.0, 10.0), dt=(10.0, 10.0)),
        series={"T_outlet": Series(unit="K", values=(350.0, 340.0))},
        sizing={},
        parts={
            "segment": PartResult(kind=PartKind.SEGMENT, series={"T_outlet": Series(unit="K", values=())}),
        },
    )
    empty_component = ComponentResult(
        time=TimeAxis(),
        series={"T_outlet": Series(unit="K", values=())},
        sizing={},
    )

    assert math.isnan(mean(component, "T_outlet", part="segment"))
    assert math.isnan(mean(empty_component, "T_outlet"))
    assert mean(component, "T_outlet") == 345.0


def test_the_summary_table_has_one_row_per_step_and_only_scalar_series(
    short: tuple[Workflow, RunResult],
) -> None:
    """Rows are step end times; profiles and the plant's equipment are left out unless asked for."""
    _, result = short
    table = summary_table(result)
    columns = {column.name: column for column in table.columns}

    assert table.time == t_end(result.components["surface"].time)
    assert columns["injection_well_T_outlet"].unit == "K"
    assert (
        columns["injection_well_T_outlet"].values
        == result.components["injection_well"].series["T_outlet"].values
    )
    assert "injection_well_T_cells" not in columns
    assert not any(name.startswith("surface.turbine") for name in columns)

    with_equipment = {column.name for column in summary_table(result, equipment=True).columns}
    assert "surface.turbine_T" in with_equipment
    assert set(columns) < with_equipment


def test_the_summary_table_lines_up_different_time_grids() -> None:
    """A component that records every second step has values only in the rows of those steps."""
    config = _config()
    config["components"]["reservoir"]["save_interval"] = 2
    _, result = _run(config)
    columns = {column.name: column.values for column in summary_table(result).columns}
    reservoir = result.components["reservoir"].series["T_outlet"].values

    assert len(columns["surface_T_outlet"]) == _STEPS
    assert None not in columns["surface_T_outlet"]
    assert columns["reservoir_T_outlet"] == (reservoir[0], None, reservoir[1], None)


def test_the_nested_dump_is_rebuilt_from_the_result(short: tuple[Workflow, RunResult]) -> None:
    """``to_config_dict`` gives the content of the workflow's own dump, and a workflow loads from it."""
    wf, result = short
    rebuilt = to_config_dict(result)

    assert rebuilt == wf.to_dict()
    reloaded = Workflow(rebuilt)
    assert reloaded._economic is not None
    assert wf._economic is not None
    assert reloaded._economic.state.LCOE.get_fresh() == wf._economic.state.LCOE.get_fresh()


# ---------------------------------------------------------------------------
# Reading a result is light
# ---------------------------------------------------------------------------


def test_the_result_module_loads_no_solver() -> None:
    """Importing ``tango_core.results`` in a fresh process loads no solver library and no component."""
    heavy = ("CoolProp", "tespy", "numpy", "scipy", "tango_core.components", "tango_core.workflows")
    script = (
        "import sys, tango_core.results\n"
        f"print([n for n in {heavy!r} if any(m == n or m.startswith(n + '.') for m in sys.modules)])"
    )

    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )

    assert done.stdout.strip() == "[]"


def test_a_component_result_is_typed(short: tuple[Workflow, RunResult]) -> None:
    """The structure is made of the typed classes; only names are strings."""
    assert all(isinstance(component, ComponentResult) for component in short[1].components.values())
