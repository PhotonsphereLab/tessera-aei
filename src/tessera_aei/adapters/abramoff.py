"""Adapter for Century and Millennial v2 (R code of https://github.com/rabramoff/Millennial, branch v2, MIT).

Both models are functions of one repository with the same interface (Abramoff et al. 2022,
https://doi.org/10.1016/j.soilbio.2021.108466; Century after Parton et al. 1987). The authors' files are sourced,
unedited, from the pinned copy by ``abramoff_driver.R`` (run with ``Rscript``; R packages deSolve and rootSolve in
``dependencies/R-library``). Environment: ``TESSERA_AEI_RSCRIPT``, ``TESSERA_AEI_R_LIBRARY`` as for CASSIA.

Site values reach the models through their parameters. Two are fixed in the authors' code but are site values in
the paper; the parameter next to them is scaled so that the paper's equation results:

- Millennial, eq. 11: storage capacity = depth x bulk density x silt+clay x pc. The code leaves out depth (1 m);
  ``param_bulkd`` is used only there and gets the soil mass per area [kg m-2] = depth x bulk density.
- Century, eq. B3: texture effect = c1 - c2 x silt+clay. The code has 80 % in place of the site's silt+clay;
  ``c2`` is used only there and gets c2 x (site silt+clay) / 0.80.

One soil compartment; litter of all categories together, as shed (or with the optional surface delay). CO2: a
state of Millennial's own; Century returns pools only, so CO2 = litter - change of its pools (its only loss).
"""

from __future__ import annotations

import csv
import os
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

from tessera_aei import compatibility, provenance, records, simulation
from tessera_aei import inputs as framework_inputs
from tessera_aei.adapters import cassia, orchimic
from tessera_aei.catalogue import Catalogue
from tessera_aei.registry import Registry, default_registry
from tessera_aei.specification import ExperimentSpecification

DRIVER = Path(__file__).resolve().parent / "abramoff_driver.R"
R_PACKAGES = ("deSolve", "rootSolve")
DAYS_PER_YEAR = 365.25
LITTER_CATEGORIES = ("aboveground", "belowground", "mycorrhizal")
CODE_CLAY_SILT = 0.80                                     # fixed in derivs_Century.R
MODELS = {
    "century": {"derivs_file": "R/models/derivs_Century.R", "derivs": "derivs_Century", "co2_state": "no",
                "pools": ("StrLitter", "MetLitter", "ACTIVE", "SLOW", "PASSIVE")},
    "millennial": {"derivs_file": "R/models/derivs_V2_MM.R", "derivs": "derivs_V2_MM", "co2_state": "yes",
                   "pools": ("POM", "LMWC", "AGG", "MIC", "MAOM")},
}
CODE_FILES = ("R/models/derivs_Century.R", "R/models/derivs_V2_MM.R", "R/simulation/run_functions.R")
MICROBES = "MIC"


def source_identity(model_dir: Path | str) -> dict:
    """Repository state and digest of the authors' files used."""
    model_dir = Path(model_dir)
    found = [provenance.file_record(model_dir / f, model_dir) for f in CODE_FILES]
    return {"repository_state": provenance.git_state(model_dir), "code_digest": provenance.content_digest(found)}


def install(model_dir: Path, commit: str, repository: str, dependencies: Path, log=print) -> None:
    """Install the missing R packages into ``<dependencies>/R-library`` (the model's own files need no build)."""
    lib = Path(dependencies) / cassia.R_LIBRARY
    lib.mkdir(parents=True, exist_ok=True)
    missing = [p for p in R_PACKAGES if not (lib / p / "DESCRIPTION").is_file()]
    if not missing:
        return
    log(f"  installing R packages {' '.join(missing)} into {lib}")
    names = ", ".join(repr(p) for p in missing)
    code = f"install.packages(c({names}), lib={lib.as_posix()!r}, repos={cassia.CRAN!r})"
    done = subprocess.run([cassia.rscript(), "--vanilla", "-e", code], capture_output=True, text=True)
    if done.returncode != 0 or any(not (lib / p / "DESCRIPTION").is_file() for p in missing):
        raise RuntimeError(f"installing R packages failed:\n{done.stderr[-2000:]}")


