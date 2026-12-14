# Concept: one model for a circuit

A discussion draft for the maintainers and the team. It proposes a different center for the circuit API than `design.md` has today. Nothing in it is decided. If we agree on it, `proposal.md`, `design.md`, the spec and the tasks are rewritten to match.

## The idea in short

TANGO-core gets one model of a circuit: labeled components and the connections between them. The model may be unfinished, and it reports what is wrong with it as a list instead of raising at the first problem. A script, a YAML file, the web app and an agent all work on this same model.

To make that possible, each component is split in two. A *spec class* holds what a person writes about the component: its fields with types, bounds, units and defaults, and its ports. The component class that runs inherits from its spec and adds the physics. The specs load no solver, so a program can describe, check and store a circuit cheaply, and only a run needs the heavy part.

## Why we need it

Today `Workflow(config)` takes a complete config and raises `ConfigError` at the first problem. There is no object to build step by step, and no way to ask an unfinished design what is still missing. Three uses need more than that:

- **Scripts.** Building a circuit in Python, step by step, with editor completion for the fields, reads better than assembling a YAML dict.
- **The web app.** A person composes and rewires a whole circuit, the subsurface and the plant. While they do, the design is unfinished most of the time, and the app must show what is missing.
- **Agents.** An agent sees and edits the same design as the person. So the design lives in the app's database, not in a process's memory. Each edit loads the design, changes it, checks it and stores it again. No Python object lives longer than one request.

The third use sets the main requirement: the model must go to plain data and back without loss, and checking it must be cheap.

## Today

```mermaid
flowchart LR
  yml["config.yml<br/>must be complete"] --> wf["Workflow(config)<br/>raises at the first problem"]
  wf --> comp["Component classes<br/>fields + wiring + physics + state"]
  comp --> orch["Orchestrator<br/>runs the time loop"]
```

A component class carries four things at once: its config fields, its wiring (`component_idx`, `prev`, `next`), its physics and its state. That is why the field list cannot be read without the solver, and why a component cannot exist before every value it needs is known.

## Proposed

```mermaid
flowchart TB
  script["Python script"]
  yml["YAML file"]
  db["App database"]
  clients["Web app and agents"]

  subgraph light ["tango_core.config: loads no solver"]
    spec["Spec classes<br/>fields, units, bounds, defaults, ports"]
    circ["Circuit<br/>labeled specs and connections<br/>may be unfinished"]
    iss["Issues<br/>every problem, as a list"]
    cat["Catalog<br/>the specs as JSON"]
  end

  subgraph heavy ["needs the solver"]
    wf["Workflow"]
    comp["Component classes<br/>inherit their spec, add physics and state"]
  end

  script --> circ
  yml <--> circ
  db <--> circ
  spec --> circ
  spec --> cat
  cat --> clients
  circ -- "validate()" --> iss
  circ -- "build()" --> wf
  wf --> comp
  spec -. "inherited by" .-> comp
```

Everything in the upper box works on plain data and pydantic models. It belongs in `tango_core.config`, the package for logic that works on a config without a run.

## The building blocks

The snippets below are taken from a prototype that runs with pydantic alone. It is printed in full at the end. The class names, fields and values are illustrative.

### 1. Spec classes

A spec is a pydantic model with the fields of one component and nothing else.

```python
class ReservoirSpec(ComponentSpec):
    TYPE, VARIANT = "reservoir", "lumped"
    PORTS = {"in1": PortKind.DOWNHOLE, "out1": PortKind.DOWNHOLE}

    reservoir_depth: PositiveFloat = quantity(5000.0, "m", review=True)
    thickness: PositiveFloat = quantity(300.0, "m", review=True)
    permeability: PositiveFloat = quantity(5e-14, "m2", review=True)
```

Three choices are visible here:

- **Every field has a default.** A new component is valid the moment it is added. A value that depends on the site is marked `review=True`, and leaving it on its default is reported as a warning. So a default never hides silently behind a result.
- **The unit is data**, not part of a docstring.
- **The ports and their kinds are declared on the class.** A port is at the wellhead or downhole, and an outlet may only feed an inlet of the same kind.

A value that TANGO-core derives from others, such as an injection well's length from the reservoir depth, is optional in the spec. Left out, it is derived.

### 2. The circuit

```python
circuit = Circuit()
circuit.add("injection_well", InjectionWellSpec(diameter=0.5))
circuit.add("reservoir", ReservoirSpec())          # valid at once
circuit.add("production_well", ProductionWellSpec())
circuit.add("surface", SurfaceSpec(injection_pressure=3.0e6))

circuit.connect("injection_well", "reservoir")
circuit.connect("reservoir", "production_well")
circuit.connect("production_well", "surface")
```

