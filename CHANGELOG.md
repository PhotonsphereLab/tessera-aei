# Changelog

All notable changes to TESSERA-AEI. Dates are YYYY-MM-DD.

## [Unreleased]

### Added
- 2027-01-01 — Century and Millennial v2 as soil models (registry entries `century`, `millennial`; adapter `adapters.abramoff`; documentation §19). The
  authors' R code (rabramoff/Millennial, branch v2) is run unedited from a pinned copy. New quantity `leached_carbon` (quantities v9); registry field
  `not_supported`; records hold `model_environment` (versions of R and its packages) and `surface_litter`. Several experiments that use
  different models of one repository can be installed together. ORCHIMIC's results are byte-identical; registry and site record change, so
  resolved experiments get a new digest and ORCHIMIC repeats its spin-up once.
- 2026-12-31 — Dead wood can follow temperature (management mapping parameter `dead_wood_temperature`, optional): response of Chen et al. (2000)
  or a constant Q10, one temperature series per material, rate 1 on average over a reference period. Mappings without it give identical
  files. Documentation §18.5 lists every rate with its range and reference. The managed SMEAR II experiments use it (mapping version 3),
  with stumps and coarse roots apart; the soil model's results are unchanged.
- 2026-12-27 — Soil moisture from a complete daily dataset (mapping algorithm `soil_moisture`; it fills nothing and stops at a missing
  value). Soil moisture version 2 for SMEAR II (documentation §9) is now used by the standard and all coupled experiments; the
  manuscript experiments keep the earlier series. Results with version 2 are identical until 2017 and differ by up to 5 % per year after.
- 2026-12-25 — Management: the fine-root residue can have its own exponential delay (`fine_root_residue_delay_days`, optional), as the
  foliage residue. Mappings without it give the same results as before.
- 2026-12-25 — Management of the stand (role `management_disturbance`; modules `management`, `dead_wood`; documentation §18): dated thinning
  and understorey clearing change the litter that goes to the soil model, with the residue as litter, wood in separate first-order
  dead-wood pools, and a carbon ledger in the record. Days before the first event are identical to the run without management.
  Management records can hold the share of the stand removed and the destination of each material; records with dates only keep their
  identity. CASSIA also gives the carbon in fine roots and mycorrhiza (quantities v8). Runs without management: results unchanged.
- 2026-12-25 — ORCHIMIC's surface delay of aboveground litter can be computed forward only (recipe
  `aboveground_litter_delay`: `calculation: forward_only` with `history_years`): the same kernel, taken from ORCHIMIC,
  without the factor over the whole period, so later litter never changes earlier days. Records then list the litter
  on the surface at the start and end (`soil_receipt`). Experimental; without the setting the manuscript calculation is used and
  model results are unchanged. The registry's identity changes, so resolved experiments get a new digest.
- 2026-12-23 — Transfer contract in every coupled run's record (`transfers.<id>.contract`): substance, source pool, units, timing,
  arrival delay, depth split, litter quality and mapping of each transferred category. A run now stops on a source
  quantity of another unit, element or time support, on depth parts that do not sum to 1, and on missing days or values in the
  source model's output (before: filled with prescribed litter without notice). Model results are unchanged.
- 2026-12-23 — Budgets from tree to soil in every coupled run's record: CASSIA's donor pools and sugar store
  (`donor_budget`; module `adapters.cassia_budget`; files `budget.csv`, `budget_residuals.csv`), what the soil model
  took in after its surface delay (`soil_receipt`), and the nitrogen residual between CASSIA's litter and the soil model's
  litter C:N (`nitrogen_accounting`). CASSIA's driver also writes root and mycorrhiza litter nitrogen (quantities v7).
  Registry: known issue on CASSIA's growing sugar and starch store. Model results are unchanged.
- 2026-12-23 — Evaluation of the vegetation model's own outputs (module `vegetation`, specification section
  `vegetation_evaluation`, D-102): needle litter over the trap collection intervals, basal area, height and foliage on
  inventory dates, yearly ring width, GPP; pine-only or whole-stand benchmarks, not mixed; evidence label `setup_data`;
  results for all years and before / after dated management (catalogue folder `management/`). CASSIA's driver also writes GPP,
  stem diameter, tree height and needle carbon (quantities v6). `evaluate` checks the files in `sources/` too. Experiments
  without the section keep their content identity; R_h results are unchanged.