# ------------------------------------------------------------------ parameters and inputs

def _model(spec: ExperimentSpecification, name: str) -> str:
    return spec.implementations[name].implementation


def _kind(spec: ExperimentSpecification) -> str:
    (compartment,) = spec.domain.compartments
    return compartment.kind


def model_parameters(spec: ExperimentSpecification, catalogue: Catalogue, name: str) -> dict[str, float]:
    """Parameters as the authors' function takes them: the parameterisation plus the site values."""
    ref = spec.parameterisations[name]
    p = {k: float(v) for k, v in catalogue.parameterisations[(ref.id, ref.version)].resolve().items()}
    site = {k: v.value for k, v in catalogue.sites[spec.domain.site].compartment(_kind(spec)).properties.items()}
    clay_silt = float(site["silt_clay_fraction"])
    if _model(spec, name) == "century":
        return {**p, "c2": p["c2"] * clay_silt / CODE_CLAY_SILT, "LigFrac": float(site["litter_lignin_fraction"])}
    return {**p, "param_pH": float(site["ph_water"]), "porosity": float(site["porosity"]),
            "param_bulkd": float(site["soil_mass"]), "param_claysilt": 100.0 * clay_silt}


def gamma_kernel(mean_days: float, shape: float) -> np.ndarray:
    """Share of litter arriving 0, 1, ... days after shedding (sum 1): gamma density at whole days, cut at six
    times the mean, as ORCHIMIC's surface delay."""
    days = np.arange(int(max(60, 6 * mean_days)), dtype=float)
    density = np.where(days > 0, days ** (shape - 1.0) * np.exp(-days * shape / mean_days), 0.0)
    return density / density.sum()


def daily_inputs(spec: ExperimentSpecification, catalogue: Catalogue, name: str,
                 registry: Registry | None = None) -> tuple[pd.DataFrame, dict | None]:
    """Daily soil temperature [degC], soil water [m3 m-3] and litter carbon reaching the soil [g C m-2 d-1];
    and, with the surface delay, the litter on the surface at the start and end [g C m-2]."""
    kind = _kind(spec)
    prepared = framework_inputs.prepare(spec, catalogue)
    litter = prepared["litter_carbon_input"][kind]
    unknown = sorted(set(litter) - set(LITTER_CATEGORIES))
    if unknown:
        raise ValueError(f"{kind}: unknown litter categories {unknown}")
    delay = compatibility.full_recipes(spec, registry)[name]["aboveground_litter_delay"]
    above, surface = np.asarray(litter["aboveground"], dtype=float), None
    if delay is not None:
        above, start, end = orchimic.forward_delay(gamma_kernel(delay["mean_days"], delay["shape"]), above,
                                                   prepared["dates"], delay["history_years"])
        surface = {kind: {"start": start, "end": end}}
    table = pd.DataFrame({
        "soil_temperature": np.asarray(prepared["soil_temperature"][kind], dtype=float) - 273.15,
        "soil_water": np.asarray(prepared["soil_volumetric_water_content"][kind], dtype=float),
        "litter": above + litter["belowground"] + litter["mycorrhizal"]}, index=prepared["dates"])
    if not np.isfinite(table.to_numpy()).all():
        raise ValueError("daily inputs have missing values")
    return table, surface


def spinup_litter(spec: ExperimentSpecification, catalogue: Catalogue, name: str,
                  registry: Registry | None = None) -> float:
    """Litter input of the spin-up regime [g C m-2 yr-1], as ORCHIMIC's."""
    regime = compatibility.full_initialisation_settings(spec, registry)[name]["litter_regime"]
    return orchimic.OrchimicAdapter._litter_budget(catalogue.sites[spec.domain.site], _kind(spec), regime)


