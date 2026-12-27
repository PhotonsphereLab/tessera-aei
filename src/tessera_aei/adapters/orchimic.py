"""ORCHIMIC adapter.

ORCHIMIC is not part of TESSERA-AEI: it is loaded at run time from a local copy of its own
repository (``model_dir``). The adapter

- builds ORCHIMIC's model arguments from a parameterisation (with ORCHIMIC's array shapes) and
  the fixed settings of the registry, and its layer properties from the site record;
- sets ORCHIMIC's switches (recipe and switch parameters) in the process environment for the
  duration of a session and restores the environment afterwards;
- initialises ORCHIMIC with its own functions (initial pools ``spinup._init_state``, one year
  ``spinup._iterate_to_eq_single``, effective forcing ``spinup._load_smear_forcings``, metric
  ``spinup._tc_total``) driven by the framework's initialisation engine;
- runs the historical period one day at a time with ORCHIMIC's own daily step
  (``spinup._step_one``; two-layer ``spinup.step_two_layer``) and aboveground litter delay
  (``spinup.apply_aboveground_delay``), driven by the framework's simulation loop.
"""

from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from tessera_aei import checkpoint, compatibility, initialisation, provenance, records, simulation
from tessera_aei import identity as ident
from tessera_aei.catalogue import Catalogue, Site
from tessera_aei.parameterisation import Parameterisation
from tessera_aei.registry import Registry, default_registry
from tessera_aei.specification import ExperimentSpecification

MODULES = ("ORCHIMIC", "spinup", "parameters", "parameters_default", "job")
CODE_FILES = ("ORCHIMIC.py", "spinup.py", "parameters.py", "parameters_default.py", "job.py", "par/CN_MFT3.npy")
HOURS_PER_YEAR = 8766.0                      # ORCHIMIC's convention (365.25 d)

# Shapes of microbe_growth arguments as ORCHIMIC builds them (spinup._build_static_args).
SHAPE_1 = {"VmaxUptake_refin", "dMFTref", "Kein", "Kr_ref", "b", "VmaxLMC", "KMLC", "VmaxSSC", "KMSC",
           "KdesC", "KabsC", "CAE", "Adj_SA", "Adj_SP", "Ke_min", "KM_uptake", "KlossC", "KlossN",
           "KlossN2", "LMtoSS", "LStoSS", "expc", "efLS", "efSA", "efSS", "efSP", "KME_FOM", "KME_SOM",
           "KME_Avail"}
SHAPE_4 = {"ELrin"}
SHAPE_4x1 = {"BCN", "ECN"}
NOT_ARGUMENTS = {"KBAC", "doc_frac"}         # used to derive arguments, not passed to microbe_growth

# Site record property -> ORCHIMIC layer key
LAYER_KEYS = {"ph_water": "pH", "microbial_ph_optimum": "pHs", "clay_fraction": "clay",
              "porosity": "yan_phi", "moisture_optimum_prior": "yan_theta_op",
              "initial_total_carbon": "TC_init", "soil_c_to_n": "SCN",
              "litter_lignin_fraction": "lignin", "litter_c_to_n": "LCNin", "soil_mass": "mass_kgm2"}


