# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""A circuit built step by step from spec classes rebuilds ``templates/hydro_sf_electric.yml``.

See ``tango_core.config.circuit`` and ``tango_core.config.specs``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from tango_core.components.reservoir.lumped import LumpedReservoir
from tango_core.components.surface.graph import GraphSurface
from tango_core.components.well.numerical import (
    NumericalInjectionWell,
    NumericalProductionWell,
    NumericalProductionWellWithPump,
)
from tango_core.config import (
    Circuit,
    CircuitError,
    ComponentSpec,
    GraphSurfaceSpec,
    IssueLevel,
    LumpedReservoirSpec,
    NumericalInjectionWellSpec,
    NumericalProductionWellSpec,
    NumericalProductionWellWithPumpSpec,
    catalog,
    resolve_linked_quantities,
    spec_class,
)
from tango_core.workflows.workflow import Workflow

TEMPLATE = Path(__file__).resolve().parents[2] / "templates" / "hydro_sf_electric.yml"
WIRING = ("type", "variant", "component_idx", "prev", "next")
"""Keys of a template's component block that a circuit's connections replace or its spec class carries."""
RING = ("injection_well", "reservoir", "production_well_lower", "production_well_upper", "surface")
"""The template's components in flow order."""


def template() -> dict[str, Any]:
    """The template config, as read from the file."""
    config: dict[str, Any] = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    return config


def stated(label: str) -> dict[str, Any]:
    """The values the template states for one component, without the wiring."""
    block = template()["components"][label]
    return {key: value for key, value in block.items() if key not in WIRING}


def settings() -> dict[str, Any]:
    """The template's blocks besides the components, as ``to_config``/``build`` take them."""
    config = template()
    sim_config = {k: v for k, v in config["sim_config"].items() if k != "bc_checkpoint_idx"}
    return {
        "common": config["common"],
        "layout": config["layout"],
        "sim_config": sim_config,
        "economic": config["economic"],
        "title": config["title"],
    }


def codes(circuit: Circuit, level: IssueLevel | None = None) -> set[tuple[str, str]]:
    """The circuit's issues as ``(code, first part)`` pairs."""
    return {
        (issue.code, issue.parts[0] if issue.parts else "")
        for issue in circuit.validate()
        if level is None or issue.level is level
    }


def build_template_circuit() -> Circuit:
    """The template's circuit, built step by step, checked on the way."""
    circuit = Circuit()
    circuit.add("injection_well", NumericalInjectionWellSpec(**stated("injection_well")))
    circuit.add("reservoir", LumpedReservoirSpec())

    unfinished = codes(circuit)
    assert ("open_port", "injection_well.in1") in unfinished
    assert ("open_port", "reservoir.out1") in unfinished
    assert ("default_in_use", "reservoir.reservoir_depth") in unfinished
    assert ("surface_count", "") in unfinished
    warnings = codes(circuit, IssueLevel.WARNING)
    assert warnings == {
        ("default_in_use", f"reservoir.{name}")
        for name in ("reservoir_depth", "thickness", "permeability", "porosity", "over_pressure_percentage")
    }

    circuit.update("reservoir", **stated("reservoir"))
    assert not codes(circuit, IssueLevel.WARNING)

    circuit.add("production_well_lower", NumericalProductionWellSpec(**stated("production_well_lower")))
    circuit.add(
        "production_well_upper",
        NumericalProductionWellWithPumpSpec(**stated("production_well_upper")),
    )
    circuit.add("surface", GraphSurfaceSpec(**stated("surface")))
    for source, target in zip(RING, RING[1:] + RING[:1], strict=True):
        circuit.connect(source, target)
    return circuit


def test_the_template_circuit_is_built_step_by_step() -> None:
    """Five ``add``, five ``connect``: the finished circuit has no issue at all."""
    circuit = build_template_circuit()

    assert circuit.validate() == []
    assert list(circuit.components) == list(RING)


def test_an_unfinished_ring_reports_its_open_ports() -> None:
    """Before the last connection, exactly the two ports it would join are open."""
    circuit = build_template_circuit()
    circuit.disconnect("surface", "injection_well")

    assert codes(circuit) == {("open_port", "surface.out1"), ("open_port", "injection_well.in1")}


