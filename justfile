set windows-shell := ["powershell.exe", "-NoLogo", "-Command"]

# One-time (idempotent) setup after cloning: install deps, approve .envrc (macOS/Linux), and install git hooks
setup: _setup-direnv && _setup-raft-hint _setup-openspec
    uv sync
    uv run prek install --hook-type pre-commit --hook-type pre-push --hook-type post-checkout --overwrite

# Add the optional RAFT subsurface simulator (needed only for `grouped_subsurface` variant `raft`),
# and keep it installed across direnv's exact `uv sync` via the git-ignored .envrc.local.
# GEG-ETHZ/RAFT is private for now: this needs GitHub read access to it (see README).
[unix]
setup-raft:
    uv sync --group raft
    grep -qs 'TANGO_UV_SYNC_ARGS' .envrc.local || echo 'export TANGO_UV_SYNC_ARGS="--group raft"' >> .envrc.local
    command -v direnv >/dev/null 2>&1 && direnv allow . || true

[windows]
setup-raft:
    uv sync --group raft

[unix]
_setup-raft-hint:
    @grep -qs 'TANGO_UV_SYNC_ARGS' .envrc.local || echo "For the optional RAFT simulator, also run 'just setup-raft' (once per clone or worktree)."

[windows]
_setup-raft-hint:
    @echo "For the optional RAFT simulator, also run 'just setup-raft'."

# Install the OpenSpec skills for Claude Code into this clone (.claude/skills and
# .agents/skills, both git-ignored), once the repository has an openspec/ folder.
# Safe to rerun: an existing openspec/ folder and its config.yaml are left as they are.
[unix]
_setup-openspec:
    #!/usr/bin/env sh
    [ -d openspec ] || exit 0
    if ! command -v openspec >/dev/null 2>&1; then
        echo ""
        echo "Note: openspec not found (optional, for OpenSpec change proposals with Claude Code)."
        echo "  Install: brew install openspec  (or: npm install -g @fission-ai/openspec)"
        echo "  Then rerun 'just setup'."
        echo ""
        exit 0
    fi
    if ! out=$(OPENSPEC_TELEMETRY=0 openspec init --tools claude --no-animation . 2>&1); then
        echo "Warning: 'openspec init' failed, so the OpenSpec skills were not installed:"
        echo "$out"
        exit 0
    fi
    echo "OpenSpec skills for Claude Code are in .claude/skills (git-ignored)."

[windows]
_setup-openspec:
    @if ((Test-Path openspec) -and (Get-Command openspec -ErrorAction SilentlyContinue)) { $env:OPENSPEC_TELEMETRY = "0"; openspec init --tools claude --no-animation . | Out-Null; echo "OpenSpec skills for Claude Code are in .claude/skills (git-ignored)." } elseif (Test-Path openspec) { echo "Note: openspec not found (optional). Install it with 'npm install -g @fission-ai/openspec', then rerun 'just setup'." }

[unix]
_setup-direnv:
    #!/usr/bin/env sh
    if ! command -v direnv >/dev/null 2>&1; then
        echo ""
        echo "Note: direnv not found (optional — install it for automatic environment activation on cd)."
        echo "  macOS:  brew install direnv"
        echo "  Linux:  sudo apt install direnv"
        echo "  Then add the shell hook: https://direnv.net/docs/hook.html"
        echo ""
    else
        grep -q 'direnv hook' ~/.zshrc 2>/dev/null || grep -q 'direnv hook' ~/.bashrc 2>/dev/null || {
            echo ""
            echo "Note: direnv is installed but not hooked into your shell."
            echo "Add one of the following (as appropriate) to your shell rc file and restart your shell:"
            echo "  ~/.zshrc:   eval \"\$(direnv hook zsh)\""
            echo "  ~/.bashrc:  eval \"\$(direnv hook bash)\""
            echo "  See: https://direnv.net/docs/hook.html"
            echo ""
        }
        direnv allow . || {
            echo ""
            echo "Warning: 'direnv allow .' failed — run it manually after checking your .envrc."
            echo ""
        }
    fi

[windows]
_setup-direnv:
    @echo "Note: direnv is not available on Windows — skipping."