class OrchimicAdapter:
    def __init__(self, model_dir: Path | str, registry: Registry | None = None):
        self.model_dir = Path(model_dir).resolve()
        self.registry = registry or default_registry()
        self.entry = self.registry.implementations["orchimic"]

    # ------------------------------------------------------------ identity
    def source_identity(self) -> dict:
        records = [provenance.file_record(self.model_dir / f, self.model_dir) for f in CODE_FILES]
        return {"repository_state": provenance.git_state(self.model_dir),
                "code_digest": provenance.content_digest(records)}

    # ------------------------------------------------------------ arguments
    def model_arguments(self, parameterisation: Parameterisation, kind: str | None) -> dict[str, Any]:
        values = parameterisation.resolve(kind)
        args: dict[str, Any] = {}
        for name, value in values.items():
            if name in NOT_ARGUMENTS or name in self.entry.native_switches.parameters:
                continue
            if name in SHAPE_1:
                args[name] = np.asarray(value, dtype=float).reshape(1)
            elif name in SHAPE_4:
                args[name] = np.asarray(value, dtype=float).reshape(4)
            elif name in SHAPE_4x1:
                args[name] = np.asarray(value, dtype=float).reshape(4, 1)
            else:
                args[name] = float(value)
        for name, setting in self.entry.fixed_settings.items():
            if name in ("carbon_nitrogen", "mft"):
                continue
            args[name] = list(setting.value) if isinstance(setting.value, list) else setting.value
        return args

    def native_environment(self, spec: ExperimentSpecification, name: str,
                           parameterisation: Parameterisation) -> dict[str, str]:
        """Every ORCHIMIC switch for this experiment: recipe (validated defaults filled) and switch
        parameters. Switch parameters must be shared: ORCHIMIC reads them globally."""
        use = spec.implementations[name]
        out = dict(compatibility.native_settings(spec, self.registry)[name])
        specific = set(next(iter(parameterisation.compartments.values()))) if parameterisation.compartments else set()
        for switch in self.entry.native_switches.parameters:
            if switch in specific:
                raise ValueError(f"{switch} differs between compartments, but ORCHIMIC reads it globally")
            value = parameterisation.parameters[switch].value
            out[switch] = repr(float(value))
        out["ORCHIMIC_ARCH"] = self.entry.configurations[use.configuration].native_name
        return out

    def layer(self, site: Site, kind: str, kinds: list[str], recipe_regime: str) -> dict[str, Any]:
        """ORCHIMIC layer dictionary for one compartment, from the site record."""
        props = site.compartment(kind).properties
        layer = {"name": kind}
        for prop, key in LAYER_KEYS.items():
            layer[key] = props[prop].value
        top = min(kinds, key=lambda k: site.compartment(k).top_cm)
        deposition = site.properties["nitrogen_deposition"]
        if deposition.unit != "kg N ha-1 yr-1":
            raise ValueError(f"nitrogen_deposition: unexpected unit {deposition.unit}")
        # same order of operations as ORCHIMIC's site table (parameters.py)
        layer["ANin_gnkgh"] = deposition.value * 0.1 / layer["mass_kgm2"] / HOURS_PER_YEAR if kind == top else 0.0
        layer["spinup_litter_gC_m2_yr"] = self._litter_budget(site, kind, recipe_regime)
        return layer

    @staticmethod
    def _litter_budget(site: Site, kind: str, regime: str) -> float:
        suffix = {"legacy": "legacy", "current": "current"}[regime]
        def horizon(k):
            p = site.compartment(k).properties
            return p[f"aboveground_litter_{suffix}"].value + p[f"belowground_litter_{suffix}"].value
        if kind == "humus_and_mineral":
            return horizon("humus") + horizon("mineral")
        return horizon(kind)

    # ------------------------------------------------------------ session
    @contextmanager
    def session(self, environment: dict[str, str]):
        """Import ORCHIMIC with ``environment`` set; restore everything afterwards."""
        saved_env, saved_path = dict(os.environ), list(sys.path)
        saved_modules = {m: sys.modules.pop(m) for m in MODULES if m in sys.modules}
        try:
            for switch in self.entry.native_switches.all():
                os.environ.pop(switch, None)
            os.environ.update(environment)
            sys.path.insert(0, str(self.model_dir))
            import spinup  # noqa: PLC0415 - ORCHIMIC module, loaded from model_dir
            yield spinup
        finally:
            for m in MODULES:
                sys.modules.pop(m, None)
            sys.modules.update(saved_modules)
            os.environ.clear()
            os.environ.update(saved_env)
            sys.path[:] = saved_path


class _Layer(initialisation.YearlyModel):
    """One ORCHIMIC compartment driven year by year with constant spin-up forcing."""

    def __init__(self, spinup, layer, args, temperature, moisture, extra_per_h=0.0,
                 leach_doc_frac=0.0, leach_don_cn=45.0):
        self.spinup, self.layer, self.args = spinup, layer, args
        self.temperature, self.moisture = temperature, moisture
        self.litter_per_h = spinup._annual_lcin_to_per_h(layer["spinup_litter_gC_m2_yr"], layer["mass_kgm2"])
        self.extra_per_h, self.leach_doc_frac, self.leach_don_cn = extra_per_h, leach_doc_frac, leach_don_cn

    def initial_state(self):
        a = self.args
        return self.spinup._init_state(self.layer, a["mn"], a["MFTtype"], a["LC0"], N=a["N"])

    def run_year(self, state):
        return self.spinup._iterate_to_eq_single(
            self.layer, self.temperature, self.moisture, self.litter_per_h, self.args, "y",
            max_years=1, tol=0.0, initial_state=state, min_years=0,
            extra_LCin_per_h=self.extra_per_h, leach_doc_frac=self.leach_doc_frac,
            leach_don_cn=self.leach_don_cn)

    def metric(self, state):
        return self.spinup._tc_total(state)