@pytest.mark.parametrize(
    ("edit", "code"),
    [
        (lambda c: c.update("reservoir", reservoir_depth=-5.0), "invalid_value"),
        (lambda c: c.update("reservoir", depth=5000.0), "unknown_field"),
        (lambda c: c.update("nowhere", thickness=1.0), "unknown_component"),
        (lambda c: c.add("reservoir", LumpedReservoirSpec()), "duplicate_label"),
        (lambda c: c.connect("injection_well", "reservoir"), "port_in_use"),
        (lambda c: c.connect("reservoir", "surface", target_port="in2"), "unknown_port"),
        (lambda c: c.disconnect("reservoir", "surface"), "unknown_connection"),
        (lambda c: c.remove("nowhere"), "unknown_component"),
    ],
)
def test_a_refused_edit_leaves_the_circuit_unchanged(edit: Any, code: str) -> None:
    """Each refused edit raises ``CircuitError`` with the right code and changes nothing."""
    circuit = build_template_circuit()
    before = circuit.to_dict()

    with pytest.raises(CircuitError) as caught:
        edit(circuit)

    assert code in {issue.code for issue in caught.value.issues}
    assert circuit.to_dict() == before


def test_port_kinds_must_overlap() -> None:
    """An injection well ends downhole, so it cannot feed a surface plant."""
    circuit = Circuit()
    circuit.add("injection_well", NumericalInjectionWellSpec())
    circuit.add("surface", GraphSurfaceSpec())

    with pytest.raises(CircuitError) as caught:
        circuit.connect("injection_well", "surface")

    assert [issue.code for issue in caught.value.issues] == ["port_kind_mismatch"]
    assert circuit.connections == []


def test_a_value_of_none_unsets_a_field() -> None:
    """``update(label, field=None)`` goes back to the default, which is then reported again."""
    circuit = build_template_circuit()
    circuit.update("reservoir", thickness=None)

    assert "thickness" not in circuit.to_dict()["components"]["reservoir"]
    assert ("default_in_use", "reservoir.thickness") in codes(circuit)


def test_stored_form_round_trips() -> None:
    """``from_dict(to_dict())`` gives the same circuit, and the stored form holds only what was stated."""
    circuit = build_template_circuit()
    stored = json.loads(json.dumps(circuit.to_dict()))

    assert Circuit.from_dict(stored).to_dict() == stored
    assert stored["components"]["injection_well"] == {
        "type": "injection_well",
        "variant": "numerical",
        "diameter": 0.4,
        "pipe_roughness": 5.5e-05,
    }
    assert stored["connections"][0] == {"source": "injection_well", "target": "reservoir"}


def test_from_dict_reports_every_problem() -> None:
    """A stored circuit with several problems raises once, with all of them."""
    stored = {
        "components": {
            "reservoir": {"type": "reservoir", "variant": "lumped", "porosity": -1.0},
            "plant": {"type": "surface", "variant": "steam"},
        },
        "connections": [{"source": "reservoir", "target": "plant"}],
    }

    with pytest.raises(CircuitError) as caught:
        Circuit.from_dict(stored)

    assert {issue.code for issue in caught.value.issues} == {
        "invalid_value",
        "unknown_type",
        "unknown_component",
    }


def test_spec_class_knows_the_five_specs() -> None:
    """``spec_class`` finds each spec by type and variant, and refuses an unknown pair."""
    assert spec_class("reservoir", "lumped") is LumpedReservoirSpec
    with pytest.raises(CircuitError) as caught:
        spec_class("reservoir", "cmg")
    assert caught.value.issues[0].code == "unknown_type"


def test_the_components_inherit_their_spec() -> None:
    """Each component class that runs is a subclass of its spec, so a field is declared once."""
    pairs: list[tuple[type[Any], type[ComponentSpec]]] = [
        (NumericalInjectionWell, NumericalInjectionWellSpec),
        (NumericalProductionWell, NumericalProductionWellSpec),
        (NumericalProductionWellWithPump, NumericalProductionWellWithPumpSpec),
        (LumpedReservoir, LumpedReservoirSpec),
        (GraphSurface, GraphSurfaceSpec),
    ]
    for component, spec in pairs:
        assert issubclass(component, spec)
        assert set(spec.model_fields) <= set(component.model_fields)
        assert (component.TYPE, component.VARIANT) == (spec.TYPE, spec.VARIANT)


