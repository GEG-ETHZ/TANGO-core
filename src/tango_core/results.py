# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""The result of a run: one object, and the functions that read it.

``Workflow.run()`` returns a ``RunResult``. It is a snapshot: it shares
nothing with the workflow, so it does not change when the workflow runs
again. Treat it as read-only. Its classes refuse assignment to a field and
its series are tuples; the lookups by name are plain dicts, which Python
does not stop you from changing, so that part is a convention.
It holds the complete record of the run and stores each fact once:

- ``config``: the resolved config the run was built from, and nothing a
  run produced.
- ``components``: per component, the time axis of its recorded steps, one
  series per recorded field, its sizing totals, and its parts.
- ``economics``, ``shut_in``, ``external_outputs``, ``period`` and
  ``tango_core_version``.

A number that has a unit carries it: every series has its ``unit`` next
to its ``values``, and every economic value is a ``Quantity`` with a
``value`` and a ``unit``. The units come from one table,
``tango_core.core.units``.

What a component holds inside it is a *part*, laid out like a component:
the segments of a grouped subsurface, an external simulator's values, and
the equipment inside the surface plant.

Everything that follows from these is a function, not a stored value:
``t_end``, ``final``, ``outlet``, ``operating_fraction``, ``mean``,
``summary_table``, ``economic_summary`` and ``to_config_dict``.

Components, parts and fields are read by name, from plain dicts.

The classes are frozen pydantic models, like the config classes of
TANGO-core, so a result also gives its JSON form
(``result.model_dump_json()``) and the schema of that form
(``RunResult.model_json_schema()``).

The JSON form is strict JSON, which has no infinity and no not-a-number.
Such a value is written as ``null``, so in the JSON form ``null`` means
"no defined value". A result read back from its JSON has ``None`` there,
and is otherwise equal to the one written. An economic value is
not-a-number where it is not defined, e.g. the levelized cost of a plant
without positive net power. ``to_plain`` keeps these values as floats.

Importing this module loads no solver: besides the standard library and
pydantic it imports only ``tango_core.core.time_stepping`` and
``tango_core.core.units``.

Example:
    >>> from tango_core.results import TimeAxis, t_end
    >>> t_end(TimeAxis(t_start=(0.0, 10.0), dt=(10.0, 5.0)))
    (10.0, 15.0)
"""

from __future__ import annotations

import enum
import math
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from tango_core.core.time_stepping import time_weighted_mean
from tango_core.core.units import unit_of

if TYPE_CHECKING:
    # A type checker sees ``Any``, so that code reading a result can compute
    # with a value without first narrowing it from five possible types.
    Scalar = Any
    Value = Any
else:
    Scalar = bool | int | float | str | None
    Value = Scalar | tuple[Scalar, ...]
# pydantic checks against the precise types of the ``else`` branch, and the
# JSON schema names them. ``Scalar`` is one plain value. ``Value`` is what a
# series holds per step: one plain value, or a profile of them.

_TIME_DECIMALS: int = 6
"""Decimal places (of a second) to which step end times are rounded before
two components' rows of the summary table are matched, so float noise does
not split one row in two."""

_RESULT_KEYS = ("time_history", "sizing", "outlet", "outlet_history", "state", "history")
"""The keys of a block of the nested dump (``Workflow.to_dict()``) that hold
what a run produced; every other key is config."""

_OUTLET_FIELDS = (("mass_rate", "mass_rate"), ("P", "P_outlet"), ("h", "h_outlet"))
"""``(key of the outlet stream, field that holds the same value)``."""

_NODE_STATE, _NODE_HISTORY = "node_detail", "node_history"
"""Where the nested dump keeps the surface plant's equipment values."""

_SHUT_IN_VALUES_AFTER = "net_thermal_W"
"""The economic value after which the economic model keeps its two shut-in values."""

_KEEPS_NODE_VALUES = "record_node_detail"
"""The config field that marks a surface plant: it keeps values per node of its graph, even when it records none."""