SPINUP_FORCING_FILE = Path("data") / "forcing" / "smear_daily_forcing.csv"      # spinup.SMEAR_DAILY


def initialisation_identity(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str,
                            name: str = "orchimic", registry: Registry | None = None) -> dict:
    """Everything that determines ORCHIMIC's initialised state (the checkpoint identity)."""
    adapter = OrchimicAdapter(model_dir, registry)
    use = spec.implementations[name]
    ref = spec.parameterisations[name]
    parameterisation = catalogue.parameterisations[(ref.id, ref.version)]
    return {
        "model": name,
        "configuration": use.configuration,
        "code_digest": adapter.source_identity()["code_digest"],
        "registry_digest": adapter.registry.digest(),
        "parameterisation": parameterisation.digest(),
        "site": ident.digest(catalogue.sites[spec.domain.site]),
        "compartments": [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)],
        "spinup_forcing": _spinup_fingerprints(spec, catalogue, model_dir),
        "recipe": compatibility.full_recipes(spec, adapter.registry)[name],
        "native_settings": adapter.native_environment(spec, name, parameterisation),
        "initialisation": spec.initialisation[name].model_dump(mode="json"),
        "initialisation_settings": compatibility.full_initialisation_settings(spec, adapter.registry)[name],
    }


# identity entries that describe how a state was produced, not what it belongs to
_METHOD_KEYS = ("initialisation", "initialisation_settings")


def initialise(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str,
               name: str = "orchimic", registry: Registry | None = None,
               checkpoints: Path | str | None = None) -> tuple[dict, records.InitialisationOutcome]:
    """Initialise ORCHIMIC as specified. Returns ({kind: state}, outcome record).

    With ``checkpoints`` (a folder), a state saved earlier under an identical identity is reused
    instead of running the spin-up, and a newly computed state is saved there. Method
    ``checkpoint`` loads the named checkpoint; its identity must equal this experiment's in
    everything except the initialisation method.
    """
    method = spec.initialisation[name]
    identity = initialisation_identity(spec, catalogue, model_dir, name, registry)
    if method.method == "checkpoint":
        if checkpoints is None:
            raise ValueError("method 'checkpoint' needs a checkpoint folder")
        found = checkpoint.load_key(checkpoints, method.checkpoint)
        if found is None:
            raise ValueError(f"checkpoint {method.checkpoint} not found in {checkpoints}")
        states, saved = found
        current = json.loads(ident.canonical_json(identity))
        mismatch = sorted(k for k in set(current) | set(saved["identity"])
                          if k not in _METHOD_KEYS and saved["identity"].get(k) != current.get(k))
        if mismatch:
            raise ValueError(f"checkpoint {method.checkpoint} was made for a different experiment: {mismatch}")
        return states, _outcome("checkpoint", saved["metadata"]["compartments"], saved["digest"], True)
    if checkpoints is not None:
        found = checkpoint.load(checkpoints, identity)
        if found is not None:
            states, saved = found
            return states, _outcome(method.method, saved["metadata"]["compartments"], saved["digest"], True)
    states, outcomes = _run(spec, catalogue, model_dir, name, registry)
    compartments = {k: _compartment(o) for k, o in outcomes.items()}
    digest = None
    if checkpoints is not None:
        checkpoint.save(checkpoints, identity, states, {
            "compartments": {k: c.model_dump(mode="json") for k, c in compartments.items()},
            "model_repository": OrchimicAdapter(model_dir, registry).source_identity()["repository_state"],
            "environment": provenance.environment_snapshot()})
        digest = ident.digest(identity)
    return states, records.InitialisationOutcome(method=method.method, compartments=compartments,
                                                 checkpoint=digest, reused_checkpoint=False)


def _finite(x: float | None) -> float | None:
    return None if x is None or not np.isfinite(x) else float(x)


