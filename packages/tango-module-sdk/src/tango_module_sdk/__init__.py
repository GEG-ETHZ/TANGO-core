# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's module SDK: serve a model to TANGO over the REST API of its kind's contract.

A module's author writes the model's side of one contract and serves it with that contract's app
function in ``server``:

- ``contract``: the routes, the envelope every contract shares and each contract's messages;
- ``sessions``: one model per session, and the order of calls the server enforces;
- ``server``: ``create_surface_plant_app`` and ``create_subsurface_loop_app``, the FastAPI app
  for any model of that contract (the ``server`` extra);
- ``timing``: the ``Server-Timing`` header each answer carries.
- ``conformance``: one check per kind, which a module's tests call to show it keeps its contract,
  in process and over the REST API (the ``server`` extra).

Nothing here imports tango-core, so a module's server runs in the module's own environment.
TANGO reaches it with ``tango_universal_connector``, TANGO's side of the connector.
"""