# Format Python code with ruff
fmt:
    uv run ruff format .

# Lint Python code with ruff
lint:
    uv run ruff check .

# Type-check tango (legacy old-tango package removed; tests/ isn't clean enough for mypy yet)
typecheck:
    # TODO: expand to `uv run mypy .` once tests/ are clean
    uv run mypy src/tango_core/

# Type-check tango with ty, alongside mypy (config: [tool.ty] in pyproject.toml)
typecheck-ty:
    uv run ty check src/

# Run test suite. No args/--fast: fast subset (matches pre-push). --perf: perf tests only. --all: everything.
test *args:
    #!/usr/bin/env bash
    # -u: an unset variable is an error instead of an empty string.
    # -o pipefail: a pipeline fails if any command in it fails, not just the last.
    # No -e: pytest's exit status is captured below and reported, not aborted on.
    set -uo pipefail
    # For anything else, pass your own -m straight through, e.g.
    # `just test -m "perf"` or `just test -m "slow"`.
    args="{{args}}"
    # -X warn_default_encoding: fail on a text file opened without an encoding
    # (see pytest.ini's filterwarnings).
    pytest=(uv run python -X warn_default_encoding -m pytest)
    if [[ "$args" == *"--all"* ]]; then
        args="${args/--all/}"
        "${pytest[@]}" -v $args
    elif [[ "$args" == *"--templates"* ]]; then
        # Full-length regression coverage for every templates/*.yml
        # (see tests/regtest/test_templates.py's own module docstring
        # and CONTRIBUTING.md's "Every templates/ YAML is
        # regression-tested" Commandment) -- already included in --all
        # above (no -m filter there), this is just a fast, direct way to
        # run only this slice without the rest of the suite.
        args="${args/--templates/}"
        "${pytest[@]}" -v tests/regtest/test_templates.py tests/regtest/test_lcoe_regression.py $args
    elif [[ "$args" == *"--perf"* ]]; then
        args="${args/--perf/}"
        "${pytest[@]}" -v -m "perf" $args
    else
        args="${args/--fast/}"
        "${pytest[@]}" -v -m "not perf and not slow" $args
    fi
    status=$?
    # pytest's own arg parser is the only thing that can validate free-form
    # pytest flags (-m/-k/-x/file paths/...) — exit 4 is specifically its
    # USAGE_ERROR code (a bad/unrecognized flag, as opposed to a real test
    # failure = 1), so only THIS case gets an extra line pointing back at
    # `just test`, not every failure.
    if [ "$status" -eq 4 ]; then
        echo "" >&2
        echo "just test: pytest rejected an argument above (usage error) — check for a typo of --all/--templates/--perf/--fast, or an invalid pytest flag." >&2
    fi
    exit "$status"

# Update src/tango_core.hash from what's staged under src/tango_core/, and stage it, so the next commit passes the hash hook first time
hash-src:
    uv run python tools/hash_tango.py --stage

# TANGO's module SDK, packages/tango-module-sdk/ (experimental): what a module's server installs, without
# tango-core. A workspace package with its own dependencies, which `uv run` there installs. fmt and lint above cover it.

# Type-check the module SDK: mypy strict on its sources and tests, ty on its sources
typecheck-sdk:
    cd packages/tango-module-sdk && uv run mypy
    uv run --package tango-module-sdk ty check packages/tango-module-sdk/src/

# Run the module SDK's tests
test-sdk:
    cd packages/tango-module-sdk && uv run python -X warn_default_encoding -m pytest

# The universal connector, packages/tango-universal-connector/ (experimental): TANGO's side, built on the
# module SDK. A workspace package with its own dependencies, which `uv run` there installs. fmt and lint above cover it.

# Type-check the universal connector: mypy strict on its sources, tests and demo, ty on its sources
typecheck-connector:
    cd packages/tango-universal-connector && uv run mypy
    uv run --package tango-universal-connector ty check packages/tango-universal-connector/src/

# Run the universal connector's tests, which include TANGO-core's backend-contract and lifecycle tests over HTTP
test-connector:
    cd packages/tango-universal-connector && uv run python -X warn_default_encoding -m pytest

