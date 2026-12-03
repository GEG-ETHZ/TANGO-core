# Reproducibility

This page says whether the same config gives the same result twice, and what a caller may rely on when it stores, compares, or caches results. A run has no random input: on one machine, the result is a function of the config and the TANGO version.

| Question | Answer | Checked by |
|---|---|---|
| Does the same config give the same numbers in two separate processes? | Yes, byte for byte: `<stem>.results.yml`, `<stem>.smry.csv`, and `<stem>.econ.csv` are identical | 18 templates, three runs each, each in its own process |
| Are the phase diagrams identical too? | No. Each `<stem>.phase_<fluid>.html` embeds an id that changes per run. Compare the three data files, not the diagrams | the same runs |
| Can one Python process run several configs one after the other? | Yes. Each `Workflow` is built from its config and shares nothing with the previous one; the results equal those of separate processes | two templates, run alternately five times |
| Can two runs share a process in two threads? | Two runs in two threads gave the results of two separate runs, but no test covers it. Use one process per concurrent run, as `pymoo_api` does | two templates at once, three trials |
| Does another machine give the same numbers? | Not checked. The regression suite compares each template's LCOE with a relative tolerance of `1e-6`; that tolerance was set from reruns on one machine and has not been run on another platform | `tests/regtest/test_templates.py` |
| Does another TANGO version give the same numbers? | Not necessarily. Quote the version with every result (`tango_core --version`); a golden LCOE changes only with a checked run, see [Contributing](../project/contributing.md) | — |

The checks ran on TANGO 1.2.0 at commit `b8280fc0`, on macOS 26.6 (Apple M5 Max), Python 3.13, on 2026-12-03. `AGS_ORC_electric_raft.yml` was not run, as it needs the optional RAFT install. `AGS_ORC_electric_grouped_subsurface.yml` wrote its three data files and then failed while writing its phase diagram.

## Check it yourself

Run a config twice into two directories and compare the data files:

```bash
uv run tango_core run templates/hydro_sf_electric.yml --save-dir run1/
uv run tango_core run templates/hydro_sf_electric.yml --save-dir run2/
for ext in results.yml smry.csv econ.csv; do
  cmp run1/hydro_sf_electric.$ext run2/hydro_sf_electric.$ext && echo "$ext identical"
done
```

An optimization adds a random search on top of deterministic runs; its seed is covered in [Optimization](../guides/optimization.md#stopping-and-restarting).
