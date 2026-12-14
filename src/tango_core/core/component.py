# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""Component base class for tango.

Components are Pydantic models — the instantiated object is 1:1 with the YAML
input file.  All fields, including runtime state, history, and derived quantities,
are public Pydantic fields so that solved models can be serialized and restored.

Two classes:

- ``Component``: what every component shares — YAML config fields, ``state``/
  ``history``, serde, and convergence snapshot/restore.
- ``FlowComponent(Component)``: a component the working fluid flows through
  (wells, reservoir, surface plant). Adds the ``outlet`` Stream and
  ``solve(inlet, step) -> Stream``, which returns that outlet so the orchestrator
  can pass it straight to the next component. The economic component is a
  plain ``Component``: it has no fluid inlet or outlet.

Fields that are absent from YAML (state, history, outlet, derived quantities)
use ``default_factory`` and are populated when ``init()`` runs or, in the case of
state/history/outlet, when ``solve()``/``record()`` run. ``inlet`` is NOT a
field — see ``FlowComponent.solve()``'s docstring for why.

Serialization design
--------------------
``model_dump()`` returns all fields, including state, history, and (for a
``FlowComponent``) outlet.
This allows a solved model to be saved and later restored via ``from_dict()``.

Round-trip test pattern (config-only, skip_init=True)::

    comp1 = MyComponent.from_dict(d, skip_init=True)
    json1 = comp1.model_dump()
    comp2 = MyComponent.model_validate(json1)
    json2 = comp2.model_dump()
    assert json1 == json2