# Run TANGO's RAFT example with RAFT in process and over HTTP, and compare the results (real RAFT, ~9 min)
demo-connector years="3":
    cd packages/tango-universal-connector && uv run --group raft python demo/run_raft_demo.py --years {{years}}

# The RAFT module, modules/raft/ (experimental): RAFT behind the subsurface-loop contract. A workspace member,
# so it runs in TANGO's environment (in process) and the dev group installs it, without RAFT itself.

# Type-check the RAFT module: mypy strict on its sources and tests, ty on its sources
typecheck-raft-module:
    cd modules/raft && uv run mypy
    uv run --package tango-raft-module ty check modules/raft/src/

# Run the RAFT module's tests, on TANGO's fake RAFT
test-raft-module:
    cd modules/raft && uv run python -X warn_default_encoding -m pytest

# The RevORC module, modules/revorc/ (experimental): its own uv project with RevORC's pinned versions, outside
# the workspace, so `uv run` there builds RevORC's environment, not TANGO's. fmt and lint above cover it.

# Type-check the RevORC module (mypy strict on its sources and tests) in RevORC's environment
typecheck-revorc:
    cd modules/revorc && uv run mypy

# Run the RevORC module's tests against RevORC itself, in RevORC's environment
test-revorc:
    cd modules/revorc && uv run python -X warn_default_encoding -m pytest

# Evaluate a representative year (288 hours) with RevORC in its process and over HTTP from TANGO's, and compare
demo-revorc repeats="5":
    cd modules/revorc && uv sync --locked
    cd packages/tango-universal-connector && uv run python demo/run_revorc_demo.py --repeats {{repeats}}

# Run all quality checks in CI order: format → lint → typecheck (mypy, ty) → test, then the module SDK's, the universal connector's and the RAFT module's
check: fmt lint typecheck typecheck-ty test typecheck-sdk test-sdk typecheck-connector test-connector typecheck-raft-module test-raft-module

# The gitleaks hook only checks each commit's staged changes; run this to scan the whole history, e.g. before pushing rewritten history.
# prek builds the gitleaks version pinned in .pre-commit-config.yaml, so nothing else needs installing.
# Scan the whole git history (every branch and tag) for secrets
leaks:
    uv run prek run --hook-stage manual gitleaks-history