def _compartment(o: initialisation.Outcome) -> records.CompartmentInitialisation:
    return records.CompartmentInitialisation(
        executed_years=o.executed_years, stopped_early=o.stopped_early,
        final_relative_change=_finite(o.final_relative_change), last_year_mean_flux=_finite(o.last_year_mean_flux),
        seconds=o.seconds, warnings=[records.WarningSummary(**vars(w)) for w in o.warnings])


def _outcome(method: str, compartments: dict, digest: str, reused: bool) -> records.InitialisationOutcome:
    return records.InitialisationOutcome(method=method, compartments=compartments, checkpoint=digest,
                                         reused_checkpoint=reused)


def run_spinup(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str,
               name: str = "orchimic", registry: Registry | None = None,
               stop_after: str | None = None, given: dict | None = None) -> tuple[dict, dict]:
    """Run the spin-up without checkpoints. Returns ({kind: state}, {kind: initialisation.Outcome}).

    Compartments are initialised from the top down. ``stop_after`` (a compartment kind) stops after
    that compartment; ``given`` ({kind: (state, outcome)}) supplies compartments already initialised
    (e.g. while solving a lower compartment's parameter; the two-layer mineral spin-up depends on
    the humus result only through its final-year respiration)."""
    return _run(spec, catalogue, model_dir, name, registry, stop_after, given or {})


def state_soil_carbon(spec: ExperimentSpecification, catalogue: Catalogue, states: dict) -> dict[str, float]:
    """Soil organic carbon stock [kg C m-2] per compartment kind of one state (ORCHIMIC total
    carbon ``spinup._tc_total``, same pools and order, x soil mass)."""
    site = catalogue.sites[spec.domain.site]
    out = {}
    for kind, st in states.items():
        total = np.squeeze(st[SOC_POOLS[0]])
        for v in SOC_POOLS[1:]:
            total = total + np.squeeze(st[v])
        out[kind] = float(total) * site.compartment(kind).properties["soil_mass"].value / 1000.0
    return out


def _run(spec, catalogue, model_dir, name, registry, stop_after=None, given=None) -> tuple[dict, dict]:
    given = given or {}
    adapter = OrchimicAdapter(model_dir, registry)
    use = spec.implementations[name]
    ref = spec.parameterisations[name]
    parameterisation = catalogue.parameterisations[(ref.id, ref.version)]
    site = catalogue.sites[spec.domain.site]
    method = spec.initialisation[name]
    settings = compatibility.full_initialisation_settings(spec, adapter.registry)[name]
    kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
    environment = adapter.native_environment(spec, name, parameterisation)
    recipe = compatibility.full_recipes(spec, adapter.registry)[name]
    states, outcomes = {}, {}
    with adapter.session(environment) as spinup:
        _check_forcing_source(spinup, catalogue, spec)
        forcing = spinup._load_smear_forcings()
        native_kind = {"humus": "humus", "mineral": "mineral", "humus_and_mineral": "composite"}
        if use.configuration == "single_layer":
            kind = kinds[0]
            model = _Layer(spinup, adapter.layer(site, kind, kinds, settings["litter_regime"]),
                           adapter.model_arguments(parameterisation, None),
                           forcing[f"T_{native_kind[kind]}"], forcing[f"H_{native_kind[kind]}"])
            states[kind], outcomes[kind] = initialisation.run_method(model, method)
        elif use.configuration == "two_layer":
            humus_kind, mineral_kind = kinds
            humus_layer = adapter.layer(site, humus_kind, kinds, settings["litter_regime"])
            mineral_layer = adapter.layer(site, mineral_kind, kinds, settings["litter_regime"])
            doc_frac = float(parameterisation.resolve(humus_kind)["doc_frac"])
            don_cn = float(recipe["doc_don_transfer"]["dom_c_to_n"])
            if humus_kind in given:
                states[humus_kind], outcomes[humus_kind] = given[humus_kind]
            else:
                humus = _Layer(spinup, humus_layer, adapter.model_arguments(parameterisation, humus_kind),
                               forcing["T_humus"], forcing["H_humus"], leach_doc_frac=doc_frac,
                               leach_don_cn=don_cn)
                states[humus_kind], outcomes[humus_kind] = initialisation.run_method(humus, method)
            if stop_after == humus_kind:
                return states, outcomes
            # constant DOC input to the mineral layer from the humus final-year mean respiration
            # (ORCHIMIC two-layer spin-up scheme, spinup.solve_equilibrium_two_layer)
            rc_h = outcomes[humus_kind].last_year_mean_flux
            doc_per_h = (doc_frac * rc_h * humus_layer["mass_kgm2"] / mineral_layer["mass_kgm2"]) / 24.0
            mineral = _Layer(spinup, mineral_layer, adapter.model_arguments(parameterisation, mineral_kind),
                             forcing["T_mineral"], forcing["H_mineral"], extra_per_h=doc_per_h)
            states[mineral_kind], outcomes[mineral_kind] = initialisation.run_method(mineral, method)
        else:
            raise ValueError(f"unknown ORCHIMIC configuration {use.configuration}")
    return states, outcomes