- 2026-12-11 — Command `install FILE... [--dependencies DIR]` (module `install`): installs the pinned model versions
  into the dependencies folder (one managed copy per repository, moved to the pin; never discards uncommitted work
  or local commits) and runs the adapter's step (CASSIA: R package built into `R-library` with RemoteSha, missing
  CRAN dependencies installed). `run` and `calibrate` take models from the dependencies folder when `--model` is not
  given (`--dependencies`, default `dependencies`) and print the install command when a model is missing or at
  another version; CASSIA's R library defaults to `R-library` next to its copy.
- 2026-12-10 — Logo in the README; logo and icon in `docs/images/` (web-sized copies of the definitive design).
- 2026-12-10 — Records store the git state of the framework code that ran (`environment.tessera_aei_source`:
  commit, branch, remote, dirty; `null` outside its own repository) in Execution and Calibration Records and in
  re-evaluations (`provenance.framework_source`).
- 2026-11-24 — B2 (D-077, D-078): transfer algorithm `litter_input_vegetation` (switches for needles,
  cones, fine roots, mycorrhiza and symbiont carbon; the last replaces the belowground closure);
  quantity `symbiont_carbon_per_tree` (quantities v5) written by the CASSIA driver; per-category transfer
  accounting (`accounting_by_category`); input checks for `source_quantities`.

### Changed
- 2026-12-27 — Each prescribed role gives only its own quantity (`thermal_state`: soil temperature; `hydrology`: soil moisture), so the
  two can use different mappings. Experiments with one mapping for both give the same results.
- 2026-12-27 — The identity of ORCHIMIC's initialised state contains only the forcing file its spin-up reads, so another daily forcing
  reuses the same state.
- 2026-12-21 — CASSIA registry known issues describe the data-derived start tree (D-101: whole-stand basal-area
  mean diameter at 1,117 trees ha⁻¹, measured pine height/diameter ratio) and its results; the documentation's
  example parameterisation is `cassia-hyde-notebook` v4 (h0 14.8 m, D0 0.159 m).
- 2026-12-10 — Repository layout (D-097): unit tests in `tests/`, documentation in `docs/`, licence GPL-3.0
  (`LICENSE`, `pyproject.toml`); the folders the framework needs (`dependencies/`, `experiments/`, `catalogue/`,
  `data/`, `runs/`) live in the repository with only a README published. README states the development status.
- 2026-12-09 — CASSIA pin 3a325df (D-096): our branch merged with the author's 853f393 (N-uptake unit fix,
  mycorrhiza turnover from stand age, mycorrhiza growth by the law of the minimum, N transfer on nitrogen). No
  argument or registry option changed; only the mycorrhiza outputs differ. Experiments re-pinned.
- 2026-12-08 — Transfer algorithm `litter_input_vegetation`: optional parameter `belowground_closure`
  (`prescribed` default | `zero`, which removes the closure term on the source's days and needs `symbiont_carbon`
  off). Mappings `hyytiala-litter-input-cassia` v2 and `hyytiala-litter-input-cassia-650` v2 use it (D-094, I-040:
  with CASSIA 169b1bd the symbiont carbon reaches the soil as mycorrhiza litter, v1 counted it twice); the B2
  experiments use v2.
- 2026-12-08 — CASSIA pin 169b1bd (tag tessera-dev-2026-12-08; D-083, D-088, D-089): our branch merged with the
  author's update (leaf-area feedback, mycorrhiza growth and N balance, N parameters in kg N per kg C, no_trees
  and nitrogen_balance0 in the parameter table, trees_grow removed) plus the built-in 20-year spin-up. Registry:
  `trees_grow` and `nitrogen_balance` removed; new recipe options `root_leaf_correction` and
  `leaf_area_from_leaf_mass`; defaults are the author's ORCHIMIC-feeding set-up (`fapar_tian` now false). The R
  driver records the stand density actually used in the parameter table it writes. New catalogue entries:
  parameterisations `cassia-hyde-notebook` v3 (inventory tree, D-091) and `cassia-hyde-650` v1, mapping
  `hyytiala-litter-input-cassia-650` v1, dataset `icos-fi-hyy-gpp-daily`.
- 2026-11-29 — CASSIA pin 90224f2, a provisional development pin (D-083): the author's leaf-mass fixes,
  live-tissue N concentrations, complete bundled weather and a weather check before every run. The
  CASSIA driver now evaluates `CASSIA_cpp`'s own `GPP_ref_in` default, passes it explicitly and records
  that table (before it recorded the built-in `GPP_ref`, which is not the default since 4519102). The
  coupled experiments use the weather dataset `cassia-hyde-weather-smear` (D-082).