A node is a spec instance, so an editor completes the field names and a wrong value fails on the line that writes it. The rule that follows: *a single value is always valid; the structure may be unfinished.* An open port or a missing connection is a state the circuit can be in. A negative depth is not.

### 3. Issues

`validate()` returns every problem of the circuit as it stands, and never raises. For the circuit above, which is not closed yet:

```text
error   open_port       injection_well.in1         Not connected.
warning default_in_use  reservoir.reservoir_depth  Uses the default 5000 m; it depends on the site.
warning default_in_use  reservoir.thickness        Uses the default 300 m; it depends on the site.
warning default_in_use  reservoir.permeability     Uses the default 5e-14 m2; it depends on the site.
error   open_port       surface.out1               Not connected.
```

Each issue has a level, a code, the parts it concerns and a message. An error stops a run, a warning does not. A value that is not allowed is refused when it is set, and comes back in the same form:

```python
circuit.update("reservoir", reservoir_depth=-5.0)
# [Issue(level="error", code="invalid_value",
#        parts=["reservoir.reservoir_depth"], message="Input should be greater than 0")]
```

### 4. What the model allows and what the solver can run

The model is more general than today's solver. A component may declare several inlets and outlets, so the model can hold a split, a merge, several wells side by side, or more than one surface plant. The orchestrators cannot solve those yet. They march once around a single ring.

So `validate()` checks in two tiers, and both report in the same list:

- **Structure.** Rules of the model itself, which hold for any solver: every connection names ports that exist, a port has at most one connection, the kinds at both ends agree, labels are unique.
- **Runnable today.** The limits of the current orchestrators: exactly one surface plant, every component has one inlet and one outlet connected, and the connections form one closed ring. No splits and no merges.

A circuit with a split passes the first tier and fails the second:

```text
error   not_runnable_yet  reservoir.out2  The solver cannot run a split yet: reservoir feeds two components.
```

This keeps today's restrictions exactly as they are: a circuit that cannot be solved never reaches a run, and no template changes meaning. It also keeps the door open. When the solver learns to handle a split, the matching check is removed from the second tier. The model, the stored form, the catalog and the app stay as they are.

### 5. The stored form

`to_dict()` writes only what was stated. This one form serves a YAML file, a database row and an API body.

```json
{
  "components": {
    "injection_well": {"type": "injection_well", "variant": "numerical", "diameter": 0.5},
    "reservoir": {"type": "reservoir", "variant": "lumped",
                  "reservoir_depth": 4200.0, "thickness": 250.0, "permeability": 4e-14},
    "production_well": {"type": "production_well", "variant": "numerical"},
    "surface": {"type": "surface", "variant": "graph", "injection_pressure": 3000000.0}
  },
  "connections": [
    {"source": "injection_well", "target": "reservoir"},
    {"source": "reservoir", "target": "production_well"},
    {"source": "production_well", "target": "surface"},
    {"source": "surface", "target": "injection_well"}
  ]
}
```

The connections replace `component_idx`, `prev`, `next` and `sim_config.bc_checkpoint_idx`. They use the words the surface plant's own graph already uses: `source`, `target`, `source_port`, `target_port`.

### 6. The catalog

The catalog is the specs as data. A client reads it to learn which components exist, which fields each has, and where it can be connected. Pydantic exports most of it:

```json
{
  "ports": {"in1": "downhole", "out1": "downhole"},
  "fields": {
    "reservoir_depth": {"type": "number", "default": 5000.0, "exclusiveMinimum": 0,
                        "unit": "m", "review": true}
  }
}
```

The web app draws its forms and its nodes from this. A new component in TANGO-core then appears in the app without a change to the app. Because the catalog and the running component come from the same class, they cannot drift apart.

### 7. The component that runs

The component class inherits its fields from the spec and adds the physics and the state:

```python
class LumpedReservoir(ReservoirSpec, FlowComponent):
    def solve(self, inlet, step): ...
```

`circuit.build(common=, layout=, sim_config=, economic=)` checks the circuit, creates the components from their specs, and returns a fresh `Workflow`. Results are read from the workflow, `wf["reservoir"]`.

## The classes