class _Record(BaseModel):
    """Base of the result classes: nothing can be assigned to, and no field can be made up."""

    model_config = ConfigDict(extra="forbid", frozen=True, ser_json_inf_nan="null")
    # "null" keeps the JSON form strict JSON, which has no infinity or not-a-number;
    # see the module docstring for what a reader of that form gets.


class PartKind(enum.StrEnum):
    """What a part of a component is."""

    SEGMENT = "segment"
    """A sub-unit with a model of its own: a well segment of a grouped subsurface, or an external simulator."""
    EQUIPMENT = "equipment"
    """A point inside the surface plant: one node of its graph, or one outlet of such a node."""


class TimeAxis(_Record):
    """The time axis of a component's recorded steps; entry ``i`` belongs to entry ``i`` of every series."""

    t_start: tuple[float, ...] = ()
    """Start of each recorded step (s since the start of operation)."""
    dt: tuple[float, ...] = ()
    """Length of each recorded step (s)."""

    def __len__(self) -> int:
        """The number of recorded steps."""
        return len(self.t_start)


class Series(_Record):
    """One field over the recorded steps, with its unit: per step one value, or one profile."""

    unit: str
    """The unit of every value of the series; ``"-"`` for a dimensionless field."""
    values: tuple[Value, ...]
    """One entry per recorded step. In a profile series each entry is a tuple."""

    @property
    def is_profile(self) -> bool:
        """Whether each step holds a profile (a tuple) and not one value; False for an empty series."""
        return bool(self.values) and isinstance(self.values[0], tuple)

    def __len__(self) -> int:
        """The number of recorded steps."""
        return len(self.values)


class PartResult(_Record):
    """What a part of a component recorded; its series share the component's time axis."""

    kind: PartKind
    """Whether this is a sub-unit with its own model or a point inside the surface plant."""
    series: dict[str, Series]
    """One series per field, by field name; empty where the part recorded no step."""
    unrecorded_final: dict[str, Value] | None = None
    """The part's state after the last accepted step, only where ``series`` does not hold it.
    A storage detail: read a final state with ``final()``, which answers for every part."""
    fluid: str | None = None
    """The fluid whose state this part records, for the outlet of a node of the surface plant; else ``None``."""
    parts: dict[str, PartResult] = Field(default_factory=dict)
    """Parts inside this part, by name."""


class ComponentResult(_Record):
    """What one component of the circuit recorded."""

    time: TimeAxis
    """The steps this component recorded."""
    series: dict[str, Series]
    """One series per field, by field name; empty where the component recorded no step."""
    sizing: dict[str, dict[str, Scalar]]
    """The running totals this component's costs are sized on, by quantity; they cover every accepted step."""
    unrecorded_final: dict[str, Value] | None = None
    """The component's state after the last accepted step, only where ``series`` does not hold it.
    A storage detail: read a final state with ``final()``, which answers for every component."""
    parts: dict[str, PartResult] = Field(default_factory=dict)
    """What the component holds inside it, by name."""


class ShutIn(_Record):
    """When and why a run's plant stopped operating before the end of its lifetime."""

    time: float
    """Start of the interval the plant could not operate in; it ran up to here (s).

    The whole interval is dropped, so this understates the time the plant
    operated by up to one sync interval; see ``docs/runtime/time-stepping.md``.
    """
    reason: str
    """The failure that stopped it, with its type, e.g. ``NegativeNetPowerError: ...``."""
    T_produced: float
    """Temperature of the produced fluid reaching the surface plant in the interval it could not operate in (K).

    When that interval failed to solve (``SHUT_IN_SOLVE_ERRORS``), the
    temperature in the last interval it operated in.
    """
    T_produced_initial: float
    """The same temperature in the first interval (K); higher than ``T_produced``."""


class Quantity(_Record):
    """One value with its unit."""

    value: Scalar
    unit: str