def _forcing_ids(spec: ExperimentSpecification, catalogue: Catalogue) -> set[str]:
    return {d for _, a in spec.roles.items() if a.data for d in a.data if catalogue.datasets[d].kind == "forcing"}


def _spinup_fingerprints(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str) -> list[str]:
    """Fingerprint of the forcing dataset the spin-up reads (ORCHIMIC's own file). Forcing used only by the daily run, e.g. another
    soil moisture, does not change the initialised state. No match: all of them; ``_check_forcing_source`` then stops the run."""
    all_ = sorted(catalogue.datasets[d].sha256 for d in _forcing_ids(spec, catalogue))
    file = Path(model_dir) / SPINUP_FORCING_FILE
    own = provenance.sha256_lf(file) if file.is_file() else None
    return [own] if own in all_ else all_


def _check_forcing_source(spinup, catalogue: Catalogue, spec: ExperimentSpecification) -> None:
    """ORCHIMIC reads its spin-up forcing file itself; it must be the catalogue's dataset."""
    fingerprints = {catalogue.datasets[d].sha256 for d in _forcing_ids(spec, catalogue)}
    actual = provenance.sha256_lf(Path(spinup.SMEAR_DAILY))
    if actual not in fingerprints:
        raise ValueError("ORCHIMIC's spin-up forcing file is not the catalogue's forcing dataset")


# ====================================================================== historical run (A6)
class _Daily(simulation.DailyModel):
    """ORCHIMIC advanced one day at a time with daily inputs in ORCHIMIC's units.

    Single-layer: ``spinup._step_one``. Two-layer: ``spinup.step_two_layer`` (humus step, DOC and
    DON export, Eqs. 12-13, mineral step with the DOC as extra carbon input).
    """

    def __init__(self, spinup, configuration, layers, args, daily, doc_frac=None, doc_don_cn=None):
        self.spinup, self.configuration = spinup, configuration
        self.layers, self.args, self.daily = layers, args, daily
        self.doc_frac, self.doc_don_cn = doc_frac, doc_don_cn

    def advance(self, states, day):
        d, sp = self.daily, self.spinup
        if self.configuration == "single_layer":
            (kind,) = self.layers
            layer = self.layers[kind]
            st, rc = sp._step_one(layer, states[kind], d[kind]["T"][day], d[kind]["H"][day],
                                  d[kind]["lcin"][day], self.args[kind], "y")
            mass = layer["mass_kgm2"]
            return {kind: st}, {"heterotrophic_respiration": {kind: rc * mass},
                                "litter_carbon_input": {kind: d[kind]["lcin"][day] * mass * 24.0}}
        h, m = self.layers
        H, M = self.layers[h], self.layers[m]
        sh, sm, rch, rcm, doc, don = sp.step_two_layer(
            H, M, states[h], states[m], d[h]["T"][day], d[h]["H"][day], d[h]["lcin"][day],
            d[m]["T"][day], d[m]["H"][day], d[m]["lcin"][day], self.args[h], self.args[m],
            self.doc_frac, self.doc_don_cn, "y", 0.95)
        HM, MM = H["mass_kgm2"], M["mass_kgm2"]
        return {h: sh, m: sm}, {
            "heterotrophic_respiration": {h: rch * HM, m: rcm * MM},
            "dissolved_organic_carbon_transfer": {h: doc},
            "dissolved_organic_nitrogen_transfer": {h: don},
            "litter_carbon_input": {h: d[h]["lcin"][day] * HM * 24.0, m: d[m]["lcin"][day] * MM * 24.0}}

    def snapshot(self, states):
        return {k: {v: np.asarray(a) for v, a in st.items()} for k, st in states.items()}