```mermaid
classDiagram
  direction TB
  class ComponentSpec {
    <<new>>
    +TYPE: str
    +VARIANT: str
    +PORTS: dict
  }
  class ReservoirSpec {
    <<new>>
    +reservoir_depth
    +thickness
    +permeability
  }
  class Circuit {
    <<new>>
    +add(label, spec)
    +connect(source, target) Connection
    +update(label, changes) list~Issue~
    +remove(label)
    +validate() list~Issue~
    +build(settings) Workflow
    +to_dict() dict
    +from_dict(data)$ Circuit
  }
  class Connection {
    <<new>>
    +source: str
    +source_port: str
    +target: str
    +target_port: str
  }
  class Issue {
    <<new>>
    +level: str
    +code: str
    +parts: list~str~
    +message: str
  }
  class catalog {
    <<new function>>
  }
  class FlowComponent {
    +solve(inlet, step) Stream
  }
  class LumpedReservoir
  class Workflow {
    +run()
  }

  ComponentSpec <|-- ReservoirSpec
  ReservoirSpec <|-- LumpedReservoir
  FlowComponent <|-- LumpedReservoir
  Circuit "1" o-- "*" ComponentSpec : nodes, by label
  Circuit "1" *-- "*" Connection
  Circuit ..> Issue : validate()
  Circuit ..> Workflow : build()
  Workflow --> "*" FlowComponent : built components
  catalog ..> ComponentSpec : exports as JSON
```

Classes marked `<<new>>` do not exist today. `FlowComponent`, `LumpedReservoir` and `Workflow` exist; the component classes lose their field declarations to the specs they inherit from.

## How the app and an agent use it

```mermaid
sequenceDiagram
  actor Person
  actor Agent
  participant API as TANGO app API
  participant DB as Database
  participant Core as tango_core.config

  Person->>API: connect reservoir to production_well (based on revision 7)
  API->>DB: load design, revision 7
  API->>Core: Circuit.from_dict, connect, validate
  Core-->>API: circuit and issues
  API->>DB: store as revision 8
  API-->>Person: revision 8, 2 issues

  Agent->>API: read the design
  API-->>Agent: revision 8, 2 issues
  Agent->>API: set reservoir_depth to 4200 (based on revision 8)
  API->>DB: store as revision 9
  Person->>API: what is the current revision?
  API-->>Person: 9, so the browser reloads
```

The database holds the truth. The browser's copy is a cache. A write names the revision it was based on, and is refused if someone else wrote in between. A run points at one revision, so a result can always be traced to the design that produced it. This part is the app's; TANGO-core only has to turn data into a circuit, check it, and turn it back.

## What the prototype does not show

The prototype has four components with one inlet and one outlet each. These points are open and need a look at the real code:

- **Shared settings.** Components declare `common`, `well_spacing` and similar as their own fields today, although the build fills them in. They do not belong in a spec, so they have to leave the component fields first.
- **Nested blocks.** A grouped subsurface holds three segments, and the surface plant holds a graph of its own.
- **Ports that depend on a value.** A production well's outlet is downhole or at the wellhead, depending on `wellhead_depth`.
- **Linked quantities.** They are found by component name today. With connections, they could follow the wiring instead.
- **Time stepping and costs.** Subsystems name components, and the costs decide a well's role from `component_idx == 0`.
- **Heavy field types.** `core/specs.py` imports the fluid backend, so some types may need untangling before a spec is light.

## Decisions to take

