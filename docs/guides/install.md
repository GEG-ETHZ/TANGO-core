# Install

There are two ways to install TANGO:

| You want to | Install as | Section |
|---|---|---|
| Use TANGO in your own analysis project | A dependency from PyPI | [Use a release](#use-a-release) |
| Change TANGO itself | A development checkout | [Develop TANGO](#develop-tango) |

## Prerequisites

| Requirement | Version | Install |
|---|---|---|
| Python | 3.11, 3.12, or 3.13 (TANGO requires `>=3.11,<3.14`) | macOS: `brew install python@3.11` · Ubuntu/Debian: `sudo apt install python3.11 python3.11-venv` · Windows: [python.org](https://www.python.org/downloads/windows/) |
| uv | latest | macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh \| sh` · Windows: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |

TANGO is released under the Apache License 2.0 (see [`LICENSE.txt`](https://github.com/GEG-ETHZ/TANGO-core/blob/main/LICENSE.txt)).

## Use a release

1. Create a new project for your analysis:

   ```bash
   uv init --python 3.13 my-study && cd my-study
   ```

   In the new `pyproject.toml`, set `requires-python = ">=3.13,<3.14"` (or any range within 3.11 to 3.13). TANGO supports Python 3.11 to 3.13, and uv doesn't enforce that upper bound: on Python 3.14 the install fails later, while building a dependency from source.

2. From inside the new project, add TANGO from [PyPI](https://pypi.org/project/tango-core/):

   ```bash
   uv add tango-core
   ```

   With pip instead of uv: `pip install tango-core`. `uv` records the installed version in `uv.lock`, so the build stays reproducible until you upgrade. To pin a specific release, use `uv add "tango-core==1.2.0"`; to install a tagged release from source, use `uv add "git+https://github.com/GEG-ETHZ/TANGO-core.git" --tag v1.2.0`. Releases are listed in [`CHANGELOG.md`](../project/changelog.md) and cut as described in [Contributing](../project/contributing.md#cutting-a-release).

3. Check the installation:

   ```bash
   uv run tango_core --version
   ```

   Expected output starts with `tango_core 1.2.0`, followed by the copyright and license line.

4. Copy the templates and the application pipelines into your project as a starting point:

   ```bash
   uv run tango_core init .
   ```

   This copies the `templates/`, the RAFT example's module files (`modules/`: the modules file and RAFT's template and mesh) and every `applications/` pipeline (optimizations and demos) that ship with the installed version. Files that already exist are left as they are, so local edits are never overwritten. To copy only some pipelines, add `--app <name>` (repeatable; `--list-apps` prints the available names); to skip them, add `--no-apps`.

5. Optional: add [RAFT](https://github.com/GEG-ETHZ/RAFT), the finite-element simulator the `grouped_subsurface` component's `external` variant runs with `module: raft`, and run the RAFT example (`templates/AGS_ORC_electric_raft.yml`, with RAFT's template and mesh in `modules/raft/templates/` and the modules file `modules/modules.yml`). tango reaches RAFT through the RAFT module (`tango-raft-module`), which, like RAFT, is not on PyPI yet, so for now the RAFT example runs from a source checkout of TANGO-core. In the checkout's root:

   ```bash
   just setup-raft
   uv run tango_core run templates/AGS_ORC_electric_raft.yml --no-save --modules modules/modules.yml
   ```

   `just setup-raft` installs the RAFT module together with RAFT v0.2.1 from its GitHub release. Run the example from the checkout's root: the modules file runs RAFT in tango's process and gives RAFT's template folder, `modules/raft/templates/`, relative to the working directory. A full run takes about 10 minutes.

To upgrade to the latest release, run `uv lock --upgrade-package tango-core && uv sync`, or `uv add "tango-core==<version>"` for a specific one.

The distribution is `tango-core`, and the import name is `tango_core`:

```python
from tango_core.workflows.workflow import Workflow
```

## Develop TANGO

1. Clone the repository and install everything, including the development tools and git hooks:

   ```bash
   git clone https://github.com/GEG-ETHZ/TANGO-core.git tango-core
   cd tango-core
   just setup
   ```

   To push branches, you need write access to the repository; members of GEG usually clone over SSH instead (`git@github.com:GEG-ETHZ/TANGO-core.git`, see [Connect to GitHub with SSH](https://docs.github.com/en/authentication/connecting-to-github-with-ssh)). Everyone else contributes through a fork and a pull request.

   Without [`just`](https://github.com/casey/just), run `uv sync`, then install the hooks as shown in [Contributing](../project/contributing.md#development-setup).

2. Optional: install [direnv](https://direnv.net/docs/installation.html) and hook it into your shell. `just setup` approves the repository's `.envrc`. From then on, entering the directory checks the lock file, syncs dependencies and activates the virtual environment.

3. Check the setup with a first run:

   ```bash
   uv run tango_core run templates/hydro_sf_electric.yml --no-save
   ```

### Optional: RAFT subsurface simulator

The `grouped_subsurface` component's `external` variant delegates the wells and surrounding rock to a loop module; with `module: raft` that is [RAFT](https://github.com/GEG-ETHZ/RAFT), through the RAFT module (`modules/raft`, package `tango-raft-module`), which TANGO finds by its registered name, `raft`. In a source checkout, the dev environment installs the RAFT module without RAFT itself; RAFT is an optional dependency group pinned to a release tag in `pyproject.toml` (in your own project, see step 5 of [Use a release](#use-a-release)):

1. Run `just setup-raft` (or `uv sync --group raft`). With direnv, the recipe also writes `TANGO_UV_SYNC_ARGS="--group raft"` to the git-ignored `.envrc.local`, so the automatic `uv sync` keeps RAFT installed. `.envrc.local` belongs to one checkout, so run `just setup-raft` again in each new clone or git worktree.
2. RAFT meshes are made by hand (with RAFT's developer), never generated by tango. The example's mesh, `modules/raft/templates/AGS_single.msh`, is committed to git; other meshes are stored with DVC (see [Contributing](../project/contributing.md#large-files)).

RAFT's console output follows the RAFT module's log level, which tango sets apart from its own `--log-level`, with `--module-log-level raft=LEVEL`: `DEBUG` shows everything RAFT prints (each timestep's extrapolation error included), `INFO` one line per internal RAFT timestep, `WARNING` (the default) and above nothing. The same flag sets it on a RAFT server, when the modules file runs RAFT on one. With `run: start_server` in the modules file, `tango_core run --modules` starts the RAFT module's server for the run and stops it at the end. RAFT prints this output directly rather than through Python's `logging`, so it can't be redirected with tango's logging settings (GEG-ETHZ/RAFT#10).

### Running checks

| Check | Command |
|---|---|
| Everything, in CI order (format, lint, type check, fast tests) | `just check` |
| Tests, fast subset | `just test` |
| Tests, full suite | `just test --all` |
| Lint | `uv run ruff check .` |
| Format | `uv run ruff format .` (add `--check` to verify only) |
| Type check | `just typecheck` |
| Docs site | `just docs-build` |

Run every command from the repository root.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Permission denied (publickey)` during `uv add` or `git clone` | Your SSH key is not registered on GitHub, or your account lacks access to `GEG-ETHZ/TANGO-core`. Follow the SSH guide linked above, then ask a maintainer for access. |
| `requires-python` / no matching Python | TANGO needs Python 3.11, 3.12, or 3.13. Install one, or let uv fetch it: `uv python install 3.13`. |
| `tango_core init` leaves `templates/` or `modules/` unchanged | Intended: it never overwrites an existing folder. Choose another destination, or move the existing folder to get fresh copies. |