def test_to_config_equals_the_template() -> None:
    """The circuit's config resolves to the template's resolved config, for every key the template states."""
    ours = resolve_linked_quantities(build_template_circuit().to_config(**settings()))
    theirs = resolve_linked_quantities(template())

    for block in ("title", "common", "layout", "sim_config", "economic"):
        assert ours[block] == theirs[block], block
    assert set(ours["components"]) == set(theirs["components"])
    for label, block in theirs["components"].items():
        for key, value in block.items():
            assert ours["components"][label][key] == value, f"{label}.{key}"


def test_to_config_refuses_an_unfinished_circuit() -> None:
    """A circuit with an error has no config; the error carries the issues."""
    circuit = build_template_circuit()
    circuit.disconnect("surface", "injection_well")

    with pytest.raises(CircuitError) as caught:
        circuit.to_config(**settings())

    assert {issue.code for issue in caught.value.issues} == {"open_port"}


def relabeled(names: dict[str, str]) -> Circuit:
    """The template's circuit with other labels."""
    stored = build_template_circuit().to_dict()
    stored["components"] = {names[label]: block for label, block in stored["components"].items()}
    for connection in stored["connections"]:
        for end in ("source", "target"):
            connection[end] = names[connection[end]]
    return Circuit.from_dict(stored)


OTHER_LABELS = dict(zip(RING, ("inj", "res", "low", "up", "plant"), strict=True))


def test_derived_values_follow_the_connections_not_the_labels() -> None:
    """Under any labels the circuit derives what the template's names derive."""
    resolved = resolve_linked_quantities(template())["components"]

    circuit = relabeled(OTHER_LABELS)

    assert not codes(circuit)
    derived = circuit.derived()
    assert derived["inj"] == {"well_length": resolved["injection_well"]["well_length"], "wellhead_depth": 0.0}
    assert derived["low"] == {
        "well_length": resolved["production_well_lower"]["well_length"],
        "wellhead_depth": resolved["production_well_lower"]["wellhead_depth"],
    }
    assert derived["up"] == {"wellhead_depth": 0.0}
    assert derived["res"] == {
        "hydro_static_pressure": resolved["reservoir"]["hydro_static_pressure"],
        "well_eff_diameter": resolved["reservoir"]["well_eff_diameter"],
    }
    assert derived["plant"] == {}


def test_other_labels_give_the_template_lcoe() -> None:
    """A relabeled circuit runs to exactly the template's LCOE."""
    built = relabeled(OTHER_LABELS).build(**settings())
    built.run()
    reference = Workflow.from_file(TEMPLATE)
    reference.run()

    assert built._economic is not None
    assert reference._economic is not None
    assert built._economic.state.LCOE.get_fresh() == reference._economic.state.LCOE.get_fresh()


def test_one_production_well_takes_the_reservoirs_depth() -> None:
    """A single production well needs no length; the missing pump is a warning."""
    circuit = Circuit()
    circuit.add("a", NumericalInjectionWellSpec())
    circuit.add("b", LumpedReservoirSpec(reservoir_depth=4200.0))
    circuit.add("c", NumericalProductionWellSpec())
    circuit.connect("a", "b")
    circuit.connect("b", "c")

    assert circuit.derived()["c"] == {"well_length": 4200.0, "wellhead_depth": 0.0}
    assert ("no_pump", "c") in codes(circuit, IssueLevel.WARNING)
    assert not any(code == "not_runnable_yet" for code, _ in codes(circuit))


def test_only_one_length_of_a_split_well_is_derived() -> None:
    """Two segments without a length are reported together, with what to do."""
    circuit = build_template_circuit()
    circuit.update("production_well_upper", well_length=None)

    issue = next(i for i in circuit.validate() if i.code == "not_runnable_yet")

    assert issue.parts == ["production_well_upper.well_length", "production_well_lower.well_length"]
    assert "State the length of the others" in issue.message


def test_lengths_that_miss_the_reservoir_disagree() -> None:
    """Stated lengths that do not add up to the reservoir's depth are an error."""
    circuit = build_template_circuit()
    circuit.update("injection_well", well_length=4000.0)

    assert ("values_disagree", "injection_well.well_length") in codes(circuit, IssueLevel.ERROR)


