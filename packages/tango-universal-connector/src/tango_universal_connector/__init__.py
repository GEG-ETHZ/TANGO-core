# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""TANGO's universal connector: an external model reached over a REST API.

Two sides, so a model can run in its own environment:

- The model's side, without tango-core: ``contract`` (the envelope and each contract's
  messages, in pydantic only) and the server kit, ``sessions`` and ``server.create_app``,
  which serves any in-process model of one contract.
- TANGO's side, with tango-core: ``client.HttpBackend`` implements TANGO's ``ModelBackend``
  over HTTP, so a wrapper reaches a model in another process exactly as it reaches one in
  TANGO's own process; ``plant_client.HttpSurfacePlantBackend`` reaches a surface-plant
  module; ``wire`` is the subsurface-loop contract built on TANGO's messages; ``errors`` maps
  errors to TANGO's; ``serve_raft`` serves RAFT.

Install it with the ``tango`` extra on TANGO's side; a model server installs it without.
"""