def forward_delay(kernel: np.ndarray, litter: np.ndarray, dates, history_years: int) -> tuple[np.ndarray, float, float]:
    """Delayed litter without ORCHIMIC's whole-period factor: (litter arriving per day, litter on the
    surface at the start, at the end). ``kernel``: share arriving 0, 1, ... days after shedding (sum 1).

    Litter shed before the first day is the mean year (per calendar day) of the first ``history_years``
    complete calendar years. A day after those years depends on earlier days only. Conservation:
    arrived = shed + on the surface at the start - on the surface at the end."""
    dates = pd.DatetimeIndex(dates)
    if history_years != int(history_years):
        raise ValueError(f"history_years must be a whole number, not {history_years}")
    first = dates[0].year + (0 if (dates[0].month, dates[0].day) == (1, 1) else 1)
    last = first + int(history_years) - 1
    if dates[-1] < pd.Timestamp(year=last, month=12, day=31):
        raise ValueError(f"history_years: the run has fewer than {int(history_years)} complete calendar years")
    used = (dates.year >= first) & (dates.year <= last)
    # 29 February counts as 28 February, so every calendar day has history_years values
    calendar = lambda d: d.month * 100 + np.where((d.month == 2) & (d.day == 29), 28, d.day)     # noqa: E731
    mean_year = pd.Series(np.asarray(litter, dtype=float)[used]).groupby(calendar(dates[used])).mean()
    before = pd.date_range(end=dates[0] - pd.Timedelta(days=1), periods=len(kernel), freq="D")
    history = mean_year.reindex(calendar(before)).to_numpy()
    n = len(history)
    arriving = np.convolve(np.concatenate([history, litter]), kernel, mode="full")
    start = float(np.convolve(history, kernel, mode="full")[n:].sum())
    return arriving[n:n + len(litter)], start, float(arriving[n + len(litter):].sum())


def delay_kernel(spinup, tau: float, kernel: str, alpha: float) -> np.ndarray:
    """ORCHIMIC's own delay kernel, read from its function as the response to litter of a single day (the
    series has the kernel's length, so ORCHIMIC's whole-period factor is 1)."""
    impulse = np.zeros(int(max(60, 6 * tau)))
    impulse[0] = 1.0
    return spinup.apply_aboveground_delay(impulse, tau, kernel, alpha)


def orchimic_inputs(spinup, prepared: dict, layers: dict, environment: dict[str, str],
                    delay: dict | None = None, surface: dict | None = None) -> dict:
    """Prepared daily inputs (registry units) -> ORCHIMIC's daily inputs per compartment:
    T [K], H [m3 m-3], litter carbon [g C kg-1 soil h-1] with ORCHIMIC's aboveground delay (M5):
    applied to the whole period with its whole-period factor (``spinup.apply_aboveground_delay``), or, if the
    recipe ``delay`` says ``calculation: forward_only``, with ``forward_delay``; ``surface`` then receives the
    litter on the surface at the start and end [g C m-2] per compartment.
    N deposition must equal the constant site value ORCHIMIC uses."""
    forward = bool(delay) and delay.get("calculation") == "forward_only"
    tau = float(environment.get("R15_TAU_DAYS", "180"))
    kernel = environment.get("R18_KERNEL", "exponential").lower()
    alpha = float(environment.get("R18_GAMMA_ALPHA", "2.0"))
    out = {}
    for kind, layer in layers.items():
        mass = layer["mass_kgm2"]
        litter = prepared["litter_carbon_input"][kind]
        if forward:
            aboveground, start, end = forward_delay(delay_kernel(spinup, tau, kernel, alpha),
                                                    litter["aboveground"] / mass / 24.0, prepared["dates"],
                                                    delay["history_years"])
            if surface is not None:
                surface[kind] = {"start": start * mass * 24.0, "end": end * mass * 24.0}
        else:
            aboveground = spinup.apply_aboveground_delay(litter["aboveground"] / mass / 24.0, tau, kernel, alpha)
        lcin = (aboveground
                + litter["belowground"] / mass / 24.0 + litter["mycorrhizal"] / mass / 24.0)
        unknown = set(litter) - {"aboveground", "belowground", "mycorrhizal", "aboveground_residue"}
        if unknown:
            raise ValueError(f"{kind}: unknown litter categories {sorted(unknown)}")
        if "aboveground_residue" in litter:             # management residue that already had its own delay
            lcin = lcin + litter["aboveground_residue"] / mass / 24.0
        deposition = prepared["nitrogen_deposition"][kind] / mass / 24.0
        if np.ptp(deposition) != 0 or not np.isclose(deposition[0], layer["ANin_gnkgh"], rtol=1e-12, atol=0):
            raise ValueError(f"{kind}: N deposition is not the constant site value ORCHIMIC uses")
        out[kind] = {"T": np.asarray(prepared["soil_temperature"][kind], dtype=float),
                     "H": np.asarray(prepared["soil_volumetric_water_content"][kind], dtype=float),
                     "lcin": np.asarray(lcin, dtype=float)}
    return out


