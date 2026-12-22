# Write a module

A module puts your own model into a TANGO simulation without changing TANGO. Your model lives
in your own repository, with its own dependencies, and TANGO reaches it in one of two ways:

- **in TANGO's own process**, when the model is a Python package installed next to TANGO;
- **over a REST API**, when the model runs as a server. The server can be written in any language and
  run in its own environment, on the same machine or on another one.

Either way the TANGO config is the same. Only the modules file, which the person running
TANGO writes, says how the module runs.

!!! note "A module is not a component"
    A component is a part of TANGO's circuit, written in TANGO-core and listed under
    `components:` in a config: a well, the reservoir, `grouped_subsurface`, the surface plant. A
    module is a model outside TANGO-core that a component hands its work to. For example,
    `grouped_subsurface` with `variant: external` asks a module to simulate its wells and the
    rock. The component stays in TANGO's circuit and exchanges the fluid with its neighbours; the
    module only answers the component's calls.

!!! warning "Experimental"
    Modules exist only on the branch `exp/universal-connector-prototype` of TANGO-core,
    in PR #207. The module SDK is not published on PyPI yet, so a Python module installs it
    from that branch (step 1 below).

## How TANGO reaches a module

TANGO-core holds no module. It holds the module SDK, which defines the contracts, and the
two ways TANGO reaches a module through its contract. The modules file, which the person
running TANGO writes, picks the way for each run. In both diagrams, the names in
**<span style="color:#E37400">orange</span>** are yours to choose: the module's name, `my_loop`;
its template file, `loop.yaml`; and its template folder, `my_templates`. The rest of this guide
uses the same names. The pages in yellow are the files the person running TANGO
writes; white boxes are TANGO-core, purple boxes are your module, and the stacked pages are
your model's own files.

**In TANGO's process**, for a module written in Python. TANGO finds the module by the name its
package registers, builds the model on its template folder, and calls the model's methods
directly. Model and TANGO share one Python environment, so the module's dependencies must fit
TANGO's.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#FFFFFF","primaryTextColor":"#202124","primaryBorderColor":"#DADCE0","lineColor":"#5F6368","secondaryColor":"#F8F9FA","tertiaryColor":"#F8F9FA","clusterBkg":"#F8F9FA","clusterBorder":"#DADCE0","edgeLabelBackground":"#FFFFFF"},"flowchart":{"curve":"basis","nodeSpacing":40,"rankSpacing":64,"useMaxWidth":true}} }%%
flowchart TB
  subgraph P["TANGO and your Python model in one process"]
    direction TB
    cfg@{ shape: doc, label: "<b>TANGO config</b><br/>my_study.yml<br/>module: <b style='color:#E37400'>my_loop</b><br/>template: <b style='color:#E37400'>loop.yaml</b>" }
    mods@{ shape: doc, label: "<b>Modules file</b><br/>modules.yml<br/><b style='color:#E37400'>my_loop</b>: run: in_process<br/>template_dir: <b style='color:#E37400'>my_templates</b>" }
    var("<b>Component</b><br/>grouped_subsurface<br/>variant: external")
    ada("<b>In-process adapter</b><br/>tango-core")
    mod("<b>Your module</b><br/>model class registered as <b style='color:#E37400'>my_loop</b>")
    tpl@{ shape: docs, label: "<b>Template folder</b><br/><b style='color:#E37400'>my_templates</b><br/><b style='color:#E37400'>loop.yaml</b>, meshes, ..." }
    cfg --> var
    mods --> var
    var --> ada
    ada -- "Python calls with the contract's messages:<br/>describe, start, trial, commit, diagnostics" --> mod
    mod -- "reads the file TANGO names" --> tpl
  end

  class cfg,mods config
  class var,ada tango
  class mod module
  class tpl file
  classDef config fill:#FEF7E0,stroke:#F9AB00,color:#202124,font-size:15px
  classDef tango  fill:#FFFFFF,stroke:#DADCE0,color:#202124,font-size:15px
  classDef module fill:#F3EDF9,stroke:#7D4FB0,color:#7D4FB0,font-size:15px
  classDef file   fill:#FFFFFF,stroke:#9AA0A6,color:#5F6368,stroke-dasharray:4 3,font-size:15px
