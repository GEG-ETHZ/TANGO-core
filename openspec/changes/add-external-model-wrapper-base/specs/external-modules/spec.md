# Spec Delta

## Purpose

States how a scenario names an external module, how tango-core finds an installed module, and how a module runs, in tango-core's process or on a server.

## ADDED Requirements

### Requirement: A scenario names a module and its template only

A `grouped_subsurface` component with variant `external` SHALL name its module by the name the module's package registers (`module`) and a file in the module's template folder (`template`), given relative to that folder and inside it. It SHALL NOT say how the module runs.

#### Scenario: Template outside the module's folder

- **WHEN** a scenario's `template` is an absolute path or climbs out of the folder with `..`
- **THEN** building the workflow raises `ConfigError` naming `template`

#### Scenario: How the module runs in the scenario

- **WHEN** a scenario's external loop gives a server URL or a connection mode
- **THEN** building the workflow raises `ConfigError` naming the field that does not belong there

### Requirement: Modules are found by their registered name

tango-core SHALL find a module through the `tango.modules` entry-point group, by the name its package registers, and SHALL check that the module speaks the contract the config's component expects before anything is built. A name no installed package registers, a name two packages register, an entry point that names no module entry, and a module of another contract SHALL each raise `ConfigError`.

#### Scenario: Unknown name

- **WHEN** a scenario names a module no installed package registers
- **THEN** building the workflow raises `ConfigError` listing the installed modules

#### Scenario: Module of another contract

- **WHEN** a scenario plugs a surface-plant module into a subsurface loop
- **THEN** `ConfigError` names both contracts

### Requirement: The modules file says how each module runs

The modules file SHALL give, for each module name, one way to run: `in_process` with its template folder, `start_server` with its template folder, command and port, or `running_server` with its URL. A file that cannot be read, or that does not say this for every entry, SHALL raise `ConfigError`.

#### Scenario: One way to run each module

- **WHEN** a modules file gives one module `in_process`, one `start_server` and one `running_server`, each with what it needs
- **THEN** it is read with each module's way to run and settings

### Requirement: An external module needs a modules file

`tango_core run` and `tango_core validate` SHALL take the modules file as `--modules`. Building a workflow with an external module SHALL raise `ConfigError` naming `--modules` when no modules file is given, and naming the module when the file does not.

#### Scenario: No modules file

- **WHEN** a workflow with an external module is built without a modules file
- **THEN** it fails with a `ConfigError` naming `--modules`

### Requirement: Both ways of running reach the module through the same port

A module run in process SHALL be reached through its contract's in-process adapter, and a module on a server through the REST client of `tango-universal-connector`. Both SHALL implement the same port, so the wrapper does not depend on how the module runs. Reaching a module on a server without the connector installed SHALL raise `ConfigError`.

#### Scenario: Connector missing

- **WHEN** a module is to be reached on a server and `tango_universal_connector` cannot be imported
- **THEN** `ConfigError` says that the package is needed

### Requirement: A server TANGO starts runs for the run only

For a `start_server` module, tango-core SHALL start the module's command on this machine with `{template_dir}` and `{port}` replaced, wait until its info route answers, share it between the components that use the module, and stop it when the run ends. A port already in use, and a server that stops before it answers, SHALL raise `ConfigError`, the latter with the end of the server's log. A `running_server` SHALL be used and left running.

#### Scenario: Server started for a run

- **WHEN** a run uses a `start_server` module
- **THEN** its server answers during the run and is stopped after it

#### Scenario: Server already running

- **WHEN** a run uses a `running_server` module
- **THEN** the server is still running after the run

### Requirement: Each module logs at its own level

`tango_core run --module-log-level MODULE=LEVEL` SHALL set how much the named module logs, apart from tango-core's own level, for each call in tango-core's process and for each call of the session on a module's server. A module tango-core was not asked about SHALL log at `WARNING` in tango-core's process, and at its server's own level on a server. A name that is neither an installed module nor one the modules file names SHALL raise `ConfigError`.

#### Scenario: A level for one module

- **WHEN** a module in tango-core's process is asked to log at `DEBUG`
- **THEN** it logs at `DEBUG` during each call, and at its previous level after it

#### Scenario: A level for a module only on a server

- **WHEN** the modules file runs a module on a server, and that module is not installed in tango-core's environment
- **THEN** a level asked for it is accepted and sent with the session tango-core opens

#### Scenario: A level for a module nobody knows

- **WHEN** a level is asked for a name that no installed module and no module in the modules file has
- **THEN** tango-core raises `ConfigError` naming the modules it knows

### Requirement: A model on a server keeps its own files there

When a loop module runs on a server, the results export SHALL save none of the model's own output files and SHALL log that they stay on the server.

#### Scenario: A loop module on a server

- **WHEN** a run with a loop module on a server saves its results
- **THEN** no `<stem>.<output_name>/` folder is written, and a warning names the server

### Requirement: tango-core ships no module

tango-core SHALL contain no module, no module's template and no scenario that needs a module. Each module SHALL live in its own package and repository; the URSON module, formerly RAFT's, is in URSON's repository. tango-core's own tests SHALL run on stand-in modules registered by the tests.

#### Scenario: A fresh directory after init

- **WHEN** `tango_core init` runs in an empty directory
- **THEN** it copies `templates/` and `applications/`, and no `modules/` folder

#### Scenario: Tests without a module installed

- **WHEN** tango-core's tests run in an environment with no module package installed
- **THEN** every test of the external variant runs on the stand-in modules of `tests/stand_in_modules.py`
