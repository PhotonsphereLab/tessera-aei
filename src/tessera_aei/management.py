"""Management of the stand (role ``management_disturbance``): dated events and what they do to litter and dead wood.

The module defines the event and hands material over; the vegetation and soil models keep owning their states. It works between the
models, after the litter transfer: from the first day of an event the litter of the removed trees stops (evenly over the event), their
foliage, fine roots and mycorrhiza become litter, and their wood goes to the dead-wood pool (``dead_wood``). The vegetation model's own
tree is not cut. What was removed and where it went is written to a ledger. Days before the first event are unchanged, bit for bit.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from tessera_aei import dead_wood
from tessera_aei.catalogue import Catalogue, ManagementRecord, MappingDefinition
from tessera_aei.specification import ExperimentSpecification, Mode
from tessera_aei.transfers import CATEGORIES

ROLE = "management_disturbance"
ALGORITHM = "management"
PARAMETERS = {"record", "reduce_stand", "fine_residue", "woody_residue", "foliage_residue_delay_days", "dead_wood_decay"}
# own delay of the residue, per litter part; the fine-root one is optional (absent = no delay)
DELAYS = {"needles": "foliage_residue_delay_days", "fine_roots": "fine_root_residue_delay_days"}
TEMPERATURE = "dead_wood_temperature"       # optional: the dead-wood rates follow a daily temperature
# litter parts that can be reduced: the source categories of the litter transfer and the prescribed rest
PARTS = {**{name: entry for name, (_, _, entry) in CATEGORIES.items()}, "other_aboveground": "aboveground"}
# pools of the vegetation model that become litter when a tree is removed: (litter part, stock per tree)
POOLS = {"foliage": ("needles", "needle_carbon_per_tree"), "fine_roots": ("fine_roots", "fine_root_carbon_per_tree"),
         "mycorrhiza": ("mycorrhiza", "mycorrhiza_carbon_per_tree")}
UNDELAYED = "aboveground_residue"          # litter category without the soil model's surface delay


@dataclass
class Managed:
    litter: dict                           # {kind: {category: daily}}, replaces the transferred litter
    wood: dict                             # dead_wood.decay: {material: {stock, release, ...}}
    daily: dict                            # {column: daily} of what the management changed
    record: dict = field(default_factory=dict)


def mapping_of(spec: ExperimentSpecification, catalogue: Catalogue) -> MappingDefinition | None:
    """The management mapping of the experiment, None without management."""
    a = getattr(spec.roles, ROLE)
    if a.mode is not Mode.prescribed or a.mapping is None:
        return None
    return catalogue.mapping(a.mapping.id, a.mapping.version)


def _delays(mapping: MappingDefinition) -> dict[str, float | None]:
    """Own delay of the residue [mean days] per litter part, None = no own delay."""
    return {part: mapping.value(name) if name in mapping.parameters else None for part, name in DELAYS.items()}


def _wood_parts(record: ManagementRecord) -> list[str]:
    return sorted({m.id for e in record.events for m in e.materials if m.destination == "dead_wood"})


def _reference(value) -> tuple[pd.Timestamp, pd.Timestamp]:
    start, end = (pd.Timestamp(x) for x in value)
    return start, end


def _temperature_problems(where, spec, catalogue, mapping, record) -> list[str]:
    """Checks of the parameter ``dead_wood_temperature``: {response, q10 (only for q10), reference_period, columns: {material: column}}."""
    t = mapping.value(TEMPERATURE)
    if not isinstance(t, dict) or not {"response", "reference_period", "columns"} <= set(t) <= {"response", "reference_period", "columns", "q10"}:
        return [f"{where}: {TEMPERATURE} needs response, reference_period and columns (and q10 for the response q10)"]
    out = []
    if t["response"] not in dead_wood.RESPONSES:
        out.append(f"{where}: {TEMPERATURE} has unknown response '{t['response']}' (available: {sorted(dead_wood.RESPONSES)})")
    q = t.get("q10")
    if (t["response"] == "q10") != (q is not None) or (q is not None and (isinstance(q, bool) or not isinstance(q, (int, float)) or q < 1)):
        out.append(f"{where}: {TEMPERATURE} needs q10 (1 or more) with the response q10, and only then")
    if set(t["columns"]) != set(_wood_parts(record)):
        out.append(f"{where}: {TEMPERATURE} needs one column for each of {_wood_parts(record)}")
    if len(mapping.datasets) != 1:
        return [*out, f"{where}: {TEMPERATURE} needs exactly one dataset in the mapping"]
    if mapping.datasets != (getattr(spec.roles, ROLE).data or []):
        out.append(f"role {ROLE}: mapping {mapping.id} needs dataset(s) {mapping.datasets}")
    d = catalogue.datasets.get(mapping.datasets[0])
    if d is None:
        return [*out, f"{where}: dataset '{mapping.datasets[0]}' is not in the catalogue"]
    units = {c.name: c.unit for c in d.columns}
    out += [f"{where}: dataset {d.id} has no temperature column '{c}' in degC" for c in sorted(set(t["columns"].values()))
            if units.get(c) != "degC"]
    try:
        start, end = _reference(t["reference_period"])
    except (TypeError, ValueError):
        return [*out, f"{where}: {TEMPERATURE} reference_period must be two dates"]
    needed = [e.start for e in record.events] + [start.date()]
    if not start < end or d.start > min(needed) or d.end < max(end.date(), spec.period.end):
        out.append(f"{where}: dataset {d.id} ({d.start}..{d.end}) must cover the reference period and every day from the first event")
    return out


def _rate_factors(mapping: MappingDefinition, catalogue: Catalogue, dates: pd.DatetimeIndex, first: dt.date) -> dict[str, np.ndarray]:
    """Daily factor of the dead-wood rate per material; 1 before the first event, when there is no wood."""
    t = mapping.value(TEMPERATURE)
    dataset = catalogue.datasets[mapping.datasets[0]]
    frame = dataset.read(catalogue.directory, exact=True).set_index(dataset.time_column)
    start, end = _reference(t["reference_period"])
    active = np.asarray(dates >= pd.Timestamp(first))
    by_column = {}
    for column in sorted(set(t["columns"].values())):
        now = frame[column].reindex(dates[active]).to_numpy(float)
        reference = frame[column].reindex(pd.date_range(start, end)).to_numpy(float)
        if np.isnan(now).any() or np.isnan(reference).any():
            raise ValueError(f"dataset {dataset.id}: missing values in {column}; the dead wood needs a complete series")
        by_column[column] = np.ones(len(dates))
        by_column[column][active] = dead_wood.rate_factor(now, reference, t["response"], t.get("q10"))
    return {material: by_column[c] for material, c in t["columns"].items()}


def record_of(mapping: MappingDefinition, catalogue: Catalogue) -> ManagementRecord | None:
    ref = mapping.value("record")
    return catalogue.management.get((ref["id"], int(ref["version"])))


def problems(spec: ExperimentSpecification, catalogue: Catalogue, recipes: dict[str, dict]) -> list[str]:
    """Checks of the management of ``spec``. ``recipes``: complete recipe per implementation."""
    a = getattr(spec.roles, ROLE)
    if a.mode is Mode.inactive:
        return []
    if a.mode is not Mode.prescribed or a.mapping is None:
        return [f"role {ROLE}: only 'inactive' or 'prescribed' with a management mapping is available"]
    mapping = catalogue.mappings.get((a.mapping.id, a.mapping.version))
    if mapping is None:
        return [f"role {ROLE}: mapping {a.mapping.id} v{a.mapping.version} is not in the catalogue"]
    where = f"mapping {mapping.id}"
    if mapping.algorithm != ALGORITHM:
        return [f"{where}: '{mapping.algorithm}' is not the management algorithm"]
    if set(mapping.parameters) - {DELAYS["fine_roots"], TEMPERATURE} != PARAMETERS:
        return [f"{where}: needs the parameters {sorted(PARAMETERS)} (optional: {DELAYS['fine_roots']}, {TEMPERATURE})"]
    record = record_of(mapping, catalogue)
    if record is None:
        return [f"{where}: its management record is not in the catalogue"]

    out = []
    if record.site != spec.domain.site:
        out.append(f"{where}: management record {record.id} is for site '{record.site}'")
    switches = mapping.value("reduce_stand")
    unknown = sorted(set(switches) - set(PARTS))
    if unknown:
        out.append(f"{where}: reduce_stand has unknown litter parts {unknown}")
    if not all(isinstance(v, bool) for v in [*switches.values(), mapping.value("fine_residue")]):
        out.append(f"{where}: reduce_stand and fine_residue take true or false")
    if mapping.value("woody_residue") not in ("release", "not_represented"):
        out.append(f"{where}: woody_residue must be 'release' or 'not_represented'")
    for part, delay in _delays(mapping).items():
        if delay is not None and not (isinstance(delay, (int, float)) and not isinstance(delay, bool) and delay > 0):
            out.append(f"{where}: {DELAYS[part]} must be null or a number above 0")
    rates = mapping.value("dead_wood_decay")
    first = None
    for e in record.events:
        if e.kind is None or e.trigger is None:
            out.append(f"management event {e.id}: has no kind and trigger, so it cannot be simulated (dates only)")
            continue
        if not (spec.period.start < e.start and e.end <= spec.period.end):
            out.append(f"management event {e.id}: {e.start}..{e.end} is not inside the simulated period")
        first = e.start if first is None else min(first, e.start)
        for m in e.materials:
            if m.destination == "dead_wood" and mapping.value("woody_residue") == "release":
                r = rates.get(m.id)
                if r is None or set(r) != {"k", "low", "high"} or not 0 < r["low"] <= r["k"] <= r["high"]:
                    out.append(f"{where}: dead_wood_decay needs 0 < low <= k <= high for '{m.id}'")

    if TEMPERATURE in mapping.parameters:
        out += _temperature_problems(where, spec, catalogue, mapping, record)
    elif mapping.datasets or a.data:
        out.append(f"{where}: datasets are only used with {TEMPERATURE}")

    litter = [t for t in spec.transfers if t.quantity == "litter_carbon_input"]
    transfer = catalogue.mappings.get((litter[0].mapping.id, litter[0].mapping.version)) if litter else None
    if transfer is None or "from_source" not in transfer.parameters:
        out.append(f"{where}: the management needs a litter transfer from a vegetation model with its parts (from_source)")
    else:
        missing = sorted(c for c, on in transfer.value("from_source").items() if on and c not in switches)
        if missing:
            out.append(f"{where}: reduce_stand must say true or false for {missing}")
    for name, recipe in recipes.items():
        surface = recipe.get("aboveground_litter_delay")
        if not surface or first is None:
            continue
        if surface.get("calculation") != "forward_only":
            out.append(f"{name}: with management, aboveground_litter_delay needs calculation: forward_only (otherwise litter after "
                       "the event changes the days before it)")
        else:
            start = spec.period.start
            january = start.year + (0 if (start.month, start.day) == (1, 1) else 1)
            if first.year < january + int(surface["history_years"]):
                out.append(f"{name}: the first management event ({first}) must come after the {int(surface['history_years'])} history years "
                           "of aboveground_litter_delay")
    return out


def _spread(event, dates: pd.DatetimeIndex) -> np.ndarray:
    """Share of the event done on each day (even over its days, sum 1)."""
    inside = np.asarray((dates >= pd.Timestamp(event.start)) & (dates <= pd.Timestamp(event.end)))
    return inside / inside.sum()


def apply(mapping: MappingDefinition, catalogue: Catalogue, dates: pd.DatetimeIndex, litter: dict, details: dict,
          source: pd.DataFrame) -> Managed:
    """Litter and dead wood with the management. ``litter``: transferred litter {kind: {category: daily}} [g C m-2 d-1];
    ``details``: of its transfer (``litter_input_vegetation``); ``source``: daily outputs of the vegetation model."""
    record = record_of(mapping, catalogue)
    reduce = [p for p, on in mapping.value("reduce_stand").items() if on]
    fine, release = mapping.value("fine_residue"), mapping.value("woody_residue") == "release"
    delays = _delays(mapping)
    density = details["stand_density"]
    series = source.set_index(pd.DatetimeIndex(source["date"]))
    zeros = lambda: np.zeros(len(dates))                                                             # noqa: E731
    remaining = np.ones(len(dates))                    # share of the stand's litter that is left
    residue = {part: zeros() for part, _ in POOLS.values()}
    wood, events = {}, []

    for e in record.events:
        done = _spread(e, dates)
        share = None if e.stand_reduction is None else e.stand_reduction.value
        rows = []

        def row(id, pool, destination, amount, station=None, basis="management record", low=None, high=None):
            rows.append({"id": id, "source_pool": pool, "destination": destination, "carbon_g_m2": amount,
                         "station_carbon_g_m2": station, "low_g_m2": low, "high_g_m2": high, "nitrogen_g_m2": "unknown", "basis": basis})

        def pool(column):
            day = pd.Timestamp(e.start) - pd.Timedelta(days=1)
            if column not in series or day not in series.index:
                raise ValueError(f"management event {e.id}: the vegetation model gives no {column} on {day.date()}")
            return float(series.at[day, column]) * density / 10.0

        if share is not None:                          # trees that the vegetation model represents
            station = {m.substance: m.carbon for m in e.materials if m.destination == "litter"}
            for substance, (part, column) in POOLS.items():
                amount = share * pool(column)
                if fine:
                    residue[part] += amount * done
                row(substance, column.removesuffix("_carbon_per_tree"), "litter" if fine else "not_represented", amount,
                    station.get(substance), "removed share x pool of the vegetation model the day before")
            remaining *= 1.0 - share * np.cumsum(done)
        for m in e.materials:
            if m.destination == "litter":
                if share is None:
                    if fine:
                        residue["needles"] += m.carbon * done
                    row(m.id, m.source_pool, "litter" if fine else "not_represented", m.carbon, m.carbon, low=m.low, high=m.high)
            elif m.destination == "dead_wood":
                if release:
                    wood[m.id] = wood.get(m.id, 0.0) + m.carbon * done
                row(m.id, m.source_pool, "dead_wood" if release else "not_represented", m.carbon, m.carbon, low=m.low, high=m.high)
            else:
                row(m.id, m.source_pool, m.destination, m.carbon, m.carbon, low=m.low, high=m.high)
        removed = None if e.living_carbon_removed is None else e.living_carbon_removed.value
        listed = sum(m.carbon for m in e.materials)
        events.append({"id": e.id, "kind": e.kind, "trigger": e.trigger, "start": e.start.isoformat(), "end": e.end.isoformat(),
                       "removed_share": None if share is None else e.stand_reduction.model_dump(mode="json"), "materials": rows,
                       "station_balance": {"living_carbon_removed_g_m2": removed, "materials_g_m2": listed,
                                           "residual_g_m2": None if removed is None else removed - listed}})

    # litter of the remaining stand: only days on which something was removed are touched
    changed = remaining < 1.0
    out = {kind: {c: v.copy() for c, v in parts.items()} for kind, parts in litter.items()}
    reduction = {p: zeros() for p in reduce}
    for kind, parts in details["categories"].items():
        for p in reduce:
            rows = parts[details["category_of"].get(p, p)]
            less = sum(rows[k] for k in ("from_model", "prescribed") if k in rows) * (1.0 - remaining)
            out[kind][PARTS[p]][changed] -= less[changed]
            reduction[p] += less

    # residue of the removed trees, optionally with its own delay (for foliage instead of the soil model's)
    arriving, waiting = dict(residue), 0.0
    for p, days in delays.items():
        if days is not None:
            stock, arriving[p] = dead_wood.first_order(residue[p], 1.0 / days)
            waiting += float(stock[-1])
    if fine:
        for kind in out:
            for p, amount in arriving.items():
                if not amount.any():
                    continue
                split = details["split"].get(p)
                if split is None:
                    raise ValueError(f"mapping {mapping.id}: the litter transfer takes no {p} from the vegetation model, so removed {p} "
                                     "have no place to go (set fine_residue: false)")
                category = UNDELAYED if p == "needles" and delays[p] is not None else PARTS[p]
                target = out[kind].setdefault(category, zeros())
                target[amount > 0] += (amount * split[kind])[amount > 0]

    factors = None
    if release and TEMPERATURE in mapping.parameters:
        factors = _rate_factors(mapping, catalogue, dates, min(e.start for e in record.events))
    pools = dead_wood.decay(wood, mapping.value("dead_wood_decay"), factors) if release else {}
    before = sum(float(v.sum()) for parts in litter.values() for v in parts.values())
    after = sum(float(v.sum()) for parts in out.values() for v in parts.values())
    taken = sum(float(v.sum()) for v in reduction.values())
    given = sum(float(v.sum()) for v in arriving.values()) if fine else 0.0
    daily = {"remaining_share": remaining, **{f"reduction.{p}": v for p, v in reduction.items()},
             **{f"residue.{p}": v for p, v in arriving.items()}}
    summary = {
        "mapping": {"id": mapping.id, "version": mapping.version}, "management_record": {"id": record.id, "version": record.version},
        "reduced_litter_parts": reduce, "fine_residue": fine, "woody_residue": mapping.value("woody_residue"),
        **{name: delays[p] for p, name in DELAYS.items()}, "events": events,
        "litter_balance": {"transferred_g_m2": before, "less_from_removed_trees_g_m2": taken, "residue_added_g_m2": given,
                           "residue_waiting_at_end_g_m2": waiting, "with_management_g_m2": after,
                           "residual_g_m2": after - (before - taken + given)},
        "dead_wood": {m: {"added_g_m2": float(v["added"].sum()), "released_g_m2": float(v["release"].sum()),
                          "on_site_at_end_g_m2": float(v["stock"][-1]), **mapping.value("dead_wood_decay")[m]} for m, v in pools.items()},
        "not_represented": [
            "the vegetation model's tree is not cut: no more light, water or growth for the remaining trees; its own outputs are unmanaged",
            "stem, wood and sugar carbon of the removed trees: amounts come from the record, not from the vegetation model",
            "soil temperature and moisture are measured inputs, the same in runs with and without management",
            "dead-wood respiration is not in the evaluations: they compare the soil model's own heterotrophic respiration",
            "nitrogen in residue and dead wood; dead-wood fragments that enter the soil"]}
    if factors is not None:
        years = pd.Series(dates.year)
        full = [y for y, n in years.value_counts().items() if n >= 365 and y > min(e.start.year for e in record.events)]
        summary[TEMPERATURE] = {**mapping.value(TEMPERATURE), "dataset": mapping.datasets[0], "mean_rate_factor_by_year": {
            str(y): {m: float(f[(years == y).to_numpy()].mean()) for m, f in factors.items()} for y in sorted(full)}}
    return Managed(out, pools, daily, summary)


def write(folder: Path, dates: pd.DatetimeIndex, managed: Managed, soil_respiration: np.ndarray) -> list[Path]:
    """Daily files: ``litter.csv`` (litter given to the soil model, and what changed), ``dead_wood.csv`` (per material) and
    ``respiration.csv`` (soil model, dead wood and their sum) [g C m-2 d-1; stocks g C m-2]."""
    day = {"date": dates.strftime("%Y-%m-%d")}
    release = {k: np.sum([v[k] for v in managed.wood.values()], axis=0) if managed.wood else np.zeros(len(dates))
               for k in ("release", "release_low", "release_high")}
    tables = {
        "litter": {**{f"{kind}.{c}.applied": v for kind, parts in managed.litter.items() for c, v in parts.items()}, **managed.daily},
        "dead_wood": {f"{m}.{k}": v[k] for m, v in managed.wood.items() for k in ("added", "stock", "release", "rate_factor") if k in v},
        "respiration": {"soil_model": soil_respiration, "dead_wood": release["release"], "dead_wood_low": release["release_low"],
                        "dead_wood_high": release["release_high"], "total": soil_respiration + release["release"]}}
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name, columns in tables.items():
        path = folder / f"{name}.csv"
        pd.DataFrame({**day, **columns}).to_csv(path, index=False, float_format="%.17g", lineterminator="\n")
        out.append(path)
    return out