# Runs configs one at a time; pass names to run only those: `just phase-diagrams CO2_EGS_electric hydro_sf_electric`.
# Write each template's P-h phase diagrams (plus full results) to scratch_output/<config>/
[unix]
phase-diagrams *configs:
    #!/usr/bin/env sh
    # -u: an unset variable is an error instead of an empty string.
    # No -e: a config that fails is recorded and the loop moves on; failures
    # are reported together at the end.
    set -u
    if [ -n "{{configs}}" ]; then set -- {{configs}}; else set -- $(ls templates/*.yml | xargs -n1 basename); fi
    failed=""
    for c in "$@"; do
        c="${c%.yml}"; out="scratch_output/$c"
        rm -rf "$out"; mkdir -p "$out"
        echo "== $c"
        if uv run tango_core run --save-dir "$out" "templates/$c.yml" > "$out/run.log" 2>&1; then
            ls "$out"/*.phase_*.html 2>/dev/null | sed 's/^/   /'
        else
            echo "   FAILED -- see $out/run.log"; failed="$failed $c"
        fi
    done
    if [ -n "$failed" ]; then echo "Failed:$failed"; exit 1; fi

[windows]
phase-diagrams *configs:
    $names = if ("{{configs}}") { "{{configs}}".Split(" ", [StringSplitOptions]::RemoveEmptyEntries) } else { Get-ChildItem templates/*.yml | ForEach-Object { $_.BaseName } }; $failed = @(); foreach ($c in $names) { $c = $c -replace '\.yml$', ''; $out = "scratch_output/$c"; Remove-Item -Recurse -Force $out -ErrorAction SilentlyContinue; New-Item -ItemType Directory -Path $out | Out-Null; Write-Output "== $c"; uv run tango_core run --save-dir $out "templates/$c.yml" *> "$out/run.log"; if ($LASTEXITCODE -eq 0) { Get-ChildItem "$out/*.phase_*.html" | ForEach-Object { "   $($_.FullName)" } } else { Write-Output "   FAILED -- see $out/run.log"; $failed += $c } }; if ($failed.Count -gt 0) { Write-Output "Failed: $($failed -join ' ')"; exit 1 }

# Needs the draw.io desktop app (its CLI does the export): /Applications/draw.io.app on macOS, or
# `drawio` on PATH on Linux (headless Linux also needs xvfb-run). Fonts aren't embedded, which keeps
# each SVG ~40 KB instead of ~500 KB; viewers fall back to their default sans-serif.
# Writes the README banner (docs/assets/) and the editable diagrams (docs/diagrams/*.drawio.svg), then
# exports every docs/diagrams/src/*.drawio to docs/diagrams/<name>.svg.
# Regenerate the README banner and every diagram under docs/diagrams/; needs the drawio CLI
[unix]
diagrams:
    #!/usr/bin/env sh
    set -eu
    uv run python tools/readme_assets.py
    uv run python tools/diagrams/build.py
    if [ -x /Applications/draw.io.app/Contents/MacOS/draw.io ]; then
        drawio=/Applications/draw.io.app/Contents/MacOS/draw.io
    elif command -v drawio >/dev/null 2>&1; then
        drawio=drawio
    else
        echo "draw.io not found: install the draw.io desktop app (https://github.com/jgraph/drawio-desktop/releases)"; exit 1
    fi
    for src in docs/diagrams/src/*.drawio; do
        out="docs/diagrams/$(basename "$src" .drawio).svg"
        "$drawio" --export --format svg --embed-svg-fonts false --border 10 --output "$out" "$src" >/dev/null 2>&1 || { echo "export failed: $src"; exit 1; }
        echo "$src -> $out"
    done

# templates/*.yml regression coverage lives in `just test --all` (see CONTRIBUTING.md's
# "Every templates/ YAML is regression-tested" Commandment), not duplicated here.
# Smoke-test every script in applications/
[unix]
apps:
    #!/usr/bin/env sh
    # -e: stop at the first command that fails.
    # -u: an unset variable is an error instead of an empty string.
    set -eu
    uv run python applications/demo_hydro_sf_electric/demo_hydro_sf_electric.py
    uv run python applications/demo_well_mesh_convergence/demo_well_mesh_convergence.py
    # Every opt_* app: --smoke runs a 2-generation, population-6 search over
    # ±1% around the template's design point (OptApp.smoke_bounds), plus
    # the app's own relaxations (see tango_core.pymoo_api.OptApp.smoke_args), into
    # a throwaway --save-dir, never outputs/. --no-plot then --plot-only
    # exercises the two-stage optimize/plot DVC split. Not tied to --slow: the
    # full-size runs are `just slurm` / `dvc repro`. Apps under
    # applications/_on_hold/ are skipped (see applications/README.md).
    for app in applications/opt_*/; do \
        name=$(basename "$app"); script="$app$name.py"; \
        grep -q "APP = OptApp(" "$script" 2>/dev/null || continue; \
        echo "== $name"; tmp=$(mktemp -d); \
        uv run python "$script" --smoke --save-dir "$tmp" --log-level ERROR --no-plot --quiet && \
        uv run python "$script" --save-dir "$tmp" --log-level ERROR --plot-only || exit 1; \
    done

# Runs sbatch on each app's *_job.sh from its own directory (the job scripts find the repo through
# $SLURM_SUBMIT_DIR), after checking every name. See `just slurm --help` for the full usage.
# Submit full-size Euler (SLURM) runs, one job at a time (`just slurm --help` for options)
[unix]
slurm *args:
    #!/usr/bin/env sh
    # -e: stop at the first command that fails, so nothing is submitted after an error.
    # -u: an unset variable is an error instead of an empty string.
    set -eu
    parallel=""
    apps=""
    for arg in {{args}}; do
        case "$arg" in
            -h|--help)
                echo "Usage: just slurm [--parallel] [--list] [app ...]"
                echo ""
                echo "Submit full-size Euler (SLURM) runs: sbatch each app's applications/<app>/<app>_job.sh"
                echo "from its own directory. Every name is checked before anything is submitted."
                echo ""
                echo "  app ...     apps to submit, e.g. opt_AGS_ORC_electric opt_hydro_sf_electric"
                echo "              (default: every app under applications/ that has a *_job.sh)"
                echo "  --list      print the apps that have a job script (the default set), then exit"
                echo "  --parallel  submit all jobs to run at the same time. Default: one at a time, each"
                echo "              starting when the previous one ends, whether it succeeded or not"
                echo "              (--dependency=afterany), since each job already uses its whole"
                echo "              48-core allocation"
                echo ""
                echo "Refuses to submit if the uv environment is out of date (compute nodes have no"
                echo "internet, so jobs can't sync it); run \`just setup\` first in that case."
                echo ""
                echo "Also refuses if any requested app already has a job queued or running (squeue lists"
                echo "tango_<app>): two jobs for one app share this checkout and collide on DVC's locks."
                exit 0 ;;
            --list) for f in applications/*/*_job.sh; do basename "$(dirname "$f")"; done; exit 0 ;;
            --parallel) parallel=1 ;;
            -*) echo "unknown option: $arg (see just slurm --help)"; exit 1 ;;
            *) apps="$apps $arg" ;;
        esac
    done
    command -v sbatch >/dev/null || { echo "sbatch not found -- run this on Euler"; exit 1; }
    # Compute nodes have no internet, so jobs can't install or rebuild anything
    # (e.g. after a `git pull` that changed pyproject.toml); catch that here,
    # before queueing jobs that would each fail the same way.
    # --inexact: optional groups such as `raft` (from `just setup-raft`) are
    # installed on purpose, so extra packages must not count as out of date.
    uv sync --check --offline --inexact >/dev/null 2>&1 || { echo "The uv environment is out of date: run \`just setup\` (or \`uv sync\`) first, then resubmit."; exit 1; }
    if [ -n "$apps" ]; then set -- $apps; else set -- $(ls applications/*/*_job.sh | xargs -n1 dirname | xargs -n1 basename); fi
    for a in "$@"; do
        a="${a%/}"; a="${a##*/}"
        [ -f "applications/$a/${a}_job.sh" ] || { echo "no job script: applications/$a/${a}_job.sh"; exit 1; }
    done
    # Two jobs for the same app in this one checkout collide on DVC's locks
    # (each job runs `dvc repro` here), so a second submission while the first
    # is still queued or running fails both. Job names are tango_<app> (see
    # each *_job.sh's --job-name).
    # Captured on its own: in a pipeline, a failing squeue would read as an empty queue.
    jobs=$(squeue -h -u "$USER" -o %j) || { echo "squeue failed, so queued jobs can't be checked. Nothing submitted."; exit 1; }
    queued=" $(printf '%s\n' "$jobs" | tr '\n' ' ') "
    busy=""
    for a in "$@"; do
        a="${a%/}"; a="${a##*/}"
        case "$queued" in *" tango_$a "*) busy="$busy $a" ;; esac
    done
    if [ -n "$busy" ]; then
        echo "Already queued or running (squeue -u $USER):$busy"
        echo "Nothing submitted. Wait for those jobs, or scancel them, then resubmit."
        exit 1
    fi
    prev=""
    for a in "$@"; do
        a="${a%/}"; a="${a##*/}"
        if [ -z "$parallel" ] && [ -n "$prev" ]; then dep="--dependency=afterany:$prev"; else dep=""; fi
        job=$(cd "applications/$a" && sbatch --parsable $dep "${a}_job.sh")
        job="${job%%;*}"
        printf '%-36s job %s%s\n' "$a" "$job" "${dep:+ (after $prev)}"
        prev="$job"
    done