``skip_init=True`` leaves derived fields at their defaults (zero / empty list)
and is used for serde round-trip tests. Derived fields that are pure
functions of the inputs may be excluded from serialization (e.g.
``NumericalWell``'s), so a restored model that will be solved again needs
``init()``.

History / save_interval
-----------------------
``save_interval: int | None = 1``

- ``None``  — never record history
- ``1``     — record every timestep (default)
- ``n > 1`` — record every n-th timestep

The orchestrator calls each component's ``record_step(step)`` once per
accepted step. It checks ``save_interval`` and, if due, appends the step to
``time_history`` and calls ``record(step.index)`` (inherited from
``StateMethods`` — see ``core/state_methods.py``), which pushes every
``(state, history)`` pair returned by ``_state_history_pairs()`` (``state``/
``history``, plus ``outlet``/``outlet_history`` for a ``FlowComponent``).
``time_history`` is therefore the time axis of every other history list on
the same component: entry ``i`` of each belongs to the same step.

Frozen config fields
---------------------
Every field that is genuinely YAML config — set once at construction and
never reassigned by ``init()``/``solve()``/the orchestrator afterward — is
declared ``Field(frozen=True)`` in each concrete ``Component`` subclass
(``component_idx``/``save_interval`` here on the base class; geometry,
physics-model selections, etc. in each subclass). This mirrors ``Common``
(``core/specs.py``): the only supported way to change one of these values
is the dict-modify-then-reinstantiate pattern (``Workflow.to_dict()`` →
mutate the copy → ``Workflow(cfg)``), never live attribute assignment —
see ``Workflow``'s class docstring for a worked example.

This is deliberately NOT applied to every field. Some fields are plain
Pydantic fields (not ``LockedState``-wrapped) that are legitimately
reassigned during the simulation itself, not by a user tweaking config —
freezing these would break ``init()``/``solve()``, not protect anything:

- ``FlowComponent.outlet`` — reassigned by ``solve()`` every timestep.
- ``state``/``history`` — the object itself is never reassigned (its
  fields mutate internally instead), so freezing the container field would
  add nothing.
- ``SurfaceComponent.injection_pressure`` — the BC-iteration guess,
  explicitly updated in place by ``SystemBCIteration`` every convergence
  pass (see its docstring).
- A handful of subclass-specific "derived, computed once by ``init()``"
  fields that happen to be plain floats rather than ``LockedState``, e.g.
  ``NumericalWell.cell_length``/``relative_roughness``/``T_r`` and
  ``LumpedReservoir.T_initial``/``rock_volume``/``rock_C_v`` — these are
  pure functions of frozen config fields, computed exactly once in
  ``init()`` and never reassigned by ``solve()``, so there is nothing for
  write-once enforcement to protect and no reason for them to live in
  ``state`` (next paragraph) either. See each class's own comments for why.

Every field that IS reassigned by ``solve()`` — every call, or only some
calls, doesn't matter — belongs in ``state``, not as a bare ``Component``
field, no matter whether it also happens to be a pure function of already-
restored inputs (e.g. ``LumpedReservoir``'s ``p1``/``p2``/``p3``) or a
genuine cross-timestep accumulator that depends on its own prior value
(e.g. ``LumpedReservoir.energy_extracted``/``ever_solved``,
``NumericalWell.state.t_d``). ``state`` is restored in full before every
re-solve (next paragraph) precisely so this one rule has no exceptions to
track per-field: anything ``solve()`` writes is protected the same way,
accumulator or not.
"""

from __future__ import annotations

import copy
import math
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from tango_core.core.costs import SizingAccumulators
from tango_core.core.errors import ConfigError
from tango_core.core.state_methods import StateMethods
from tango_core.core.stream import Stream, StreamHistory
from tango_core.core.time_stepping import TimeHistory, TimeStep

if TYPE_CHECKING:
    from tango_core.core.costs import CostContext, CostItem, DrillingQuantity, SizingBasis


class Component(BaseModel, ABC, StateMethods):
    """Abstract base for every tango component.

    Subclass this (usually through ``FlowComponent``) and declare
    YAML-configuration fields as normal Pydantic fields. Override ``init()``
    to compute derived quantities. ``record(timestep)`` (inherited from
    ``StateMethods``) already appends to history generically — override
    ``_state_history_pairs()`` instead if a subclass has more
    ``(state, history)``-shaped pairs to push than ``state``/``history``.

    The orchestrator calls ``mark_all_stale()`` immediately before every
    ``solve()`` call — ``solve()`` itself does not do this. A component fresh
    from construction already starts with a stale ``state`` (each field's
    ``default_factory`` marks it stale), so the very first ``solve()`` call
    needs no explicit ``mark_all_stale()`` first; every subsequent call does.
    Callers invoking ``solve()`` directly (bypassing an orchestrator — tests,
    scratch scripts) must call ``mark_all_stale()`` themselves before any
    call after the first.
    """

    model_config = ConfigDict(
        arbitrary_types_allowed=True,
        extra="forbid",
        populate_by_name=True,
    )

    component_idx: int = Field(frozen=True)
    """Circuit index.  0 is the circuit entry (injection well, solved first).
    The BC checkpoint (surface) is identified separately via ``bc_checkpoint_idx``
    in ``sim_config``."""

    save_interval: int | None = Field(default=1, frozen=True)
    """Timestep interval at which ``record()`` appends state to history.
    ``None`` disables history recording entirely.  Default ``1`` records
    every timestep (matches the original ``record_history=True`` behavior).
    """

    time_history: TimeHistory = Field(default_factory=TimeHistory)
    """Time axis of this component's recorded history: the step behind each
    recorded entry (see ``record_step``)."""

    sizing: SizingAccumulators = Field(default_factory=SizingAccumulators)
    """Running totals of the quantities this component's costs and output are
    sized on (``_sizing_quantities``), over every accepted step whatever
    ``save_interval`` is."""

    keeps_external_state: ClassVar[bool] = False
    """Whether part of this component's memory across steps lives outside
    ``state``, in an external simulator that only ``accept_timestep()``
    commits. Such a component can take only one step per sync interval,
    since a step cannot be accepted before the interval has converged."""

    requires_constant_mass_rate: ClassVar[bool] = False
    """Whether this component's model holds only for a mass flow rate that
    does not change over the run. A run whose ``sim_config.mass_rate``
    changes over time refuses such a component (``Workflow``)."""

    _held_records: list[tuple[TimeStep, list[Any]]] = PrivateAttr(default_factory=list)
    """Steps solved earlier in the current sync interval, each with a copy of
    the state ``record_step`` would have recorded for it (see ``hold_step_record``)."""
    _held_sizing: list[tuple[float, dict[str, float]]] = PrivateAttr(default_factory=list)
    """Every step solved earlier in the current sync interval, recorded or not: its
    length (s) and its sizing quantities, added to ``sizing`` once the interval is accepted."""

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    @classmethod
    def from_dict(cls, config: dict[str, Any], skip_init: bool = False) -> Component:
        """Instantiate from a merged YAML config dict.

        Args:
            config: Merged dict of common + layout + component-specific fields.
            skip_init: If ``True``, skip ``init()`` — for serde round-trip
                tests that compare serialized fields only.

        """
        obj = cls.model_validate(config)
        if not skip_init:
            obj.init()
        return obj

    def _set_derived(self, **values: Any) -> None:
        """Assign fields computed by ``init()``, rejecting a config value that disagrees.

        A derived field is a pure function of other inputs, so a config that
        supplies one (by hand, or as a stale copy left in an edited
        ``to_dict()`` output) and gets a different value back would otherwise
        have its value silently replaced. Only fields the config explicitly
        set are checked (``model_fields_set``), so re-running ``init()`` on an
        already-initialized component is fine.

        Raises:
            ConfigError: A field in ``values`` was given in the config with a
                different value (beyond float noise).
        """
        for name, value in values.items():
            if name in self.model_fields_set and not _same_value(getattr(self, name), value):
                raise ConfigError(
                    f"{type(self).__name__}.{name} given in the config ({_short(getattr(self, name))}) doesn't "
                    f"match the value computed from its inputs ({_short(value)}). It is derived, not an "
                    "input: leave it out of the config.",
                )
            setattr(self, name, value)

    def init(self) -> None:
        """Compute derived quantities from validated input fields.

        Called by ``from_dict()`` unless ``skip_init=True``.  Override in
        subclasses to pre-compute geometry constants, look-up tables, etc.
        """

    def snapshot_convergence_state(self) -> Any:
        """Deep-copy ``state`` — the only thing that must not leak across a within-timestep re-solve.

        Used by orchestrators that re-solve a component more than once for
        the same calendar timestep (e.g. an injection-temperature
        convergence loop): restore this snapshot before every re-solve so
        each attempt starts from "state as committed at the end of the
        previous timestep," not from whatever the last attempt left behind
        (whether that's an unconverged re-solve's own output, or a stale
        read of a cross-timestep accumulator via last attempt's leftovers).

        Scope: ``self.state`` only. Every field a component's ``solve()``
        writes — whether recomputed from scratch each call or a genuine
        cross-timestep accumulator that depends on its own prior value —
        lives in ``state`` by convention (see the class docstring's "Frozen
        config fields" section); nothing outside ``state`` is ever mutated
        by ``solve()``. A ``FlowComponent``'s ``inlet``/``outlet`` are
        excluded implicitly (they aren't part of ``state``) because they must
        evolve iteration-to-iteration during a convergence loop — restoring
        them would prevent any loop from moving. ``history`` is excluded the same way — only
        ``record()`` touches it, once per timestep after any convergence
        loop finishes, never during it.
        """
        return copy.deepcopy(self.state)

    def restore_convergence_state(self, snapshot: Any) -> None:
        """Write a fresh deep copy of a ``snapshot_convergence_state()`` snapshot back onto ``self.state``.

        Deep-copies again at restore time, not just at snapshot time — the
        snapshot must stay pristine across repeated restores within the
        same timestep, so a ``solve()`` call's in-place mutation of what
        was handed out on one attempt must not corrupt what the next
        attempt reads back.
        """
        self.state = copy.deepcopy(snapshot)

    def _sizing_quantities(self) -> dict[str, float]:
        """The current step's values of the quantities this component's costs and output are sized on.

        Read after each accepted step into ``sizing``. A component that sizes
        nothing returns an empty dict.

        Raises:
            NotImplementedError: The subclass does not implement it. This base
                raises rather than returning an empty dict, so that a new kind
                of component never sizes its equipment on nothing by omission.
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not implement _sizing_quantities(). Return an empty dict if nothing "
            "it reports is sized on its run.",
        )

    def record_step(self, step: TimeStep) -> None:
        """Add an accepted ``step`` to ``sizing``, and record this component's state for it, with the step itself.

        ``sizing`` takes every accepted step. ``time_history`` takes ``step``
        whenever ``record()`` pushes state, so the two stay aligned under
        ``save_interval`` thinning.

        Args:
            step: The step that was just accepted.
        """
        self.sizing.add(self._sizing_quantities(), step.dt)
        if not self.is_recorded(step.index):
            return
        self.time_history.record(step)
        self.record(step.index)

    def hold_step_record(self, step: TimeStep) -> None:
        """Keep a copy of what ``record_step(step)`` would record, to record once the interval converges.

        A subsystem that takes several steps in one sync interval solves
        them all before the interval is accepted, and may solve them again
        on the next pass of a convergence loop. Its earlier steps' states
        are overwritten by the later ones, so each is copied here after it
        solves; ``record_held_steps`` records the copies from the pass that
        is accepted.

        Its sizing quantities are held for every step, recorded or not.

        Args:
            step: The step that was just solved.
        """
        self._held_sizing.append((step.dt, self._sizing_quantities()))
        if self.is_recorded(step.index):
            self._held_records.append(
                (step, [copy.deepcopy(state) for state, _ in self._state_history_pairs()]),
            )

    def discard_held_steps(self) -> None:
        """Drop the held records and sizing quantities, at the start of each pass over a sync interval."""
        self._held_records.clear()
        self._held_sizing.clear()

    def record_held_steps(self) -> None:
        """Add the held sizing quantities and record the held copies, in step order, then drop them.

        Called once the interval is accepted, so a step the convergence loop
        solved again is counted once.
        """
        for dt, values in self._held_sizing:
            self.sizing.add(values, dt)
        self._held_sizing.clear()
        for step, states in self._held_records:
            self.time_history.record(step)
            for state, (_, history) in zip(states, self._state_history_pairs(), strict=True):
                history.record(state)
        self._held_records.clear()

    def accept_timestep(self) -> None:
        """Commit the timestep whose final solve just ran; called once per timestep, before ``record()``.

        An orchestrator may solve a component several times for the same
        timestep (see ``snapshot_convergence_state``) and only the last of
        those solves is kept. Components whose cross-timestep memory lives
        entirely in ``state`` need nothing here. A component that delegates
        to an external simulator holding its own state overrides this to
        tell that simulator to keep its last trial solve. Default: no-op.
        """

    def check_operable(self) -> None:
        """Raise if the timestep just solved leaves this component unable to operate; called before it is accepted.

        For a limit that only applies to a converged timestep, not to every
        solve within it (e.g. a plant's net output, which a convergence loop
        may pass through negative values on its way to the answer). The
        orchestrator calls it once the timestep has converged, before
        ``accept_timestep``; an ``InvalidPowerStateError`` raised here after
        the first timestep shuts the plant in rather than failing the run
        (see ``SystemDirect.run``). Default: no-op.
        """


class FlowComponent(Component):
    """Abstract base for a component the working fluid flows through: wells, reservoir, surface plant.

    The orchestrator passes ``inlet`` directly into ``solve(inlet, step)`` — it is
    NOT a stored field (see ``solve()``'s docstring for why). ``solve()``
    writes ``outlet``, which IS a stored field, and returns it; the
    orchestrator hands the returned Stream to the next component.
    """

    # ------------------------------------------------------------------
    # Runtime stream — written and returned by solve()
    # ------------------------------------------------------------------
    outlet: Stream = Field(default_factory=Stream)
    """Downstream stream — written by solve(), once per call, same
    write-once-per-solve pattern as ``state`` (``outlet``'s fields are
    ``LockedState``-wrapped — see ``core/stream.py``). There is no
    corresponding ``inlet`` field: see ``solve()``'s docstring."""
    outlet_history: StreamHistory = Field(default_factory=StreamHistory)
    """Per-timestep history of ``outlet`` — pushed alongside ``state``'s own
    history every ``record()`` call (see ``_state_history_pairs()``).
    TANGO Commandment: every ``*State``-shaped attribute (``outlet``
    included) needs a ``*History`` analog."""

    @abstractmethod
    def solve(self, inlet: Stream, step: TimeStep) -> Stream:
        """Compute this component's outlet from ``inlet`` over ``step``, store it in ``outlet``, and return it.

        ``inlet`` is passed as an explicit call parameter — never a stored
        field — and the outlet comes back as the return value, so that the
        whole hand-off reads at one place: the orchestrator's wiring code
        (``outlet = component.solve(self._next_inlet(component), step)``, then
        ``self._record_outlet(component, outlet)``, tracked in
        ``SystemDirect._pending_inlets``). That one site tells you exactly
        which upstream component a given component's input causally depends
        on, for a given pass.

        ``step`` is the interval being solved over, also passed per call:
        a component with memory across steps (a well's dimensionless time,
        a reservoir's extracted energy, an external simulator's clock)
        advances it by ``step.dt``, and a component without such memory
        ignores it. No component stores a step length of its own.

        Every concrete ``solve()`` records ``inlet`` into its own
        ``state.T_inlet``/``P_inlet``/``mass_rate`` (``LockedState``-
        protected, restored by ``restore_convergence_state()``), the durable
        record of "what this component's inlet was, this solve"; the
        parameter itself is transient.

        Args:
            inlet: The stream entering this component.
            step: The step being solved over.

        Returns:
            ``self.outlet``, freshly written by this call. Callers that keep
            it past the next ``solve()`` should copy its values (as
            ``SystemDirect._record_outlet`` does), since the next call
            overwrites them.

        """

    def cost_items(self, basis: SizingBasis, context: CostContext) -> list[CostItem]:
        """Report this component's equipment costs, sized on ``basis`` over its own steps.

        Called once, after the run, by the economic component; it reads the
        component's results and changes nothing. A component with no
        equipment cost (a reservoir) returns an empty list.

        Args:
            basis: Which part of the run sizes the equipment.
            context: Inputs that come from the rest of the circuit.

        Returns:
            One item per piece of equipment, with names unique within this component.

        Raises:
            NotImplementedError: The subclass does not implement it. This base
                raises rather than returning an empty list, so that a new
                kind of component is never costed at 0 by omission.
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not implement cost_items(), so it cannot be costed. Return an empty list "
            "if it has no equipment cost.",
        )

    def drilling_quantities(self) -> list[DrillingQuantity]:
        """Report the well sections this component drills, for the economic component to price.

        Drilling is reported as quantities rather than as a cost because it
        is priced per asset group: the lengths of one group are summed before
        the cost formula is applied. A component that drills nothing (a
        reservoir, a surface plant) returns an empty list.

        Returns:
            One quantity per drilled section, in flow order.

        Raises:
            NotImplementedError: The subclass does not implement it. This base
                raises rather than returning an empty list, so that a new
                kind of well is never drilled for free by omission.
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not implement drilling_quantities(), so its drilling cannot be priced. "
            "Return an empty list if it drills nothing.",
        )

    def starts_flow(self) -> bool:
        """Whether this component carries a pump that starts the circuit's flow, such as a production-well pump.

        When any component of a circuit does, no surface pump is sized to
        start the flow (see ``StartupPumpSizing``). Called once, after the run,
        by the economic component.
        """
        return False

    def startup_friction_loss_Pa(self) -> float:
        """Report the pressure (Pa) this component's flow loses to friction on its first step.

        This is its share of what a pump must supply to start a
        thermosiphon's flow (``StartupPumpSizing.FIRST_STEP_FRICTION``):
        losses that don't come back around the loop, such as wall friction or
        a passive pressure drop, not the gravity head, which the other leg
        gives back. Called once, after the run, by the economic component,
        and only when no component ``starts_flow``.

        Returns:
            A magnitude (Pa); 0 for a component whose flow loses nothing.

        Raises:
            NotImplementedError: The subclass does not implement it. This base
                raises rather than returning 0, so that a new kind of
                component never leaves its friction out of the startup pump by
                omission.
        """
        raise NotImplementedError(
            f"{type(self).__name__} does not implement startup_friction_loss_Pa(), so the pump that starts the "
            "circuit's flow cannot be sized. Return 0.0 if its flow loses nothing to friction.",
        )

    def _state_history_pairs(self) -> list[tuple[Any, Any]]:
        """Add ``(outlet, outlet_history)`` to ``StateMethods``'s default ``(state, history)`` pair."""
        pairs = super()._state_history_pairs()
        pairs.append((self.outlet, self.outlet_history))
        return pairs


_DERIVED_REL_TOL = 1e-9
"""Relative tolerance for a supplied derived value to count as matching (float noise only)."""


def _same_value(given: Any, computed: Any) -> bool:
    if isinstance(computed, float) or isinstance(given, float):
        return math.isclose(float(given), float(computed), rel_tol=_DERIVED_REL_TOL)
    if isinstance(computed, list):
        return (
            isinstance(given, list)
            and len(given) == len(computed)
            and all(_same_value(g, c) for g, c in zip(given, computed, strict=True))
        )
    return bool(given == computed)


def _short(value: Any) -> str:
    if isinstance(value, list):
        return f"{len(value)} values, first {value[0]:.6g}" if value else "[]"
    return f"{value:.6g}" if isinstance(value, float) else repr(value)
