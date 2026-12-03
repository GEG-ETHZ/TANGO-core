# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Prototype of TANGO's universal connector: an external model reached over a REST API.

``client.HttpBackend`` implements TANGO's ``ModelBackend`` over HTTP, so a
wrapper reaches a model in another process exactly as it reaches one in
TANGO's own process. ``server.create_app`` serves any in-process
``ModelBackend`` of the subsurface loop over the same API, with its OpenAPI
description generated from TANGO's message models.
"""
