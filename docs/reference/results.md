# Results

What a run returns, and the functions that read it.

`Workflow.run()` returns a `RunResult`: one object with the complete record of the run. It is a snapshot that shares nothing with the workflow; treat it as read-only. It keeps the config apart from what the run produced, stores each fact once, and every series and economic value in it carries its unit. Components, their parts and their fields are read by name, from plain dicts.

```python
from pathlib import Path

from tango_core import results_export
from tango_core.results import economic_summary, final, mean, summary_table
from tango_core.workflows.workflow import Workflow

result = Workflow.from_file("templates/hydro_sf_electric.yml").run()

# One series, with its unit and its time axis
reservoir = result.components["reservoir"]
temperatures = reservoir.series["T_outlet"].values  # one value per recorded step
unit = reservoir.series["T_outlet"].unit  # "K"
step_starts = reservoir.time.t_start  # s since the start of operation

# What follows from the record is a function
final(reservoir)["T_outlet"]  # the state after the last accepted step
mean(result.components["surface"], "net_power_W")  # time-weighted mean

# Inside the surface plant: one part per point of its graph
turbine_inlet = result.components["surface"].parts["separator:out2"]
turbine_inlet.series["p"].values, turbine_inlet.fluid

# The two tables the CSV files hold, without writing a file
table = summary_table(result)  # table.time, and name, unit and values per column
economics = economic_summary(result)  # value and unit per economic quantity, by name
result.economics["LCOE"].value, result.economics["LCOE"].unit

# The plant stopped early?
if result.shut_in is not None:
    print(result.shut_in.time, result.shut_in.reason)

# The files, when they are wanted
results_export.write_results(result, Path("results"), "hydro_sf_electric")
```

The result classes are frozen pydantic models, like the config classes. So `result.model_dump_json()` gives the whole result as JSON, `RunResult.model_json_schema()` describes the shape of that JSON, and `RunResult.model_validate_json(text)` reads it back as a result. The JSON is strict JSON, which has no infinity and no not-a-number, so such a value is written as `null`: in the JSON form, `null` means "no defined value". A result read back from its JSON has `None` there and is otherwise equal to the one written. An economic value is not-a-number where it is not defined, for example the levelized cost of a plant without positive net power.

`to_plain(result)` gives the same content as dicts, lists and numbers, and keeps infinity and not-a-number as floats.

The series of a component that records every step (`save_interval: 1`, the default) hold its final state as their last entry. A component that does not record its last step has that state stored in `unrecorded_final`. Read a final state with the function `final()`, which returns the right one either way.

::: tango_core.results

::: tango_core.core.units