```

**Over the REST API**, for a module written in any language. The module runs as a server, in its
own process and environment, on the same machine or another one. TANGO sends the contract's
messages as JSON over HTTP. A Python module gets its server from the SDK; a module in another
language implements the same contract from its OpenAPI file. TANGO cannot tell the two apart.

```mermaid
%%{init: {"theme":"base","themeVariables":{"primaryColor":"#FFFFFF","primaryTextColor":"#202124","primaryBorderColor":"#DADCE0","lineColor":"#5F6368","secondaryColor":"#F8F9FA","tertiaryColor":"#F8F9FA","clusterBkg":"#F8F9FA","clusterBorder":"#DADCE0","edgeLabelBackground":"#FFFFFF"},"flowchart":{"curve":"basis","nodeSpacing":40,"rankSpacing":64,"useMaxWidth":true}} }%%
flowchart TB
  subgraph T["TANGO's process"]
    direction TB
    cfg@{ shape: doc, label: "<b>TANGO config</b><br/>my_study.yml<br/>module: <b style='color:#E37400'>my_loop</b><br/>template: <b style='color:#E37400'>loop.yaml</b>" }
    mods@{ shape: doc, label: "<b>Modules file</b><br/>modules.yml<br/><b style='color:#E37400'>my_loop</b>: run: start_server<br/>or running_server" }
    var("<b>Component</b><br/>grouped_subsurface<br/>variant: external")
    cli("<b>REST client</b><br/>tango-universal-connector")
    cfg --> var
    mods --> var
    var --> cli
  end
  subgraph S["Your module's server: its own process and environment"]
    direction TB
    srv("<b>Server of the contract</b><br/>Python: the SDK's server<br/>(create_subsurface_loop_app)<br/><i>or</i><br/>any other language:<br/>your server, built<br/>from the OpenAPI file")
    mod("<b>Your model</b>")
    tpl@{ shape: docs, label: "<b>Template folder</b><br/><b style='color:#E37400'>my_templates</b><br/><b style='color:#E37400'>loop.yaml</b>, meshes, ..." }
    srv --> mod
    mod -- "reads the file TANGO names" --> tpl
  end
  cli -- "HTTP and JSON:<br/>/v1/info, /v1/sessions,<br/>trial, commit, diagnostics" --> srv

  class cfg,mods config
  class var,cli tango
  class srv,mod module
  class tpl file
  classDef config fill:#FEF7E0,stroke:#F9AB00,color:#202124,font-size:15px
  classDef tango  fill:#FFFFFF,stroke:#DADCE0,color:#202124,font-size:15px
  classDef module fill:#F3EDF9,stroke:#7D4FB0,color:#7D4FB0,font-size:15px
  classDef file   fill:#FFFFFF,stroke:#9AA0A6,color:#5F6368,stroke-dasharray:4 3,font-size:15px
```

With `run: start_server`, TANGO starts the server when the run begins and stops it at the end.
With `run: running_server`, someone else runs it, and TANGO only sends it requests.

## Where the files in this guide are

Three sorts of paths appear below. Each table row says where the file is and what a relative
path is relative to.

**In TANGO-core's repository.** These paths are relative to the root of a checkout of
TANGO-core on the branch `exp/universal-connector-prototype`
(`https://github.com/GEG-ETHZ/TANGO-core`):

| Path | What it is |
|---|---|
| `packages/tango-module-sdk/` | The module SDK, the package a Python module depends on |
| `packages/tango-module-sdk/README.md` | The SDK's reference: every contract, check and file |
| `packages/tango-module-sdk/openapi/subsurface-loop.json` | The subsurface-loop contract as an OpenAPI 3.1 file |
| `packages/tango-module-sdk/openapi/surface-plant.json` | The surface-plant contract as an OpenAPI 3.1 file |
| `packages/tango-module-sdk/src/tango_module_sdk/contract/` | The contracts' messages in Python, with a docstring and SI unit for every field |

**In URSON's repository.** The worked example is the URSON module, which runs URSON as a
subsurface-loop module under the name `urson`. It is in URSON's repository
(`https://github.com/GEG-ETHZ/URSON`), in the folder `tango-module/` at the top of that
repository, next to URSON's own code in `src/`. The folder is a Python package of its own,
`tango-urson-module`:

```text
URSON/                        the root of URSON's repository
├── src/urson/                URSON itself
└── tango-module/             the URSON module
    ├── pyproject.toml
    ├── src/tango_urson_module/
    ├── templates/
    ├── examples/
    └── tests/
```

These paths are relative to the root of URSON's repository:

| Path | What it is |
|---|---|
| `tango-module/pyproject.toml` | The module's package, with its `tango.modules` entry and its server command |
| `tango-module/src/tango_urson_module/backend.py` | The model class, with the methods of step 2 below |
| `tango-module/src/tango_urson_module/module.py` | The module's entry (step 3) |
| `tango-module/src/tango_urson_module/serve.py` | The server command, `tango-urson-serve` (step 4) |
| `tango-module/tests/test_conformance.py` | The conformance check (step 5) |
| `tango-module/templates/` | The module's template folder: URSON's config template and its mesh |
| `tango-module/examples/AGS_ORC_electric_urson.yml` | A TANGO config that uses the module |
| `tango-module/examples/modules.yml` | Its modules file. Its `template_dir: templates` is relative to `tango-module/`, the folder the README runs TANGO from |

**In your module's repository.** You choose these paths:

| Path | What it is |
|---|---|
| `pyproject.toml` (Python only) | Your package, where you register the module |
| Your template folder, for example `my_templates/` | Your model's own input files: configs, meshes, tables. TANGO never reads them; it names one of them per session and your model reads it |

**Where TANGO runs.** The person running TANGO writes these files:

| Path | Relative to |
|---|---|
| The TANGO config, for example `my_study.yml` | The working directory of `tango_core run`, or absolute |
| The modules file given to `--modules`, for example `modules.yml` | The working directory of `tango_core run`, or absolute |
| `template_dir` inside the modules file | **The working directory of `tango_core run`, not the modules file's folder**, or absolute |
| `template:` inside the TANGO config | **Your module's template folder.** A relative name with `/` between folders, such as `site_a/loop.yaml`; an absolute path or `..` is refused |

## Before you start: pick the contract

A contract is the work a TANGO component can hand to a module; the component itself stays in
TANGO's circuit. Each contract belongs to one component and sets the messages TANGO and the
module exchange, in SI units. Your model has to fit an existing contract:

| Contract | Version | What the model does | TANGO component that hands it the work |
|---|---|---|---|
| Subsurface loop, `subsurface-loop` | 1.0 | Simulates a closed loop of injection, horizontal and production well in the rock; step by step, and each step can be tried several times before it is kept | `grouped_subsurface` with `variant: external` |
| Surface plant, `surface-plant` | 1.0 | Answers operating points with the plant's results; no state between calls | None yet |

- A **subsurface loop** module runs in TANGO end to end today.
- A **surface plant** module can be written and checked, but no TANGO config can use it yet.
- If **no contract fits** your model (storage, dispatch, a doublet, a field of several wells), a
  new contract and a TANGO component are needed first. That is work on TANGO-core: open an
  issue there before writing the module.
- If your model **fits a contract but needs a little more**:
    - something more your model answers can be an optional field in a minor version of the contract;
    - something more TANGO has to send is a new major version.

    A new major version is still the same contract: your module keeps its entry type and its name.

    Either way, ask in an issue on TANGO-core.

The rest of this guide uses the subsurface loop. A surface plant follows the same steps with
`describe` and `evaluate` in place of the loop's methods, and with
`SurfacePlantModule`, `create_surface_plant_app` and `check_surface_plant_module` in place of
the loop's names.

## A module written in Python

A Python module gets both ways to run from the same code: TANGO can build it in its own process,
and the SDK's server can serve it over the REST API. The URSON module (`tango-module/` in URSON's
repository, listed above) is the full example of every step below.

### 1. Make your package

Your package depends on the SDK with its `server` extra, never on tango-core. Until the SDK
is published, take it from the branch with a uv source:

```toml
# pyproject.toml, at the root of your module's repository
[project]
name = "my-loop-module"
version = "0.1.0"
requires-python = ">=3.11,<3.14"
dependencies = [
    "tango-module-sdk[server]",
    "uvicorn>=0.30,<1.0",
]

[tool.uv.sources]
tango-module-sdk = { git = "https://github.com/GEG-ETHZ/TANGO-core", branch = "exp/universal-connector-prototype", subdirectory = "packages/tango-module-sdk" }
```

`subdirectory` is the SDK's folder relative to the root of TANGO-core's repository.

### 2. Write the model

A subsurface-loop model is a class with four methods, plus an optional fifth. Their arguments
and answers are the contract's messages, from
`tango_module_sdk.contract.subsurface_loop`:

```python
# src/my_loop/model.py
from pathlib import Path

from tango_module_sdk.contract.subsurface_loop import (
    LoopSettings,
    LoopSetup,
    LoopTrialDiagnostics,
    LoopTrialInputs,
    LoopTrialResult,
)
from tango_module_sdk.templates import template_file


class MyLoop:
    def __init__(self, template_dir: Path) -> None:
        self.template_dir = template_dir

    def describe(self, setup: LoopSetup) -> LoopSettings:
        """Read the template TANGO names, check it against TANGO's loop, and report the model's settings."""
        template = template_file(self.template_dir, setup.template)
        ...

    def start(self, run_dir: Path, output_dir: Path | None) -> None:
        """Prepare the model's first step."""
        ...

    def trial(self, t_start: float, t_end: float, inputs: LoopTrialInputs) -> LoopTrialResult:
        """Run one step from the kept state and return the wellhead values."""
        ...

    def commit(self) -> None:
        """Keep the last trial as the new state."""
        ...

    def diagnostics(self) -> LoopTrialDiagnostics:
        """Optional: the well profile and your model's own numbers for the last trial."""
        ...
```

What each method must do:

| Method | Rule |
|---|---|
| `__init__(template_dir)` | `template_dir` is your template folder, as an absolute or relative path. In process it is the modules file's `template_dir`, relative to TANGO's working directory; on your server it is whatever your server was started with |
| `describe(setup)` | `setup.template` is a file name relative to the template folder. Open it with `template_file(self.template_dir, setup.template)`, which refuses a name that leads out of the folder. Check your template against `setup.geometry` (TANGO's lengths, diameter and roughness), and raise `ModelConfigurationError` if they disagree |
| `start(run_dir, output_dir)` | `run_dir` is an absolute path to an empty, temporary folder for your model's working files; it is deleted after the run. `output_dir` is an absolute path where TANGO wants your model's own output files, or `None` for none. Over REST it is always `None` |
| `trial(t_start, t_end, inputs)` | Runs one step, in seconds, **from the last committed state**. TANGO may try the same step several times with different inputs before it commits one, so a trial must leave no trace until `commit` |
| `commit()` | Keeps the last trial's state; the next trial starts from it |
| `diagnostics()` | Optional. The fluid's profile along the well (TANGO uses it to draw the subsurface phase diagram and to work out the loop's friction) and your model's own statistics |

To report a failure, raise one of the SDK's errors from `tango_module_sdk.contract.envelope`.
TANGO turns each into its own error of the same meaning:

| Raise | When | TANGO reports |
|---|---|---|
| `ModelConfigurationError` | The template is missing, or disagrees with TANGO's loop | `ConfigError` |
| `ModelConvergenceError` | Your solver did not converge on this trial | `ConvergenceError` |
| `ModelPhysicsError` | Any other failure of the model on this call | `ComponentSolveError` |

Any other exception counts as a failure outside the model's physics.

### 3. Register the module

Declare one entry for the module: its contract's entry type, a display name, and the class that
builds the model on a template folder:

```python
# src/my_loop/module.py
from tango_module_sdk.modules import SubsurfaceLoopModule

from my_loop.model import MyLoop

MY_LOOP = SubsurfaceLoopModule(name="My loop", create=MyLoop)
```

Register it under the `tango.modules` entry-point group in your `pyproject.toml`:

```toml
[project.entry-points."tango.modules"]
my_loop = "my_loop.module:MY_LOOP"
```

The key, `my_loop`, is the module's name. A TANGO config names the module by it
(`module: my_loop`), and so does the modules file. TANGO checks the entry's type to make sure
the module speaks the contract the config's component expects.

### 4. Add a server command

The same entry gives the REST server. A small command, modelled on the URSON module's
`tango-module/src/tango_urson_module/serve.py` in URSON's repository:

```python
# src/my_loop/serve.py
import argparse
from pathlib import Path

import uvicorn

from tango_module_sdk.server import create_subsurface_loop_app
from my_loop.module import MY_LOOP


def main() -> None:
    parser = argparse.ArgumentParser(prog="my-loop-serve")
    parser.add_argument("--template-dir", type=Path, default=Path("my_templates"))
    parser.add_argument("--port", type=int, default=8765)
    arguments = parser.parse_args()
    template_dir = arguments.template_dir.resolve()  # relative to where the server starts
    app = create_subsurface_loop_app(lambda: MY_LOOP.create(template_dir), model_name=MY_LOOP.name)
    uvicorn.run(app, host="127.0.0.1", port=arguments.port)
```

```toml
[project.scripts]
my-loop-serve = "my_loop.serve:main"
```

