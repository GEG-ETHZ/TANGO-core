# SPDX-FileCopyrightText: 2025 ETH Zurich
# SPDX-License-Identifier: Apache-2.0

"""tango_core — command-line entry point for tango simulations.

Usage examples
--------------
Run a simulation and save its results (``--save-dir`` or ``--no-save`` is
required)::

    tango_core run templates/hydro_sf_electric.yml --save-dir results/

Run with debug logging, saving nothing::

    tango_core run templates/hydro_sf_electric.yml --no-save --log-level DEBUG

Validate an input file without running::

    tango_core validate templates/hydro_sf_electric.yml

Print version::

    tango_core --version

Copy the bundled templates into a local directory to start from::

    tango_core init my_project
"""

from __future__ import annotations

import argparse
import importlib.resources
import logging
import shutil
import sys
import time
from pathlib import Path

from tango_core import __version__, phase_diagrams, results_export
from tango_core.core.errors import ConfigError, TangoError
from tango_core.external.in_process import DEFAULT_MODULE_LOG_LEVEL
from tango_core.external.module_log_levels import request_module_log_levels
from tango_core.external.module_servers import using_modules
from tango_core.external.modules_file import ModulesFile
from tango_core.workflows.workflow import Workflow
from tango_module_sdk.contract.envelope import LogLevel

_AVAILABLE_APPS = frozenset(
    {
        "demo_hydro_sf_electric",
        "demo_well_mesh_convergence",
        "opt_AGS_direct_heat",
        "opt_hydro_df_electric",
        "opt_hydro_sf_electric",
    },
)  # must track applications/'s subdirectories and pyproject.toml's
# [tool.hatch.build.targets.wheel.force-include] entries for them

_LICENSE_NOTICE = "Copyright 2025 ETH Zurich. Licensed under the Apache License, Version 2.0."


def add_modules_argument(parser: argparse.ArgumentParser) -> None:
    """Add ``--modules``, the modules file, to ``parser``."""
    parser.add_argument(
        "--modules",
        type=Path,
        default=None,
        metavar="MODULES_FILE",
        help=(
            "The modules file: per module the config uses, how it runs (in_process, start_server "
            "or running_server) and its template folder. A config with an external module needs "
            "it; servers TANGO starts stop when the run ends (see tango_core.external.modules_file)."
        ),
    )


def read_modules_file(path: Path | None) -> ModulesFile | None:
    """Return the modules file at ``path``, or ``None`` without one.

    Raises:
        ConfigError: The file cannot be read or is not a modules file.
    """
    return None if path is None else ModulesFile.from_file(path)