# Run on your laptop, from the checkout to sync into. Euler host and repo default to `euler` and
# ~/tango-core; override with TANGO_EULER_HOST / TANGO_EULER_DIR. See `just slurm-fetch --help`.
# Copy finished Euler results (outputs, logs, dvc.lock, DVC cache) back here (`just slurm-fetch --help` for options)
[unix]
slurm-fetch *args:
    #!/usr/bin/env sh
    # -e: stop at the first command that fails. -u: an unset variable is an error.
    set -eu
    host="${TANGO_EULER_HOST:-euler}"
    remote="${TANGO_EULER_DIR:-tango-core}"
    dry=""
    push=""
    all=""
    apps=""
    for arg in {{args}}; do
        case "$arg" in
            -h|--help)
                echo "Usage: just slurm-fetch [--dry-run] [--push] [--list] (--all | app ...)"
                echo ""
                echo "Copy each app's outputs/, job logs (*.out/*.err), and dvc.lock from the Euler checkout"
                echo "($host:$remote) into this checkout, then Euler's DVC cache, which \`dvc push\` needs."
                echo "Each app's files are mirrored (--delete), so a file removed on Euler is removed here."
                echo "The DVC cache is only added to, never pruned."
                echo ""
                echo "  app ...     apps to fetch"
                echo "  --all       fetch every app under applications/ that has a *_job.sh, skipping"
                echo "              apps whose job is still queued or running"
                echo "  --dry-run   show what would change, change nothing"
                echo "  --push      run \`uv run dvc push\` afterwards"
                echo "  --list      print the apps that have a job script (the --all set), then exit"
                echo ""
                echo "Name the apps or pass --all: with neither, nothing is fetched. An app with no outputs/"
                echo "on Euler is skipped, so a never-run app's local results aren't mirrored away."
                echo ""
                echo "An app with a job still queued or running on Euler (squeue lists tango_<app>) has"
                echo "half-written outputs: a named app makes the whole fetch refuse, while --all skips it"
                echo "and fetches the rest. Override the host or repo path with TANGO_EULER_HOST /"
                echo "TANGO_EULER_DIR."
                exit 0 ;;
            -n|--dry-run) dry="-n" ;;
            --all) all=1 ;;
            --list) for f in applications/*/*_job.sh; do basename "$(dirname "$f")"; done; exit 0 ;;
            --push) push=1 ;;
            -*) echo "unknown option: $arg (see just slurm-fetch --help)"; exit 1 ;;
            *) apps="$apps $arg" ;;
        esac
    done
    if command -v sbatch >/dev/null 2>&1; then echo "Run this on your laptop, not on Euler."; exit 1; fi
    if [ -n "$apps" ] && [ -n "$all" ]; then echo "Name apps or pass --all, not both."; exit 1; fi
    if [ -z "$apps" ] && [ -z "$all" ]; then
        echo "Nothing fetched: name the apps to fetch, or pass --all for every one of these:"
        for f in applications/*/*_job.sh; do echo "  $(basename "$(dirname "$f")")"; done
        exit 1
    fi
    if [ -n "$apps" ]; then set -- $apps; else set -- $(ls applications/*/*_job.sh | xargs -n1 dirname | xargs -n1 basename); fi
    names=""
    for a in "$@"; do
        a="${a%/}"; a="${a##*/}"
        [ -d "applications/$a" ] || { echo "no such app: applications/$a"; exit 1; }
        names="$names $a"
    done
    set -- $names
    # One ssh call: Euler's queued job names ("job <name>") and which apps have
    # an outputs/ there ("outputs <app>"). squeue is captured on its own, since
    # in a pipeline a failing squeue would read as an empty queue.
    state=$(ssh "$host" "cd $remote/applications || exit 4
        jobs=\$(squeue -h -u \"\$USER\" -o %j) || exit 3
        printf '%s\n' \"\$jobs\" | sed 's/^/job /'
        for a in $names; do if [ -d \"\$a/outputs\" ]; then echo \"outputs \$a\"; fi; done") || {
        case $? in
            3) echo "squeue failed on $host, so running jobs can't be checked. Nothing fetched." ;;
            4) echo "no $remote/applications on $host. Nothing fetched." ;;
            *) echo "ssh to $host failed. Nothing fetched." ;;
        esac
        exit 1
    }
    queued=" $(printf '%s\n' "$state" | sed -n 's/^job //p' | tr '\n' ' ') "
    with_outputs=" $(printf '%s\n' "$state" | sed -n 's/^outputs //p' | tr '\n' ' ') "
    busy=""
    idle=""
    for a in "$@"; do
        case "$queued" in *" tango_$a "*) busy="$busy $a" ;; *) idle="$idle $a" ;; esac
    done
    if [ -n "$busy" ] && [ -z "$all" ]; then
        echo "Still queued or running on $host:$busy"
        echo "Nothing fetched. Wait for those jobs to finish, or leave those apps out."
        exit 1
    fi
    if [ -n "$busy" ]; then
        echo "Skipped, still queued or running on $host:$busy"
        if [ -z "$idle" ]; then echo "Nothing fetched."; exit 1; fi
    fi
    set -- $idle
    for a in "$@"; do
        echo "== $a"
        case "$with_outputs" in *" $a "*) ;; *) echo "  nothing to fetch (no outputs/ on $host)"; continue ;; esac
        # Captured rather than piped, so a failing rsync still stops the recipe.
        changes=$(rsync -a $dry --itemize-changes --delete \
            --include='outputs/***' --include='*.out' --include='*.err' --include='dvc.lock' --exclude='*' \
            "$host:$remote/applications/$a/" "applications/$a/")
        # Spell out rsync's change codes; skip directories whose only change is a timestamp.
        printf '%s\n' "$changes" | awk '
            { code = $1; name = substr($0, length(code) + 1); sub(/^ +/, "", name) }
            code ~ /^\*deleting/ { print "  deleted  " name; n++; next }
            code ~ /^>f\+/       { print "  new      " name; n++; next }
            code ~ /^>f/         { print "  updated  " name; n++; next }
            code ~ /^cd\+/       { print "  new dir  " name; n++; next }
            END { if (!n) print "  no changes" }'
    done
    echo "== DVC cache"
    rsync -a $dry "$host:$remote/.dvc/cache/" ".dvc/cache/"
    # Silence google-api-core's Python-version FutureWarning and gRPC's fork-handler INFO lines.
    if [ -n "$push" ] && [ -z "$dry" ]; then
        PYTHONWARNINGS='ignore::FutureWarning' GRPC_VERBOSITY=ERROR uv run dvc push
    fi

