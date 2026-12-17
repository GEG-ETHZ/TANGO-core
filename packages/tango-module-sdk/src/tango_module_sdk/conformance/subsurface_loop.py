# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0
"""Check a subsurface-loop module against its contract, in process and over the REST API.

``check_subsurface_loop_module`` runs one sequence of calls on the module's model in process:
a trial, a different trial of the same step, the first trial again, a commit, and a trial of the
next step. It checks that each trial starts from the committed state and that a commit keeps the
last trial. Then it serves the module with the SDK's server, in memory, and checks that the same
calls over the REST API give exactly the same messages.
"""

from __future__ import annotations

import math
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Protocol

from fastapi.testclient import TestClient

from tango_module_sdk.conformance.shared import (
    answer,
    close_session,
    expect,
    expect_same_over_rest,
)
from tango_module_sdk.contract.envelope import CommitRequest, SessionStatus
from tango_module_sdk.contract.routes import COMMIT, CREATE_SESSION, DIAGNOSTICS, TRIAL
from tango_module_sdk.contract.subsurface_loop import (
    LoopSessionCreated,
    LoopSettings,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialRequest,
    LoopTrialResponse,
    LoopTrialResult,
)
from tango_module_sdk.modules import SubsurfaceLoopModel, SubsurfaceLoopModule
from tango_module_sdk.server import create_subsurface_loop_app
from tango_module_sdk.sessions import RUN_DIR_PREFIX, ReportsDiagnostics


@dataclass(frozen=True)
class LoopCase:
    """What the check of a loop module runs: a session's setup, and two different trials of one step."""

    setup: LoopSetup
    """The session's setup: a template of the module's, and a geometry that template fits."""
    inputs: LoopTrialInputs
    """The trial the check commits."""
    other_inputs: LoopTrialInputs
    """A different trial of the same step, which must leave no trace once the first is run again."""
    step_s: float
    """The length of one step (s)."""

    def __post_init__(self) -> None:
        """Refuse a case that could not show a trial leaving a trace.

        Raises:
            ValueError: The two trials are the same, or the step is not a positive finite length.
        """
        if not (math.isfinite(self.step_s) and self.step_s > 0.0):
            raise ValueError(f"A loop case needs a positive, finite step; got {self.step_s!r} s.")
        if self.other_inputs == self.inputs:
            raise ValueError(
                "A loop case needs two trials that differ: inputs and other_inputs are the same.",
            )


@dataclass(frozen=True)
class LoopRun:
    """What one model answered along the check's sequence of calls."""

    settings: LoopSettings
    """The settings it reported for the case's setup."""
    first: LoopTrialResult
    """The first trial, with the case's inputs."""
    other: LoopTrialResult
    """The trial of the same step with the other inputs."""
    again: LoopTrialResult
    """The first trial once more, which the check then commits."""
    next_step: LoopTrialResult
    """The trial of the next step, with the other inputs."""
    diagnostics: LoopTrialDiagnostics
    """The model's diagnostics of the next step's trial."""