class RunResult(_Record):
    """The complete record of one run. Read it by name; see the module docstring."""

    config: dict[str, Any]
    """The resolved config the run was built from, with every linked value filled in.
    ``Workflow`` accepts it; pass a copy (``copy.deepcopy(result.config)``) to keep the result untouched."""
    components: dict[str, ComponentResult]
    """What each component recorded, by component name, in config order."""
    economics: dict[str, Quantity] | None
    """Every value the economic model computed, with its unit, by name; ``None`` without an economic model."""
    shut_in: ShutIn | None
    """When and why the plant stopped before the end of its lifetime; ``None`` if it ran to the end."""
    period: tuple[float, float]
    """Start and end of the time the run was planned to cover (s)."""
    external_outputs: dict[str, Path]
    """The folder an external simulator kept its own files in, by component name."""
    tango_core_version: str
    """The version of TANGO-core that produced this result."""


class Column(_Record):
    """One series of the summary table."""

    name: str
    """``<component>_<field>``, or ``<component>.<part>_<field>`` for a part's series."""
    unit: str
    """The unit of the field."""
    values: tuple[Scalar, ...]
    """One entry per row of the table; ``None`` where the series has no step ending at that row's time."""


class SummaryTable(_Record):
    """The scalar series of a run on one time axis.

    The table is built from tuples only, so reading it needs no pandas. To
    work with it as a DataFrame, hand the columns over as they are. pandas
    takes each tuple as one column and turns a ``None`` into ``NaN``:

    Example:
        >>> import pandas as pd
        >>> from tango_core.results import Column, SummaryTable
        >>> table = SummaryTable(
        ...     time=(10.0, 20.0),
        ...     columns=(
        ...         Column(name="well_T_outlet", unit="K", values=(350.0, 349.0)),
        ...         Column(name="reservoir_P_outlet", unit="Pa", values=(None, 2.0e7)),
        ...     ),
        ... )
        >>> frame = pd.DataFrame(
        ...     {column.name: column.values for column in table.columns},
        ...     index=pd.Index(table.time, name="time"),
        ... )
        >>> frame["reservoir_P_outlet"].tolist()
        [nan, 20000000.0]

        A DataFrame has no place for units, so keep them next to it:

        >>> units = {column.name: column.unit for column in table.columns}
        >>> units["well_T_outlet"]
        'K'
    """

    time: tuple[float, ...]
    """End time of each row's step (s since the start of operation), ascending."""
    columns: tuple[Column, ...]
    """One column per scalar series, components in config order."""


# ---------------------------------------------------------------------------
# Plain data in, plain data out
# ---------------------------------------------------------------------------


def to_plain(value: Any) -> Any:
    """Plain data for ``value``: dicts, lists, numbers, strings, booleans and ``None``.

    Turns a result, or any part of one, into something ``json`` or ``yaml``
    can write and ``Workflow`` can read. Non-finite floats stay as they
    are; JSON cannot carry them, so a caller that needs JSON replaces them.

    Example:
        >>> from tango_core.results import TimeAxis, to_plain
        >>> to_plain(TimeAxis(t_start=(0.0,), dt=(10.0,)))
        {'t_start': [0.0], 'dt': [10.0]}
    """
    if isinstance(value, BaseModel):
        return {name: to_plain(getattr(value, name)) for name in type(value).model_fields}
    if isinstance(value, Mapping):
        return {key: to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(item) for item in value]
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    return value


def _same(a: Any, b: Any) -> bool:
    """Whether two plain values are equal, counting not-a-number as equal to itself."""
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return bool(a == b)


# ---------------------------------------------------------------------------
# Building a result
# ---------------------------------------------------------------------------