- 2026-11-23 — CASSIA pin ec9da51 (stand density as the argument `no_trees`): the adapter passes the
  transfer mapping's `stand_density` as `no_trees`; the registry no longer fixes it (D-076).
- 2026-11-23 — CASSIA registry: parameter `growth.myco` (allocation to belowground symbionts) can be
  set by the parameterisation (D-075).
- 2026-11-20 — CASSIA (D-073): registry defaults are the author's current Hyytiälä set-up (new recipe
  options `needle_mass_grows`, `height_diameter_correction`, `fapar_tian`, all true; `needle_mass_in`
  0); registry parameters `h0`, `D0`, `GPP_mean`, `GPP_initial`; fixed setting `parameter_tables`
  (`initialize_parameters` | `package`); the R driver builds the tables, sets the parameterisation's
  site values (`parameters_in.csv`) and writes the tables used; the run record has `site_parameters`.
  Parameter origin `model_developer_runs`.

### Added
- 2026-11-10 — Package skeleton (`tessera_aei`, version 0.0.1, setuptools).
- 2026-11-10 — `tessera_aei.provenance`: SHA-256 file fingerprints (raw and LF-normalised),
  directory inventories, inventory digest, git state, environment snapshot, deterministic JSON.
- 2026-11-10 — `tessera_aei.identity`: canonical JSON and SHA-256 content digests of records.
- 2026-11-10 — `tessera_aei.specification`: Experiment Specification schema 0.1 (ten sections,
  all nine functional roles with explicit participation mode), consistency validation, YAML
  loading that rejects duplicate keys, content digest.
- 2026-11-10 — `tessera_aei.records`: Resolved Experiment and Execution Record schema 0.1,
  run identifiers, JSON reading and writing.
- 2026-11-10 — `tessera_aei.schemas`: JSON Schema (draft 2020-12) files for the three records,
  generated from the models and shipped with the package.
- 2026-11-10 — Dependencies: pydantic >= 2, PyYAML >= 6.
- 2026-11-11 — Specification 0.1: `period.end` inclusive and `Period.days()`; required
  `period.timezone` (fixed UTC offset); required `domain.location` (latitude, longitude,
  optional elevation); optional `compartments` in output requests.
- 2026-11-11 — Command line: `python -m tessera_aei validate FILE...`.
- 2026-11-11 — `tessera_aei.registry`: quantity dictionary (10 quantities, CF standard names
  where the meaning matches) and ORCHIMIC registry entry (roles, configurations, requirements,
  outputs, states, initialisation, recipe options with defaults), shipped as YAML.
- 2026-11-11 — `tessera_aei.compatibility`: checks of a specification against the registry
  (configuration, recipe, requirements, single state ownership, outputs, initialisation),
  complete recipes and initialisation settings with defaults, state owners.
- 2026-11-11 — Resolved Experiment 0.1 records the registry digest, complete recipes and
  initialisation settings.
- 2026-11-11 — `validate` command also checks compatibility with the registered models.
- 2026-11-11 — Registry revision (D-033, D-034): ORCHIMIC defaults are the validated
  manuscript settings; other values are experimental and reported as warnings
  (`compatibility.warnings`). New option `dormancy_stress` (A2_USE_THETA). Each option records
  its native ORCHIMIC switches (`native_settings`); `native_switches` classifies every switch
  the ORCHIMIC code reads; `verified_against` records the ORCHIMIC commit checked.
- 2026-11-11 — Registry: supported `time_steps` per model (ORCHIMIC: P1D) with a register of
  daily-step assumptions; compartment kinds per configuration (top to bottom).
- 2026-11-11 — Specification: compartments require a `kind` (`surface_litter`, `humus`,
  `mineral`, `humus_and_mineral`).
- 2026-11-11 — Quantities (version 2): fluxes and transfers are mean rates over the time step.
- 2026-11-11 — Resolved Experiment records native settings and warnings; `validate` prints
  warnings.
- 2026-11-11 — `tessera_aei.catalogue`: dataset entries (fingerprint, time axis, columns),
  site records (compartment properties with source and derivation), mapping definitions.
- 2026-11-11 — `tessera_aei.mappings`: input algorithms `soil_forcing` (four-stage gap filling,
  °C → K, mass-weighted combination), `litter_input` (daily litterfall per category:
  aboveground, belowground, mycorrhizal), `nitrogen_deposition`.
- 2026-11-11 — `tessera_aei.inputs`: checks of a specification against the catalogue, and
  `prepare` (daily prescribed inputs).
