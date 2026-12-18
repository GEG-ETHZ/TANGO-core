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

import pytest

from tango_core.components.reservoir.gringarten import GringartenReservoirHistory, GringartenReservoirState
from tango_core.components.reservoir.lumped import LumpedReservoirHistory, LumpedReservoirState
from tango_core.components.surface.graph import GraphSurfaceHistory, GraphSurfaceState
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
    """A ``PumpOrValve`` node's power ``P`` is recorded as 0.0 on steps it does not pump.

    A ``PumpOrValve`` node reports its power only on the steps it pumps. Its
    series still has one entry per recorded step, so each value stays at
    its own step and the series is as long as the time axis.
    """
    valve = {"circulation_control": {"T": 300.0}, "turbine": {"P": -5.0}}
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


def test_node_history_refuses_missing_quantity_other_than_power() -> None:
    """Only ``P`` may be absent on a step; any other missing quantity raises instead of padding 0.0."""
    state = GraphSurfaceState()
    history = GraphSurfaceHistory()

    _record_step(state, history, {"circulation_control": {"T": 300.0, "p": 1.0e5}})
    with pytest.raises(ValueError, match="circulation_control.*'T'.*step 2"):
        _record_step(state, history, {"circulation_control": {"p": 1.0e5}})

    assert history.node_history == {"circulation_control": {"T": [300.0], "p": [1.0e5]}}
    assert len(history.mass_rate) == 1


def test_node_history_refuses_late_quantity_other_than_power() -> None:
    """Only ``P`` may first appear after step 1; any other late quantity raises instead of backfilling 0.0."""
    state = GraphSurfaceState()
    history = GraphSurfaceHistory()

    _record_step(state, history, {"heater": {"T": 300.0}})
    with pytest.raises(ValueError, match="heater.*'Q'.*step 2"):
        _record_step(state, history, {"heater": {"T": 300.0, "Q": 500.0}})
    with pytest.raises(ValueError, match="late_node.*'T'.*step 2"):
        _record_step(state, history, {"heater": {"T": 300.0}, "late_node": {"T": 310.0}})

    assert history.node_history == {"heater": {"T": [300.0]}}
    assert len(history.mass_rate) == 1