def build_result(
    dump: Mapping[str, Any],
    *,
    shut_in: ShutIn | None,
    period: tuple[float, float],
    external_outputs: Mapping[str, Path],
    tango_core_version: str,
    fluids: Mapping[str, Mapping[str, str]] | None = None,
) -> RunResult:
    """The result of a finished run, from the workflow's nested dump.

    ``Workflow.run()`` calls this; a program reads results and does not
    build them.

    Args:
        dump: ``Workflow.to_dict()`` after the run: config and results
            interleaved per component.
        shut_in: The run's shut-in, if the plant stopped early.
        period: Start and end of the time the run was planned to cover (s).
        external_outputs: The folder each external simulator kept its files in, by component name.
        tango_core_version: The version that ran it.
        fluids: Per surface plant, by component name: the fluid each of its
            recorded connection states carries, by part name.

    Raises:
        KeyError: A recorded field has no unit (``tango_core.core.units``).
        ValueError: The dump holds a result this module cannot store without
            loss, e.g. an outlet stream that differs from the recorded outlet
            fields. That is a bug in TANGO-core, not in a config.
    """
    config: dict[str, Any] = {}
    components: dict[str, ComponentResult] = {}
    economics: dict[str, Quantity] | None = None
    for key, value in dump.items():
        if key == "components":
            config[key] = {}
            for name, block in value.items():
                config[key][name], components[name] = _split_component(
                    block,
                    ("components", name),
                    (fluids or {}).get(name, {}),
                )
        elif key == "economic":
            config[key], economics = _split_economic(value, shut_in, period)
        else:
            config[key] = value

    return RunResult(
        config=config,
        components=components,
        economics=economics,
        shut_in=shut_in,
        period=period,
        external_outputs=dict(external_outputs),
        tango_core_version=tango_core_version,
    )


def _series(fields: Mapping[str, Any], state: Mapping[str, Any]) -> dict[str, Series]:
    """One series per recorded field, and an empty one per field of ``state`` that recorded nothing.

    So every field of a block has a series, and with it a unit, whether or
    not a step was recorded.

    Raises:
        KeyError: A field has no unit (``tango_core.core.units``).
    """
    series = {name: Series(unit=unit_of(name), values=values) for name, values in fields.items()}
    for name in state:
        series.setdefault(name, Series(unit=unit_of(name), values=()))
    return series


def _split_block(
    block: Mapping[str, Any],
    path: tuple[str, ...],
    fluids: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Series], dict[str, Value] | None, dict[str, PartResult]]:
    """Split one block of the dump into its config, its series, its final state (if needed) and its parts."""
    state: dict[str, Any] = dict(block.get("state", {}))
    history: dict[str, Any] = dict(block.get("history", {}))
    where = ".".join(path[1:]) or path[0]

    config: dict[str, Any] = {}
    parts: dict[str, PartResult] = {}
    for key, value in block.items():
        if key in _RESULT_KEYS:
            continue
        if isinstance(value, Mapping) and ("state" in value or "history" in value):
            config[key], parts[key] = _split_part(value, (*path, key))
        else:
            config[key] = value

    node_state: dict[str, Any] = state.pop(_NODE_STATE, {})
    node_history: dict[str, Any] = history.pop(_NODE_HISTORY, {})
    for node in dict.fromkeys((*node_history, *node_state)):
        if node in parts:
            raise ValueError(f"{where}: {node!r} is both a nested block and a node of the plant.")
        node_series = _series(node_history.get(node, {}), node_state.get(node, {}))
        parts[node] = PartResult(
            kind=PartKind.EQUIPMENT,
            series=node_series,
            unrecorded_final=_final_if_needed(node_state.get(node, {}), node_series),
            fluid=(fluids or {}).get(node),
        )

    series = _series(history, state)
    lengths = {len(s) for s in series.values()}
    if len(lengths) > 1:
        raise ValueError(f"{where}: its recorded fields differ in length ({sorted(lengths)}).")

    if "outlet" in block:
        outlet = {field_name: block["outlet"][key] for key, field_name in _OUTLET_FIELDS}
        if not all(_same(state.get(name), value) for name, value in outlet.items()):
            raise ValueError(f"{where}: its outlet stream differs from its state's outlet fields.")
    if "outlet_history" in block:
        recorded = {field_name: block["outlet_history"][key] for key, field_name in _OUTLET_FIELDS}
        if not all(_same(history.get(name), values) for name, values in recorded.items()):
            raise ValueError(f"{where}: its recorded outlet stream differs from its recorded outlet fields.")
    return config, series, _final_if_needed(state, series), parts


