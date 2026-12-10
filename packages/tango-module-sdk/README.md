# TANGO module SDK: serve a model to TANGO

An experimental package of TANGO-core, on the branch `exp/universal-connector-prototype`. A
module's author uses it to serve a model to TANGO over the REST API of the model's kind: the
SDK holds each kind's contract and the server, and TANGO reaches the server with its side of
the connector, `packages/tango-universal-connector`. It never needs tango-core, so a module's
server runs in the module's own environment with the module's own versions.

The contracts and sessions need only pydantic. The server needs FastAPI as well, so a module's
server installs the SDK with its `server` extra: `tango-module-sdk[server]`.

## What a module's author writes

A class with the methods of its kind's trial mode, and one call that builds the server. A
stateless model, such as a plant at the surface, answers `describe` and `evaluate`:

```python
from pathlib import Path

import uvicorn

from tango_module_sdk.contract.surface_plant import (
    OperatingPoints,
    PlantResults,
    PlantSettings,
    PlantSetup,
)
from tango_module_sdk.server import create_surface_plant_app
from tango_module_sdk.templates import template_file


class MyPlant:
    def __init__(self, template_dir: Path) -> None:
        self.template_dir = template_dir

    def describe(self, setup: PlantSetup) -> PlantSettings:
        """Read the template TANGO names (template_file(self.template_dir, setup.template)); report modes and ranges in SI."""
        ...

    def evaluate(self, points: OperatingPoints) -> PlantResults:
        """Evaluate each operating point and return one result per point, in SI."""
        ...


uvicorn.run(create_surface_plant_app(lambda: MyPlant(Path("templates")), model_name="My plant"), port=8766)
```

`create_surface_plant_app` builds one model per session with the factory it is given. A module
is built on its template folder, and each session names one file in it (`PlantSetup.template`,
`LoopSetup.template`); `template_file` finds that file and refuses any name leading outside the
folder. A type checker checks that the class matches the contract (`modules.SurfacePlantModel`).
A repeatable model, such as a reservoir loop, answers `describe`, `start`, `trial` and `commit`
instead (`modules.SubsurfaceLoopModel`), and `create_subsurface_loop_app` serves it.
`modules/revorc` is a complete example.

## Registering a module, so TANGO finds it by name

To run in TANGO's own process as well, a module's package declares one entry: its kind's entry
type, its name, and how to build its model on its template folder:

```python
# my_plant/module.py
from tango_module_sdk.modules import SurfacePlantModule

MY_PLANT = SurfacePlantModule(name="My plant", create=MyPlant)  # create(template_dir)
```

and registers it in its `pyproject.toml` under the `tango.modules` entry-point group:

```toml
[project.entry-points."tango.modules"]
my_plant = "my_plant.module:MY_PLANT"
```

Once the package is installed, TANGO finds the entry by the name a config gives (`my_plant`),
checks it is of the kind the config plugs it into, and reaches the model through that kind's
in-process adapter. The kind is the entry's type (`SurfacePlantModule`, `SubsurfaceLoopModule`),
never a string. A server can build its sessions from the same entry, as RevORC's does
(`modules/revorc/src/tango_revorc_module/module.py`).

## Layout

| File | What it holds |
|---|---|
| `src/tango_module_sdk/contract/routes.py` | Each route's HTTP method and path, named once (`INFO`, `CREATE_SESSION`, `TRIAL`, `EVALUATE`, ...); the server serves them and TANGO's clients request them |
| `src/tango_module_sdk/contract/envelope.py` | The envelope every contract shares: sessions, trials, evaluations, errors, trial modes, `ContractSpec` |
| `src/tango_module_sdk/contract/subsurface_loop.py` | The `subsurface-loop` contract: the loop's geometry, settings, trial inputs and results in SI units, repeatable; `SUBSURFACE_LOOP` |
| `src/tango_module_sdk/contract/surface_plant.py` | The `surface-plant` contract: operating points and results in SI units, stateless; `SURFACE_PLANT` |
| `src/tango_module_sdk/module_logging.py` | A module's log level, held on its package's logger for one call: the level TANGO asks for when it opens a session (`LogLevel`, the `log_level` query parameter of `CREATE_SESSION`) |
| `src/tango_module_sdk/sessions.py` | One model per session, and the order of calls the server enforces; the `RepeatableModel` and `StatelessModel` interfaces |
| `src/tango_module_sdk/modules.py` | A module's entry of each kind (`SubsurfaceLoopModule`, `SurfacePlantModule`), the entry-point group they register under, and the model interface of each kind |
| `src/tango_module_sdk/server.py` | `create_surface_plant_app` and `create_subsurface_loop_app`: the FastAPI app for any model of that contract, written with its message types |
| `src/tango_module_sdk/timing.py` | The `Server-Timing` header each answer carries, written and read |
| `tests/test_module_logging.py` | A session's log level holds for each of its calls, and for that call alone |
| `tests/test_modules.py` | Each entry carries its kind's contract, and its model has its kind's interface |
| `tests/test_independence.py` | No SDK file imports tango-core or TANGO's side, and the SDK declares neither |
| `tests/test_routes.py` | The published method and path of every route |
| `tests/test_subsurface_loop.py` | The loop's messages: frozen, finite, and a JSON Schema that names units |
| `tests/test_timing.py` | The `Server-Timing` header |

tango-core depends on the SDK for the contracts' messages (pydantic only, without the server
extra), so a model in TANGO's process and a model behind the REST API use the same classes. TANGO's
checks of what a loop model reports stay in tango-core (`tango_core.external.loop_checks`).

## Running the checks

From the repository root:

```sh
uv sync --all-packages
just typecheck-sdk   # mypy strict on sources and tests; ty on sources
just test-sdk        # the SDK's own tests
```

The connector's tests (`just test-connector`) run the SDK's server behind TANGO's client, and
the RevORC server's tests (`just test-revorc`) run it in an environment without tango-core.