The SDK's server takes care of the API for you:

- each session gets its own model;
- it enforces the order of calls;
- it turns your errors into the right answers;
- it reports its own time in a `Server-Timing` header.

A relative `--template-dir` is relative to the folder the server is started in.

### 5. Check the module against its contract

Your module's own tests call the SDK's conformance check:

```python
# tests/test_conformance.py
from pathlib import Path

from tango_module_sdk.conformance import LoopCase, check_subsurface_loop_module
from tango_module_sdk.contract.subsurface_loop import LoopSetup, LoopTrialInputs

from my_loop.module import MY_LOOP

TEMPLATE_DIR = Path(__file__).parent / "my_templates"  # a test template folder, next to this file


def test_my_loop_keeps_the_subsurface_loop_contract() -> None:
    case = LoopCase(setup=LoopSetup(...), inputs=LoopTrialInputs(...), other_inputs=LoopTrialInputs(...), step_s=3600.0)
    check_subsurface_loop_module(MY_LOOP, TEMPLATE_DIR, case)
```

The check runs your model in the test's process, then over the REST API in memory (no port,
no TANGO). It fails, naming the rule, if any of these happens:

- a trial leaves a trace after a different trial in between;
- a commit does not keep the last trial;
- the REST answers differ from the in-process ones.

A module that passes it runs in TANGO both ways. The check needs `httpx` among your test
dependencies. `tango-module/tests/test_conformance.py` in URSON's repository is a
full example.

## A module written in another language

A module in any other language is a server that implements its contract over the REST
API. TANGO reaches it only over HTTP, so there is no entry point, no in-process mode and no
SDK to install. The steps below use the subsurface loop.

### 1. Take your contract

Each contract is published as one OpenAPI 3.1 file. The paths are relative to the root
of TANGO-core's repository:

- `packages/tango-module-sdk/openapi/subsurface-loop.json`
- `packages/tango-module-sdk/openapi/surface-plant.json`

The file holds every route, every message and the SI unit of every field. Most languages can
generate a server stub from it.

### 2. Answer TANGO's calls, in order

