# TESSERA-AEI documentation

**TESSERA-AEI (The Environmental Systems Simulation, Experimentation and Research Architecture
for Atmosphere–Ecosystem Interactions)**

Version 0.0.1 · updated 2026-12-23

---

## 1. What it is

A framework to **define, validate, execute and trace** atmosphere–ecosystem modelling experiments. 
TESSERA-AEI is not a model itself; it integrates existing scientific models (e.g., ORCHIMIC and CASSIA) as 
implementations of defined scientific roles. Researchers describe experiments using YAML specifications, 
while the framework validates scientific compatibility, coordinates execution and records the configurations, 
inputs and outputs needed for reproducibility.

## 2. Status

| Works now | Coming next |
|---|---|
| Write an experiment specification (YAML) | CASSIA calibration in the coupled system (D-075) |
| Check structure, model compatibility, data and parameters: `validate` | Morris screening, Yan pre-calibration (backlog) |
| Run a whole experiment: `run` (§13) | Comparing two runs (e.g. single- vs two-layer) |
| Evaluate against benchmarks with labelled evidence: `evaluations`, `evaluate` (§14) | |
| Calibrate parameters (MCMC, SOC anchor) into a new parameter set: `calibrate` (§15) | |
| Save a run's state on chosen days and continue it exactly: `run --save-state`, `--continue-from` (§16) | |
| Model registry and quantity dictionary (ORCHIMIC, CASSIA, Century, Millennial v2) | |
| Century and Millennial v2 as soil models, with the authors' own code (§19) | More soil models (RothC, MIMICS); calibration to the site |
| One-way coupling: CASSIA litter (needles, cones, fine roots, mycorrhiza, carbon to symbionts) into ORCHIMIC through a transfer mapping with a switch per category, single- and two-layer, with continuation and a carbon and nitrogen budget from tree to soil (§17) | Two-way coupling (after the CASSIA author's next version) |
| Evaluate CASSIA's own outputs (GPP, needle litter, tree size, foliage, ring widths) against stand observations, before and after dated management (§14.1) | |
| Management of the stand: dated thinning and understorey clearing, their residue, a dead-wood pool and a carbon ledger (§18) | More kinds of events; response of the trees and of soil climate |
| Data catalogue (datasets, site record, input mappings); prepared inputs identical to the manuscript runs | |
| Complete parameter sets with the origin of every value; identical to ORCHIMIC's manuscript arguments | |
| ORCHIMIC spin-up through the framework, with checkpoints; states identical to the manuscript (§11) | |
| ORCHIMIC historical run through the framework, day by day (§12) | |
| Content fingerprint of each experiment | |

`run` writes the resolved experiment, the execution record and the requested outputs (§13).

## 3. Setup

Needs Python ≥ 3.11 with `pydantic` ≥ 2 and `PyYAML` ≥ 6.

From the repository root:

```bash
pip install -e .                  # or: pip install -e ".[test]" to also run the tests
python -m pytest tests            # unit tests
```

Or without installing, from the repository root:

```bash
PYTHONPATH=src python -m tessera_aei validate experiments/orchimic-hyytiala/*.yaml
```

Commands below are run from the repository root. The folders `dependencies/` (models), `experiments/`,
`catalogue/`, `data/` and `runs/` belong there; their contents are not published (see `README.md`).

## 4. Commands

| Command | What it does |
|---|---|
| `python -m tessera_aei install FILE... [--dependencies DIR]` | Installs the model versions the experiments (or calibrations) pin into the dependencies folder (default `dependencies`): one managed copy per model repository, cloned from GitHub and moved to the pinned version (branch, tag or commit), with its submodules; then the model's own step (CASSIA: built into `DIR/R-library` with the commit recorded, after installing missing CRAN dependencies). Refuses, without changing anything, a copy with uncommitted changes or local commits the pinned branch lacks, a copy of another repository, and experiments that pin two versions of one model. Private repositories (ORCHIMIC) need your access. `TESSERA_AEI_GIT_BASE` replaces `https://github.com`. |
| `python -m tessera_aei run FILE --catalogue DIR [--model NAME=PATH ...] [--dependencies DIR] [--runs DIR] [--allow-uncommitted] [--save-state DATE ...] [--continue-from STATE_FILE]` | Runs an experiment (§13): checks and resolves it, runs the spin-up (reusing a saved one when identical) and the simulation, and writes records and outputs under `--runs` (default `runs`). Each model is taken from its copy in the dependencies folder (`--dependencies`, default `dependencies`; put there by `install`); `--model NAME=PATH` uses another working copy instead, e.g. a development copy. If a model is missing or not at the pinned version, the run stops and prints the `install` command. Example: `python -m tessera_aei run experiments/orchimic-hyytiala/two-layer-historical.yaml --catalogue catalogue`. `--save-state DATE` saves the complete state at the start of DATE; `--continue-from RUN/states/DATE.npz` continues the same experiment from it (§16). |
| `python -m tessera_aei evaluate RUN_FOLDER --catalogue DIR` | Evaluates a finished run again (§14) without rerunning it; checks that its outputs and the benchmark data are unchanged; writes `RUN_FOLDER/evaluations/<time>/evaluation.json`. |
| `python -m tessera_aei calibrate FILE... --catalogue DIR [--model NAME=PATH ...] [--dependencies DIR] [--runs DIR] [--workers N] [--resume RUN_FOLDER] [--allow-uncommitted]` | Runs calibrations (§15). Several files run in dependency order (a two-layer calibration that takes shared parameters from single-layer runs after it). `--workers N` evaluates candidates in N processes (same result for any N). `--resume` continues a stopped run exactly. Writes the chain, posterior summary, record and a proposed parameter set under `--runs`. |
| `python -m tessera_aei validate FILE... [--catalogue DIR]` | Checks one or more experiment files: structure (§6.11), compatibility with the registered models (§6.12) and, with `--catalogue`, with the data catalogue (§9). Prints `OK` with the experiment id, its fingerprint (digest) and number of days (and any warnings), or `INVALID` with each problem. Example: `python -m tessera_aei validate experiments/orchimic-hyytiala/*.yaml --catalogue catalogue` |

## 5. Key ideas

- **Functional role**: a scientific job (e.g. soil biogeochemistry). There are nine (§6.4).
- **Implementation**: a model that does a role (e.g. ORCHIMIC).
- **Configuration**: a structural variant of a model (e.g. ORCHIMIC single-layer or two-layer).
- **Parameterisation**: a named, versioned set of parameter values for one configuration.
- **Experiment**: the combination of all the above plus period, site, data and outputs.
- **Three records**:
  - *Experiment Specification* — what you write (YAML).
  - *Resolved Experiment* — the framework adds exact model versions, data fingerprints and
    parameter versions (JSON).
  - *Execution Record* — what happened in one run (JSON).
- **Quantity**: a named scientific variable with a fixed meaning, unit and support (§8).
  Models declare which quantities they need and provide.
- **Digest**: a fingerprint of the content (`sha256:…`). Same content → same digest, whatever
  the layout or comments. Any change → new digest.

## 6. Writing an experiment

A file has eleven top-level keys, all shown in the example (§6.10). Unknown keys are errors.

### 6.1 `schema_version`
Always `"0.1"` (with quotes).

### 6.2 `identity`
| Field | Required | Allowed values |
|---|---|---|
| `id` | yes | lowercase letters, digits, `-` (e.g. `orchimic-hyytiala-two-layer-historical`) |
| `title` | yes | any text |
| `description` | no | any text |
| `parent` | no | id of the experiment this one branches from |

### 6.3 `domain` and `period`
| Field | Required | Allowed values |
|---|---|---|
| `domain.site` | yes | site id (e.g. `smear2-hyytiala`) |
| `domain.location.latitude` / `longitude` | yes | decimal degrees, WGS84 (−90…90 / −180…180) |
| `domain.location.elevation_m` | no | metres above sea level |
| `domain.compartments` | yes | list of `{id, kind, top_cm, bottom_cm}`; ids lowercase with `_`; layers must not overlap; depth measured downward from the top of the humus layer. `kind`: `humus`, `mineral`, `humus_and_mineral` (both combined, single-layer), `surface_litter` (reserved for a future litter layer on the soil) |
| `period.start`, `period.end` | yes | dates `YYYY-MM-DD`; **both days are simulated** |
| `period.calendar` | no | `gregorian` (default) |
| `period.timezone` | yes | `UTC` or a fixed offset `UTC+HH:MM` / `UTC-HH:MM`. No named zones (they change with daylight saving time). |
| `period.time_step` | yes | model time step, ISO 8601 duration: `P1D` (1 day), `P7D` or `P1W` (1 week), `P1M` (1 month), `P1Y` (1 year). Hours not yet supported. **Each model accepts only the steps it supports — ORCHIMIC: `P1D` only** (§7). |
| `period.reporting_step` | yes | output interval, same format as `time_step` |

### 6.4 `roles` — all nine must be listed
Roles: `atmospheric_forcing`, `radiation_state`, `canopy_radiative_transfer`,
`canopy_physiology_exchange`, `vegetation_dynamics`, `hydrology`, `thermal_state`,
`soil_biogeochemistry`, `management_disturbance`.

Each role has one mode:

| Mode | Meaning | Write |
|---|---|---|
| `resolved` | simulated by a model | `{mode: resolved, implementation: NAME}` |
| `prescribed` | taken from data, prepared by a mapping (§9) | `{mode: prescribed, data: [DATASET, ...], mapping: {id: MAPPING, version: N}}` — `data` or `mapping` may be omitted if not needed |
| `implicit` | handled inside another model, not exposed | `{mode: implicit, host: NAME}` |
| `inactive` | not part of this experiment | `{mode: inactive}` |

### 6.5 `implementations`
One entry per model used, keyed by a short name:

| Field | Required | Allowed values |
|---|---|---|
| `implementation` | yes | model name (see §7) |
| `version.repository` / `version.ref` | yes | repository and branch/tag; the exact commit is recorded by the framework |
| `configuration` | yes | a configuration of that model (§7) |
| `recipe` | no | process options of that model (§7). Options you leave out take the **validated** setting; the Resolved Experiment lists all of them. |
| `drivers` | no | datasets the model reads itself, in its own format and period (e.g. CASSIA's weather, `cassia-hyde-weather-smear`); they need not cover the experiment period |

### 6.6 `parameterisations`
One per resolved model: `{id: PARAMETERISATION_ID, version: 1}`, pointing to a parameter set in
the catalogue (§10) for the same model and configuration.

### 6.7 `data`
List of `{id, kind}`; `kind` is `forcing`, `prescribed_input`, `site` or `observation`.
Every dataset must be used by a role, an evaluation, a model's `drivers` or a transfer.

### 6.8 `initialisation`
Per model, one method:

| Method | Fields |
|---|---|
| `fixed_duration` | `years`, `settings` (optional) |
| `convergence` | `max_years`, `min_years`, `tolerance`, `settings` (optional) — after each year, relative change = \|m − m_previous\| / m of the model's metric (ORCHIMIC: total soil C); stops when it is below `tolerance` and the year index (from 0) is at least `min_years` (so at least `min_years` + 1 years), never more than `max_years` |
| `checkpoint` | `checkpoint`: digest of a saved state (§11); it must belong to the same experiment |

### 6.9 `workflow` and `outputs`
- `workflow`: ordered steps `{id, kind}`; `kind` is `initialise` (needs `implementation`) or
  `simulate`.
- `outputs`: `{quantity, aggregation, compartments}`; `quantity` from §8; `aggregation` is
  `daily`, `monthly` or `annual`; `compartments` is optional (omit = whole profile). The same
  quantity may be requested with several aggregations; each combination only once. Rules in §13.

### 6.9b `evaluations`
Comparisons of a model output with observations (§14):

```yaml
evaluations:
  - id: toheli
    quantity: heterotrophic_respiration          # needs the daily profile output of this quantity
    benchmark: {data: toheli-rs, mapping: {id: toheli-rh-proxy, version: 1}}
    evidence: held_out                           # or calibration_target
    operators: [monthly_matched, climatology]    # and/or annual_mean
    model_start: 1998-01-01                      # optional; climatology and annual mean start here
```

The dataset must be listed in `data` with `kind: observation`; the mapping (catalogue) turns it
into the quantity. Add a workflow step `{id: evaluation, kind: evaluate}` after `simulate`.
The vegetation model's own outputs are evaluated in a separate section, `vegetation_evaluation` (§14.1).

### 6.10 Example
See `experiments/orchimic-hyytiala/single-layer-historical.yaml` (not published yet).

### 6.11 Structure checks
All nine roles present; each mode has exactly the fields it needs; every model, dataset,
compartment and initialisation referred to exists; nothing defined is unused; one
parameterisation per resolved model; dates in order; layers do not overlap; no duplicate ids,
steps or outputs; no duplicate YAML keys.

### 6.12 Compatibility checks (against the model registry)
- the model and configuration exist; the time step is one the model supports;
- the compartment kinds, top to bottom, are exactly those of the configuration
  (ORCHIMIC single-layer: `humus_and_mineral`; two-layer: `humus`, `mineral`);
- the model can do the role it is given;
- every recipe option exists for that configuration and has an allowed value;
- everything the model needs comes from a role that is not `inactive`
  (e.g. ORCHIMIC needs `soil_temperature` from `thermal_state`);
- every state has exactly one owner;
- every output is produced by a resolved model, per compartment only where possible;
- every model with states has a supported initialisation method and valid settings.

**Warnings.** A recipe or initialisation value that is allowed but differs from the
validated setting is accepted and reported as `WARNING ... is experimental (validated: ...)`.
This allows comparisons with other formulations while making them visible. A verified defect of
a model configuration is reported as `WARNING ... known issue of ...` for every experiment that
uses it. Warnings are recorded with the experiment.

Not yet checked (A3–A4): whether datasets really contain the quantities, and whether the
parameter sets exist.

## 7. Models

| Model | Role | Configurations | Status |
|---|---|---|---|
| ORCHIMIC | `soil_biogeochemistry` | `single_layer` (0–30 cm), `two_layer` (humus 0–5 cm, mineral 5–30 cm) | being connected (Stage A) |
| CASSIA | `vegetation_dynamics` | `standard` (a tree model: no soil compartments) | connected one-way (Stage B, B1, §17) |
| Century (soil carbon part) | `soil_biogeochemistry` | `single_layer` (0–30 cm) | runs alone (§19) |
| Millennial v2 | `soil_biogeochemistry` | `single_layer` (0–30 cm) | runs alone (§19) |

### ORCHIMIC
Needs: `soil_temperature` (thermal_state), `soil_volumetric_water_content` (hydrology),
`litter_carbon_input` (vegetation_dynamics), `nitrogen_deposition` (atmospheric_forcing).
Provides: `heterotrophic_respiration`, `soil_organic_carbon_stock`, `microbial_biomass_carbon`;
two-layer also `dissolved_organic_carbon_transfer`, `dissolved_organic_nitrogen_transfer`.

Time step: **`P1D` only.** ORCHIMIC's code assumes a daily step in several places (hourly
rates × 24, dormancy rates per day, 8766 h per year, 365-day spin-up years, …); the full list
with file and line is `time_step_assumptions` in `tessera_aei/registry/orchimic.yaml`, to be
reworked before any other step is allowed.

Recipe options. **Validated** = the manuscript (SMEAR II) setting, used by default. Other values
exist in the ORCHIMIC code for development only, are known not to work for the field
application unless stated, and give a warning.

| Option | Validated (default) | Experimental |
|---|---|---|
| `moisture_response` | **`yan_nc`** (Yan et al. 2018; M2) | `quadratic` (original), `yan2018`, `moyano`, `moyano_quad`, `skopp`, `century`, `manzoni`, `manzoni_psi`, `damm_theta` |
| `temperature_response` | **`arrhenius`** (Eq. 1, T_ref 285.15 K) | `q10`, `lloyd_taylor`, `tuomi2008`, `mmrt`, `damm_t` (adsorption/desorption stay Arrhenius) |
| `carbon_use_efficiency` | **`allison`** (M4) | `constant` (original), `manzoni` |
| `dormancy` | **`temperature_gate`** (M3) | `substrate_only` (original) |
| `dormancy_stress` | **`temperature`** (M3, Eq. 6) | `temperature_or_moisture` (ORCHIMIC's built-in default) |
| `aboveground_litter_delay` | **gamma kernel, `shape: 2`, `mean_days: 180`** (M5), over the whole period | off (null), `exponential`, other values, `calculation: forward_only` (below) |
| `doc_don_transfer` (two-layer only, cannot be off) | **`dom_c_to_n: 45`** (M6) | other values |

**Two ways to compute the surface delay.** Both use the same kernel (gamma, 180 days), which sets when heterotrophic respiration
peaks and how much falls in winter.

| `calculation` | Litter on the surface at the start | Total | A day depends on |
|---|---|---|---|
| not given, or `whole_period` (manuscript) | none | one factor over the whole period makes the total arriving equal the total shed | all days, later ones too |
| `forward_only`, with `history_years: N` | from the mean year of the first N complete calendar years | arrived = shed + on the surface at the start − at the end | earlier days, and the first N years |

Use `forward_only` when litter changes at a date and earlier days must stay identical (management, branches). Such a change must
come after the N history years.

```yaml
aboveground_litter_delay: {kernel: gamma, shape: 2, mean_days: 180, calculation: forward_only, history_years: 9}
```

Initialisation: methods `convergence`, `fixed_duration`, `checkpoint`; settings `forcing`
(**`constant_effective`**) and `litter_regime` (**`legacy`**; `current` experimental).

Important: several of ORCHIMIC's own built-in defaults are the original settings. TESSERA-AEI
therefore always sets every ORCHIMIC switch explicitly; the registry lists each switch the code
reads (`native_switches`), and a check confirms that the validated settings equal the
manuscript runs.

**Known issue (two-layer).** Humus available C reaches 0 on the first spin-up day; ORCHIMIC
then divides by it, so humus available and adsorbed N are NaN from day 2 on. Humus N limitation
is inactive and the DON transfer to the mineral layer is zero. This is also the case in the
manuscript runs (their carbon results are correct). The framework reproduces it and warns; the
fix will come as a new ORCHIMIC version after Stage A.

ORCHIMIC is not open source and is not distributed with TESSERA-AEI.

## 8. Quantities

| Quantity | Unit | Meaning |
|---|---|---|
| `soil_temperature` | K | soil temperature, daily mean, per compartment |
| `soil_volumetric_water_content` | m3 m-3 | liquid water per soil volume, daily mean, per compartment |
| `litter_carbon_input` | g C m-2 d-1 | carbon in fresh litter reaching the soil, per compartment and category (`aboveground`, `belowground`, `mycorrhizal`), before any processing in the soil model |
| `litter_nitrogen_input` | g N m-2 d-1 | nitrogen in fresh litter entering the soil, per compartment |
| `nitrogen_deposition` | g N m-2 d-1 | atmospheric inorganic N deposited on the soil surface |
| `heterotrophic_respiration` | g C m-2 d-1 | CO2-C from microbial decomposition; per compartment or whole profile |
| `soil_organic_carbon_stock` | kg C m-2 | organic C in litter and soil organic matter (not microbes, not enzymes) |
| `microbial_biomass_carbon` | g C m-2 | C in active + dormant microbes |
| `leached_carbon` | g C m-2 d-1 | dissolved C leached out of the model's soil column (Millennial) |
| `dissolved_organic_carbon_transfer` | g C m-2 d-1 | DOC moved from upper to lower compartment |
| `dissolved_organic_nitrogen_transfer` | g N m-2 d-1 | DON moved from upper to lower compartment |

Fluxes (units with d-1) are **mean rates over the time step**, so they mean the same for any
step length; a total over a step is rate × step length. Full definitions, and the matching CF
standard name where one exists, are in the package file `tessera_aei/registry/quantities.yaml`.

## 9. Data catalogue

The folder `catalogue/` with the research data descriptions (not published yet):

| Folder | One file per | Contains |
|---|---|---|
| `datasets/` | dataset | file path (relative to the catalogue), SHA-256 fingerprint, time column, frequency, time zone, coverage, columns with units, source |
| `sites/` | site | location, time zone, compartments (kind, depths) with properties; every value with unit, source and derivation |
| `mappings/` | mapping version | algorithm and its parameters, each with source |
| `priors/` | prior set version | per parameter: mean, sd, lower and upper bound (truncated normal), unit, the model's own name, source (§15) |
| `management/` | management record version | site, dated events (start, end, description), source; splits evaluations into before / after (§14.1). With the kind of each event, the share of the stand removed and where the material went, it is also the input of the management module (§18) |

`validate --catalogue` checks: the site exists and agrees with the experiment (location, time
zone, compartment depths); every dataset exists, has the same kind and time zone, covers the
period (daily forcing) and is unchanged (fingerprint); every mapping exists and has the datasets
it needs; every quantity a model needs from a prescribed role is provided by that role's mapping.

Mappings (algorithms in the framework, parameters in the catalogue):

| Mapping | Provides | What it does |
|---|---|---|
| `smear2-soil-forcing` v1 | `soil_temperature`, `soil_volumetric_water_content` | gap filling in four stages (interpolation up to 14 days from each side; humus from the mineral probe + median offset; day-of-year climatology; mean), °C → K, soil-mass-weighted mean for `humus_and_mineral` |
| `smear2-soil-moisture` v1 | `soil_volumetric_water_content` | reads a complete daily dataset (soil moisture version 2, below); stops at a missing value; same weighted mean for `humus_and_mineral` |
| `hyytiala-litter-input` v1 | `litter_carbon_input` | annual budgets from the site record spread by month: aboveground by litter-trap shape (leaf + fine), belowground by fixed monthly fractions + 170 g C m-2 yr-1 restore (76/24), mycorrhizal by Gaussian weights (peak July–August) |
| `site-nitrogen-deposition` v1 | `nitrogen_deposition` | constant site value (kg N ha-1 yr-1) on the top compartment |

The aboveground surface delay is not part of the input: ORCHIMIC applies it (recipe).

**Each role gives only its own quantity.** `thermal_state` gives soil temperature and `hydrology` gives soil moisture, also when
one mapping can make both. So the two roles can use different mappings:

```yaml
thermal_state: {mode: prescribed, data: [smear2-soil-daily], mapping: {id: smear2-soil-forcing, version: 1}}
hydrology:     {mode: prescribed, data: [smear2-soil-moisture-v2], mapping: {id: smear2-soil-moisture, version: 1}}
```

**Soil moisture version 2** (dataset `smear2-soil-moisture-v2`, the standard since 2026-12-27) equals the earlier series until
2017-12-31. After that:

| Days | Organic layer (`wsoil_humus`) | Mineral A (`wsoil_A`) |
|---|---|---|
| Measured, old probes (to 2021-05-28) | as measured | as measured |
| Missing, to 2022-10-10 | −0.1200 + 0.2285 h − 0.0956 b1 + 1.5263 b2 | −0.1268 + 0.1170 h + 0.3727 b1 + 1.1520 b2 |
| From 2022-10-11 (new probes, reading x) | 0.0308 + 1.0116 A (no probe; A = scaled mineral value) | 0.0109 + 1.4685 x |

h, b1 and b2 are the SMEAR II probes near pit 50 in the organic layer, at 10 cm and at 25 cm (`wsoil_humus_p50`, `wsoil_B1_p50`,
`wsoil_B2_p50`). The regressions are fitted on 2018-01-01 to 2021-05-28 (r 0.96, residual standard deviation 0.027 m³ m⁻³). The new
probes read lower in wet soil; they are scaled by matching mean and standard deviation, with the ICOS probes at 10 cm (FLUXNET
product) as the bridge between old and new. Against pit 50, not used in that scaling, the error falls from 0.135 to 0.031 m³ m⁻³
(174 days). Six days are interpolated. Limits: pit 50 is one location; the scaling is checked independently in one wet season only;
ORCHIMIC's spin-up and parameters still come from the earlier series.

**Standard and manuscript runs.** `*-layer-standard.yaml` and all coupled experiments use version 2. `*-layer-historical.yaml` keep the
earlier series, to reproduce the manuscript; run both when comparing with it. The initialised state is the same for both: only the
forcing file that ORCHIMIC's spin-up reads counts in its identity.

## 10. Parameter sets

Folder `parameterisations/` in the catalogue, one file per parameter set and version. A
parameter set is **complete**: it gives every numeric parameter the model needs (the list is in
the registry), so nothing comes from hidden model defaults. Each parameter has:

| Field | Meaning |
|---|---|
| `value` or `formula` | the value, or a formula for a derived value (e.g. `KdesC * KBAC`) |
| `unit` | unit; "not documented" where the model does not state it (audit list) |
| `basis` | `per_hour` (the model multiplies by its step of 24 h — never pre-multiply), `per_step` (per day), `none` |
| `origin` | where the value comes from (below) |
| `uncertainty` | optional, for estimated values: `{kind: posterior, sd, lower, upper, level}` (MCMC; central interval at `level`, e.g. 0.95) or `{kind: solved_range, lower, upper}` (value solved for a target, solved again at the edges of the target's uncertainty; not a posterior interval) |
| `source` | file, chain, equation or publication |

Origins: `orchimic_default` (model default file), `orchimic_builtin` (literal in the model code),
`incubation_calibration` (CN-MFT3 vector, Huang et al. 2018), `literature`, `stage_a_fit`
(pre-calibration S0a), `mcmc_best_fit` (single-layer), `mcmc_posterior_mean` (two-layer),
`transferred_posterior_mean` (single-layer mean held fixed in two-layer), `soc_anchor_resolve`
(V_maxSS / Adj_SP for the SOC target after 600 years), `derived`.

Two-layer: values that differ between layers are given per compartment kind (`humus`,
`mineral`); all others are shared. `validate --catalogue` checks that the parameter set exists,
belongs to the experiment's model and configuration, is complete and covers its compartments.

ORCHIMIC structural settings (three microbial functional types, coupled C–N, adsorption on,
leaching and plant N uptake off, …) are fixed in the registry (`fixed_settings`) and cannot be
changed from an experiment.

Current sets: `orchimic-hyytiala-single-layer-manuscript` v1 and
`orchimic-hyytiala-two-layer-manuscript` v1 — the manuscript parameters.

## 11. Initialisation (spin-up) and checkpoints

The framework runs the method the experiment declares (§6.8) and records what happened; the
model adapter decides what one spin-up year is. For ORCHIMIC: initial pools from the site record,
constant effective soil temperature and moisture, constant legacy litter input; two-layer: humus
first, then mineral with a constant DOC input from the humus final-year respiration.

From Python (ORCHIMIC from its own repository folder):

```python
from tessera_aei.adapters import orchimic
states, outcome = orchimic.initialise(spec, catalogue, "dependencies/pORCHIMIC", checkpoints="runs/checkpoints")
```

`outcome` (stored in the Execution Record) gives per compartment: years executed, stopped early
or not, final relative change, last-year mean flux, run time and every warning with its count
and code location; and the checkpoint used.

**Checkpoints.** With a `checkpoints` folder, the state is saved as `<digest>.npz` (arrays) and
`<digest>.json` (identity and outcome). The identity is everything that determines the state:
model code digest, registry, parameter set, site record, spin-up forcing fingerprint, compartments,
recipe, native switches and initialisation method. A saved state is reused only when the identity
is identical, so a change of any input runs the spin-up again. Experiment runs and checkpoints go
to `runs/`.

Cost: about 2.7 min (single-layer) and 5.4 min (two-layer) for 600 years.

## 12. Historical run

The framework advances the model one day at a time over the experiment period and collects the
fluxes it applied; the adapter calls the model's own daily step.

```python
states, outcome = orchimic.initialise(spec, catalogue, model_dir, checkpoints="runs/checkpoints")
trajectory = orchimic.run_historical(spec, catalogue, model_dir, states, keep_states=True)
trajectory.fluxes["heterotrophic_respiration"]["humus"]     # g C m-2 d-1, one value per day
```

`trajectory` holds the dates, the daily fluxes per compartment (`heterotrophic_respiration`,
`litter_carbon_input` as applied; two-layer also `dissolved_organic_carbon_transfer` and
`dissolved_organic_nitrogen_transfer`), the final state, every daily state if `keep_states`, the
run time and the warnings. `litter_regime_step` gives the litter input of the spin-up regime and
the mean applied in the run (the step at the transition is part of the method).

ORCHIMIC inputs: soil temperature and moisture and litter input per compartment from the
prepared inputs (§9); the aboveground litter delay (recipe `aboveground_litter_delay`) is
ORCHIMIC's own and is applied to the whole period before the run, as in the manuscript (or forward only, §7). N
deposition must equal ORCHIMIC's constant site value.

Two-layer, each day: humus step; DOC export min(DOC_frac × R_h,humus, 0.95 × available C) and DON
export min(DOC/45, 0.95 × available N) leave the humus layer; the DOC enters the mineral layer as
extra carbon input. With the known issue (§7) the DON export is zero.

Accuracy: with exactly the manuscript driver's inputs, every daily state is identical. The
framework computes the inputs in a different order (differences of one last digit, ~1e-16).
Two-layer results are not affected (states within 3e-12 of their scale, R_h within 1e-14). The single-layer model amplifies such tiny
differences: daily values differ by up to ~0.3 %, annual R_h and r² by ~1e-6; rounded manuscript
values are unchanged.

Cost: about 9 s (single-layer) and 18 s (two-layer) for 1996–2026.

## 13. Running an experiment

```bash
python -m tessera_aei run experiments/orchimic-hyytiala/two-layer-historical.yaml --catalogue catalogue
```

Steps: check (structure, models, catalogue) → **resolve** → spin-up → simulation → outputs →
records. If the experiment cannot be resolved, nothing is run or written and the reasons are
printed (`NOT RUN`). A run that fails later still writes its record (`FAILED`, status `failure`).

**Model version.** Each model's working copy must be the repository named in
`implementations.<name>.version` and be at the commit its `ref` names, with no uncommitted
changes. `--allow-uncommitted` runs anyway; the record then says the code differed from the
commit (it is identified by its code digest only).

**Files** (under `--runs`, by default `runs/`):

```
checkpoints/                                  saved spin-ups (shared)
<experiment id>/<first 12 digits of the resolved digest>/
    resolved-experiment.json                  the experiment with everything pinned
    <start time UTC>/execution-record.json    what happened in this run
    <start time UTC>/outputs/<quantity>__<aggregation>__<compartments or profile>.csv + .json
```

A new run never overwrites an earlier one.

- **Resolved experiment**: the specification plus model commit and code digest, registry digest,
  complete recipes and switches, dataset fingerprints, parameter-set, site-record and mapping
  digests, state owners and warnings.
- **Execution record**: run id, start and end, environment, spin-up outcome per compartment (§11),
  simulation days, time and warnings, the input step between spin-up and run (ORCHIMIC: litter,
  g C m-2 yr-1), the digest of every output file, status and error.
- **Environment** (Execution and Calibration Records, re-evaluations): the TESSERA-AEI version
  (`tessera_aei`), the framework code that ran (`tessera_aei_source`: commit, branch, remote and `dirty` =
  uncommitted changes; `null` when the package does not run from its own git repository, e.g. an installed
  copy), Python, platform and package versions. The framework's own uncommitted changes are recorded, not
  refused; commit before runs meant to be kept.

**Outputs.** One CSV per request: a period column (`date`, `month` or `year`) and one column per
compartment (compartment ids), `profile` (sum over compartments) or, for a transfer, the
interface (`humus_0_5_to_mineral_5_30`). The JSON file next to it gives quantity, definition,
unit, CF name, aggregation, cell method, columns and the file's fingerprint.

| Aggregation | Fluxes and transfers | States (stocks, biomass) |
|---|---|---|
| `daily` | mean rate over the day | value at the end of the day |
| `monthly`, `annual` | mean rate over the period (same unit); sum = rate × `days` | `<column>_end` (end of the period), `_mean`, `_min`, `_max` |

For states, `_end` is the authoritative value: it is the state the model carries on with, and only
end values close a mass balance (stock at the end − stock at the start = net flux). Compute any
change of stock (e.g. carbon sequestration) from `_end` values, never from means. `_mean`,
`_min` and `_max` describe the period (useful for fast pools such as microbial biomass).

Monthly and annual tables also have `days` (days simulated in the period) and `complete`
(`false` for a period only partly inside the experiment, e.g. 2026, January–April).

ORCHIMIC quantities: `soil_organic_carbon_stock` = ORCHIMIC total carbon: soil organic matter
(active, slow, passive) + available + adsorbed + litter (metabolic, structural) carbon, kg C m-2
(the anchored SOC of the manuscript); it excludes microbial biomass, enzymes and the internal
labile pool. Bulk soil carbon = this + microbial biomass + enzymes. `microbial_biomass_carbon` =
active + dormant biomass (g C m-2).

Manuscript diagnostics (R_h climatology against the Di target, r², annual R_h from 1998) are
evaluation, not model output; they come with A8.

## 14. Evaluation

Each evaluation compares a model output with a **benchmark** (observations turned into the same
quantity by a catalogue mapping) and labels the result with its **evidence role**:
`calibration_target` (the model was fitted to it: agreement is not independent evidence) or
`held_out` (not used in calibration).

| Operator | What is compared |
|---|---|
| `monthly_matched` | monthly means of model and benchmark, paired where both exist |
| `climatology` | means per calendar month (12 values); metrics need at least 3 months |
| `annual_mean` | mean daily value × 365.25 (only meaningful for a benchmark covering whole years) |

Every operator is reported with two **temporal supports**:

- `manuscript`: the model averages every day (from `model_start` for climatology and annual mean),
  the benchmark only its observed days — as in the ORCHIMIC manuscript;
- `matched`: the model is first sampled on the benchmark's observed days, so both average the same
  days. With sparse benchmarks the two can differ a lot (e.g. TR1-CUT, two-layer: monthly r²
  0.798 manuscript vs 0.565 matched).

Metrics: r², RMSE, bias (model − benchmark), ratio of means (model / benchmark), N.

Benchmarks at SMEAR II (catalogue mappings): `di-rh-target` (EC-based R_h, calibration target),
`toheli-rh-proxy` (chamber R_s × 0.55; Pumpanen et al. 2015), `tr1cut-rh` (trenched TR1-CUT
efflux as is, necromass-inclusive).

Files: `evaluation/evaluation.json` in the run folder (inputs with their fingerprints, one entry
per evaluation × operator × support) and one CSV of the paired values per entry, all listed with
their digests in the execution record. `evaluate RUN_FOLDER` writes a new
`evaluations/<time>/` folder instead and leaves the run unchanged.

Check: on the manuscript runs these operators reproduce `climatology.csv`, `summary.txt`, Table 3
and the climatological r² of Figs. 4a and 5a (TR1-CUT: 0.894 / 0.928 as in the figure; the
manuscript text says 0.896 / 0.929).

### 14.1 Vegetation outputs: `vegetation_evaluation`

The vegetation source model (CASSIA) is evaluated against stand observations, which are mostly not
daily: litter collections, inventory dates, ring years. Optional section of the specification; an
experiment without it keeps its content identity.

```yaml
vegetation_evaluation:
  source: cassia
  represents: whole_stand                          # or pine: what the model's mean tree stands for
  management: {id: smear2-stand, version: 1}       # optional: dated events of the stand
  model_start: 2006-01-01                          # optional
  comparisons:
    - {id: needles_yearly, quantity: needle_litter_carbon, operator: interval_yearly, evidence: held_out,
       benchmark: {data: smear2-needle-trap-collections, mapping: {id: smear2-needle-traps-area, version: 1}}}
    - {id: basal_area, quantity: stand_basal_area, operator: snapshot, evidence: held_out, setup_years: [2008],
       benchmark: {data: smear2-stand-inventories, mapping: {id: smear2-basal-area-all, version: 1}}}
```

**Quantities**, made from CASSIA's daily outputs with the stand density of the run (the one of its
transfer mapping, N trees ha⁻¹):

| Quantity | From | Unit |
|---|---|---|
| `gross_primary_production` | as is | g C m⁻² d⁻¹ |
| `needle_litter_carbon`, `foliage_carbon_stock` | per tree × N / 10 | g C m⁻² d⁻¹, g C m⁻² |
| `stand_basal_area` | π/4 × diameter² × N | m² ha⁻¹ |
| `tree_height` | as is (compared with the basal-area-weighted mean height) | m |
| `stem_radius` | diameter / 2 | mm |

**Operators:**

| Operator | What is compared |
|---|---|
| `interval_yearly` | model summed over exactly the days of each collection, added up per calendar year (years with enough collections) |
| `interval_season` | share of the year's sum per month of collection; reported as the June–August share |
| `yearly`, `monthly` | calendar-year totals (complete years only); monthly means of the days in both |
| `snapshot` | model on the observation date |
| `increment` | change of the model over each interval (yearly ring width from `stem_radius`) |

**What the tree stands for.** `represents` holds for the whole section. Each benchmark mapping lists what it
accepts (`represents`), and `validate` and `run` refuse a benchmark of other trees. Traps, ring widths and GPP
accept both, each with its caveat in the report.

**Management.** Every result is given for all items, for those that end before the first event, and for those
that begin with or after the start of the last event. Items in between count only in "all". The simulation is
not changed.

**Evidence.** Besides `calibration_target` and `held_out` (§14), `setup_data` marks observations used to set up the
run (e.g. the start tree): agreement with them is expected. `setup_years` marks single years of a benchmark;
a result without them is added.

**Results** are in `evaluation/evaluation.json` under `vegetation` (stand density, events, per comparison the
metrics of each group), with the paired values in `vegetation__<comparison>.csv`. Metrics: means, standard error of the
benchmark (mean of the items' errors: they share traps or plots, so they are not reduced by the number of items),
ratio, bias, RMSE, and r and r² from four items on. The R_h results (`results`) are not affected.

A run made before CASSIA's GPP, diameter and height were written (2026-12-23) has to be run again for them.

## 15. Calibration

A **calibration specification** (YAML, `kind: calibration`, in `experiments/`) names an experiment
(model, site, data, period, starting parameter set) and says what to estimate and how. Example:
`experiments/orchimic-hyytiala/single-layer-calibration.yaml` (manuscript settings).

| Field | Required | Meaning |
|---|---|---|
| `schema_version`, `kind`, `identity` | yes | `"0.1"`, `calibration`, `{id, title, description}` |
| `experiment` | yes | experiment file (path relative to this file); its content becomes part of the calibration's identity |
| `implementation` | no | model name in the experiment (default `orchimic`) |
| `priors` | with a sampler | prior set `{id, version}` in the catalogue; `prior_scale` multiplies every prior sd (default 1) |
| `free` | with a sampler | parameters to estimate: `NAME` (shared) or `NAME:kind` for a parameter that differs between compartments (e.g. `VmaxSSC:humus`). Must be in the parameter set, not derived, with a prior, starting value inside the bounds |
| `shared_from` | no | `{calibration, run: latest, statistic: posterior_mean, parameters: [...]}`: these parameters are fixed at the posterior means of a finished run of another calibration (the most recent successful one, or a named run folder), which is pinned. Used for the microbial physiology two-layer shares with single-layer (D-053) |
| `candidate_initialisation` | with a sampler | initialisation of every candidate (`convergence` or `fixed_duration`, as §6.8) |
| `objective` | with a sampler | `soc_stock: {target: {kind: kg C m-2}, sigma_relative}` and/or `benchmarks: [{evaluation, operator: climatology or annual_mean, support, sigma_relative, target}]` — `evaluation` is an id of the experiment's evaluations, which must be labelled `calibration_target` |
| `sampler` | no | `{walkers, steps, burn_in, stretch: 2.0, seed, start: {around: prior_mean or parameterisation, spread: 0.5}, checkpoint_every: 10}`; walkers even and ≥ 2 × free parameters |
| `point_estimate` | with a sampler | `best_fit` (maximum log posterior after burn-in) or `posterior_mean` |
| `anchor` | no | `{solve, target: {kind: kg C m-2}, initialisation, bracket: [lo, hi], tolerance: 1e-4, band: 0.20}`: after the sampler (or alone), `solve` is found per compartment, top down, so that the SOC after `initialisation` equals the target within `tolerance` (relative); every other parameter keeps its value. With `band`, it is also solved at target × (1 ∓ band) (a range, not a posterior interval) |
| `result` | yes | `{id, version}` of the proposed parameter set; must not exist in the catalogue |

**Log posterior** (up to a constant): sum of the Gaussian log priors (−∞ outside the bounds) −
½ × [Σ ((SOC − target) / (σ × target))² + Σ climatology ((model − benchmark) / (σ × benchmark))²
+ ((annual − target) / (σ × target))²]. A candidate that fails is rejected and counted.

**Sampler**: affine-invariant ensemble MCMC, stretch move (Goodman and Weare 2010); the two
halves of the ensemble are updated in turn. Same chain as the ORCHIMIC calibration kit for the same
seed. The random-number state is saved with the chain, so `--resume` continues exactly.

**Run folder** `runs/<calibration id>/<digest12>/<UTC start>/`:

| File | Content |
|---|---|
| `../resolved-calibration.json` | the calibration with the resolved experiment, prior-set digest and the pinned shared run |
| `chain.npz` | every step: positions, log posterior and its terms; acceptance; random-number state |
| `posterior_summary.csv` | per parameter: mean, sd, 2.5/16/50/84/97.5 %, best fit, best of the final ensemble, prior, sd ratio (posterior / prior), split-R̂ |
| `posterior_correlation.csv` | correlation between parameters (e.g. V_maxSS and Adj_SP: weakly identified pairs) |
| `parameterisation.yaml` | proposed parameter set: calibrated values with origin `mcmc_best_fit` / `mcmc_posterior_mean` / `soc_anchor_resolve` / `transferred_posterior_mean`, source (run id, chain digest) and `uncertainty` (posterior sd and 2.5–97.5 % interval, or the anchor's solved range); all other values unchanged. Review it, then copy it into the catalogue's `parameterisations/` |
| `calibration-record.json` | status, settings, evaluations and failures, diagnostics, anchor evaluations, file digests |

Not yet in the framework: Morris screening and the Yan pre-calibration (backlog).

Check (VERIFIED): the sampler gives the ORCHIMIC kit's chain exactly for the same seed; for fixed
candidates, the log posterior and each of its terms equal the kit's (two-layer: SOC, climatology and
annual R_h to 1e-15, log posterior to 1e-12; single-layer: SOC identical, climatology within 5e-4,
annual R_h within 5e-5, log posterior within 0.005 — the single-layer model amplifies last-digit input
differences, I-026).

## 16. Saving and continuing a run

`run ... --save-state 2010-01-01` (repeatable) saves, at the start of that day,
`RUN_FOLDER/states/2010-01-01.npz` + `.json`:

- the complete model state (every state array of every compartment);
- the cursor (first day not yet simulated) and the days already simulated (fluxes, kept states,
  warning counts);
- the Resolved Experiment digest, the run id and a digest of the model's daily inputs for the whole
  period.

`run SPEC ... --continue-from RUN_FOLDER/states/2010-01-01.npz` continues the **same** experiment from
there: it is refused if the specification resolves to another experiment (different code, data,
parameters, recipe or period), if the daily inputs differ, or if the saved file was changed. The
inputs are prepared for the whole period, as in the original run, because some depend on the whole
period (ORCHIMIC's aboveground litter delay is rescaled with whole-period means). The continued run
skips the initialisation and writes outputs and evaluations for the whole period; its Execution Record
names the saved state (`continued_from`) and carries the earlier run's initialisation record, marked
`inherited_from: <run id>`, so every record is complete on its own. Saving does not change a run, and a continued run gives
byte-identical output files to the uninterrupted run (gate V7).

Changing anything at the restart day (forcing, parameters, period) is a different experiment with a
parent (branch), planned for a later stage.

## 17. Coupling CASSIA to ORCHIMIC (Stage B, one-way)

CASSIA (trees) can supply litter to ORCHIMIC (soil). The first coupling supplies **pine needle
litter only**; every other litter category stays prescribed as in the ORCHIMIC-alone runs
(D-069 to D-071, D-073). Details of CASSIA itself: `documentation/cassia.md`.

**How it runs.** CASSIA runs once over its own weather period (2005-2023), before ORCHIMIC's
historical run (nothing goes back from the soil to the trees yet, so this equals a day-by-day
exchange). A transfer mapping turns CASSIA's daily needle litter (kg C per tree) into ORCHIMIC's
litter input; ORCHIMIC then runs as before.

**Pinned CASSIA** (2026-12-09, D-083, D-089, D-096): 3a325df, a provisional development pin (our branch
`tree-density-input`: our stand-density input, nitrogen, complete weather and a built-in 20-year spin-up, merged
with the CASSIA author's updates up to 853f393; proposed to her as pull request josimms/CASSIA#13); runs on it are
for development and discussion, not final results. The paper runs use a version tagged by the CASSIA author once
our contributions are merged. Before: 169b1bd (2026-12-08; only the mycorrhiza differs), 90224f2 (2026-11-29).

**Setup.** `install` puts both models in `dependencies/` and builds CASSIA into `dependencies/R-library`
with the pinned commit recorded in the installed package's DESCRIPTION as `RemoteSha` / `RemoteRepo` (the run
refuses another one). The run finds that library by itself (`TESSERA_AEI_R_LIBRARY` overrides it):

```bash
export TESSERA_AEI_RSCRIPT="C:/Program Files/R/R-4.6.1/bin/Rscript.exe"   # if Rscript is not on the PATH
python -m tessera_aei install experiments/orchimic-cassia-hyytiala/single-layer-needles.yaml
python -m tessera_aei run experiments/orchimic-cassia-hyytiala/single-layer-needles.yaml --catalogue catalogue
```

**In the experiment file** (examples: `experiments/orchimic-cassia-hyytiala/single-layer-needles.yaml`,
`two-layer-needles.yaml`; each has its control in `experiments/orchimic-hyytiala/`):

- `roles.vegetation_dynamics: {mode: resolved, implementation: cassia}`;
- `implementations.cassia` with `version.ref` = the pinned commit, `configuration: standard`,
  `drivers: [cassia-hyde-weather-smear-v2]` (CASSIA's weather with measured SMEAR II PAR and soil drivers,
  gaps filled; soil moisture version 2 since 2026-12-27, same method as in §9; first complete version: `cassia-hyde-weather-smear`,
  2026-11-29; before: `cassia-hyde-weather-smear-par`, whose missing soil drivers
  switch CASSIA's root growth off in most years);
  `parameterisations.cassia: {id: cassia-hyde-notebook, version: 4}` (initial tree h0 14.8 m, D0 0.159 m:
  the basal-area mean diameter of the whole stand at 1,117 trees ha⁻¹ and the measured pine height/diameter
  ratio, D-101; before: v3, 15.3 m and 0.141 m, D-091; GPP_mean, GPP_initial; growth.myco, the share of
  photosynthesis sent to mycorrhiza, to be calibrated, D-075). `cassia-hyde-650` v2 has the pine tree for
  650 trees ha⁻¹ (h0 16.9 m, D0 0.181 m; density comparison, D-088);
- CASSIA's settings are the registry defaults (`registry/cassia.yaml`): the author's ORCHIMIC-feeding
  set-up (D-088): `leaf_mass_correction`, `root_leaf_correction`, `height_diameter_correction`,
  `leaf_area_from_leaf_mass` (fAPAR from the tree's own leaf mass), `needle_mass_grows` on;
  `growth_proxy_height` and `fapar_tian` off; `organ_level_sugar = FALSE`, the original whole-tree sugar
  model; `needle_mass_in = 0`; year-to-year carry-over (`storage_reset`, `soil_water_reset` off). Every
  CASSIA run starts with a 20-year spin-up at fixed tree size (inside CASSIA; its outputs cover only the
  weather period). Recipe options can change the set-up, e.g. `leaf_area_from_leaf_mass: "false"` with
  `fapar_tian: "true"` (no leaf-area feedback). The fixed setting `parameter_tables` says how the driver builds CASSIA's
  parameter tables: `initialize_parameters` (as the author's notebooks; default) or `package`;
  the tables actually used are written to `sources/cassia/parameters.csv`;
- CASSIA's stand density (`no_trees`, trees ha⁻¹; divides stand GPP per tree and, with the leaf-area
  feedback, turns leaf area per tree into LAI) is not set in the experiment: the framework passes the
  `stand_density` of the transfer mapping (1,117 in `hyytiala-litter-input-cassia`; 650 in
  `hyytiala-litter-input-cassia-650`), so CASSIA and the per-area conversion use the same value (D-076). It
  overrides CASSIA's own parameter-table value (Hyde 650 since the author's update);
- a workflow step `{id: vegetation, kind: simulate, implementation: cassia}` before ORCHIMIC's
  `simulate` step;
- a `transfers` section:

| Field | Meaning |
|---|---|
| `id` | name of the transfer (letters, digits, `_`) |
| `quantity` | the quantity the destination requires (`litter_carbon_input`) |
| `source` / `destination` | the two resolved models (`cassia` → `orchimic`) |
| `mapping` | the transfer mapping (`hyytiala-litter-input-cassia-needles`, v1) |
| `data` | prescribed datasets the mapping also uses (the litter traps) |

One transfer per quantity of a destination (one owner of the litter input).

**The mapping** (`catalogue/mappings/hyytiala-litter-input-cassia-needles-v1.yaml`): the prescribed
litter of Stage A (mapping `hyytiala-litter-input` v1) is computed as usual; on CASSIA's days, the
pine-needle share of the aboveground litter (111.5 of 236.4 g C m⁻² yr⁻¹, Ding et al. 2021, Table 4) is
replaced by CASSIA's needle litter × stand density / 10 (1,117 trees ha⁻¹, Schiestl-Aalto et al. 2019),
split 70/30 humus/mineral; ORCHIMIC's surface delay (M5) still applies. Outside 2005-2023 the
prescribed series is unchanged. `needles_from_source: false` gives the prescribed litter bit for bit
(the control).

**What a run keeps.** `sources/cassia/` (request, all CASSIA settings, CASSIA's daily outputs, its
carbon budget, parameter tables, R and CASSIA identity, console log); `transfers/needle_litter.csv` (daily: what
ORCHIMIC received per input category, and each litter category with its source, g C m⁻² d⁻¹). The
Execution Record has `sources` (CASSIA's run: commit, settings, digests) and `transfers` (annual means
per category and source, the check that the needle litter applied equals what CASSIA gave, CASSIA's
needle-litter C:N for comparison, a leaf-mass balance diagnostic).

**Checks** (project verification, outside this repository): CASSIA through the framework equals a direct `CASSIA_cpp()` call;
the control mapping equals the prescribed litter bit for bit; the needle replacement and the 70/30
split; the applied CASSIA litter equals what CASSIA gave; ORCHIMIC fed the transfer file reproduces
the coupled run bit for bit (replay); a coupled run continued from a saved state equals the
uninterrupted run, also with all of CASSIA's litter and from a day with litter still on the surface (CASSIA is rerun;
the continuation checks the transferred inputs are identical).

**More CASSIA litter (B2; D-077, D-078, D-094).** Mapping `hyytiala-litter-input-cassia` v1/v2 (algorithm
`litter_input_vegetation`), experiments `orchimic-cassia-hyytiala/single-layer-litter.yaml` and
`two-layer-litter.yaml`. Parameter `from_source` has one switch per CASSIA part, all `true` by default:

| Switch | CASSIA output | Replaces (prescribed) | Split between compartments |
|---|---|---|---|
| `needles` | `needle_litter_carbon_per_tree` | pine needles 111.5 of the aboveground 236.4 | like aboveground (70/30), then M5 |
| `cones` | `cone_litter_carbon_per_tree` | cones 9.3 (Portillo-Estrada et al. 2013) | like aboveground (70/30), then M5 |
| `fine_roots` | `root_litter_carbon_per_tree` | pine fine roots 32.6 (understorey 28.9 stays) | like the measured belowground litter (65/35) |
| `mycorrhiza` | `mycorrhiza_litter_carbon_per_tree` | ectomycorrhizal input 9.2 | 76/24 |
| `symbiont_carbon` | `symbiont_carbon_per_tree` (CASSIA's sugar to mycorrhiza) | the +170 belowground closure (D-078) | 76/24 |

All switches `false` gives the prescribed litter bit for bit; `needles` alone gives the B1 mapping bit for
bit. The record has `accounting_by_category` (what CASSIA gave = what was applied, per switch).

Optional parameter `belowground_closure`: `prescribed` (default: with `symbiont_carbon` off the +170 closure
stays) or `zero` (the closure is removed on CASSIA's days; needs `symbiont_carbon` off). **Version 2** of the
mapping (used by the B2 experiments since 2026-12-08, D-094) has `symbiont_carbon: false` and
`belowground_closure: zero`: since CASSIA 169b1bd the mycorrhiza is built from the symbiont carbon and turns
over in about 50 days, so that carbon reaches the soil as CASSIA's mycorrhiza litter; v1 also passed it as the
closure and counted it twice (I-040). `hyytiala-litter-input-cassia-650` v1/v2 are the same at 650 trees ha⁻¹.

**What the transfer declares.** The Execution Record describes every transferred litter category in
`transfers.<id>.contract.categories`, so a run can be read without the code:

| Field | Meaning |
|---|---|
| `material_kind`, `element` | what is transferred (e.g. fine-root turnover, carbon) |
| `source_quantity`, `source_pool` | the CASSIA output, and the pool of the tree that loses it |
| `source_unit`, `unit`, `conversion_factor` | kg C tree⁻¹ d⁻¹ → g C m⁻² d⁻¹ with stand density / 10 |
| `time_support`, `interval` | mean rate over one day |
| `input_category`, `arrival_delay` | ORCHIMIC's input category; the surface delay (M5) for aboveground litter, `null` for litter that arrives the same day |
| `destination_split` | part that goes to each compartment (sum 1) |

`contract` also holds the mapping's id and version and the litter quality ORCHIMIC uses (C:N and lignin fraction per compartment).
`uncertainty` is `null`: CASSIA gives none. A run stops if a source quantity has another unit, element or time support than
the mapping converts, if the depth parts do not sum to 1, or if CASSIA's output is not one complete row per day (a gap would otherwise
be filled with prescribed litter without notice).

**Time.** CASSIA and ORCHIMIC exchange daily values, with no averaging or interpolation between them. CASSIA decides when litter is shed; ORCHIMIC's delay
is the time aboveground litter then stays on the surface, a separate process, so the season is not applied twice.

**Budgets from tree to soil.** Every coupled run checks the whole chain and writes the result in its Execution
Record. Residuals are recorded, never corrected.

| Link | Where in the record | What is checked |
|---|---|---|
| CASSIA's pools | `sources.cassia.donor_budget` | needles, fine roots, mycorrhiza and the mycorrhiza's sugar reserve change every day by growth − litter; the cones shed equal the bud growth since the last shedding; sugar and starch change by GPP − growth − respiration − carbon to symbionts. `closed` is true when all residuals are within rounding |
| CASSIA → transfer | `transfers.<id>.accounting` | what CASSIA gave × stand density / 10 = what was applied, per category and day |
| Transfer → ORCHIMIC | `transfers.<id>.soil_receipt` | what ORCHIMIC took in, after its surface delay (M5), = what was transferred. The delay moves carbon in time, so the totals agree over the whole run and differ slightly on CASSIA's days. With the forward-only delay the litter on the surface at the start and end is listed and counted |
| Nitrogen | `transfers.<id>.nitrogen_accounting` | the nitrogen CASSIA's litter holds against the nitrogen ORCHIMIC adds |

CASSIA lends sugar to stem cells while they enlarge and takes it back some days later, without writing this out. The
sugar check therefore allows a loan: it may never be negative, and must be back to zero (within 1 mg C per tree) at
the end of each year. The largest loan is recorded. With `organ_level_sugar` on, CASSIA writes no respiration and
the sugar check is left out. Files: `sources/cassia/budget.csv` (daily pools and fluxes, kg C per tree) and
`budget_residuals.csv`.

**Nitrogen is not conserved across the coupling, by design.** The transfer carries carbon only; ORCHIMIC gives all litter one
C:N per compartment (its own parameter), while CASSIA has its own C:N per litter type. The residual (received − given)
is the nitrogen the coupled system adds (> 0) or loses (< 0). CASSIA has no nitrogen for cones, so cones are left out
of the residual.

**Comparing with the control and checking CASSIA:** the comparison and checking scripts for these runs are part
of the project verification, outside this repository.

## 18. Management of the stand

The role `management_disturbance` simulates dated events in a coupled run (§17). Module `management`; dead wood in `dead_wood`.

```yaml
management_disturbance: {mode: prescribed, data: [smear2-dead-wood-temperature], mapping: {id: smear2-management, version: 3}}
```

It works between the models, after the litter transfer:

1. From the first day of an event, the litter of the removed trees stops. The share grows evenly over the days of the event.
2. The foliage, fine roots and mycorrhiza of the removed trees become litter, spread evenly over the event.
3. Their wood goes into dead-wood pools that belong to the soil role. It never enters the soil model.
4. Days before the first event stay identical to the run without management, bit for bit.

### 18.1 What it needs

- a management record (§9) whose events have `kind` (`thinning`, `understorey_clearing`), `trigger: date`, and, if used,
  `stand_reduction` (share removed), `living_carbon_removed` and `materials`. Each material has a source pool, an amount in g C m⁻²
  and a destination: `litter` (foliage), `dead_wood`, `exported` or `not_represented` (wood);
- a litter transfer from a vegetation model with its parts (`from_source`, §17);
- the soil model's surface delay with `calculation: forward_only` (§7), and events after its history years.

`validate` refuses anything else. Calibration of an experiment with management is not available.

### 18.2 Settings of the mapping (algorithm `management`; all required unless marked)

| Parameter | Meaning |
|---|---|
| `record` | id and version of the management record |
| `reduce_stand` | per litter part, `true` = multiplied by (1 − share removed): `needles`, `cones`, `fine_roots`, `mycorrhiza`, `symbiont_carbon`, `other_aboveground`. It also applies on days when the part is prescribed (after the vegetation model's last day) |
| `fine_residue` | `true` = the removed share of the vegetation model's own needles, fine roots and mycorrhiza (stock on the day before the event) becomes litter, so carbon is conserved between the models. Foliage of trees the model does not have (understorey) comes from the record |
| `woody_residue` | `release` = dead-wood pools; `not_represented` = only listed in the ledger |
| `foliage_residue_delay_days` | `null` = the soil model's own surface delay; a number = mean days of an exponential delay for the foliage residue only |
| `fine_root_residue_delay_days` | optional; mean days of an exponential delay for the fine-root residue. Absent or `null` = no delay |
| `dead_wood_decay` | per material `k`, `low`, `high` in yr⁻¹, first order |
| `dead_wood_temperature` | optional; the rates follow a daily temperature. Absent = the same rate every day |

`dead_wood_temperature` holds:
- `response`: `chen2000` (Q10 = 4.31 exp(−0.036 T), T in °C, integrated to a rate) or `q10` with the number `q10` (constant);
- `reference_period`: two dates. The factor is 1 on average over them, so `k` belongs to that climate and warmer years decay faster;
- `columns`: per material, the temperature column (°C) of the mapping's one dataset, which the role also names in `data`.

The dataset must be complete from the first event to the end of the run and over the reference period; nothing is filled.

### 18.3 What it writes

| File in the run folder | Content (daily) |
|---|---|
| `management/litter.csv` | litter given to the soil model, share of the stand left, reduction and residue per part |
| `management/dead_wood.csv` | per material: added, stock, release, and `rate_factor` when the rate follows temperature |
| `management/respiration.csv` | R_h of the soil model, of dead wood (with low and high rate), and their sum |

`transfers/<id>.csv` keeps the litter before the management. The execution record gets `management`: every event with its materials and
destinations (the ledger), the station's balance, the litter balance with its residual, the dead wood released and left, and the
mean rate factor of each year.

### 18.4 Limits

- The vegetation model's tree is not cut: the remaining trees get no more light or water, and their litter does not recover.
- Soil temperature and moisture are measured inputs, equal in both runs. The difference between the runs is the effect of litter and
  wood only, not the whole effect of the thinning.
- `heterotrophic_respiration` and the evaluations are the soil model's R_h without dead wood. The sum is in `management/respiration.csv`.
- All carbon lost from dead wood is counted as CO₂; the fragments that enter the soil are not known.
- Dead wood does not respond to moisture: no wood moisture is available. In dry summers the release is probably too high.
- Nitrogen in residue and dead wood is not followed; the ledger says "unknown". The soil model gives fine residue its own litter C:N.

### 18.5 Dead wood and residue: values, ranges and evidence

Values of the management mapping of SMEAR II, version 3. Rates are k in yr⁻¹, first order, at the mean climate of 2006–2018. The rate given to each part is our choice.
The ranges are the `low` and `high` runs of `respiration.csv`.

| Part | k | Range | Temperature | Evidence |
|---|---|---|---|---|
| Stumps, also of the understorey | 0.058 | 0.048–0.10 | organic layer | Scots pine stumps 0.058 ± 0.007 (carbon) [1]. Low: whole pine stumps, southern Finland, above ground [8]. High: pine, first 5 years, calculated from [1], Table 7 |
| Coarse roots (> 1 cm), also of the understorey | 0.045 | 0.024–0.077 | organic layer | Between spruce roots of 5–10 cm (0.044) and > 10 cm (0.031) in the first 10 years, fitted by us to [9], and about 0.058 for 3 cm, our estimate with the size curve of [7]. Low: spruce > 10 cm over 40 years [9]; Scots pine, spruce, birch and fir together give 0.025 [10]. High: ponderosa pine [11] |
| Branches | 0.127 | 0.089–0.127 | air | Scots pine branches > 10 mm 0.127 (mass) [2]; 10 mm 0.089, calculated from the 8-year mass loss in [3] |
| Tops and stem wood | 0.043 | 0.043–0.058 | air | Scots pine branches 30–40 mm, calculated from the 8-year mass loss in [3]; high: stumps [1] |
| Understorey stems | 0.089 | 0.043–0.127 | air | as branches of 10 mm [3]; range from the two rows above |
| Needle and fine-root residue: mean delay | 1,418 days (k 0.258) | k 0.15–0.4 | – | Scots pine needles lost 22.7 % in the first year [3]; range quoted in [4] |

Stumps and coarse roots are one amount in the station's data. Stumps are 24 % of it for the thinning and 16 % for the understorey: our calculation, tree by tree, with the equations of [12].

| Choice | Value | Compare with | Evidence | How firm |
|---|---|---|---|---|
| Response to temperature | Q10 = 4.31 exp(−0.036 T) | constant Q10 of 2.0 and 3.0 | Dead conifer roots, laboratory: 3.99 at 5–10 °C, 2.4 at 10–15, 2.0 at 15–30; the authors advise against a constant 2 [5]. Residue, laboratory: spruce 2.0 (12–20 °C) and 1.6 (20–28), birch 2.4 and 1.9, calculated from [6] | Two laboratory studies; field months fit a constant Q10 equally well. Extrapolated below 5 °C |
| Temperature | air above ground, organic layer below | organic layer for all | Monthly field CO₂ of residue [6] follows air better than the organic layer; a study at the station used soil temperature for dead roots, with a constant Q10 of 2.5 [7] | Tested above ground only |
| Climate of the rates | mean of 2006–2018 | – | Assumption | Not tested: no data |

**Weakest value:** coarse roots. No rate of Scots pine roots of 1–5 cm in boreal forest was found.

**Effect at SMEAR II** (g C m⁻² yr⁻¹; the soil model's own R_h does not change):

| | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 |
|---|---|---|---|---|---|---|
| Version 3 | 94 | 88 | 78 | 73 | 73 | 63 |
| Version 2 | 91 | 89 | 82 | 75 | 69 | 63 |

November–March share of the total R_h, 2020–2023: 24.9 % (single-layer) and 24.3 % (two-layer); version 2: 29.1 and 28.4 %.
Constant Q10 of 2.0 or 3.0: 92 or 93 g C m⁻² in 2020, winter share 26.3 or 25.1 % (single-layer). All rates at `low` or `high` together: 60 or 126 g C m⁻² in 2020.

**Version 2** (kept, gives the same results as before): the same rate every day; stumps and coarse roots together at 0.058 (0.051–0.065).

References: [1] Palviainen et al. 2010, https://doi.org/10.1016/j.foreco.2009.10.034. [2] Vávřová et al. 2009, https://doi.org/10.1016/j.foreco.2008.09.017.
[3] Hyvönen et al. 2000, https://doi.org/10.1016/S0378-1127(99)00092-4. [4] Aslan et al. 2024, https://doi.org/10.1016/j.agrformet.2024.110061.
[5] Chen et al. 2000, https://doi.org/10.1016/S0378-1127(00)00411-4. [6] Laihonen et al. 2024, https://doi.org/10.1007/s10342-024-01688-8.
[7] Ryhti et al. 2021, https://doi.org/10.1016/j.agrformet.2020.108266. [8] Shorohova et al. 2012, https://doi.org/10.1016/j.foreco.2011.09.006.
[9] Palviainen and Finér 2015, https://doi.org/10.1016/j.foreco.2015.08.036. [10] Shorohova and Kapitsa 2016, https://doi.org/10.1007/s10342-016-0957-8.
[11] Chen, H. 1999, PhD thesis, Oregon State University, Table 2-6. [12] Repola 2009, http://www.metla.fi/silvafennica/full/sf43/sf434625.pdf.

## 19. Century and Millennial v2

Two soil models to compare with ORCHIMIC: Century (soil carbon part; first-order pools) and Millennial version 2 (microbes, mineral-associated
carbon, aggregates). Both are R functions of the same authors (https://github.com/rabramoff/Millennial, branch `v2`, MIT; Abramoff et al. 2022 [1]; Century after
Parton et al. 1987). The framework runs their files unedited, from a pinned copy. Carbon only, one soil layer.

**Install and run** (needs R; `deSolve` and `rootSolve` are installed into `dependencies/R-library`):

```bash
python -m tessera_aei install EXPERIMENT.yaml
python -m tessera_aei run EXPERIMENT.yaml --catalogue catalogue
```

```yaml
implementations:
  century:                                   # or millennial
    implementation: century
    version: {repository: rabramoff/Millennial, ref: eb3301b827060127427ae1b287770a155c006500}
    configuration: single_layer
initialisation:
  century:
    method: convergence                      # or fixed_duration
    max_years: 3000
    min_years: 20
    tolerance: 1.0e-5                        # relative change of total carbon in one year
    settings: {mean_year: {first_year: 1998, last_year: 2017}, litter_regime: legacy}
```

### 19.1 Inputs and outputs

| | Century | Millennial v2 |
|---|---|---|
| Daily inputs | soil temperature, soil water, litter carbon (all categories together) | same |
| Site record | `silt_clay_fraction`, `litter_lignin_fraction` | `silt_clay_fraction`, `ph_water`, `porosity`, `soil_mass` |
| `heterotrophic_respiration` | litter − change of the pools (its only loss) | the model's own CO2 |
| `soil_organic_carbon_stock` | all five pools | POM + LMWC + AGG + MAOM |
| `microbial_biomass_carbon` | – | MIC |
| `leached_carbon` | – | litter − change of the pools − CO2 |

Optional, off by default: `aboveground_litter_delay: {kernel: gamma, shape: 2, mean_days: 180, calculation: forward_only, history_years: 9}`, the surface delay of ORCHIMIC
(§7). These models have their own litter pools and the 180 days were tuned with ORCHIMIC, so it is for comparison only.

Not available yet, refused with a message: inputs from another model (`transfers`), management, saved states, calibration.

### 19.2 Two constants of the authors' code that are site values in the paper

The code is not edited; the parameter next to the constant is scaled, so the equation of the paper results.

| Model | Paper | Code | What the framework passes |
|---|---|---|---|
| Millennial, eq. 11 | capacity = depth × bulk density × silt+clay × `param_pc` | no depth (1 m) | soil mass per area (depth × bulk density) as `param_bulkd` |
| Century, eq. B3 | texture effect = `c1` − `c2` × silt+clay | silt+clay = 80 % | `c2` × silt+clay / 0.80 |

Century's field capacity (0.39) is also fixed in the code; it stays at 0.39, the paper's default.

### 19.3 Parameters

Each model has two published sets: the defaults, and the values fitted by the authors to all their data (Tables A1 and A2 of [1]). None is fitted to SMEAR II.
Century's structural litter rate is 0.01 d⁻¹ in the paper (Table A2) and 0.1 d⁻¹ in the authors' file `soilpara_in_century.txt`; we use the paper's value.

### 19.4 Time step and spin-up

- Runge-Kutta 4, one step per day, as the authors. Each day is integrated with its own inputs, so the litter of a day is exactly what enters that day.
- Spin-up: the authors' steady-state solver for the mean inputs, then the mean year of soil temperature and water repeated, with constant litter of the chosen regime, until the total carbon
  changes less than `tolerance` in a year. Not stored as a checkpoint; Century needs about 2 minutes.

### 19.5 Checks

- Same numbers as the authors' `Run_Model` for their example year (two years, every day, all pools).
- Same as the equations of the paper programmed independently, three real years (relative difference below 1e-9).
- Eight steps per day instead of one, 1996–2026: monthly R_h changes by at most 0.02 %. Above about 17 °C for several weeks the one-day step of Millennial (default parameters) can become
  unstable; SMEAR II soil does not stay that warm.

### 19.6 Limits

- The authors tested Millennial v2 against carbon stocks only, not its behaviour in time [1].
- Yearly R_h says little about these models: over decades it follows the litter input, which is the same for all. Compare the season, the stock and the responses.
- At SMEAR II, ORCHIMIC is calibrated to the site and these models are not. Say so with every comparison.

[1] Abramoff et al. 2022, https://doi.org/10.1016/j.soilbio.2021.108466.