- 2026-11-11 — Specification: prescribed roles may name a `mapping`; `data` optional when a
  mapping works from the site record alone.
- 2026-11-11 — Registry (ORCHIMIC v3): ectomycorrhizal input moved from the ORCHIMIC recipe to
  the litter-input mapping (D-035).
- 2026-11-11 — `validate --catalogue DIR`. Dependencies: numpy, pandas.
- 2026-11-16 — `tessera_aei.parameterisation`: complete parameter sets with value or formula,
  unit, time basis, origin and source; shared and compartment-specific values; resolution of
  derived values (safe formula evaluation); completeness check against the registry.
- 2026-11-16 — Catalogue loads `parameterisations/`; `validate --catalogue` checks that each
  experiment's parameter set exists, matches model and configuration, is complete and covers the
  compartments.
- 2026-11-16 — Registry (ORCHIMIC v4): `fixed_settings` (structural flags, D-038) and the list of
  parameters every parameter set must give (plus `doc_frac` for two-layer).
- 2026-11-16 — `tessera_aei.initialisation`: initialisation engine (fixed duration, convergence
  with the stopping rule as declared); records years executed, stopped early, final relative
  change, last-year mean flux, run time and every warning with its count and code location.
- 2026-11-16 — `tessera_aei.checkpoint`: model states saved as `.npz` with a JSON identity;
  reused only under an identical identity; changed state files and edited identities refused.
- 2026-11-16 — `tessera_aei.adapters.orchimic`: ORCHIMIC model arguments from parameter sets,
  layer properties from the site record, switches set per session, spin-up through ORCHIMIC's own
  functions driven by the engine (single-layer; two-layer humus then mineral), checkpoint
  identity, `initialise` with checkpoint reuse and method `checkpoint`.
- 2026-11-16 — Execution Record 0.1: initialisation outcome per compartment (`method`,
  `compartments`, `checkpoint`, `reused_checkpoint`; warnings summarised).
- 2026-11-16 — Registry: configurations may list `known_issues`, reported as warnings for every
  experiment that uses them. ORCHIMIC v5: two-layer humus nitrogen known issue.
- 2026-11-16 — `tessera_aei.simulation`: daily simulation loop (`run_daily`, `Trajectory`):
  advances a model day by day, collects the applied fluxes per quantity and compartment, keeps
  daily states on request, captures warnings.
- 2026-11-16 — ORCHIMIC adapter: historical run (`run_historical`) with ORCHIMIC's own daily step
  (two-layer: `spinup.step_two_layer`) and aboveground litter delay
  (`spinup.apply_aboveground_delay`); `orchimic_inputs` (prepared inputs to ORCHIMIC's units, N
  deposition checked against the site value); `litter_regime_step`. Needs a pORCHIMIC version
  that provides these two functions.
- 2026-11-17 — Registry: ORCHIMIC `verified_against` pORCHIMIC 03e123c (provides
  `spinup.step_two_layer` and `spinup.apply_aboveground_delay`).
- 2026-11-17 — `tessera_aei.resolve`: Resolved Experiment from specification, catalogue and model
  working copies (repository, commit at `version.ref`, code digest; uncommitted code refused unless
  allowed and then marked).
- 2026-11-17 — Resolved Experiment 0.1: pinned site record and mappings; `uncommitted` flag per
  implementation. Execution Record 0.1: `simulation` (days, time, warnings, input transition).
- 2026-11-17 — `tessera_aei.outputs`: output requests as profile, compartment or interface columns;
  monthly/annual aggregation (fluxes: mean rate; states: end of period; incomplete periods flagged);
  CSV + JSON metadata.
- 2026-11-17 — `tessera_aei.runner` and command `run`: resolve, initialise (checkpoints reused),
  simulate, write outputs and records; failures recorded.
- 2026-11-17 — ORCHIMIC adapter: `extract` (soil organic carbon stock, microbial biomass carbon,
  fluxes), `source_identity`, `input_transition`; `adapters.get`.
- 2026-11-17 — Fix: output requests are unique by quantity, aggregation and compartments (the same
  quantity can now be requested daily and monthly).
- 2026-11-17 — `provenance.git_commit_of`.
- 2026-11-17 — Outputs: monthly/annual states give `_end` (canonical), `_mean`, `_min`, `_max` per
  column; every monthly/annual table has `days`; cell methods per statistic in the metadata.
- 2026-11-17 — Quantities (version 3): soil organic carbon stock definition lists all pools and the
  exclusions (microbial biomass, enzymes, internal labile pool).