def _final_if_needed(state: Mapping[str, Any], series: Mapping[str, Series]) -> dict[str, Value] | None:
    """``state``, unless it is the last entry of every series, in which case ``final()`` can compute it."""
    recorded_last = {name: s.values[-1] for name, s in series.items() if s.values}
    if state.keys() == series.keys() == recorded_last.keys() and _same(dict(state), recorded_last):
        return None
    if not state and not series:
        return None
    return dict(state)


def _split_component(
    block: Mapping[str, Any],
    path: tuple[str, ...],
    fluids: Mapping[str, str],
) -> tuple[dict[str, Any], ComponentResult]:
    """Split a component's block into its config and its ``ComponentResult``."""
    config, series, final_state, parts = _split_block(block, path, fluids)
    time_history = block["time_history"]
    time = TimeAxis(t_start=tuple(time_history["t_start"]), dt=tuple(time_history["dt"]))
    if any(len(s) != len(time) for s in series.values()):
        raise ValueError(f"{path[-1]}: its recorded fields and its time axis differ in length.")
    _check_parts_share_the_time_axis(parts, len(time), path[-1])
    return config, ComponentResult(
        time=time,
        series=series,
        sizing=block["sizing"]["quantities"],
        unrecorded_final=final_state,
        parts=parts,
    )


def _check_parts_share_the_time_axis(parts: Mapping[str, PartResult], steps: int, where: str) -> None:
    """Require every series of every part to have one entry per recorded step of its component.

    A series may also be empty: a part that records nothing of its own (a
    segment of a RAFT subsurface, the equipment of a plant that keeps no
    node detail) still has a series per field, for its unit.

    Raises:
        ValueError: A part's series is neither empty nor as long as the component's time axis.
    """
    for name, part in parts.items():
        lengths = {len(series) for series in part.series.values()} - {0, steps}
        if lengths:
            raise ValueError(
                f"{where}.{name}: its recorded fields ({sorted(lengths)} steps) and its component's "
                f"time axis ({steps} steps) differ in length.",
            )
        _check_parts_share_the_time_axis(part.parts, steps, f"{where}.{name}")


def _split_part(
    block: Mapping[str, Any],
    path: tuple[str, ...],
) -> tuple[dict[str, Any], PartResult]:
    """Split a nested block (a well segment, an external simulator) into its config and its ``PartResult``."""
    config, series, final_state, parts = _split_block(block, path)
    where = ".".join(path[1:])
    time_history = block.get("time_history", {"t_start": [], "dt": []})
    if time_history["t_start"] or time_history["dt"]:
        raise ValueError(f"{where}: a part has a time axis of its own; it must share its component's.")
    if block.get("sizing", {"quantities": {}})["quantities"]:
        raise ValueError(f"{where}: a part has sizing totals of its own; they belong to its component.")
    return config, PartResult(
        kind=PartKind.SEGMENT,
        series=series,
        unrecorded_final=final_state,
        parts=parts,
    )


def _split_economic(
    block: Mapping[str, Any],
    shut_in: ShutIn | None,
    period: tuple[float, float],
) -> tuple[dict[str, Any], dict[str, Quantity]]:
    """Split the economic block into its config and the values the economic model computed."""
    state = dict(block["state"])
    if block["time_history"]["t_start"] or block["sizing"]["quantities"]:
        raise ValueError("economic: the economic component recorded steps or sizing totals; it must not.")
    derived = {
        "shut_in_time": _shut_in_time(shut_in),
        "operating_fraction": _operating_fraction(shut_in, period),
    }
    for name, value in derived.items():
        if name in state and not _same(float(state.pop(name)), value):
            raise ValueError(f"economic: its {name} differs from the run's shut-in.")
    config = {key: value for key, value in block.items() if key not in _RESULT_KEYS}
    return config, {name: Quantity(value=value, unit=unit_of(name)) for name, value in state.items()}


def _shut_in_time(shut_in: ShutIn | None) -> float:
    """When the plant stopped (s); infinite if it never did."""
    return math.inf if shut_in is None else shut_in.time