# Works on Euler and on a laptop that rsynced the logs back. Never touches the log of a job that
# squeue still lists. See `just slurm-clean --help`.
# Delete old SLURM job logs (*.out/*.err), keeping each app's newest (`just slurm-clean --help` for options)
[unix]
slurm-clean *args:
    #!/usr/bin/env sh
    # -e: stop at the first command that fails. -u: an unset variable is an error.
    set -eu
    keep_newest=1
    dry_run=""
    partials=""
    for arg in {{args}}; do
        case "$arg" in
            -h|--help)
                echo "Usage: just slurm-clean [--all] [--partials] [--dry-run]"
                echo ""
                echo "Delete SLURM job logs (<app>_<jobid>.out/.err) in applications/<app>/ and"
                echo "applications/_on_hold/<app>/. By default each app keeps its newest job's logs."
                echo "Logs of jobs that squeue still lists (pending or running) are never deleted."
                echo ""
                echo "  --all       delete every app's logs, including the newest"
                echo "  --partials  also delete each app's outputs/pareto_results_partial.csv and"
                echo "              outputs/pareto_configs_partial/ (an interrupted run's progress), except"
                echo "              for apps with a job still queued or running"
                echo "  --dry-run   list what would be deleted, delete nothing"
                exit 0 ;;
            --all) keep_newest="" ;;
            --partials) partials=1 ;;
            -n|--dry-run) dry_run=1 ;;
            *) echo "unknown option: $arg (see just slurm-clean --help)"; exit 1 ;;
        esac
    done
    # Jobs that are still pending or running, and their apps (job name tango_<app>);
    # squeue only exists on Euler.
    active=" "
    active_apps=" "
    if command -v squeue >/dev/null 2>&1; then
        # Captured on its own: in a pipeline, a failing squeue would read as an
        # empty queue, and the logs of running jobs would be deleted.
        jobs=$(squeue -h -u "$USER" -o '%i %j') || { echo "squeue failed, so running jobs can't be checked. Nothing deleted."; exit 1; }
        active=" $(printf '%s\n' "$jobs" | awk 'NF { print $1 }' | tr '\n' ' ') "
        active_apps=" $(printf '%s\n' "$jobs" | awk 'NF { sub(/^tango_/, "", $2); print $2 }' | tr '\n' ' ') "
    fi
    n=0
    for dir in applications/*/ applications/_on_hold/*/; do
        [ -d "$dir" ] || continue
        # Job IDs from <app>_<jobid>.out/.err, newest (largest) last.
        ids=$(ls "$dir" | sed -n -E 's/.*_([0-9]+)\.(out|err)$/\1/p' | sort -un)
        [ -n "$ids" ] || continue
        newest=$(printf '%s\n' "$ids" | tail -n 1)
        for id in $ids; do
            if [ -n "$keep_newest" ] && [ "$id" = "$newest" ]; then continue; fi
            case "$active" in *" $id "*) echo "keeping $dir*_$id.* (job $id is still queued or running)"; continue ;; esac
            for f in "$dir"*_"$id".out "$dir"*_"$id".err; do
                [ -e "$f" ] || continue
                if [ -n "$dry_run" ]; then echo "would delete $f"; else rm -- "$f"; fi
                n=$((n + 1))
            done
        done
    done
    if [ -n "$partials" ]; then
        for dir in applications/*/ applications/_on_hold/*/; do
            app=$(basename "$dir")
            case "$active_apps" in *" $app "*) echo "keeping $app's partial outputs (it has a job queued or running)"; continue ;; esac
            for f in "${dir}outputs/pareto_results_partial.csv" "${dir}outputs/pareto_configs_partial"; do
                [ -e "$f" ] || continue
                if [ -n "$dry_run" ]; then echo "would delete $f"; else rm -r -- "$f"; fi
                n=$((n + 1))
            done
        done
    fi
    if [ -n "$dry_run" ]; then echo "$n files would be deleted"; else echo "deleted $n files"; fi