| Step | Request | Answer | Rule |
|---|---|---|---|
| 1 | `GET /v1/info` | `200` with `contract`, `contract_version`, `model`, `trial_mode` | `contract` must be `subsurface-loop` and `contract_version` `1.0` (the same major and no newer minor than TANGO's), `trial_mode` `repeatable`. TANGO refuses any other contract or version before it opens a session |
| 2 | `POST /v1/sessions`, body: the setup (`template`, `geometry`) | `201` with `session_id` and `settings` | Optional query parameter `log_level` (`DEBUG`, `INFO`, `WARNING`, `ERROR`): how much the model logs in this session. `template` is a file name relative to your server's template folder; refuse one that leads outside it |
| 3 | `POST /v1/sessions/{session_id}/trial`, body: `trial_id`, `t_start`, `t_end`, `inputs` | `200` with `trial_id`, `t_end`, `result` | Start the model on the first trial. `trial_id` must be larger than any used in the session. `t_start` must be the last committed time (0 at first), within a relative 1e-12. A new trial replaces the pending one and runs from the committed state |
| 4 | `GET /v1/sessions/{session_id}/diagnostics` | `200` with the pending trial's diagnostics, both parts optional | `409` if no trial is pending |
| 5 | `POST /v1/sessions/{session_id}/commit`, body: `trial_id` | `200` with the session's status | Keeps the pending trial. Committing the last committed trial again changes nothing |
| — | `GET /v1/sessions/{session_id}/status` | `200` with `started`, `committed_time`, `pending_trial_id`, `last_committed_trial_id` | TANGO asks this when a commit's answer was lost |
| last | `DELETE /v1/sessions/{session_id}` | `204` | Releases the session and its files; also `204` for a session the server does not hold |

Steps 3 to 5 repeat for every step of the simulation.

### 3. Answer errors in the contract's form

Every error answer has the body `{"error": {"kind": ..., "message": ...}}`, with this status:

| Status | `kind` | When |
|---|---|---|
| `400` | `protocol` | The request does not match the API |
| `404` | `protocol` | There is no such session |
| `409` | `protocol` | The request is out of order, such as a reused `trial_id` or a commit with no trial pending |
| `422` | `configuration`, `convergence` or `physics` | The model failed: its template disagrees with TANGO's loop, its solver did not converge, or anything else in its physics |
| `500` | `infrastructure` | The server or the model failed outside its physics |

TANGO shows the `message` to its user. Don't put your server's folders or secrets in it.

### 4. Keep to the contract's rules

- **No fields beyond the contract.** TANGO refuses an answer with a field the contract
  version does not have.
- **Finite numbers only**, in the SI units the OpenAPI file gives.
- **`Server-Timing` is optional.** If an answer carries an `app` metric (`Server-Timing: app;dur=12.3`,
  in milliseconds), TANGO reports how much of each call was your server's time.
- **Listen on `127.0.0.1` by default.** The API has no authentication.

### 5. Read templates from your own folder, and take a port

Your server reads its model's files from a template folder of its own, given when it starts.
`template` in each session's setup is a file name relative to that folder; refuse a name that
is absolute or leads out of it with `..`.

Take the folder and the port as command-line arguments, as the SDK's servers do
(`--template-dir`, `--port`). TANGO then can start your server for a run with
`run: start_server`: it puts the modules file's `template_dir` in place of `{template_dir}` in
your command, and the port in place of `{port}`. A relative `--template-dir` is relative to the
folder the server is started in.

### 6. Check it with TANGO

The Python conformance check doesn't apply directly to a server in another language. Run your
server, point TANGO at it with `run: running_server` (below), and run a short simulation.

## Use the module in TANGO

This part is for the person who runs TANGO with your module.

### 1. Name the module in the TANGO config

```yaml
# in the TANGO config, for example my_study.yml
components:
  grouped_subsurface:        # the component's key, which names its columns in the outputs
    type: grouped_subsurface
    variant: external
    module: my_loop          # the module's name: its entry-point key, and its key in the modules file
    template: loop.yaml      # a file in the module's template folder, relative to that folder
    ...                      # the loop's geometry, as for the other variants
```

`tango-module/examples/AGS_ORC_electric_urson.yml` in URSON's repository is a complete config, with
its modules file next to it. The
[grouped subsurface](../components/grouped-subsurface.md) page lists every key.

### 2. Say how it runs, in a modules file

The modules file is a YAML file with one entry per module name. `run` picks one of three ways:

```yaml
# modules.yml, anywhere; relative paths inside it are relative to TANGO's working directory

# A Python module installed in TANGO's environment, run in TANGO's process:
my_loop:
  run: in_process
  template_dir: ../my-loop-module/my_templates

# A server TANGO starts for the run and stops at the end:
# my_loop:
#   run: start_server
#   template_dir: ../my-loop-module/my_templates
#   command: [uv, run, --project, ../my-loop-module, my-loop-serve, --template-dir, "{template_dir}", --port, "{port}"]
#   port: 8765

# A server already running, here or on another machine:
# my_loop:
#   run: running_server
#   url: http://127.0.0.1:8765
```

| `run` | Module written in | Needs | Paths |
|---|---|---|---|
| `in_process` | Python | The module's package installed in TANGO's environment, with dependencies that fit TANGO's | `template_dir` is relative to TANGO's working directory |
| `start_server` | Any language | Only the command that starts the server; the server runs in its own environment | `command` runs in TANGO's working directory, so its relative paths are relative to it as well. TANGO puts `template_dir` in place of `{template_dir}` exactly as written, and the port in place of `{port}`. The server listens on this machine |
| `running_server` | Any language | The server's URL; TANGO neither starts nor stops it | None in this file. The server reads templates from the folder it was started with, relative to where it was started |

Choose `running_server` for a model that must stay with its owners, such as a model under a
licence or with private code: they run the server, and TANGO only sends it requests.

For `in_process`, install the module's package into the environment TANGO runs in. In a
TANGO-core checkout, for example:

```bash
uv pip install -e ../my-loop-module   # path relative to the checkout's root; a later `uv sync` removes it again
```

Installing a module into a TANGO-core checkout this way has not been tried yet. The URSON module
runs in process the other way round: its own environment installs TANGO (see
`tango-module/README.md` in URSON's repository).

### 3. Run

```bash
uv run tango_core run my_study.yml --modules modules.yml
```

Both paths are relative to the working directory. Add `--module-log-level my_loop=DEBUG` to
see everything the module logs, separately from TANGO's own `--log-level`.

Results:

- Your model's values appear in TANGO's outputs as `<component>.my_loop_<value>`.
- In process, and when TANGO saves results, your model's own output files go to the folder
  `<stem>.my_loop` next to TANGO's result files, where `<stem>` is the name the result files share.
- A module on a server keeps its files on its server.