def _operating_fraction(shut_in: ShutIn | None, period: tuple[float, float]) -> float:
    """Share of ``period`` the plant operated: 1 without a shut-in."""
    if shut_in is None:
        return 1.0
    start, end = period
    return (shut_in.time - start) / (end - start)


# ---------------------------------------------------------------------------
# Functions over a result
# ---------------------------------------------------------------------------


def t_end(time: TimeAxis) -> tuple[float, ...]:
    """End of each recorded step (s since the start of operation)."""
    return tuple(start + dt for start, dt in zip(time.t_start, time.dt, strict=True))


def final(block: ComponentResult | PartResult) -> dict[str, Value]:
    """The state of a component or part after its last accepted step, by field name.

    That is the last entry of every series. A component that did not record
    its last accepted step (``save_interval`` above 1, or ``null``) has the
    state stored, and this returns the stored one.
    """
    if block.unrecorded_final is not None:
        return dict(block.unrecorded_final)
    return {name: series.values[-1] for name, series in block.series.items() if series.values}


def outlet(block: ComponentResult | PartResult) -> dict[str, Value]:
    """The stream leaving a component after its last accepted step: ``mass_rate`` (kg/s), ``P`` (Pa) and ``h`` (J/kg).

    Raises:
        KeyError: The block records no outlet fields (an external simulator's own values, a node of the plant).
    """
    state = final(block)
    return {key: state[field_name] for key, field_name in _OUTLET_FIELDS}


def operating_fraction(result: RunResult) -> float:
    """Share of the run's planned time the plant operated: 1 without a shut-in."""
    return _operating_fraction(result.shut_in, result.period)


def mean(component: ComponentResult, field_name: str, part: str | None = None) -> float:
    """Mean of a scalar series, each value weighted by the length of its step; ``nan`` for an empty series.

    Args:
        component: The component whose time axis the series is on.
        field_name: The field.
        part: Name of a part of ``component`` to read the field from; ``None`` reads the component's own.

    Raises:
        KeyError: There is no such part or field.
        TypeError: The series holds a profile per step.
    """
    series = (component if part is None else component.parts[part]).series[field_name]
    if series.is_profile:
        raise TypeError(f"{field_name!r} holds a profile per step; a mean is defined for one value per step.")
    if not series.values:
        return math.nan
    return time_weighted_mean(series.values, component.time.dt)


def summary_table(result: RunResult, *, equipment: bool = False) -> SummaryTable:
    """The scalar series of every component, and of its segment parts, on one time axis.

    A value sits in the row of its own step's end time. Components that
    recorded at different times share the table; a series has ``None`` in a
    row where it has no step ending. Series that hold a profile per step,
    and empty series, are left out.

    Args:
        result: The run.
        equipment: Also include the series of the equipment inside the
            surface plant (``<surface>.<node>_<field>``). Off by default,
            which gives the columns of ``<stem>.smry.csv``.
    """
    columns: list[tuple[str, str, dict[float, Value]]] = []
    for name, component in result.components.items():
        times = [round(time, _TIME_DECIMALS) for time in t_end(component.time)]
        blocks: list[tuple[str, ComponentResult | PartResult]] = [(name, component)]
        blocks += [
            (f"{name}.{part_name}", part)
            for part_name, part in component.parts.items()
            if equipment or part.kind is PartKind.SEGMENT
        ]
        for block_name, block in blocks:
            for field_name, series in block.series.items():
                if not series.values or series.is_profile:
                    continue
                by_time = dict(zip(times, series.values, strict=True))
                columns.append((f"{block_name}_{field_name}", series.unit, by_time))
    rows = tuple(sorted({time for _, _, by_time in columns for time in by_time}))
    return SummaryTable(
        time=rows,
        columns=tuple(
            Column(name=name, unit=unit, values=tuple(by_time.get(time) for time in rows))
            for name, unit, by_time in columns
        ),
    )