def _build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser with sub-commands.

    ``--log-level`` is accepted BOTH before and after the subcommand
    (``tango_core --log-level DEBUG run f.yml --no-save`` and
    ``tango_core run f.yml --no-save --log-level DEBUG`` both work). The
    top-level parser owns an INDEPENDENT copy with a real default
    (``"INFO"``) — NOT inherited via ``parents``, and NOT combined with
    ``set_defaults()`` — while each subparser gets a separate copy (via a
    shared parent parser) with ``default=argparse.SUPPRESS``, so it only
    overrides the top-level value when the user actually gives
    ``--log-level`` after the subcommand.

    Both pieces of that split matter, confirmed empirically: giving the
    subparser copy a real default (no ``SUPPRESS``) makes argparse
    re-apply IT unconditionally when dispatching to the subparser,
    silently discarding a top-level ``--log-level DEBUG`` back to
    ``"INFO"`` even though the user never touched ``--log-level`` after
    the subcommand. And making the TOP-level parser inherit the same
    ``SUPPRESS``-defaulted parent (instead of an independent, real-default
    copy) reproduces the exact same silent-discard bug the other
    direction — confirmed with an isolated repro, `argparse`'s subparser
    dispatch does not treat ``parents``-inherited actions the way a
    naive reading of ``SUPPRESS``'s docs would suggest.
    """
    log_level_parent = argparse.ArgumentParser(add_help=False)
    log_level_parent.add_argument(
        "--log-level",
        default=argparse.SUPPRESS,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help=("Logging verbosity.  Use DEBUG to see per-iteration convergence output. Default: INFO."),
    )

    parser = argparse.ArgumentParser(
        prog="tango_core",
        allow_abbrev=False,
        description=(
            "tango — next-generation TANGO simulation framework.\n"
            "Directed-graph geothermal simulation with Pydantic-validated inputs."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  tango_core run templates/hydro_sf_electric.yml --save-dir results/\n"
            "  tango_core run my_config.yml --no-save --log-level DEBUG\n"
            "  tango_core --log-level DEBUG run my_config.yml --no-save\n"
            "  tango_core validate my_config.yml\n"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"tango_core {__version__}\n\n{_LICENSE_NOTICE}",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help=("Logging verbosity.  Use DEBUG to see per-iteration convergence output. Default: %(default)s."),
    )

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    # ---- run ----
    run_p = sub.add_parser(
        "run",
        allow_abbrev=False,
        help="Run a tango simulation.",
        description=(
            "Load a tango YAML input file, build the component graph, "
            "and execute the simulation.  Logs a one-line summary per timestep."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[log_level_parent],
    )
    run_p.add_argument(
        "input_file",
        type=Path,
        metavar="INPUT_FILE",
        help=("Path to the tango YAML input file (e.g. templates/hydro_sf_electric.yml)."),
    )
    # Every run says where its results go, or that it writes none: a forgotten
    # --save-dir would otherwise lose them silently.
    save_group = run_p.add_mutually_exclusive_group(required=True)
    save_group.add_argument(
        "--save-dir",
        type=Path,
        default=None,
        metavar="DIR",
        help=(
            "Write results to DIR (created if needed): <name>.results.yml (full "
            "results -- every component's final config/state, reloadable "
            "with Workflow.from_file()), <name>.smry.csv (one row per "
            "timestep, one column per component's own scalar history "
            "field), <name>.econ.csv (one row, the economic component's "
            "final state -- omitted if the config has no economic: block; "
            "every CSV header ends in its unit, e.g. [K]), "
            "and <name>.phase_<fluid>.html per working fluid (interactive "
            "P-h phase diagram with a time slider -- omitted if the config "
            "has no GraphSurface surface component). A RAFT subsurface also "
            "keeps its own output (VTKs at its template's output_vtk, flow "
            "logs) in <name>.raft/. "
            "Either this or --no-save is required."
        ),
    )
    save_group.add_argument(
        "--no-save",
        action="store_true",
        help="Write nothing to disk (tests, quick checks). Either this or --save-dir is required.",
    )
    add_modules_argument(run_p)
    run_p.add_argument(
        "--module-log-level",
        action="append",
        type=module_log_level_argument,
        default=[],
        metavar="MODULE=LEVEL",
        help=(
            "How much the module MODULE logs, apart from --log-level: one of "
            f"{', '.join(level.value for level in LogLevel)}, e.g. raft=DEBUG for all of RAFT's "
            "output. MODULE is an installed module or one the modules file names. Repeat for each "
            "module. It holds in tango's process and on a module's server. "
            f"Default: {DEFAULT_MODULE_LOG_LEVEL.value} in process, the server's own level on a server."
        ),
    )
    run_p.add_argument(
        "--phase-diagram-config",
        default=None,
        metavar="CONFIG",
        help=(
            "Reference lines drawn on the phase diagrams written by --save-dir: "
            "a YAML/JSON file path, or the same as an inline string. Keys "
            "(each a count, spread over the plotted states, or a list of "
            "values): isotherm_temperatures_kelvin, "
            "isentrope_entropies_kj_per_kg_kelvin, "
            "isochore_densities_kg_per_m3, qualities; optional "
            "fluids.<name> overrides per working fluid. Defaults: 5 "
            "isotherms/isentropes/isochores, qualities [0.2, 0.4, 0.6, 0.8]. "
            "Example: '{isotherm_temperatures_kelvin: [350, 450], qualities: 3}'."
        ),
    )
    # ---- validate ----
    val_p = sub.add_parser(
        "validate",
        allow_abbrev=False,
        help="Validate a tango input file without running the simulation.",
        description=(
            "Parse and validate the YAML input file: check that all required "
            "fields are present, all component types are registered, and all "
            "Pydantic specs are satisfied.  Does not execute any physics."
        ),
        parents=[log_level_parent],
    )
    val_p.add_argument(
        "input_file",
        type=Path,
        metavar="INPUT_FILE",
        help="Path to the tango YAML input file to validate.",
    )
    add_modules_argument(val_p)

    # ---- init ----
    init_p = sub.add_parser(
        "init",
        allow_abbrev=False,
        help="Copy the bundled templates, module files and applications into a local directory.",
        description=(
            "Copy tango's bundled templates/, the RAFT example's module files "
            "(modules/: the modules file and RAFT's template and mesh) and every "
            "applications/ pipeline into DEST (created if needed) as a starting point for "
            "your own analysis. Anything that already exists under DEST is "
            "left as-is (not overwritten, not an error), so re-running init "
            "is always safe -- e.g. to pull down applications/ after an "
            "earlier init only fetched templates/. Pass --app one or "
            "more times to copy only specific applications/ instead of all "
            "of them, or --no-apps to skip applications/ entirely."
        ),
        parents=[log_level_parent],
    )
    init_p.add_argument(
        "dest",
        type=Path,
        nargs="?",
        default=Path(),
        metavar="DEST",
        help="Directory to copy templates/ and applications/ into. Default: current directory.",
    )
    init_p.add_argument(
        "--app",
        action="append",
        choices=sorted(_AVAILABLE_APPS),
        dest="apps",
        metavar="APP",
        help="Copy only DEST/applications/APP instead of every application. "
        "Repeatable. See --list-apps for the available names, or "
        "applications/README.md in the repository for what each one does.",
    )
    init_p.add_argument(
        "--no-apps",
        action="store_true",
        help="Copy only templates/ and modules/, skipping applications/ entirely.",
    )
    init_p.add_argument(
        "--list-apps",
        action="store_true",
        help="Print the available --app names and exit, without copying anything.",
    )

    return parser


def module_log_level_argument(text: str) -> tuple[str, LogLevel]:
    """Return the module name and level of a ``--module-log-level`` value, ``MODULE=LEVEL``.

    Raises:
        argparse.ArgumentTypeError: ``text`` is not a name, ``=`` and a level.
    """
    name, separator, level = text.partition("=")
    levels = [member.value for member in LogLevel]
    if not separator or not name or level.upper() not in levels:
        raise argparse.ArgumentTypeError(f"expected MODULE=LEVEL with LEVEL one of {levels}, got {text!r}")
    return name, LogLevel(level.upper())


def _configure_logging(level: str) -> None:
    """Configure root logger and third-party loggers with a timestamped format."""
    numeric_level = getattr(logging, level.upper())
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stdout,
    )
    # TESPy manages its own logger ("TESPyLogger") with a hardcoded level; sync it.
    logging.getLogger("TESPyLogger").setLevel(numeric_level)


def _cmd_run(args: argparse.Namespace, log_level: str) -> int:
    """Execute the ``run`` sub-command.

    Returns:
        Exit code: 0 on success, non-zero on error.

    """
    _configure_logging(log_level)

    logger = logging.getLogger(__name__)
    logger.info(
        "tango_core %s",
        __version__,
    )
    logger.info("Input: %s", args.input_file)

    phase_config = None
    if args.phase_diagram_config is not None:
        try:
            phase_config = phase_diagrams.load_phase_diagram_config(args.phase_diagram_config)
        except ConfigError as exc:
            logger.error("Phase diagram config error: %s", exc)
            return 1

    try:
        modules = read_modules_file(args.modules)
        request_module_log_levels(
            dict(args.module_log_level),
            in_modules_file=() if modules is None else modules.root.keys(),
        )
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 1
    with using_modules(modules):
        return _run_workflow(args, phase_config)


def _run_workflow(args: argparse.Namespace, phase_config: phase_diagrams.PhaseDiagramConfig | None) -> int:
    """Build, run and save the workflow of ``args.input_file``, with the run's modules in force.

    Returns:
        Exit code: 0 on success, 1 on a configuration error, 2 on a simulation error.
    """
    logger = logging.getLogger(__name__)
    try:
        wf = Workflow.from_file(args.input_file)
    except ConfigError as exc:
        logger.error("Configuration error: %s", exc)
        return 1

    external_dirs = (
        results_export.keep_external_outputs(wf, args.save_dir, args.input_file.stem)
        if args.save_dir is not None
        else []
    )

    t_start = time.time()
    try:
        wf.run()
    except TangoError as exc:
        logger.error("Simulation error: %s", exc)
        return 2

    elapsed = time.time() - t_start
    print(f"Simulation finished normally. Elapsed time: {elapsed:.3g} seconds.")

    if args.save_dir is not None:
        written = results_export.write_results(wf, args.save_dir, args.input_file.stem)
        written += phase_diagrams.write_phase_diagrams(wf, args.save_dir, args.input_file.stem, phase_config)
        written += [directory for directory in external_dirs if directory.is_dir()]
        for path in written:
            print(f"Wrote: {path}")

    return 0


def _cmd_validate(args: argparse.Namespace, log_level: str) -> int:
    """Execute the ``validate`` sub-command.

    Returns:
        Exit code: 0 if valid, 1 if invalid.

    """
    _configure_logging(log_level)
    logger = logging.getLogger(__name__)
    logger.info("Validating: %s", args.input_file)

    try:
        with using_modules(read_modules_file(args.modules)):
            Workflow.from_file(args.input_file)
        logger.info("OK — input file is valid.")
        return 0
    except (ConfigError, Exception) as exc:
        logger.error("Validation failed: %s", exc)
        return 1


def _cmd_init(args: argparse.Namespace, log_level: str) -> int:
    """Execute the ``init`` sub-command.

    Returns:
        Exit code: 0 on success, 1 if the destination already exists.

    """
    _configure_logging(log_level)
    logger = logging.getLogger(__name__)

    if args.list_apps:
        for app in sorted(_AVAILABLE_APPS):
            print(app)
        return 0

    # No --app given at all -> copy every application (the common case: get
    # a fully working project in one shot). --app one-or-more times narrows
    # that to just the named apps. --no-apps skips applications/ entirely.
    # These three are mutually exclusive by construction (argparse's
    # choices= already rejects unknown --app values; --no-apps + --app
    # together is nonsensical but harmless -- --no-apps just wins below).
    explicit_apps = args.apps is not None
    apps: list[str] = [] if args.no_apps else (args.apps if explicit_apps else sorted(_AVAILABLE_APPS))

    templates_dest = args.dest / "templates"
    app_targets = [args.dest / "applications" / app for app in apps]

    # Only abort on an existing target when the user named that app
    # explicitly -- an explicit ask that can't be honored without
    # overwriting is worth stopping for. In the default "copy everything"
    # case, an already-existing app is just something to leave alone (see
    # the per-app skip below), same treatment as templates/.
    if explicit_apps:
        for target in app_targets:
            if target.exists():
                logger.error("%s already exists -- remove it or choose a different DEST.", target)
                return 1

    copy_shipped(("templates",), templates_dest)
    copy_shipped(("modules",), args.dest / "modules")
    for app, app_dest in zip(apps, app_targets, strict=True):
        copy_shipped(("applications", app), app_dest)

    print(f"tango_core run {templates_dest / 'hydro_sf_electric.yml'} --save-dir results/")
    print(
        "With RAFT and the RAFT module installed, from DEST: "
        "tango_core run templates/AGS_ORC_electric_raft.yml --save-dir results/ --modules modules/modules.yml",
    )
    return 0


def copy_shipped(parts: tuple[str, ...], dest: Path) -> None:
    """Copy the folder the package ships at ``tango_core/<parts>`` to ``dest``, unless ``dest`` exists."""
    logger = logging.getLogger(__name__)
    if dest.exists():
        logger.info("%s already exists -- leaving it as-is.", dest)
        return
    # NOT importlib.resources.files("tango_core.templates") -- templates/
    # has no __init__.py, so Python treats it as an implicit namespace package,
    # and importlib.resources.as_file() cannot materialize a namespace
    # package's MultiplexedPath as a directory (tries to read it as a single
    # file's bytes, raising FileNotFoundError). Resolving it as a subdirectory
    # of the real tango package (which has __init__.py) avoids that path; the
    # same holds for modules/ and each applications/<app>.
    src = importlib.resources.files("tango_core").joinpath(*parts)
    with importlib.resources.as_file(src) as src_path:
        shutil.copytree(src_path, dest)
    logger.info("Copied %s to %s", "/".join(parts), dest)


def main() -> None:
    """Entry point registered as ``tango_core`` in pyproject.toml."""
    parser = _build_parser()
    args = parser.parse_args()

    # Global log level (may be overridden per sub-command)
    global_level: str = args.log_level

    if args.command == "run":
        sys.exit(_cmd_run(args, global_level))
    elif args.command == "validate":
        sys.exit(_cmd_validate(args, global_level))
    elif args.command == "init":
        sys.exit(_cmd_init(args, global_level))
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
