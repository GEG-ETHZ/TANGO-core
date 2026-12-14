# AGENTS.md

Operating instructions for AI coding agents in the TANGO repository. `CLAUDE.md` and `GEMINI.md` point here; this file is the single source of agent instructions. It routes to the documents that own each rule and does not repeat them.

Read before any change:

1. [`.agent/rules.md`](.agent/rules.md): agent permissions, pre-approved commands, commit format, Markdown and Python rules.
2. [`CONTRIBUTING.md`](CONTRIBUTING.md): the TANGO commandments, which every code change must satisfy.
3. [`src/tango_core/README.md`](src/tango_core/README.md): how the package works.

## Repository at a glance

| Item | Value |
|---|---|
| Package | `tango_core` (distribution `tango-core`), Python 3.11 to 3.13 (developed on 3.11), in `src/tango_core/` |
| Other packages | In `packages/<name>/`, members of the uv workspace with their own dependencies (experimental, on this branch): `tango_module_sdk`, the contracts and server a module's server installs, without tango-core (tango-core depends on its contracts); `tango_universal_connector`, TANGO's side; see their READMEs |
| Modules | In `modules/<name>/` (experimental, on this branch): a model behind its kind's contract, registered under the `tango.modules` entry-point group and served with the module SDK; never imported by tango-core. `modules/raft/` (`tango_raft_module`) is a workspace member, so it runs in TANGO's process; `modules/revorc/` (`tango_revorc_module`) is a uv project outside the workspace, with RevORC's own pinned environment and lock; see their READMEs. Each module keeps its templates in `modules/<name>/templates/`; a scenario names the module and its template only. `modules/modules.yml`, the modules file of a source checkout, says how each module runs (in process, on a server TANGO starts, or on a running server); a config with an external module needs it (`tango_core run --modules modules/modules.yml`) |
| Entry points | `tango_core` (`run`, `validate`, `init`), `tango_core.workflows.workflow.Workflow` |
| Environment | `uv sync`; tasks in `justfile` |
| Checks | `just check` = ruff format, ruff lint, mypy strict, ty, pytest, then the module SDK's, the universal connector's and the RAFT module's mypy, ty and tests |
| Code CI | GitHub Actions (`.github/workflows/tests.yml`): format check, lint, mypy, ty, `tools/gen_reference.py --check`, and `tests/unit/` only, on macOS, Linux, and Windows; a separate job checks the module SDK and the universal connector |
| Docs site | Zensical (`mkdocs.yml`); `just docs` serves it at <http://127.0.0.1:8000>, `just docs-build` writes `site/`, `just docs-internal` adds the internal pages; built on GitHub by `.github/workflows/docs.yml` |
| Issue tracker | GitHub issues on `GEG-ETHZ/TANGO-core` |

## A. Using TANGO for someone

1. Ask which system they study (hydrothermal, EGS, CPG, AGS) and whether they need one run, a sweep or an optimization.
2. Start from the closest file in [`templates/`](templates/README.md). Never write a config from scratch.
3. Validate before running: `uv run tango_core validate <config>`, then `uv run tango_core run <config> --save-dir results/`.
4. For sweeps and optimizations, use [`applications/`](applications/README.md). Run a sweep with `--smoke` first. For an `opt_*` app, run a tiny `--n-max-gen`/`--pop-size` with a throwaway `--save-dir` first.
5. Report the LCOE together with the config and version that produced it (`uv run tango_core --version`).

## B. Changing TANGO

### Where each fact lives

| Fact | Owner |
|---|---|
| Agent rules, permissions, commit format | `.agent/rules.md`, `.agent/rules/` |
| Code rules (object == config, LockedState, schemas, docstrings) | `CONTRIBUTING.md` |
| Setup and first run | `README.md`, `docs/guides/` |
| How the code is built and runs | `src/tango_core/**/README.md`, `docs/architecture/`, `docs/runtime/` |
| API | Docstrings, rendered under `docs/reference/` |
| Changes per release | `CHANGELOG.md` |
| Open work | GitHub issues, `docs/tango_tasks.md` |
| Observations outside the task | `.agent/FINDINGS.md` |
| Changes not yet shown working in a real run | `.agent/DEFERRED_VERIFICATION.md` |

### How a change moves

1. Branch off `main`. Never commit to `main` or `develop`; a hook blocks it. Agents do not commit unless the person asks ([`commit-permissions.md`](.agent/rules/commit-permissions.md)).
2. Make one logical change, with a test that fails without it.
3. Run `just check` before handing back.
4. A behavior change updates the documents that describe it in the same change: the package README and the `docs/architecture/` or `docs/runtime/` page.
5. A documentation change passes `just docs-build`. Page and diagram rules are in [`docs/AGENTS.md`](docs/AGENTS.md).
6. Diagrams are generated: edit the script in `tools/diagrams/` (or `tools/readme_assets.py` for the banner), run `just diagrams`, and commit the script with the regenerated `.drawio.svg`. `just diagrams` needs the `drawio` command line from the draw.io desktop app; without it, a `.drawio.svg` can still be opened and saved in draw.io by hand.
7. Record anything noticed outside the task in `.agent/FINDINGS.md`; do not fix it in passing.

### Things that will bite you

1. `tests/regtest/` takes over an hour. CI runs only `tests/unit/`; the pre-push hook runs the fast subset (`not slow and not perf`), and `just test --all` runs everything before a release tag.
2. A hook regenerates `src/tango_core.hash` on every `src/tango_core/` change. The DVC stages in `applications/` depend on it.
3. Every shipped example sets `sim_config.injection_mode`, so every example runs `SystemBCIteration`. `SystemDirect` runs only when the key is absent.
4. The docs site is public and deploys only the public build (`mkdocs.yml`). Internal pages (task log, roadmap, archive) stay in the repository but must stay on the `exclude` list in `mkdocs.yml`; `mkdocs.internal.yml` adds them back for `just docs-internal --open`, the only place they are rendered. A page that names people, partners, or business plans goes on that list, not in the public nav.
5. Links in `src/tango_core/**/README.md` are absolute GitHub URLs, because the site includes those files from a different path.
6. A new or renamed config field, or a changed field docstring, changes the generated docs: run `just docs-gen` and commit the result, or the CI check `tools/gen_reference.py --check` fails. Likewise a change to a module contract's messages changes its published OpenAPI file: run `uv run python tools/gen_openapi.py` and commit the result, or the module SDK's `tests/test_openapi_files.py` fails.
7. Two type checkers gate `src/`: mypy strict and ty (`[tool.ty]` in `pyproject.toml`). A suppressed line needs both `# type: ignore[code]` and `# ty: ignore[rule]`, because each checker reports its own unused ignores. Both stay until ty has caught real errors and the team decides whether to drop mypy.
8. A plain `uv sync` installs `tango-core` with its dev group, which includes the RAFT module (`modules/raft`) without RAFT itself, and removes what it does not list, RAFT included: run `just setup-raft` (or `uv sync --group raft`) to keep RAFT. `uv sync --all-packages` adds the packages in `packages/` and their dependencies; `uv run` inside a package's folder installs that package. The workspace members share `uv.lock`, so a dependency of one changes the lock for all. `modules/revorc` is excluded from the workspace and keeps its own `uv.lock`; `uv run` inside its folder builds RevORC's environment, never TANGO's (`just test-revorc`, `just typecheck-revorc`).

### Definition of done

1. `just check` is green.
2. The documents that describe the changed code are updated.
3. `CHANGELOG.md` has an entry if users will notice the change.
4. The change has been run for real once, or is listed in `.agent/DEFERRED_VERIFICATION.md`.
5. The person has seen the result.
