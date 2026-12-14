# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""A circuit: labeled component specs and the connections between them.

A circuit may be unfinished. Every single value in it is valid, because a
spec refuses a value that is not allowed, but the structure may still have
open ports or no surface plant. ``Circuit.validate()`` reports what is
missing as a list of issues instead of raising at the first problem, so a
script, a web app or an agent can build a circuit step by step and ask it
what is still wrong.

An edit that cannot be applied (a duplicate label, an unknown port, a port
that already has a connection, ...) raises ``CircuitError``, and the circuit
is left as it was.

Example:
    >>> from tango_core.config import Circuit, LumpedReservoirSpec
    >>> circuit = Circuit()
    >>> circuit.add("reservoir", LumpedReservoirSpec(reservoir_depth=4200.0))
    >>> [issue.code for issue in circuit.validate()][:2]
    ['open_port', 'open_port']
"""

from __future__ import annotations

import copy
import enum
import math
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, ValidationError

from tango_core.config.specs import (
    SPEC_CLASSES,
    ComponentSpec,
    GraphSurfaceSpec,
    LumpedReservoirSpec,
    NumericalWellSpec,
    ReservoirSpec,
    WellSpec,
)
from tango_core.core.errors import ConfigError

if TYPE_CHECKING:
    from tango_core.workflows.workflow import Workflow


class IssueLevel(enum.StrEnum):
    """How bad an issue is: an error stops a run, a warning does not."""

    ERROR = "error"
    """The circuit cannot run."""
    WARNING = "warning"
    """The circuit can run, but a person should look at it."""


class Issue(BaseModel):
    """One problem of a circuit or of an edit."""

    level: IssueLevel
    """Whether the problem stops a run."""
    code: str
    """What kind of problem it is, e.g. ``open_port`` (see the module's issue codes)."""
    parts: list[str]
    """What it concerns: ``"label"``, ``"label.field"`` or ``"label.port"``."""
    message: str
    """The problem, for a person."""


class CircuitError(ConfigError):
    """An edit or a stored circuit that cannot be applied; ``issues`` says why."""

    def __init__(self, issues: list[Issue]) -> None:
        """Keep ``issues`` and join their messages into the exception's message.

        Args:
            issues: Every reason the edit was refused.
        """
        self.issues = issues
        super().__init__("; ".join(f"{', '.join(i.parts) or 'circuit'}: {i.message}" for i in issues))


def error(code: str, parts: list[str], message: str) -> Issue:
    """An issue of level ``error``."""
    return Issue(level=IssueLevel.ERROR, code=code, parts=parts, message=message)


def spec_class(type: str, variant: str) -> type[ComponentSpec]:
    """The spec class of a ``(type, variant)`` pair.

    Raises:
        CircuitError: No spec has that type and variant (``unknown_type``).
    """
    try:
        return SPEC_CLASSES[(type, variant)]
    except KeyError:
        known = ", ".join(f"{t}/{v}" for t, v in SPEC_CLASSES)
        raise CircuitError(
            [
                error(
                    "unknown_type",
                    [],
                    f"No component of type {type!r} and variant {variant!r}; known: {known}.",
                ),
            ],
        ) from None


def non_finite_issues(label: str, spec: ComponentSpec) -> list[Issue]:
    """An ``invalid_value`` issue for every number of ``spec`` that is infinite or not a number.

    Pydantic's number types accept them, but JSON cannot carry them, so the
    stored form of a circuit would not be readable by a strict parser.
    """
    return [
        error("invalid_value", [f"{label}.{name}"], "Input should be a finite number")
        for name in type(spec).model_fields
        if isinstance(value := getattr(spec, name), float) and not math.isfinite(value)
    ]


def validation_issues(label: str, exc: ValidationError) -> list[Issue]:
    """Turn pydantic's errors about one component's values into issues."""
    issues: list[Issue] = []
    for err in exc.errors():
        field = str(err["loc"][0]) if err["loc"] else ""
        part = f"{label}.{field}" if field else label
        code = "unknown_field" if err["type"] == "extra_forbidden" else "invalid_value"
        issues.append(error(code, [part], err["msg"]))
    return issues


def field_extra(spec_type: type[ComponentSpec], name: str) -> dict[str, Any]:
    """The unit and markers of a spec field (see ``spec_field``)."""
    extra = spec_type.model_fields[name].json_schema_extra
    return extra if isinstance(extra, dict) else {}


def stated_values(spec: ComponentSpec) -> dict[str, Any]:
    """The values a person stated, as plain data."""
    return spec.model_dump(mode="json", exclude_unset=True)


def config_values(spec: ComponentSpec) -> dict[str, Any]:
    """Every value that is not ``None``, as plain data: defaults explicit, derived ones left out."""
    return spec.model_dump(mode="json", exclude_none=True)


class Connection(BaseModel):
    """One outlet of a component feeding one inlet of another."""

    model_config = ConfigDict(frozen=True)

    source: str
    """Label of the component the fluid leaves."""
    target: str
    """Label of the component the fluid enters."""
    source_port: str = "out1"
    """The outlet of ``source``."""
    target_port: str = "in1"
    """The inlet of ``target``."""


class Circuit:
    """Labeled component specs and the connections between them; may be unfinished.

    Attributes:
        components: The specs by label, in the order they were added.
        connections: The connections, in the order they were made.
    """

    def __init__(self) -> None:
        """Start an empty circuit."""
        self.components: dict[str, ComponentSpec] = {}
        self.connections: list[Connection] = []

    # ------------------------------------------------------------------
    # Edits
    # ------------------------------------------------------------------

    def add(self, label: str, spec: ComponentSpec) -> None:
        """Add a component under ``label``.

        Raises:
            CircuitError: ``label`` is taken (``duplicate_label``) or empty
                (``invalid_value``), or ``spec`` is not an instance of a
                known spec class (``unknown_type``).
        """
        if not isinstance(label, str) or not label:
            raise CircuitError(
                [error("invalid_value", [], f"A label must be a non-empty string, got {label!r}.")],
            )
        if label in self.components:
            raise CircuitError(
                [error("duplicate_label", [label], f"The circuit already has a component {label!r}.")],
            )
        if type(spec) not in SPEC_CLASSES.values():
            raise CircuitError(
                [
                    error(
                        "unknown_type",
                        [label],
                        f"{type(spec).__name__} is not a component spec a circuit can hold.",
                    ),
                ],
            )
        if issues := non_finite_issues(label, spec):
            raise CircuitError(issues)
        self.components[label] = spec.model_copy(deep=True)

    def update(self, label: str, /, **values: Any) -> None:
        """Change values of one component; a value of ``None`` unsets the field.

        The ``**values`` are the spec's field names, which differ per spec.

        Raises:
            CircuitError: ``label`` is unknown (``unknown_component``), a
                name is not a field of the spec (``unknown_field``), or a
                value is not allowed (``invalid_value``).
        """
        spec = self.spec(label)
        spec_type = type(spec)
        unknown = [name for name in values if name not in spec_type.model_fields]
        if unknown:
            raise CircuitError(
                [
                    error("unknown_field", [f"{label}.{n}"], f"{spec_type.__name__} has no field {n!r}.")
                    for n in unknown
                ],
            )
        merged = {**stated_values(spec), **copy.deepcopy(values)}
        merged = {name: value for name, value in merged.items() if value is not None}
        try:
            new = spec_type.model_validate(merged)
        except ValidationError as exc:
            raise CircuitError(validation_issues(label, exc)) from None
        if issues := non_finite_issues(label, new):
            raise CircuitError(issues)
        self.components[label] = new

    def remove(self, label: str) -> None:
        """Remove a component and its connections.

        Raises:
            CircuitError: ``label`` is unknown (``unknown_component``).
        """
        self.spec(label)
        del self.components[label]
        self.connections = [c for c in self.connections if label not in (c.source, c.target)]

    def connect(
        self,
        source: str,
        target: str,
        source_port: str = "out1",
        target_port: str = "in1",
    ) -> Connection:
        """Connect an outlet of ``source`` to an inlet of ``target``.

        Raises:
            CircuitError: A label is unknown (``unknown_component``), a port
                is not an outlet or inlet of its component (``unknown_port``),
                a port already has a connection (``port_in_use``), or the
                kinds of the two ports do not overlap (``port_kind_mismatch``).
        """
        issues: list[Issue] = [
            error("unknown_component", [label], f"The circuit has no component {label!r}.")
            for label in dict.fromkeys((source, target))
            if label not in self.components
        ]
        if issues:
            raise CircuitError(issues)
        out_kinds = self.port_kinds(source, source_port, "out", issues)
        in_kinds = self.port_kinds(target, target_port, "in", issues)
        for c in self.connections:
            if (c.source, c.source_port) == (source, source_port):
                issues.append(
                    error(
                        "port_in_use",
                        [f"{source}.{source_port}"],
                        f"Already connected to {c.target}.{c.target_port}.",
                    ),
                )
            if (c.target, c.target_port) == (target, target_port):
                issues.append(
                    error(
                        "port_in_use",
                        [f"{target}.{target_port}"],
                        f"Already fed by {c.source}.{c.source_port}.",
                    ),
                )
        if out_kinds and in_kinds and not out_kinds & in_kinds:
            issues.append(
                error(
                    "port_kind_mismatch",
                    [f"{source}.{source_port}", f"{target}.{target_port}"],
                    f"{source} ends {' or '.join(sorted(out_kinds))}, but {target} starts "
                    f"{' or '.join(sorted(in_kinds))}.",
                ),
            )
        if issues:
            raise CircuitError(issues)
        connection = Connection(
            source=source,
            target=target,
            source_port=source_port,
            target_port=target_port,
        )
        self.connections.append(connection)
        return connection

    def disconnect(
        self,
        source: str,
        target: str,
        source_port: str = "out1",
        target_port: str = "in1",
    ) -> None:
        """Remove a connection.

        Raises:
            CircuitError: The circuit has no such connection (``unknown_connection``).
        """
        connection = Connection(
            source=source,
            target=target,
            source_port=source_port,
            target_port=target_port,
        )
        if connection not in self.connections:
            raise CircuitError(
                [
                    error(
                        "unknown_connection",
                        [f"{source}.{source_port}", f"{target}.{target_port}"],
                        f"{source}.{source_port} is not connected to {target}.{target_port}.",
                    ),
                ],
            )
        self.connections.remove(connection)

    def spec(self, label: str) -> ComponentSpec:
        """The spec of ``label``.

        Raises:
            CircuitError: ``label`` is unknown (``unknown_component``).
        """
        try:
            return self.components[label]
        except KeyError:
            raise CircuitError(
                [error("unknown_component", [label], f"The circuit has no component {label!r}.")],
            ) from None

    def port_kinds(self, label: str, port: str, direction: str, issues: list[Issue]) -> frozenset[str]:
        """The kinds of an outlet (``direction="out"``) or inlet; adds ``unknown_port`` to ``issues`` if there is none."""
        ports = type(self.components[label]).PORTS
        if port.startswith(direction) and port in ports:
            return frozenset(ports[port])
        names = ", ".join(p for p in ports if p.startswith(direction))
        word = "outlet" if direction == "out" else "inlet"
        issues.append(
            error("unknown_port", [f"{label}.{port}"], f"{label} has no {word} {port!r}; it has: {names}."),
        )
        return frozenset()

    # ------------------------------------------------------------------
    # Checks
    # ------------------------------------------------------------------

    def validate(self) -> list[Issue]:
        """Every problem of the circuit as it stands; never raises.

        Two tiers. Structure: open ports (``open_port``) and site-dependent
        values left on their default (``default_in_use``, a warning).
        Runnable with today's orchestrators: exactly one surface
        (``surface_count``), every component on one closed ring
        (``not_a_ring``), and anything else a run cannot do without
        (``not_runnable_yet``), such as a well length the circuit cannot
        derive or a surface without a power plant. Linked values that
        disagree are ``values_disagree``; a production side without a pump
        is the warning ``no_pump``.
        """
        issues: list[Issue] = []
        used = {(c.source, c.source_port) for c in self.connections} | {
            (c.target, c.target_port) for c in self.connections
        }
        for label, spec in self.components.items():
            issues.extend(
                error("open_port", [f"{label}.{port}"], "Not connected.")
                for port in type(spec).PORTS
                if (label, port) not in used
            )
            issues.extend(self.default_issues(label, spec))
        surfaces = [label for label, spec in self.components.items() if spec.TYPE == "surface"]
        if len(surfaces) != 1:
            issues.append(
                error(
                    "surface_count",
                    surfaces,
                    f"A circuit needs exactly one surface plant; it has {len(surfaces)}.",
                ),
            )
        open_ports = any(issue.code == "open_port" for issue in issues)
        issues.extend(self.ring_issues(check_closed=not open_ports))
        issues.extend(self.run_issues())
        return issues

    def default_issues(self, label: str, spec: ComponentSpec) -> list[Issue]:
        """A ``default_in_use`` warning for each site-dependent value left on its default."""
        issues: list[Issue] = []
        for name in type(spec).model_fields:
            extra = field_extra(type(spec), name)
            if extra.get("review") and name not in spec.model_fields_set:
                unit = f" {extra['unit']}" if extra.get("unit") else ""
                issues.append(
                    Issue(
                        level=IssueLevel.WARNING,
                        code="default_in_use",
                        parts=[f"{label}.{name}"],
                        message=f"Uses the default {getattr(spec, name):g}{unit}; it depends on the site.",
                    ),
                )
        return issues

    def ring_issues(self, *, check_closed: bool) -> list[Issue]:
        """``not_runnable_yet`` for a split or a merge, and ``not_a_ring`` unless every component is on one ring."""
        issues: list[Issue] = []
        outgoing: dict[str, list[Connection]] = {label: [] for label in self.components}
        incoming: dict[str, list[Connection]] = {label: [] for label in self.components}
        for c in self.connections:
            outgoing[c.source].append(c)
            incoming[c.target].append(c)
        for label in self.components:
            if len(outgoing[label]) > 1:
                issues.append(
                    error(
                        "not_runnable_yet",
                        [label],
                        f"The solver cannot run a split yet: {label} feeds two components.",
                    ),
                )
            if len(incoming[label]) > 1:
                issues.append(
                    error(
                        "not_runnable_yet",
                        [label],
                        f"The solver cannot run a merge yet: {label} is fed twice.",
                    ),
                )
        if issues or not check_closed or not self.components:
            return issues
        start = next(iter(self.components))
        ring, label = [start], outgoing[start][0].target
        while label != start and label not in ring:
            ring.append(label)
            label = outgoing[label][0].target
        off_ring = [label for label in self.components if label not in ring]
        if label != start or off_ring:
            issues.append(
                error(
                    "not_a_ring",
                    off_ring,
                    "The components do not form one closed ring: " + ", ".join(off_ring) + ".",
                ),
            )
        return issues

    def run_issues(self) -> list[Issue]:
        """Values a run needs that are neither stated nor derivable, and a surface without a plant."""
        derived, issues = self.derive()
        reported = {part for issue in issues for part in issue.parts}
        for label, spec in self.components.items():
            issues.extend(
                error(
                    "not_runnable_yet",
                    [f"{label}.{name}"],
                    f"The {name.replace('_', ' ')} is not stated, and {label} is not connected to a reservoir "
                    "it could take it from. Connect it to the reservoir, or state the value.",
                )
                for name in sorted(type(spec).NEEDED_TO_RUN)
                if getattr(spec, name) is None
                and name not in derived[label]
                and f"{label}.{name}" not in reported
            )
            if isinstance(spec, GraphSurfaceSpec) and not spec.power_plant:
                issues.append(
                    error(
                        "not_runnable_yet",
                        [f"{label}.power_plant"],
                        "The surface has no power plant. Take one from a template's surface, "
                        "for example the single-flash plant of hydro_sf_electric.",
                    ),
                )
        return issues

    # ------------------------------------------------------------------
    # Values that follow from the connections
    # ------------------------------------------------------------------

    def derived(self) -> dict[str, dict[str, float]]:
        """The values the circuit derives from its connections, by label and field.

        A value is derived only where it is not stated. Around each reservoir:
        its ``hydro_static_pressure`` is ``brine_density x gravity x
        reservoir_depth``; the wells that lead to it, and the wells that lead
        away from it, each reach its depth together, so one well length per
        side may be left out; a well's ``wellhead_depth`` is the length of the
        wells above it; and a lumped reservoir's ``well_eff_diameter`` is the
        mean diameter of the two wells that touch it. The components' labels
        play no part.
        """
        return self.derive()[0]

    def derive(self) -> tuple[dict[str, dict[str, float]], list[Issue]]:
        """``derived()`` and the issues found on the way: lengths that cannot be derived or disagree."""
        values: dict[str, dict[str, float]] = {label: {} for label in self.components}
        issues: list[Issue] = []
        following: dict[str, str] = {}
        preceding: dict[str, str] = {}
        for c in self.connections:
            following.setdefault(c.source, c.target)
            preceding.setdefault(c.target, c.source)
        for label, spec in self.components.items():
            if not isinstance(spec, ReservoirSpec):
                continue
            if spec.hydro_static_pressure is None:
                values[label]["hydro_static_pressure"] = (
                    spec.brine_density * spec.gravity * spec.reservoir_depth
                )
            # Both lists run from the wellhead down to the reservoir.
            injection = self.wells_from(label, preceding)[::-1]
            production = self.wells_from(label, following)[::-1]
            for wells in (injection, production):
                issues.extend(self.derive_lengths(label, spec.reservoir_depth, wells, values))
            if production and not any(
                self.components[w].TYPE == "production_well_with_pump" for w in production
            ):
                issues.append(
                    Issue(
                        level=IssueLevel.WARNING,
                        code="no_pump",
                        parts=[production[0]],
                        message="No production well has a pump. Without one the water can boil on its way up, "
                        "and the well model cannot run that. Use a production well with pump for the upper part.",
                    ),
                )
            if (
                isinstance(spec, LumpedReservoirSpec)
                and spec.well_eff_diameter is None
                and injection
                and production
            ):
                values[label]["well_eff_diameter"] = 0.5 * (
                    self.well(injection[-1]).diameter + self.well(production[-1]).diameter
                )
        return values, issues

    def well(self, label: str) -> WellSpec:
        """The spec of a component that ``wells_from`` found to be a well."""
        spec = self.components[label]
        assert isinstance(spec, WellSpec)
        return spec

    def wells_from(self, start: str, step: dict[str, str]) -> list[str]:
        """The wells met from ``start`` along ``step``, nearest first, up to the first component that is no well."""
        wells: list[str] = []
        label = step.get(start)
        while label is not None and label not in wells and isinstance(self.components[label], WellSpec):
            wells.append(label)
            label = step.get(label)
        return wells

    def derive_lengths(
        self,
        reservoir: str,
        depth: float,
        wells: list[str],
        values: dict[str, dict[str, float]],
    ) -> list[Issue]:
        """Fill in the one missing length of ``wells`` (wellhead first) and each missing ``wellhead_depth``."""
        lengths: dict[str, float | None] = {w: self.well(w).well_length for w in wells}
        missing = [w for w, length in lengths.items() if length is None]
        stated = sum(length for length in lengths.values() if length is not None)
        together = " and ".join(wells)
        if len(missing) > 1:
            return [
                error(
                    "not_runnable_yet",
                    [f"{w}.well_length" for w in missing],
                    f"{together} together reach {reservoir} at {depth:g} m, so only one of their lengths "
                    "can be derived. State the length of the others.",
                ),
            ]
        if len(missing) == 1:
            if stated >= depth:
                return [
                    error(
                        "values_disagree",
                        [f"{w}.well_length" for w in wells if w not in missing],
                        f"{together} together reach {reservoir} at {depth:g} m, but the stated lengths already "
                        f"add up to {stated:g} m, which leaves nothing for {missing[0]}.",
                    ),
                ]
            lengths[missing[0]] = values[missing[0]]["well_length"] = depth - stated
        elif wells and not math.isclose(stated, depth, rel_tol=1e-9):
            return [
                error(
                    "values_disagree",
                    [f"{w}.well_length" for w in wells],
                    f"{together} together reach {reservoir} at {depth:g} m, but their lengths add up to "
                    f"{stated:g} m. Clear one length so it is derived, or correct them.",
                ),
            ]
        above = 0.0
        for well in wells:
            spec = self.components[well]
            if isinstance(spec, NumericalWellSpec) and spec.wellhead_depth is None:
                values[well]["wellhead_depth"] = above
            above += lengths[well] or 0.0  # every length is known here
        return []

    # ------------------------------------------------------------------
    # Stored form and config
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        """The stored form: only what was stated, as plain data."""
        return {
            "components": {
                label: {"type": spec.TYPE, "variant": spec.VARIANT, **stated_values(spec)}
                for label, spec in self.components.items()
            },
            "connections": [c.model_dump(exclude_defaults=True) for c in self.connections],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Circuit:
        """Read the stored form that ``to_dict()`` writes.

        Raises:
            CircuitError: With every issue found: a component or connection
                that ``add`` or ``connect`` would refuse, or data that does not
                have the stored form's shape (``invalid_value``).
        """
        circuit = cls()
        components = data.get("components", {}) if isinstance(data, dict) else None
        connections = data.get("connections", []) if isinstance(data, dict) else None
        if not isinstance(components, dict) or not isinstance(connections, list):
            raise CircuitError(
                [
                    error(
                        "invalid_value",
                        [],
                        "A circuit is a mapping with 'components' (a mapping) and 'connections' (a list).",
                    ),
                ],
            )
        issues: list[Issue] = []
        for label, raw in components.items():
            if not isinstance(raw, dict):
                issues.append(error("invalid_value", [str(label)], "A component is a mapping of its values."))
                continue
            values = {k: v for k, v in raw.items() if k not in ("type", "variant")}
            try:
                spec_type = spec_class(str(raw.get("type")), str(raw.get("variant")))
                spec = spec_type.model_validate(values)
            except CircuitError as exc:
                issues.extend(i.model_copy(update={"parts": [str(label)]}) for i in exc.issues)
                continue
            except ValidationError as exc:
                issues.extend(validation_issues(str(label), exc))
                continue
            try:
                circuit.add(str(label), spec)
            except CircuitError as exc:
                issues.extend(exc.issues)
        for raw in connections:
            try:
                connection = Connection.model_validate(raw)
                circuit.connect(
                    connection.source,
                    connection.target,
                    connection.source_port,
                    connection.target_port,
                )
            except CircuitError as exc:
                issues.extend(exc.issues)
            except ValidationError as exc:
                issues.append(error("invalid_value", [], f"Not a connection: {exc.errors()[0]['msg']}."))
        if issues:
            raise CircuitError(issues)
        return circuit

    def to_config(
        self,
        *,
        common: dict[str, Any],
        layout: dict[str, Any],
        sim_config: dict[str, Any],
        economic: dict[str, Any],
        title: str | None = None,
    ) -> dict[str, Any]:
        """Today's config dict for this circuit, which ``Workflow(config)`` accepts.

        The ring is walked from the component the surface's outlet feeds
        (``component_idx`` 0) to the surface (the last index), which gives
        each component's ``component_idx``, ``prev`` and ``next`` and the
        config's ``sim_config.bc_checkpoint_idx``. Each component is written
        with its type, variant and every value that is not ``None``: defaults
        are explicit, and so are the values the circuit derives from its
        connections (see ``derived()``), so the result does not depend on
        the components' labels.

        Args:
            common: The config's ``common`` block.
            layout: The config's ``layout`` block.
            sim_config: The config's ``sim_config`` block; its
                ``bc_checkpoint_idx`` is replaced.
            economic: The config's ``economic`` block.
            title: The config's title, if any.

        Raises:
            CircuitError: ``validate()`` reports an error; carries the errors.
        """
        errors = [issue for issue in self.validate() if issue.level is IssueLevel.ERROR]
        if errors:
            raise CircuitError(errors)
        surface = next(label for label, spec in self.components.items() if spec.TYPE == "surface")
        following = {c.source: c.target for c in self.connections}
        order = [following[surface]]
        while order[-1] != surface:
            order.append(following[order[-1]])
        index = {label: i for i, label in enumerate(order)}
        derived = self.derived()
        components = {}
        for i, label in enumerate(order):
            spec = self.components[label]
            components[label] = {
                "type": spec.TYPE,
                "variant": spec.VARIANT,
                "component_idx": i,
                "prev": (i - 1) % len(order),
                "next": index[following[label]],
                **config_values(spec),
                **derived[label],
            }
        config: dict[str, Any] = {}
        if title is not None:
            config["title"] = title
        config |= {
            "common": copy.deepcopy(common),
            "layout": copy.deepcopy(layout),
            "sim_config": {**copy.deepcopy(sim_config), "bc_checkpoint_idx": index[surface]},
            "economic": copy.deepcopy(economic),
            "components": components,
        }
        return config

    def build(
        self,
        *,
        common: dict[str, Any],
        layout: dict[str, Any],
        sim_config: dict[str, Any],
        economic: dict[str, Any],
        title: str | None = None,
    ) -> Workflow:
        """A fresh ``Workflow`` of this circuit: ``Workflow(self.to_config(...))``.

        Imports the solver, which nothing else in ``tango_core.config`` does.

        Raises:
            CircuitError: ``validate()`` reports an error.
        """
        from tango_core.workflows.workflow import Workflow  # here, so the module loads no solver

        return Workflow(
            self.to_config(
                common=common,
                layout=layout,
                sim_config=sim_config,
                economic=economic,
                title=title,
            ),
        )