def run_historical(spec: ExperimentSpecification, catalogue: Catalogue, model_dir: Path | str,
                   initial_states: dict, name: str = "orchimic", registry: Registry | None = None,
                   keep_states: bool = False, daily_inputs: dict | None = None,
                   start: simulation.Partial | None = None, input_digest: str | None = None,
                   save_days: frozenset = frozenset(), on_save=None,
                   transferred: dict | None = None) -> simulation.Trajectory:
    """Run ORCHIMIC over the experiment period from ``initial_states`` ({kind: state}, e.g. from
    ``initialise``). ``daily_inputs`` (ORCHIMIC units, as returned by ``orchimic_inputs``) replaces
    the prepared inputs; for verification only.

    Continuation (A10): ``start`` continues from a saved point; the daily inputs of the whole period
    must have ``input_digest`` (the digest saved with it). At the start of each day in ``save_days``,
    ``on_save(partial, input_digest)`` is called.

    ``transferred``: inputs made by transfer mappings from another implementation's outputs (Stage
    B); they replace the prescribed inputs of the same quantity."""
    from tessera_aei import continuation
    from tessera_aei import inputs as framework_inputs
    adapter = OrchimicAdapter(model_dir, registry)
    use = spec.implementations[name]
    ref = spec.parameterisations[name]
    parameterisation = catalogue.parameterisations[(ref.id, ref.version)]
    site = catalogue.sites[spec.domain.site]
    settings = compatibility.full_initialisation_settings(spec, adapter.registry)[name]
    recipe = compatibility.full_recipes(spec, adapter.registry)[name]
    kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
    environment = adapter.native_environment(spec, name, parameterisation)
    prepared = framework_inputs.prepare(spec, catalogue, transferred)
    layers = {k: adapter.layer(site, k, kinds, settings["litter_regime"]) for k in kinds}
    if use.configuration == "single_layer":
        args = {kinds[0]: adapter.model_arguments(parameterisation, None)}
        extra = {}
    else:
        args = {k: adapter.model_arguments(parameterisation, k) for k in kinds}
        extra = {"doc_frac": float(parameterisation.resolve(kinds[0])["doc_frac"]),
                 "doc_don_cn": float(recipe["doc_don_transfer"]["dom_c_to_n"])}
    states = None if initial_states is None else         {k: {v: np.array(a, copy=True) for v, a in initial_states[k].items()} for k in kinds}
    with adapter.session(environment) as spinup:
        surface = {}
        daily = daily_inputs or orchimic_inputs(spinup, prepared, layers, environment,
                                                recipe["aboveground_litter_delay"], surface)
        digest = continuation.input_digest(daily)
        if start is not None and input_digest != digest:
            raise ValueError("the daily inputs differ from those of the saved run (data, mapping or "
                             "recipe changed); a continuation needs identical inputs")
        model = _Daily(spinup, use.configuration, layers, args, daily, **extra)
        trajectory = simulation.run_daily(
            model, states, prepared["dates"], keep_states, start=start, save_days=save_days,
            on_save=None if on_save is None else (lambda partial: on_save(partial, digest)))
    trajectory.surface_litter = surface or None
    return trajectory