def test_a_well_without_a_reservoir_cannot_derive_its_length() -> None:
    """A lone well says that it needs a reservoir or a stated length."""
    circuit = Circuit()
    circuit.add("well", NumericalInjectionWellSpec())

    issue = next(i for i in circuit.validate() if i.code == "not_runnable_yet")

    assert issue.parts == ["well.well_length"]
    assert "Connect it to the reservoir" in issue.message


def test_built_circuit_gives_the_template_lcoe() -> None:
    """``build(...).run()`` gives exactly the LCOE of the template file."""
    built = build_template_circuit().build(**settings())
    built.run()
    reference = Workflow.from_file(TEMPLATE)
    reference.run()

    assert built._economic is not None
    assert reference._economic is not None
    assert built._economic.state.LCOE.get_fresh() == reference._economic.state.LCOE.get_fresh()


def test_catalog_lists_the_five_components() -> None:
    """The catalog is plain JSON data with each component's ports and fields."""
    data = json.loads(json.dumps(catalog()))
    entries = {(c["type"], c["variant"]): c for c in data["components"]}

    assert set(entries) == {
        ("injection_well", "numerical"),
        ("reservoir", "lumped"),
        ("production_well", "numerical"),
        ("production_well_with_pump", "numerical"),
        ("surface", "graph"),
    }
    reservoir = entries[("reservoir", "lumped")]
    assert reservoir["ports"] == [
        {"name": "in1", "direction": "in", "kinds": ["downhole"]},
        {"name": "out1", "direction": "out", "kinds": ["downhole"]},
    ]
    depth = next(f for f in reservoir["fields"] if f["name"] == "reservoir_depth")
    assert depth | {"description": None} == {
        "name": "reservoir_depth",
        "kind": "number",
        "unit": "m",
        "default": 5000.0,
        "minimum": None,
        "exclusive_minimum": 0,
        "maximum": None,
        "exclusive_maximum": None,
        "choices": None,
        "review": True,
        "derived": False,
        "description": None,
    }
    assert depth["description"]
    hydrostatic = next(f for f in reservoir["fields"] if f["name"] == "hydro_static_pressure")
    assert (hydrostatic["derived"], hydrostatic["default"]) == (True, None)
    upper = entries[("production_well", "numerical")]
    assert upper["ports"][1]["kinds"] == ["downhole", "wellhead"]
    friction = next(f for f in upper["fields"] if f["name"] == "friction_model")
    assert (friction["kind"], friction["choices"]) == ("choice", ["haaland", "swamee-jain"])
    plant = next(f for f in entries[("surface", "graph")]["fields"] if f["name"] == "power_plant")
    assert plant["kind"] == "block"


def test_an_update_does_not_keep_the_callers_data() -> None:
    """Changing the dict passed as ``power_plant`` afterwards does not change the circuit."""
    circuit = build_template_circuit()
    plant: dict[str, Any] = {"nodes": {"inlet": {"type": "Source"}}}
    circuit.update("surface", power_plant=plant)

    plant["nodes"]["added_later"] = {}

    assert "added_later" not in circuit.to_dict()["components"]["surface"]["power_plant"]["nodes"]


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_a_number_that_is_not_finite_is_refused(value: float) -> None:
    """Infinity and NaN cannot be stored as JSON, so an edit that states one is refused."""
    circuit = build_template_circuit()
    before = circuit.to_dict()

    with pytest.raises(CircuitError) as refused:
        circuit.update("injection_well", angle_from_vert_deg=value)

    assert [(issue.code, issue.parts) for issue in refused.value.issues] == [
        ("invalid_value", ["injection_well.angle_from_vert_deg"]),
    ]
    assert circuit.to_dict() == before


@pytest.mark.parametrize("name", ["label", "self"])
def test_a_value_named_like_a_parameter_is_an_unknown_field(name: str) -> None:
    """``update`` takes the label by position only, so such a value is refused like any unknown field."""
    circuit = build_template_circuit()

    with pytest.raises(CircuitError) as refused:
        circuit.update("reservoir", **{name: 3})

    assert [issue.code for issue in refused.value.issues] == ["unknown_field"]