def economic_summary(result: RunResult) -> dict[str, Quantity] | None:
    """Every economic value with its unit, plus the shut-in time and the operating fraction; ``None`` without economics.

    By name, in the order of the columns of ``<stem>.econ.csv``. The shut-in
    time is infinite when the plant ran to the end.
    """
    if result.economics is None:
        return None
    return {
        name: result.economics[name]
        if name in result.economics
        else Quantity(value=value, unit=unit_of(name))
        for name, value in _economic_state(result).items()
    }


def _economic_state(result: RunResult) -> dict[str, Value]:
    """The economic values with the two shut-in values back in the place the economic model keeps them."""
    assert result.economics is not None
    derived = {
        "shut_in_time": _shut_in_time(result.shut_in),
        "operating_fraction": operating_fraction(result),
    }
    state: dict[str, Value] = {}
    for name, quantity in result.economics.items():
        state[name] = quantity.value
        if name == _SHUT_IN_VALUES_AFTER:
            state.update(derived)
    return {**derived, **state} if _SHUT_IN_VALUES_AFTER not in state else state


def to_config_dict(result: RunResult) -> dict[str, Any]:
    """The nested dict ``Workflow.to_dict()`` gives after the run: config and results interleaved per component.

    This is what ``<stem>.results.yml`` holds, and ``Workflow`` can be built
    from it. The copies the result does not store are written back: each
    component's ``outlet``, ``outlet_history`` and ``state``, the surface
    plant's ``node_detail`` and ``node_history``, and the economic state's
    shut-in values.

    The content equals ``Workflow.to_dict()``. The order of keys within a
    block is this function's own: config first, then what the run produced.
    """
    config = to_plain(result.config)
    dump: dict[str, Any] = {}
    for key, value in config.items():
        if key == "components":
            dump[key] = {name: _join_block(value[name], result.components[name]) for name in value}
        elif key == "economic":
            dump[key] = {
                **value,
                "time_history": to_plain(TimeAxis()),
                "sizing": {"quantities": {}},
                "state": _economic_state(result),
            }
        else:
            dump[key] = value
    return dump


def _join_block(
    config: Mapping[str, Any],
    block: ComponentResult | PartResult,
    recorded_steps: int = 0,
) -> dict[str, Any]:
    """One block of the nested dump: its config, with nested blocks in place, then its results."""
    steps = len(block.time) if isinstance(block, ComponentResult) else recorded_steps
    state: dict[str, Any] = to_plain(final(block))
    history: dict[str, Any] = {name: to_plain(series.values) for name, series in block.series.items()}
    if _KEEPS_NODE_VALUES in config:
        equipment = {name: part for name, part in block.parts.items() if part.kind is PartKind.EQUIPMENT}
        state[_NODE_STATE] = {name: to_plain(final(part)) for name, part in equipment.items()}
        # Nothing recorded leaves the node history empty, not a set of empty series.
        history[_NODE_HISTORY] = (
            {
                name: {q: to_plain(s.values) for q, s in part.series.items()}
                for name, part in equipment.items()
            }
            if steps
            else {}
        )

    joined: dict[str, Any] = {}
    for key, value in config.items():
        part = block.parts.get(key)
        nested = part is not None and part.kind is PartKind.SEGMENT
        joined[key] = _join_block(value, part, steps) if nested and part is not None else value

    # A block with an outlet is a component of its own, as a well segment is; it
    # has every block a component has. An external simulator's block has only its values.
    has_outlet = all(field_name in state for _, field_name in _OUTLET_FIELDS)
    if isinstance(block, ComponentResult):
        joined["time_history"] = to_plain(block.time)
        joined["sizing"] = {"quantities": to_plain(block.sizing)}
    elif has_outlet:
        joined["time_history"] = to_plain(TimeAxis())
        joined["sizing"] = {"quantities": {}}
    if has_outlet:
        joined["outlet"] = {stream_key: state[field_name] for stream_key, field_name in _OUTLET_FIELDS}
        joined["outlet_history"] = {
            stream_key: list(history[field_name]) for stream_key, field_name in _OUTLET_FIELDS
        }
    joined["state"] = state
    joined["history"] = history
    return joined