| # | Question | Proposed | Alternative |
|---|---|---|---|
| 1 | Do we split each component into a spec and the class that runs? | Yes, by inheritance, so the fields are declared once | Keep one class and tolerate missing fields at construction (today's `design.md`, D8) |
| 2 | Does every field get a default? | Yes; site-dependent ones are marked and reported as a warning when left on the default | Keep required fields; a node then holds plain data and loses editor completion |
| 3 | May a single value be invalid in a stored circuit? | No; a value that is not allowed is refused when set. Only the structure may be unfinished | Store anything and report it |
| 4 | How is the wiring written in a config? | A `connections:` block. The old keys are still read, with a deprecation warning | Keep `component_idx`, `prev` and `next` in the file and derive connections from them |
| 5 | Is the surface plant's graph part of this? | Same model, in a second step: specs for the plant's node types, the same connections and issues | Leave the plant as it is |
| 6 | Where do units and bounds come from? | Field metadata, with a test that fails when a spec lacks them | Docstrings, as today |
| 7 | How does a stored design survive an upgrade? | A config records its TANGO-core version, and TANGO-core ships a function that upgrades it | The app handles it |
| 8 | Where do rules run that span several fields or need the solver? | In `build()`, reported as issues of the same form | Not decided |
| 9 | Does the model allow more than the solver can run? | Yes; the limits of the solver are a tier of checks of their own, so loosening one later changes no model and no stored design | Build the single ring into the model |

Decision 4 is urgent for the app: whatever form the first stored design has is the form that must be migrated later.

## What stays from `design.md`

- A `Circuit` with labeled components, `connect`, and ports named `in1` and `out1`.
- Port kinds by location, available as data.
- `validate()` returning a list of issues in two tiers: structure, and "can run with today's orchestrators".
- `build()` returning a fresh `Workflow`, and results read from `wf[label]`.
- Wiring leaves the components; orchestrators go by label; a well's role does not depend on an index.

What changes: a node is a spec and no longer a component object, so the lenient constructor, `DefinitionError` and the rule "a component belongs to one circuit" fall away. The config format gains `connections:`. The catalog is new.

## A first step

Split one component, the lumped reservoir, into a spec and its class on a branch, with no other change. If the templates still give the same results and the spec imports without the solver, decision 1 is sound, and the rest can be planned on it.

## The prototype

<details>
<summary>The full script; it runs with pydantic alone</summary>

```python
from __future__ import annotations

import json
from enum import StrEnum
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PrivateAttr, ValidationError


class PortKind(StrEnum):
    WELLHEAD = "wellhead"
    DOWNHOLE = "downhole"


def quantity(default: float | None, unit: str, *, review: bool = False) -> Any:
    """A config value with a unit; `review` marks a value that depends on the site."""
    return Field(default=default, json_schema_extra={"unit": unit, "review": review})


class ComponentSpec(BaseModel):
    """Base of every spec: frozen, rejects unknown fields, knows its type and its ports."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    TYPE: ClassVar[str]
    VARIANT: ClassVar[str]
    PORTS: ClassVar[dict[str, PortKind]]


class InjectionWellSpec(ComponentSpec):
    TYPE, VARIANT = "injection_well", "numerical"
    PORTS = {"in1": PortKind.WELLHEAD, "out1": PortKind.DOWNHOLE}

    diameter: PositiveFloat = quantity(0.4, "m")
    pipe_roughness: PositiveFloat = quantity(55e-6, "m")
    well_length: PositiveFloat | None = quantity(None, "m")  # None: derived from the reservoir


class ReservoirSpec(ComponentSpec):
    TYPE, VARIANT = "reservoir", "lumped"
    PORTS = {"in1": PortKind.DOWNHOLE, "out1": PortKind.DOWNHOLE}

    reservoir_depth: PositiveFloat = quantity(5000.0, "m", review=True)
    thickness: PositiveFloat = quantity(300.0, "m", review=True)
    permeability: PositiveFloat = quantity(5e-14, "m2", review=True)


class ProductionWellSpec(ComponentSpec):
    TYPE, VARIANT = "production_well", "numerical"
    PORTS = {"in1": PortKind.DOWNHOLE, "out1": PortKind.WELLHEAD}

    diameter: PositiveFloat = quantity(0.426, "m")
    pipe_roughness: PositiveFloat = quantity(55e-6, "m")


class SurfaceSpec(ComponentSpec):
    TYPE, VARIANT = "surface", "graph"
    PORTS = {"in1": PortKind.WELLHEAD, "out1": PortKind.WELLHEAD}

    injection_pressure: PositiveFloat = quantity(3.16e6, "Pa", review=True)


SPECS: dict[tuple[str, str], type[ComponentSpec]] = {
    (spec.TYPE, spec.VARIANT): spec
    for spec in (InjectionWellSpec, ReservoirSpec, ProductionWellSpec, SurfaceSpec)
}


class Connection(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    target: str
    source_port: str = "out1"
    target_port: str = "in1"


class Issue(BaseModel):
    level: str  # "error" stops a run, "warning" does not
    code: str
    parts: list[str]
    message: str


class Circuit:
    def __init__(self) -> None:
        self.nodes: dict[str, ComponentSpec] = {}
        self.connections: list[Connection] = []

    def add(self, label: str, spec: ComponentSpec) -> None:
        if label in self.nodes:
            raise ValueError(f"the circuit already has a component {label!r}")
        self.nodes[label] = spec

    def connect(self, source: str, target: str) -> Connection:
        connection = Connection(source=source, target=target)
        self.connections.append(connection)
        return connection

    def update(self, label: str, **changes: Any) -> list[Issue]:
        """Change values of one component; a value that is not allowed is refused and reported."""
        old = self.nodes[label]
        try:
            self.nodes[label] = type(old).model_validate({**old.model_dump(exclude_unset=True), **changes})
        except ValidationError as error:
            return [
                Issue(level="error", code="invalid_value", parts=[f"{label}.{e['loc'][0]}"], message=e["msg"])
                for e in error.errors()
            ]
        return []

    def validate(self) -> list[Issue]:
        """Every problem of the circuit as it stands; never raises."""
        issues: list[Issue] = []
        for c in self.connections:
            out_kind = self.nodes[c.source].PORTS[c.source_port]
            in_kind = self.nodes[c.target].PORTS[c.target_port]
            if out_kind != in_kind:
                issues.append(
                    Issue(
                        level="error",
                        code="port_kind_mismatch",
                        parts=[f"{c.source}.{c.source_port}", f"{c.target}.{c.target_port}"],
                        message=f"{c.source} ends at the {out_kind}, {c.target} starts at the {in_kind}.",
                    )
                )
        for label, spec in self.nodes.items():
            for port in spec.PORTS:
                used = any(
                    (c.source, c.source_port) == (label, port) or (c.target, c.target_port) == (label, port)
                    for c in self.connections
                )
                if not used:
                    issues.append(
                        Issue(level="error", code="open_port", parts=[f"{label}.{port}"], message="Not connected.")
                    )
            for name, field in type(spec).model_fields.items():
                extra = field.json_schema_extra
                if isinstance(extra, dict) and extra.get("review") and name not in spec.model_fields_set:
                    issues.append(
                        Issue(
                            level="warning",
                            code="default_in_use",
                            parts=[f"{label}.{name}"],
                            message=f"Uses the default {getattr(spec, name):g} {extra['unit']}; it depends on the site.",
                        )
                    )
        return issues

    def to_dict(self) -> dict[str, Any]:
        """Only what was stated: the form a file, a database row and an API body share."""
        return {
            "components": {
                label: {"type": spec.TYPE, "variant": spec.VARIANT, **spec.model_dump(exclude_unset=True)}
                for label, spec in self.nodes.items()
            },
            "connections": [c.model_dump(exclude_defaults=True) for c in self.connections],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Circuit:
        circuit = cls()
        for label, values in data["components"].items():
            fields = {k: v for k, v in values.items() if k not in ("type", "variant")}
            circuit.add(label, SPECS[(values["type"], values["variant"])](**fields))
        circuit.connections = [Connection(**c) for c in data["connections"]]
        return circuit


def catalog() -> dict[str, Any]:
    return {
        f"{kind}/{variant}": {"ports": dict(spec.PORTS), "fields": spec.model_json_schema()["properties"]}
        for (kind, variant), spec in SPECS.items()
    }


class FlowComponent(BaseModel):
    """Stands for TANGO-core's physics base class: state and `solve`, no config fields."""

    _temperature_history: list[float] = PrivateAttr(default_factory=list)

    def solve(self, inlet_temperature: float) -> float:
        raise NotImplementedError


class LumpedReservoir(ReservoirSpec, FlowComponent):
    def solve(self, inlet_temperature: float) -> float:
        outlet = inlet_temperature + 0.03 * self.reservoir_depth  # stand-in physics
        self._temperature_history.append(outlet)
        return outlet


if __name__ == "__main__":
    circuit = Circuit()
    circuit.add("injection_well", InjectionWellSpec(diameter=0.5))
    circuit.add("reservoir", ReservoirSpec())
    circuit.add("production_well", ProductionWellSpec())
    circuit.add("surface", SurfaceSpec(injection_pressure=3.0e6))
    circuit.connect("injection_well", "reservoir")
    circuit.connect("reservoir", "production_well")
    circuit.connect("production_well", "surface")

    for issue in circuit.validate():
        print(f"{issue.level:8}{issue.code:16}{', '.join(issue.parts):32}{issue.message}")
    print(circuit.update("reservoir", reservoir_depth=-5.0))

    circuit.connect("surface", "injection_well")
    circuit.update("reservoir", reservoir_depth=4200.0, thickness=250.0, permeability=4e-14)
    assert circuit.validate() == []

    stored = json.dumps(circuit.to_dict(), indent=2)
    print(stored)
    assert Circuit.from_dict(json.loads(stored)).to_dict() == circuit.to_dict()

    print(json.dumps(catalog()["reservoir/lumped"], indent=2))

    reservoir = LumpedReservoir(**circuit.nodes["reservoir"].model_dump())
    print(reservoir.solve(60.0))
```

</details>
