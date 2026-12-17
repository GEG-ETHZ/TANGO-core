# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""What the checks of every kind share: their failure, and calls to the SDK's server in memory."""

from __future__ import annotations

import dataclasses
from http import HTTPStatus
from typing import TYPE_CHECKING, TypeVar

from fastapi.testclient import TestClient
from pydantic import BaseModel

from tango_module_sdk.contract.routes import DELETE_SESSION, Route

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

MessageT = TypeVar("MessageT", bound=BaseModel)


class ConformanceError(AssertionError):
    """A module breaks its kind's contract; the message names the rule.

    An ``AssertionError``, so pytest reports a failed check as a failed test.
    """


def expect(holds: bool, rule: str) -> None:
    """Raise ``ConformanceError`` with ``rule`` unless the module ``holds`` to it."""
    if not holds:
        raise ConformanceError(rule)


def answer(
    client: TestClient,
    route: Route,
    message_type: type[MessageT],
    session_id: str | None = None,
    body: BaseModel | None = None,
) -> MessageT:
    """Send ``body`` to ``route`` and return the server's answer, read as ``message_type``.

    Raises:
        ConformanceError: The server answered with an error.
    """
    content = None if body is None else body.model_dump(mode="json")
    response = client.request(route.method, route.path_for(session_id), json=content)
    expect(
        response.status_code < HTTPStatus.BAD_REQUEST,
        f"Over the REST API, {route.label} answered {response.status_code}: {response.text}",
    )
    return message_type.model_validate(response.json())


def close_session(client: TestClient, session_id: str) -> None:
    """Release the session on the server.

    Raises:
        ConformanceError: The server did not release it.
    """
    response = client.request(DELETE_SESSION.method, DELETE_SESSION.path_for(session_id))
    expect(
        response.status_code == HTTPStatus.NO_CONTENT,
        f"Over the REST API, {DELETE_SESSION.label} answered {response.status_code}: {response.text}",
    )


def differing_fields(actual: DataclassInstance, expected: DataclassInstance) -> list[str]:
    """Return the names of the fields in which two records of one dataclass differ."""
    return [
        field.name
        for field in dataclasses.fields(expected)
        if getattr(actual, field.name) != getattr(expected, field.name)
    ]


def expect_same_over_rest(over_rest: DataclassInstance, in_process: DataclassInstance) -> None:
    """Raise ``ConformanceError`` unless the run over the REST API equals the run in process, exactly."""
    differences = differing_fields(over_rest, in_process)
    expect(
        not differences,
        "Over the REST API the module answered differently from in process, in: "
        f"{', '.join(differences)}; the same calls must give exactly the same messages.",
    )
