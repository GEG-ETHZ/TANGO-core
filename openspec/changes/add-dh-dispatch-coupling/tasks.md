# Tasks

## 0. Agreement and prerequisites

- [ ] 0.1 Go through the open questions in `design.md` with the dispatch model's author (1–5) and the TANGO team (6–8); record the answers there.
- [ ] 0.2 Draft the library interface in the model's repository (item 5 of `prepare-for-tango-coupling`): build a case from arguments, solve, return the tables of `docs/output_contract.md` as data. A pull request to the author, with tests that reproduce today's N1 results.
- [ ] 0.3 Ask the author for a tagged release that includes it; record the release TANGO depends on.

## 1. Contract

- [ ] 1.1 Add the `dispatch` contract to the module SDK (#207): messages, OpenAPI file, conformance check, in-process adapter. Verify with a stand-in dispatch model.
- [ ] 1.2 Implement the contract in the model's repository on top of the library interface (a pull request to the author). Verify the conformance check passes against the N1 example.

## 2. Coupling

- [ ] 2.1 Map TANGO's run to milestone inputs (D3) and dispatch results to injection temperatures per step (D4). Verify with unit tests on a stand-in model.
- [ ] 2.2 Add the coupling loop (D2) with tolerance, maximum iterations and the convergence error. Verify both scenarios of "The coupling iterates" with a stand-in model.
- [ ] 2.3 Add the interface checks (D7). Verify each rejected case.

## 3. RevORC and costs

- [ ] 3.1 Let the RevORC surface take its representative days and schedule from the dispatch results (D5), including the OFF-hour check. Coordinate with `add-revorc-coupling` (#158).
- [ ] 3.2 Implement the cost ownership agreed for open question 3 (D6).

## 4. First runs

- [ ] 4.1 One-way run: TANGO's brine per milestone into the dispatch model's N1 example, results recorded. Run it for real once.
- [ ] 4.2 Coupled run with the loop on a hydrothermal template and the N1 network; record iterations, run time and the change in reinjection temperature.
- [ ] 4.3 Docs, generated config reference, `CHANGELOG.md`.