[windows]
apps:
    uv run python applications/demo_hydro_sf_electric/demo_hydro_sf_electric.py
    uv run python applications/demo_well_mesh_convergence/demo_well_mesh_convergence.py
    # See the [unix] demos recipe's comment above the equivalent loop for what
    # each opt_* app's --smoke does.
    Get-ChildItem applications -Directory -Filter "opt_*" | ForEach-Object { $script = Join-Path $_.FullName "$($_.Name).py"; if ((Test-Path $script) -and (Select-String -Path $script -Pattern "APP = OptApp\(" -Quiet)) { Write-Output "== $($_.Name)"; $tmp = Join-Path $env:TEMP ([guid]::NewGuid()); New-Item -ItemType Directory -Path $tmp | Out-Null; uv run python $script --smoke --save-dir $tmp --log-level ERROR --no-plot --quiet; if ($LASTEXITCODE -ne 0) { exit 1 }; uv run python $script --save-dir $tmp --log-level ERROR --plot-only; if ($LASTEXITCODE -ne 0) { exit 1 } } }

# Preview the docs site on localhost with live reload; `just docs --open` opens a browser
docs *args:
    uv run --group docs zensical serve {{args}}

# Build the docs site into site/ (what CI runs on every pull request)
docs-build:
    uv run --group docs zensical build --clean

# Preview the docs with the internal pages the public site leaves out (task log, roadmap, archive,
# design notes, Euler guide); they exist only locally. `just docs-internal --open` opens a browser.
docs-internal *args:
    uv run --group docs zensical serve -f mkdocs.internal.yml {{args}}

# Regenerate the README banner (docs/assets/) and the editable diagrams (docs/diagrams/); needs the drawio CLI.
# The [unix] recipe above also exports the topology diagrams.
[windows]
diagrams:
    uv run python tools/readme_assets.py
    uv run python tools/diagrams/build.py

# Regenerate the config-key and output tables of the docs from the code
docs-gen:
    uv run python tools/gen_reference.py