def litter_regime_step(spec: ExperimentSpecification, catalogue: Catalogue, trajectory: simulation.Trajectory,
                       name: str = "orchimic", registry: Registry | None = None) -> dict:
    """Litter input of the spin-up regime and mean litter input applied in the run
    [g C m-2 yr-1] per compartment: the step at the transition is part of the method."""
    registry = registry or default_registry()
    settings = compatibility.full_initialisation_settings(spec, registry)[name]
    site = catalogue.sites[spec.domain.site]
    kinds = [c.kind for c in sorted(spec.domain.compartments, key=lambda c: c.top_cm)]
    applied = trajectory.fluxes["litter_carbon_input"]
    return {k: {"spinup": OrchimicAdapter._litter_budget(site, k, settings["litter_regime"]),
                "run_mean": float(np.mean(applied[k]) * 365.25)} for k in kinds}


def litter_c_to_n(spec: ExperimentSpecification, catalogue: Catalogue) -> dict[str, float]:
    """C:N ORCHIMIC gives its litter input per compartment (one value for all litter; site record)."""
    site = catalogue.sites[spec.domain.site]
    return {c.kind: float(site.compartment(c.kind).properties["litter_c_to_n"].value) for c in spec.domain.compartments}


def litter_quality(spec: ExperimentSpecification, catalogue: Catalogue) -> dict[str, dict]:
    """C:N and lignin fraction ORCHIMIC gives its litter input per compartment (site record)."""
    site = catalogue.sites[spec.domain.site]
    names = {"c_to_n": "litter_c_to_n", "lignin_fraction": "litter_lignin_fraction"}
    return {c.kind: {k: float(site.compartment(c.kind).properties[p].value) for k, p in names.items()}
            for c in spec.domain.compartments}


def litter_arrival(spec: ExperimentSpecification, name: str = "orchimic",
                   registry: Registry | None = None) -> dict[str, dict | None]:
    """Delay between shedding and arrival per litter input category (None = the same day): only
    aboveground litter stays on the surface (M5)."""
    delay = compatibility.full_recipes(spec, registry or default_registry())[name].get("aboveground_litter_delay")
    return {"aboveground": dict(delay) if delay else None, "belowground": None, "mycorrhizal": None}


# ====================================================================== outputs (A7)
def source_identity(model_dir: Path | str) -> dict:
    """Repository state and code digest of an ORCHIMIC working copy."""
    return OrchimicAdapter(model_dir).source_identity()


# ORCHIMIC carbon pools of the registry quantity soil_organic_carbon_stock (= spinup._tc_total)
SOC_POOLS = ("SAC", "SSC", "SPC", "AvailC", "AdsorbC", "LMC", "LSC")


def extract(spec: ExperimentSpecification, catalogue: Catalogue, trajectory: simulation.Trajectory,
            quantity: str) -> dict[str, np.ndarray]:
    """Daily values of a registry quantity per compartment kind, in the registry unit.
    Fluxes and transfers are those applied (A6); states need a trajectory with kept states."""
    if quantity in trajectory.fluxes:
        return dict(trajectory.fluxes[quantity])
    if trajectory.states is None:
        raise ValueError(f"{quantity}: needs the daily states (run_historical(keep_states=True))")
    site = catalogue.sites[spec.domain.site]
    out = {}
    for kind, states in trajectory.states.items():
        mass = site.compartment(kind).properties["soil_mass"].value
        n = len(trajectory.dates)
        total = lambda v: states[v].reshape(n, -1).sum(axis=1)     # noqa: E731 - sum over MFTs
        if quantity == "soil_organic_carbon_stock":
            c = total(SOC_POOLS[0])
            for v in SOC_POOLS[1:]:
                c = c + total(v)
            out[kind] = c * mass / 1000.0                            # g C kg-1 -> kg C m-2
        elif quantity == "microbial_biomass_carbon":
            out[kind] = (total("BA") + total("BD")) * mass           # g C m-2
        else:
            raise ValueError(f"ORCHIMIC adapter cannot extract '{quantity}'")
    return out


def input_transition(spec: ExperimentSpecification, catalogue: Catalogue, trajectory: simulation.Trajectory,
                     name: str = "orchimic", registry: Registry | None = None) -> dict:
    """Litter input of the spin-up regime vs mean applied in the run [g C m-2 yr-1]."""
    return litter_regime_step(spec, catalogue, trajectory, name, registry)