class LoopSession(Protocol):
    """A loop model with its session open, in process or over the REST API."""

    def trial(self, trial_id: int, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run trial ``trial_id`` from the committed state at ``t_start`` (s) to ``t_end`` (s)."""
        ...

    def commit(self, trial_id: int) -> None:
        """Commit trial ``trial_id``, the last one."""
        ...

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Return the model's diagnostics of the last trial."""
        ...


@dataclass(frozen=True)
class InProcessLoop:
    """The module's model, called in this process as TANGO calls it."""

    model: SubsurfaceLoopModel

    def trial(self, trial_id: int, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run the trial; in process a trial has no id."""
        del trial_id
        return self.model.trial(t_start, t_end, inputs)

    def commit(self, trial_id: int) -> None:
        """Commit the last trial; in process a commit names none."""
        del trial_id
        self.model.commit()

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Return the model's diagnostics as the server reports them: empty if it reports none."""
        if not isinstance(self.model, ReportsDiagnostics):
            return LoopTrialDiagnostics()
        return LoopTrialDiagnostics.model_validate(self.model.diagnostics().model_dump())


@dataclass(frozen=True)
class RestLoop:
    """A session on the SDK's server, called through its routes."""

    client: TestClient
    session_id: str

    def trial(self, trial_id: int, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Request the trial."""
        request = LoopTrialRequest(trial_id=trial_id, t_start=t_start, t_end=t_end, inputs=inputs)
        return answer(self.client, TRIAL, LoopTrialResponse, self.session_id, request).result

    def commit(self, trial_id: int) -> None:
        """Request the commit."""
        answer(self.client, COMMIT, SessionStatus, self.session_id, CommitRequest(trial_id=trial_id))

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Request the diagnostics."""
        return answer(self.client, DIAGNOSTICS, LoopTrialDiagnostics, self.session_id)


@contextmanager
def opened_in_process(
    module: SubsurfaceLoopModule,
    template_dir: Path,
    setup: LoopSetup,
) -> Generator[tuple[LoopSettings, LoopSession], None, None]:
    """Build the module's model, describe ``setup`` to it, and start it in a temporary run directory."""
    model = module.create(template_dir)
    settings = model.describe(setup)
    with TemporaryDirectory(prefix=RUN_DIR_PREFIX) as run_dir:
        model.start(Path(run_dir), None)
        yield settings, InProcessLoop(model)


@contextmanager
def opened_over_rest(
    module: SubsurfaceLoopModule,
    template_dir: Path,
    setup: LoopSetup,
) -> Generator[tuple[LoopSettings, LoopSession], None, None]:
    """Serve the module with the SDK's server, in memory, and open a session for ``setup``."""
    app = create_subsurface_loop_app(lambda: module.create(template_dir), module.name)
    with TestClient(app) as client:
        created = answer(client, CREATE_SESSION, LoopSessionCreated, body=setup)
        yield created.settings, RestLoop(client, created.session_id)
        close_session(client, created.session_id)


def run_case(settings: LoopSettings, loop: LoopSession, case: LoopCase) -> LoopRun:
    """Run the check's sequence of calls on ``loop`` and return what it answered."""
    step_s = case.step_s
    first = loop.trial(1, 0.0, step_s, case.inputs)
    other = loop.trial(2, 0.0, step_s, case.other_inputs)
    again = loop.trial(3, 0.0, step_s, case.inputs)
    loop.commit(3)
    next_step = loop.trial(4, step_s, 2.0 * step_s, case.other_inputs)
    return LoopRun(settings, first, other, again, next_step, loop.diagnostics())


def expect_commit_keeps_the_last_trial(
    module: SubsurfaceLoopModule,
    template_dir: Path,
    case: LoopCase,
    expected_next_step: LoopTrialResult,
) -> None:
    """Commit after the other trial and then the case's own, and expect the next step of the case's own."""
    step_s = case.step_s
    with opened_in_process(module, template_dir, case.setup) as (_, loop):
        loop.trial(1, 0.0, step_s, case.other_inputs)
        loop.trial(2, 0.0, step_s, case.inputs)
        loop.commit(2)
        next_step = loop.trial(3, step_s, 2.0 * step_s, case.other_inputs)
    expect(
        next_step == expected_next_step,
        "A commit keeps the last trial: after a trial with other_inputs and then one with inputs, "
        "the next step must continue from the trial with inputs.",
    )


def check_subsurface_loop_module(module: SubsurfaceLoopModule, template_dir: Path, case: LoopCase) -> None:
    """Check that ``module`` keeps the subsurface-loop contract, in process and over the REST API.

    Args:
        module: The module's entry, as its package registers it.
        template_dir: The module's template folder, which holds ``case.setup.template``.
        case: The setup and the trials to run.

    Raises:
        ConformanceError: The module breaks a rule of the contract; the message names it.
    """
    with opened_in_process(module, template_dir, case.setup) as (settings, loop):
        in_process = run_case(settings, loop, case)
    expect(
        in_process.again == in_process.first,
        "A trial starts from the committed state: the same inputs gave a different result "
        "after a trial with other_inputs in between.",
    )
    expect_commit_keeps_the_last_trial(module, template_dir, case, in_process.next_step)
    with opened_over_rest(module, template_dir, case.setup) as (settings, loop):
        over_rest = run_case(settings, loop, case)
    expect_same_over_rest(over_rest, in_process)