def mean_year(table: pd.DataFrame, first: int, last: int) -> pd.DataFrame:
    """Mean of each calendar day over the years ``first`` to ``last`` (365 days, without 29 February)."""
    dates = table.index
    if dates[0] > pd.Timestamp(first, 1, 1) or dates[-1] < pd.Timestamp(last, 12, 31):
        raise ValueError(f"spin-up mean year {first}-{last} is not inside the experiment period")
    used = table[(dates.year >= first) & (dates.year <= last) & ~((dates.month == 2) & (dates.day == 29))]
    return used.groupby([used.index.month, used.index.day]).mean().reset_index(drop=True)


# ------------------------------------------------------------------ R

def _write_pairs(path: Path, values: dict) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["name", "value"])
        writer.writerows([k, repr(float(v)) if isinstance(v, (float, np.floating)) else v] for k, v in values.items())


def _read_pairs(path: Path) -> dict[str, str]:
    with path.open(encoding="utf-8") as f:
        return {row["name"]: row["value"] for row in csv.DictReader(f)}


def drive(model: str, model_dir: Path | str, parameters: dict[str, float], forcing: pd.DataFrame,
          state: dict[str, float] | None = None, method=None, inputs: str = "daily", steps_per_day: int = 1) -> dict:
    """One call of the driver. Without ``state``: spin-up by ``method``, returns {state, summary, environment}.
    With ``state``: a run over ``forcing``, returns {states (one row per day, its end), environment}."""
    entry = MODELS[model]
    config = {"mode": "spinup" if state is None else "run", "model_dir": Path(model_dir).resolve().as_posix(),
              "derivs_file": entry["derivs_file"], "derivs": entry["derivs"], "pools": " ".join(entry["pools"]),
              "co2_state": entry["co2_state"], "inputs": inputs, "steps_per_day": steps_per_day}
    if state is None:
        config["method"] = method.method
        if method.method == "convergence":
            config.update(max_years=method.max_years, min_years=method.min_years, tolerance=method.tolerance)
        else:
            config["max_years"] = method.years
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        _write_pairs(work / "config.csv", config)
        _write_pairs(work / "parameters.csv", parameters)
        forcing.to_csv(work / "forcing.csv", index=False, float_format="%.17g")
        if state is not None:
            _write_pairs(work / "state.csv", {k: float(v) for k, v in state.items()})
        env = dict(os.environ, R_LIBS=str(cassia.r_library(model_dir)))
        done = subprocess.run([cassia.rscript(), "--vanilla", str(DRIVER), work.as_posix()], env=env,
                              capture_output=True, text=True)
        if done.returncode != 0:
            raise RuntimeError(f"{model} failed in R:\n{done.stderr[-2000:]}")
        out = {"environment": _read_pairs(work / "environment.csv")}
        if state is None:
            out["state"] = {k: float(v) for k, v in _read_pairs(work / "state_out.csv").items()}
            out["summary"] = _read_pairs(work / "summary.csv")
        else:
            out["states"] = pd.read_csv(work / "states.csv", float_precision="round_trip")
            if len(out["states"]) != len(forcing):
                raise RuntimeError(f"{model}: {len(out['states'])} days returned, {len(forcing)} expected")
    return out


# ------------------------------------------------------------------ adapter protocol

