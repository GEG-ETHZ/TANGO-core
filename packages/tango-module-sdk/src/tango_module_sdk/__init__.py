# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's module SDK: serve a model to TANGO over the REST API of its kind's contract.

A module's author writes the model's side of one contract and serves it with ``server.create_app``:

- ``contract``: the envelope every contract shares and each contract's messages, in pydantic only;
- ``sessions``: one model per session, and the order of calls the server enforces;
- ``server``: ``create_app``, the FastAPI app for any model of one contract;
- ``timing``: the ``Server-Timing`` header each answer carries.

Nothing here imports tango-core, so a module's server runs in the module's own environment.
TANGO reaches it with ``tango_universal_connector``, TANGO's side of the connector.
"""
