# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Enforces the TANGO Commandment (CONTRIBUTING.md, rule-state-history-parity):
every attribute in a ``*State`` class (``Stream`` included) must have an
analog in its ``*History`` class.

``*History`` classes are hand-written, not auto-derived (a runtime
``dataclasses.make_dataclass()`` derivation was tried and rejected — it
produces classes ``mypy --strict`` cannot type-check at all, see git
history/session notes) — so this test is what actually enforces the
commandment: it fails CI the moment a ``*State``/``Stream`` field is added
without a matching ``*History`` field, rather than relying on a manual
per-PR audit.
"""

from __future__ import annotations

import dataclasses
import typing
from types import SimpleNamespace

import pytest

from tango_core.components.reservoir.gringarten import GringartenReservoirHistory, GringartenReservoirState
from tango_core.components.reservoir.lumped import LumpedReservoirHistory, LumpedReservoirState
from tango_core.components.surface.graph import GraphSurface, GraphSurfaceHistory, GraphSurfaceState
from tango_core.components.well.grouped_subsurface import GroupedSubsurfaceHistory, GroupedSubsurfaceState
from tango_core.components.well.lumped import (
    ProductionWellWithPumpHistory,
    ProductionWellWithPumpState,
    WellboreHistory,
    WellboreState,
)
from tango_core.components.well.numerical import NumericalWellHistory, NumericalWellState
from tango_core.core.locked_state import LockedState
from tango_core.core.stream import Stream, StreamHistory
from tango_core.external.raft_wrapper import RaftWrapperHistory, RaftWrapperState

# Fields whose *State type isn't a plain scalar/list LockedState and has a
# deliberately differently-shaped *History analog instead of a literal
# same-named field — see the referenced class's own docstring for why.
_DOCUMENTED_EXCEPTIONS: dict[type, frozenset[str]] = {
    # GraphSurfaceState.node_detail (dict[node][quantity] snapshot) -> its
    # analog is node_history (dict[node][quantity] -> list[value]),
    # transposed by node/quantity rather than by timestep.
    GraphSurfaceState: frozenset({"node_detail"}),
}

_PAIRS: list[tuple[type, type]] = [
    (Stream, StreamHistory),
    (WellboreState, WellboreHistory),
    (ProductionWellWithPumpState, ProductionWellWithPumpHistory),
    (NumericalWellState, NumericalWellHistory),
    (LumpedReservoirState, LumpedReservoirHistory),
    (GringartenReservoirState, GringartenReservoirHistory),
    (GraphSurfaceState, GraphSurfaceHistory),
    (GroupedSubsurfaceState, GroupedSubsurfaceHistory),
    (RaftWrapperState, RaftWrapperHistory),
]


def _locked_state_field_names(cls: type) -> set[str]:
    """Return the names of every ``LockedState``-typed field on a dataclass."""
    hints = typing.get_type_hints(cls)
    return {f.name for f in dataclasses.fields(cls) if typing.get_origin(hints.get(f.name)) is LockedState}


@pytest.mark.parametrize("state_cls,history_cls", _PAIRS, ids=[s.__name__ for s, _ in _PAIRS])
def test_every_state_attribute_has_history_analog(state_cls: type, history_cls: type) -> None:
    """Every LockedState field on `state_cls` has a same-named field on `history_cls`."""
    state_fields = _locked_state_field_names(state_cls)
    exceptions = _DOCUMENTED_EXCEPTIONS.get(state_cls, frozenset())
    history_field_names = {f.name for f in dataclasses.fields(history_cls)}

    missing = (state_fields - exceptions) - history_field_names
    assert not missing, (
        f"{state_cls.__name__} field(s) {sorted(missing)} have no analog in "
        f"{history_cls.__name__} (CONTRIBUTING.md's *State/*History parity "
        "commandment). Add a matching list[T] field and append it in "
        "record(), or add the field name to _DOCUMENTED_EXCEPTIONS above "
        "with a docstring explaining the differently-shaped analog — see "
        "GraphSurfaceState.node_detail for the pattern."
    )

    # Exceptions must be real: every listed name must actually be a
    # LockedState field on state_cls, or the exception is stale.
    stale_exceptions = exceptions - state_fields
    assert not stale_exceptions, (
        f"_DOCUMENTED_EXCEPTIONS[{state_cls.__name__}] lists {sorted(stale_exceptions)}, "
        "which are no longer LockedState fields on that class — remove the stale exception."
    )


def _record_step(
    state: GraphSurfaceState,
    history: GraphSurfaceHistory,
    node_detail: dict[str, dict[str, float]],
) -> None:
    """Populate ``state`` with ``node_detail`` and record one step into ``history``."""
    state.mark_all_stale()
    for name in _locked_state_field_names(GraphSurfaceState):
        getattr(state, name).update(node_detail if name == "node_detail" else 1.0)
    history.record(state)


def test_the_node_history_has_one_entry_per_recorded_step() -> None:
    """Each node quantity gets one entry per recorded step, at the step it was reported on.

    The plant reports a ``PumpOrValve`` node's power on every step, 0.0 on
    the steps it acts as a valve, so the history records what it is given
    and fills nothing in.
    """
    valve = {"circulation_control": {"T": 300.0, "P": 0.0}, "turbine": {"P": -5.0}}
    pump = {"circulation_control": {"T": 300.0, "P": 7.0}, "turbine": {"P": -5.0}}
    state = GraphSurfaceState()
    history = GraphSurfaceHistory()

    for node_detail in (valve, pump, pump, valve):
        _record_step(state, history, node_detail)

    assert history.node_history == {
        "circulation_control": {"T": [300.0] * 4, "P": [0.0, 7.0, 7.0, 0.0]},
        "turbine": {"P": [-5.0] * 4},
    }
    assert len(history.mass_rate) == 4


@pytest.mark.parametrize(
    ("second_step", "changed"),
    [
        ({"pump": {"T": 300.0}}, "pump/P"),
        ({"pump": {"T": 300.0, "P": 7.0, "Q": 500.0}}, "pump/Q"),
        ({"pump": {"P": 7.0}}, "pump/T"),
        ({"pump": {"T": 300.0, "P": 7.0}, "late_node": {"T": 310.0}}, "late_node/T"),
        ({}, "pump/P, pump/T"),
    ],
    ids=["power missing", "quantity added", "quantity missing", "node added", "node missing"],
)
def test_the_node_history_refuses_a_step_with_other_quantities(
    second_step: dict[str, dict[str, float]],
    changed: str,
) -> None:
    """A step whose nodes report other quantities than the steps before is refused, and nothing of it is recorded.

    No quantity is exempt, the power ``P`` included: a gap would be filled
    with a value nobody computed, or shift every later value by one step.
    """
    state = GraphSurfaceState()
    history = GraphSurfaceHistory()
    _record_step(state, history, {"pump": {"T": 300.0, "P": 7.0}})

    with pytest.raises(ValueError, match=rf"recorded step 2 .*\({changed}\)"):
        _record_step(state, history, second_step)

    assert history.node_history == {"pump": {"T": [300.0], "P": [7.0]}}
    assert len(history.mass_rate) == 1


def _plant_with_a_pump_or_valve(pump_or_valve: object) -> GraphSurface:
    """A plant whose one node is a ``PumpOrValve`` resolved to ``pump_or_valve``, with a solved step in its state.

    Built without TESPy: ``pump_or_valve`` stands in for the TESPy
    component, which has a power ``P`` if it is a compressor and none if it
    is a valve.
    """
    plant = GraphSurface.model_construct(
        power_plant={"nodes": {"circulation_control": {"type": "PumpOrValve"}}},
    )
    plant._nodes = {"circulation_control": pump_or_valve}
    plant._conns = []
    for name in _locked_state_field_names(GraphSurfaceState):
        getattr(plant.state, name).update(plant._collect_node_detail() if name == "node_detail" else 1.0)
    return plant


def test_a_pump_or_valve_reports_its_power_on_every_step() -> None:
    """As a valve it reports the 0 W of a pump that is off, so its node has the same quantities in both modes."""
    as_valve = _plant_with_a_pump_or_valve(SimpleNamespace())
    as_pump = _plant_with_a_pump_or_valve(SimpleNamespace(P=SimpleNamespace(val=7.0)))

    assert as_valve.state.node_detail.get_fresh() == {"circulation_control": {"P": 0.0}}
    assert as_pump.state.node_detail.get_fresh() == {"circulation_control": {"P": 7.0}}


def test_a_pump_or_valve_is_sized_on_the_steps_it_pumps() -> None:
    """The 0 W of a valve step stays out of the sizing, so the pump's mean power is its mean while it runs."""
    as_valve = _plant_with_a_pump_or_valve(SimpleNamespace())
    as_pump = _plant_with_a_pump_or_valve(SimpleNamespace(P=SimpleNamespace(val=7.0)))

    assert "node_detail/circulation_control/P" not in as_valve._sizing_quantities()
    assert as_pump._sizing_quantities()["node_detail/circulation_control/P"] == 7.0