def initialise(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str, name: str,
               registry: Registry | None = None, checkpoints: Path | str | None = None
               ) -> tuple[dict, records.InitialisationOutcome]:
    """The authors' steady state for the mean inputs, then the mean year repeated (method semantics as in
    ``initialisation``; metric: carbon of all pools). Always computed; ``checkpoints`` is not used."""
    registry = registry or default_registry()
    begin = time.perf_counter()
    years = compatibility.full_initialisation_settings(spec, registry)[name]["mean_year"]
    table, _ = daily_inputs(spec, catalogue, name, registry)
    forcing = mean_year(table, int(years["first_year"]), int(years["last_year"]))
    forcing["litter"] = spinup_litter(spec, catalogue, name, registry) / DAYS_PER_YEAR
    made = drive(_model(spec, name), model_dir, model_parameters(spec, catalogue, name), forcing,
                 method=spec.initialisation[name])
    s = made["summary"]
    kind = _kind(spec)
    outcome = records.CompartmentInitialisation(
        executed_years=int(float(s["years"])), stopped_early=s["stopped_early"] == "TRUE",
        final_relative_change=float(s["final_relative_change"]), last_year_mean_flux=float(s["last_year_mean_flux"]),
        seconds=time.perf_counter() - begin)
    return ({kind: {k: np.array(v) for k, v in made["state"].items()}},
            records.InitialisationOutcome(method=spec.initialisation[name].method, compartments={kind: outcome}))


def run_historical(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str, initial_states: dict,
                   name: str, registry: Registry | None = None, keep_states: bool = True, start=None,
                   input_digest: str | None = None, save_days: frozenset = frozenset(), on_save=None,
                   transferred: dict | None = None) -> simulation.Trajectory:
    """Run over the experiment period. Transfers and saved states are refused (registry ``not_supported``)."""
    if transferred or start is not None or save_days:
        raise NotImplementedError(f"{name}: transfers and saved states are not supported")
    begin = time.perf_counter()
    model, kind = _model(spec, name), _kind(spec)
    table, surface = daily_inputs(spec, catalogue, name, registry)
    state = {k: float(v) for k, v in initial_states[kind].items()}
    made = drive(model, model_dir, model_parameters(spec, catalogue, name), table, state=state)
    days, pools = made["states"], list(MODELS[model]["pools"])
    litter = table["litter"].to_numpy()
    change = np.diff(days[pools].sum(axis=1).to_numpy(), prepend=sum(state[p] for p in pools))
    fluxes = {"litter_carbon_input": {kind: litter}}
    if MODELS[model]["co2_state"] == "yes":
        respired = np.diff(days["CO2"].to_numpy(), prepend=0.0)
        fluxes["leached_carbon"] = {kind: litter - change - respired}
    else:
        respired = litter - change
    fluxes["heterotrophic_respiration"] = {kind: respired}
    states = {p: days[p].to_numpy() for p in pools}
    return simulation.Trajectory(
        dates=table.index, fluxes=fluxes, final_state={kind: {p: np.array(v[-1]) for p, v in states.items()}},
        states={kind: states}, seconds=time.perf_counter() - begin, surface_litter=surface,
        environment=made["environment"])


def extract(spec: ExperimentSpecification, catalogue: Catalogue, trajectory: simulation.Trajectory,
            quantity: str) -> dict[str, np.ndarray]:
    """Daily values of a registry quantity in its unit."""
    if quantity in trajectory.fluxes:
        return dict(trajectory.fluxes[quantity])
    ((kind, states),) = trajectory.states.items()
    if quantity == "soil_organic_carbon_stock":
        return {kind: sum(v for k, v in states.items() if k != MICROBES) / 1000.0}
    if quantity == "microbial_biomass_carbon" and MICROBES in states:
        return {kind: states[MICROBES]}
    raise ValueError(f"cannot extract '{quantity}'")


def input_transition(spec: ExperimentSpecification, catalogue: Catalogue, trajectory: simulation.Trajectory,
                     name: str, registry: Registry | None = None) -> dict:
    """Litter input of the spin-up regime and mean applied in the run [g C m-2 yr-1]."""
    kind = _kind(spec)
    applied = trajectory.fluxes["litter_carbon_input"][kind]
    return {kind: {"spinup": spinup_litter(spec, catalogue, name, registry),
                   "run_mean": float(np.mean(applied) * DAYS_PER_YEAR)}}
