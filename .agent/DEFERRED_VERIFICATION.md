# Deferred verification

Changes no real run has shown working yet. A row leaves, in the commit that
names its evidence, once that evidence exists.

| # | Change | Risk | Evidence that would close it |
|---|---|---|---|
| D3 | `tests.yml` runs the fast tests on every core (`-n auto`, `OMP_NUM_THREADS=1`, `PYTHONWARNDEFAULTENCODING=1`) | A worker-only failure on Windows or macOS, or a slower run on the 3-core macOS runner; the encoding check off in the workers if the variable is lost | The pull request's `tests` run green on all three systems, with the test steps shorter than the 150 to 270 s of a serial run |