- 2026-11-17 — Specification: `evaluations` section (benchmark dataset and mapping, evidence role,
  operators, model start) and workflow step `evaluate`; Resolved Experiment pins evaluation mappings.
- 2026-11-17 — `tessera_aei.evaluation`: operators `monthly_matched`, `climatology`, `annual_mean`,
  each with `manuscript` and `matched` temporal support; metrics r2, RMSE, bias, ratio, N; evidence
  labels; `evaluation.json` + paired values.
- 2026-11-17 — `mappings.observation_scale` (benchmark = dataset column × factor, observed days).
- 2026-11-17 — Command `evaluate RUN_FOLDER`: evaluates a finished run again after checking its
  outputs and the pinned benchmark data and mappings.
- 2026-11-17 — `tessera_aei.priors` and catalogue folder `priors/`: versioned prior sets
  (truncated normal per parameter, with the model's own parameter name).
- 2026-11-17 — `tessera_aei.calibration`: Calibration Specification 0.1 (`kind: calibration`; free
  parameters, priors, shared parameters from an earlier calibration, candidate initialisation,
  objective from SOC stocks and evaluation operators, stretch-move sampler, point estimate, SOC
  anchor), Resolved Calibration and Calibration Record; stretch-move sampler with saved
  random-number state and parallel candidate evaluation; split-R-hat; SOC-anchor step (Brent);
  proposed parameter set per run. JSON Schemas for the three calibration records.
- 2026-11-17 — Command `calibrate FILE...` (dependency order, `--workers`, `--resume`).
- 2026-11-18 — Continuation (A10): `tessera_aei.continuation` (saved states with cursor, days so far
  and whole-period input digest); `simulation.run_daily` continues from a saved point and saves at
  chosen days (warning counts per stretch, merged); ORCHIMIC `run_historical` checks the input digest;
  `run --save-state DATE`, `--continue-from FILE`; Execution Record `saved_states`, `continued_from`.
- 2026-11-18 — Saved states carry the run's initialisation record; a continued run's record includes
  it, marked `inherited_from` (new optional field of the initialisation record).
- 2026-11-18 — Parameterisations: optional structured `uncertainty` per parameter (`posterior`: sd and
  central interval; `solved_range`); calibrations write it for sampled, shared and anchor-solved values.
  The field changes every parameter set's digest once (saved spin-ups are recomputed once).
- 2026-11-17 — ORCHIMIC adapter: `run_spinup` can stop after a compartment and take compartments
  already initialised; `state_soil_carbon`.
- 2026-11-19 — Stage B, B1 (one-way coupling CASSIA → ORCHIMIC, D-069 to D-071): registry entry
  `cassia` (role `vegetation_dynamics`, configuration `standard` without soil compartments, every
  `CASSIA_cpp()` argument classified; recipe options for the switches decided for the coupling, fixed
  settings for the rest); quantities `needle_litter_carbon_per_tree`, `needle_litter_nitrogen_per_tree`,
  `cone_litter_carbon_per_tree`, `root_litter_carbon_per_tree`, `mycorrhiza_litter_carbon_per_tree`
  (quantity dictionary version 4).
- 2026-11-19 — Specification 0.1: optional `implementations.<name>.drivers` (datasets a model reads
  itself; no period-coverage check) and optional `transfers` (quantity, source, destination, mapping,
  data; one transfer per quantity of a destination). Compatibility: a requirement may be met through a
  transfer; registry configurations may have no compartments. JSON Schemas regenerated.
- 2026-11-19 — `tessera_aei.adapters.cassia` and `cassia_driver.R` (shipped with the package): runs
  CASSIA through Rscript from an R library (`TESSERA_AEI_R_LIBRARY`, `TESSERA_AEI_RSCRIPT`), refusing a
  CASSIA installed from another commit (RemoteSha); keeps settings, outputs, parameter tables, identity
  and console log.
- 2026-11-19 — Transfer mappings (`mappings.TRANSFER_ALGORITHMS`): `litter_input_vegetation_needles`;
  `inputs.transfer_inputs`, `inputs.prepare(..., transferred)`; ORCHIMIC `run_historical(...,
  transferred)`. `tessera_aei.transfers`: accounting summary and daily transfer file.
- 2026-11-19 — Runner: transfer sources run as workflow `simulate` steps before the soil model;
  Execution Record `sources` and `transfers`; Resolved Experiment pins transfer mappings and their base
  mappings.

