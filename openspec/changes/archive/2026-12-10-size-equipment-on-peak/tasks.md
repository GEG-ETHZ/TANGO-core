# Tasks

## 1. Sizing basis

- [x] 1.1 Add `SizingBasis.PEAK`, track each quantity's value of largest magnitude in `RunningMean`, and read it through `SizingAccumulators.peak`. Verify the sign is kept (a pump's peak is its most negative power).
- [x] 1.2 Add a `PEAK` case wherever a component reduces by basis: `GraphSurface._mean_node_detail` and `net_output`, and the downhole pump item in `WellComponent`.

## 2. Economic component

- [x] 2.1 Add `sizing_basis` to `DoubletEconomicComponent`, defaulting to `peak`. Take CAPEX from the items sized on it, and parasitic power from the items sized on the average. Verify peak sizing raises plant CAPEX and leaves net power, wells and pipes unchanged.
- [x] 2.2 Keep the refactor guards of `add-component-costs` on `sizing_basis: average`, the basis they were captured on, and extend the recording-interval test to both bases.

## 3. Goldens and docs

- [x] 3.1 Run every template once and price it on both bases; check the average reproduces each previous golden, then take the peak LCOEs as the new goldens.
- [x] 3.2 Update `docs/components/economics.md`, `docs/runtime/time-stepping.md`, the generated config reference and `CHANGELOG.md`.
