"""Input mappings: versioned procedures that turn datasets and site data into the quantities
a model requires.

Each algorithm takes a mapping definition (its parameters, from the catalogue), the catalogue,
the site record, the simulated dates and the compartment kinds of the domain, and returns
``{quantity: {compartment_kind: values}}``; for litter input, values are split by category
``{category: values}``. All values are daily, in the contract units of the quantity dictionary.
"""

from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd

from tessera_aei.catalogue import Catalogue, MappingDefinition, Site

DAYS_PER_YEAR = 365.25          # mean Gregorian year, used to spread annual budgets


def gap_fill(values: pd.Series, dates: pd.Series, limit_days: int,
             fallback: pd.Series | None = None) -> pd.Series:
    """Fill a daily series in four stages (manuscript §2.1):

    1. linear interpolation, at most ``limit_days`` days from each valid value, in both
       directions (gaps longer than 2 × limit_days keep their middle part missing);
    2. if ``fallback`` is given: fallback series + median offset between the two series;
    3. day-of-year climatology of the series;
    4. mean of the series.
    """
    filled = values.astype(float).interpolate(limit=limit_days, limit_direction="both")
    if fallback is not None:
        missing = filled.isna()
        if missing.any():
            offset = float((values - fallback).dropna().median())
            filled[missing] = fallback[missing] + offset
    climatology = filled.groupby(dates.dt.dayofyear).transform("mean")
    missing = filled.isna()
    if missing.any():
        filled[missing] = climatology[missing]
    return filled.fillna(filled.mean())


def _select_period(frame: pd.DataFrame, time_column: str, dates: pd.DatetimeIndex) -> pd.DataFrame:
    frame = frame.sort_values(time_column).reset_index(drop=True)
    if not frame[time_column].iloc[0] <= dates[0] or not frame[time_column].iloc[-1] >= dates[-1]:
        raise ValueError("dataset does not cover the simulated period")
    return frame


def soil_forcing(definition: MappingDefinition, catalogue: Catalogue, site: Site,
                 dates: pd.DatetimeIndex, kinds: list[str]) -> dict:
    """Soil temperature (K) and volumetric water content per compartment kind.

    Humus and mineral series are gap filled (humus falls back on the mineral probe); a combined
    ``humus_and_mineral`` compartment gets the soil-mass-weighted mean of the filled series.
    The whole record is filled first, then the simulated period is taken.
    """
    dataset = catalogue.datasets[definition.datasets[0]]
    frame = _select_period(dataset.read(catalogue.directory), dataset.time_column, dates)
    columns = definition.value("columns")
    limit = int(definition.value("interpolation_limit_days"))
    offset_k = float(definition.value("celsius_to_kelvin"))
    filled = {}
    for quantity in ("soil_temperature", "soil_volumetric_water_content"):
        mineral_raw = frame[columns["mineral"][quantity]].astype(float)
        humus_raw = frame[columns["humus"][quantity]].astype(float)
        filled[(quantity, "mineral")] = gap_fill(mineral_raw, frame[dataset.time_column], limit)
        filled[(quantity, "humus")] = gap_fill(humus_raw, frame[dataset.time_column], limit, fallback=mineral_raw)
    keep = frame[dataset.time_column].isin(dates).to_numpy()
    if keep.sum() != len(dates):
        raise ValueError("dataset is missing days of the simulated period")

    def series(quantity, kind):
        values = filled[(quantity, kind)].to_numpy(float)
        return values + offset_k if quantity == "soil_temperature" else values

    out = {"soil_temperature": {}, "soil_volumetric_water_content": {}}
    for quantity in out:
        humus, mineral = series(quantity, "humus"), series(quantity, "mineral")
        for kind in kinds:
            out[quantity][kind] = _of_compartment(humus, mineral, kind, site)[keep]
    return out


def _of_compartment(humus: np.ndarray, mineral: np.ndarray, kind: str, site: Site) -> np.ndarray:
    """The humus or mineral series, or their soil-mass-weighted mean for a combined compartment."""
    if kind == "humus":
        return humus
    if kind == "mineral":
        return mineral
    if kind == "humus_and_mineral":
        hm = site.compartment("humus").properties["soil_mass"].value
        mm = site.compartment("mineral").properties["soil_mass"].value
        return (hm * humus + mm * mineral) / (hm + mm)
    raise ValueError(f"no soil forcing for compartment kind '{kind}'")


def soil_moisture(definition: MappingDefinition, catalogue: Catalogue, site: Site,
                  dates: pd.DatetimeIndex, kinds: list[str]) -> dict:
    """Volumetric water content per compartment kind from a complete daily dataset (nothing is filled here)."""
    dataset = catalogue.datasets[definition.datasets[0]]
    frame = _select_period(dataset.read(catalogue.directory, exact=True), dataset.time_column, dates)
    columns = definition.value("columns")
    frame = frame.set_index(dataset.time_column)[[columns["humus"], columns["mineral"]]].astype(float).reindex(dates)
    if frame.isna().to_numpy().any():
        raise ValueError(f"dataset {dataset.id}: missing values in the simulated period; this mapping needs a complete series")
    humus, mineral = frame[columns["humus"]].to_numpy(), frame[columns["mineral"]].to_numpy()
    return {"soil_volumetric_water_content": {k: _of_compartment(humus, mineral, k, site) for k in kinds}}


def _aboveground_shape(definition: MappingDefinition, catalogue: Catalogue):
    """Monthly fractions of annual aboveground litterfall from the litter traps.

    Returns (lookup {(year, month): fraction} for complete years, mean fraction per month).
    """
    dataset = catalogue.datasets[definition.datasets[0]]
    traps = dataset.read(catalogue.directory).dropna(subset=[dataset.time_column]).copy()
    traps["year"] = traps[dataset.time_column].dt.year
    traps["month"] = traps[dataset.time_column].dt.month
    columns = definition.value("aboveground_trap_columns")
    for c in columns:
        traps[c] = pd.to_numeric(traps[c], errors="coerce").fillna(0.0)
    traps["litter"] = traps[columns].sum(axis=1)
    for year, (before, after) in definition.value("reconstructed_years").items():
        for month in range(1, 13):
            if ((traps["year"] == int(year)) & (traps["month"] == month)).any():
                continue
            v_before = traps.loc[(traps["year"] == before) & (traps["month"] == month), "litter"]
            v_after = traps.loc[(traps["year"] == after) & (traps["month"] == month), "litter"]
            if len(v_before) and len(v_after):
                traps = pd.concat([traps, pd.DataFrame([{"year": int(year), "month": month,
                                   "litter": 0.5 * (v_before.values[0] + v_after.values[0])}])],
                                  ignore_index=True)
    annual = traps.groupby("year")["litter"].sum().rename("annual").reset_index()
    traps = traps.merge(annual, on="year")
    traps["fraction"] = np.where(traps["annual"] > 0, traps["litter"] / traps["annual"], np.nan)
    mean = traps.groupby("month")["fraction"].mean()
    mean = mean / mean.sum()
    lookup = {(int(r["year"]), int(r["month"])): r["fraction"]
              for _, r in traps.iterrows() if not np.isnan(r["fraction"])}
    months = {}
    for (year, month) in lookup:
        months.setdefault(year, set()).add(month)
    complete = {year for year, ms in months.items() if len(ms) == 12}
    return {k: v for k, v in lookup.items() if k[0] in complete}, mean


def _spread(annual: float, monthly_fraction, dates: pd.DatetimeIndex) -> np.ndarray:
    """Daily rate (per day) from an annual budget and monthly fractions; rescaled so that the
    mean over the period × DAYS_PER_YEAR equals the annual budget."""
    if annual <= 0:
        return np.zeros(len(dates))
    daily = np.array([annual * monthly_fraction(d) / d.days_in_month for d in dates])
    actual = daily.mean() * DAYS_PER_YEAR
    return daily * (annual / actual) if actual > 0 else daily


def litter_input(definition: MappingDefinition, catalogue: Catalogue, site: Site,
                 dates: pd.DatetimeIndex, kinds: list[str]) -> dict:
    """Daily litterfall per compartment kind and category (aboveground, belowground,
    mycorrhizal), g C m-2 d-1, before any processing in the soil model."""
    lookup, mean_shape = _aboveground_shape(definition, catalogue)
    bg_fractions = np.asarray(definition.value("belowground_monthly_fractions"), float)
    bg_fractions = bg_fractions / bg_fractions.sum()
    ecm = definition.value("ectomycorrhizal")
    months = np.arange(1, 13, dtype=float)
    ecm_weights = np.exp(-0.5 * ((months - ecm["peak_month"]) / ecm["width_months"]) ** 2)
    ecm_weights = ecm_weights / ecm_weights.sum()
    restore_total = float(definition.value("belowground_restore_total"))
    restore_split = definition.value("belowground_restore_split")

    def budgets(kind):
        props = {k: site.compartment(k).properties for k in ("humus", "mineral")}
        def get(name, k):
            return props[k][name].value
        if kind == "humus_and_mineral":
            ag = get("aboveground_litter_current", "humus") + get("aboveground_litter_current", "mineral")
            bg = (get("belowground_litter_current", "humus") + get("belowground_litter_current", "mineral")
                  + restore_total)
            em = site.compartment("humus_and_mineral").properties["ectomycorrhizal_input"].value
        else:
            ag = get("aboveground_litter_current", kind)
            bg = get("belowground_litter_current", kind) + restore_total * restore_split[kind]
            em = props[kind]["ectomycorrhizal_input"].value
        return ag, bg, em * ecm["magnitude_scale"]

    def ag_fraction(d):
        # own-year fraction for complete trap years, otherwise the mean monthly fraction
        return lookup.get((d.year, d.month), float(mean_shape.get(d.month, 1 / 12)))

    out = {}
    for kind in kinds:
        ag, bg, em = budgets(kind)
        categories = {"aboveground": _spread(ag, ag_fraction, dates)}
        if ecm["enabled"] and em > 0:
            categories["belowground"] = _spread(bg - em, lambda d: bg_fractions[d.month - 1], dates)
            categories["mycorrhizal"] = _spread(em, lambda d: ecm_weights[d.month - 1], dates)
        else:
            categories["belowground"] = _spread(bg, lambda d: bg_fractions[d.month - 1], dates)
            categories["mycorrhizal"] = np.zeros(len(dates))
        out[kind] = categories
    return {"litter_carbon_input": out}


def _source_series(definition: MappingDefinition, source: pd.DataFrame, column: str) -> pd.Series:
    """One output of the source model, by day. It must be a complete daily series: a missing day or
    value inside the source's period is refused, because the prescribed litter would fill it silently."""
    days = pd.DatetimeIndex(source["date"])
    if not len(days) or not days.equals(pd.date_range(days[0], days[-1], freq="D")):
        raise ValueError(f"mapping {definition.id}: the source output is not one row per day without gaps")
    values = source[column].to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"mapping {definition.id}: {int((~np.isfinite(values)).sum())} missing value(s) in {column} "
                         f"from the source")
    if (values < 0).any():
        raise ValueError(f"mapping {definition.id}: negative {column} from the source")
    return pd.Series(values, index=days)


def _check_split(definition: MappingDefinition, split: dict[str, dict[str, float]]) -> dict[str, dict[str, float]]:
    """The part of each category's litter that goes to each compartment: no negative part, sum 1."""
    for category, weights in split.items():
        if min(weights.values()) < 0 or abs(sum(weights.values()) - 1.0) > 1e-9:
            raise ValueError(f"mapping {definition.id}: the parts of {category} per compartment must be >= 0 and "
                             f"sum to 1, not {weights}")
    return split


def litter_input_vegetation_needles(definition: MappingDefinition, catalogue: Catalogue, site: Site,
                                    dates: pd.DatetimeIndex, kinds: list[str], source: pd.DataFrame | None):
    """Transfer mapping (Stage B, D-069 to D-071): pine needle litter from a vegetation model, every
    other litter category prescribed.

    The prescribed litter of ``base_mapping`` (``litter_input``) is computed as usual. On the days the
    source covers, the pine-needle share of the aboveground category (``needle_litter`` /
    ``aboveground_litter`` of the site budget) is replaced by the source's needle litter, converted
    from kg C tree-1 d-1 to g C m-2 d-1 with ``stand_density`` and split between compartments like the
    prescribed aboveground litter (site budgets, 70/30). Outside the source period, and with
    ``needles_from_source: false`` (the control), the prescribed series is returned unchanged, bit
    for bit. Both aboveground parts then go through the soil model's own delay (M5), as before.

    Returns (inputs ``{"litter_carbon_input": {kind: {category: daily}}}``, details per kind and
    category with their sources, for the records).
    """
    base_ref = definition.value("base_mapping")
    base = litter_input(catalogue.mapping(base_ref["id"], int(base_ref["version"])), catalogue, site, dates, kinds)
    out = {"litter_carbon_input": {k: dict(v) for k, v in base["litter_carbon_input"].items()}}
    props = {k: site.compartment(k).properties for k in ("humus", "mineral")}
    ag_site = {k: props[k]["aboveground_litter_current"].value for k in props}
    ag_total = ag_site["humus"] + ag_site["mineral"]
    if not np.isclose(ag_total, float(definition.value("aboveground_litter")), rtol=1e-9, atol=0):
        raise ValueError(f"mapping {definition.id}: aboveground_litter {definition.value('aboveground_litter')} "
                         f"differs from the site budget {ag_total}")
    share = float(definition.value("needle_litter")) / ag_total
    density = float(definition.value("stand_density"))
    use_source = bool(definition.value("needles_from_source"))
    column = definition.value("source_quantity")
    needles_gm2 = np.zeros(len(dates))
    covered = np.zeros(len(dates), dtype=bool)
    if use_source:
        if source is None or column not in source:
            raise ValueError(f"mapping {definition.id}: the source output has no '{column}'")
        aligned = _source_series(definition, source, column).reindex(dates)
        covered = aligned.notna().to_numpy()
        if not covered.any():
            raise ValueError(f"mapping {definition.id}: the source does not cover any day of the experiment")
        needles_gm2[covered] = aligned.to_numpy()[covered] * density / 10.0   # kg C tree-1 -> g C m-2
    details = {}
    for kind in kinds:
        ag = base["litter_carbon_input"][kind]["aboveground"]
        kind_share = 1.0 if kind == "humus_and_mineral" else ag_site[kind] / ag_total
        applied = ag.copy()
        applied[covered] = ag[covered] * (1.0 - share) + needles_gm2[covered] * kind_share
        out["litter_carbon_input"][kind]["aboveground"] = applied
        needles_source = np.where(covered, needles_gm2 * kind_share, 0.0)
        needles_prescribed = np.where(covered, 0.0, ag * share)
        details[kind] = {
            "pine_needles": {"source": "vegetation model (days covered), prescribed otherwise",
                             "from_model": needles_source, "prescribed": needles_prescribed},
            "other_aboveground": {"source": "prescribed", "prescribed": ag * (1.0 - share)},
            "belowground": {"source": "prescribed", "prescribed": base["litter_carbon_input"][kind]["belowground"]},
            "mycorrhizal": {"source": "prescribed", "prescribed": base["litter_carbon_input"][kind]["mycorrhizal"]},
        }
    split = _check_split(definition, {"needles": {k: 1.0 if k == "humus_and_mineral" else ag_site[k] / ag_total
                                                  for k in kinds}})
    return out, {"covered_days": int(covered.sum()), "needle_share": share, "stand_density": density, "split": split,
                 "categories": details}


VEGETATION_CATEGORIES = ("needles", "cones", "fine_roots", "mycorrhiza", "symbiont_carbon")


def litter_input_vegetation(definition: MappingDefinition, catalogue: Catalogue, site: Site,
                            dates: pd.DatetimeIndex, kinds: list[str], source: pd.DataFrame | None):
    """Transfer mapping (Stage B, B2; D-069, D-070, D-077, D-078): litter categories from a vegetation
    model, each with a switch (``from_source``), every other part prescribed.

    The prescribed litter of ``base_mapping`` (``litter_input``) is split into its parts:

    - aboveground: pine needles (``needle_litter`` / ``aboveground_litter``), cones (``cone_litter`` /
      ``aboveground_litter``), the rest; split between compartments like the prescribed aboveground
      litter (site budgets, 70/30), then the soil model's own delay (M5);
    - belowground: pine fine roots (``pine_fine_root_litter``), the belowground closure term (the base
      mapping's ``belowground_restore_total`` with its split), the rest (understorey); fine roots split
      like the measured belowground litter of the site record (65/35);
    - mycorrhizal: the ectomycorrhizal input of the site record (76/24).

    On the days the source covers, each switched-on part is replaced by the source's output (kg C
    tree-1 d-1) × ``stand_density`` / 10 = g C m-2 d-1, split between compartments like the part it
    replaces: needles ← ``needle_litter_carbon_per_tree``, cones ← ``cone_litter_carbon_per_tree``,
    fine roots ← ``root_litter_carbon_per_tree``, mycorrhiza ← ``mycorrhiza_litter_carbon_per_tree``,
    symbiont carbon ← ``symbiont_carbon_per_tree`` (replaces the closure term, D-078). Optional
    parameter ``belowground_closure``: ``prescribed`` (default) keeps the closure term when
    ``symbiont_carbon`` is off; ``zero`` removes it on the covered days instead (D-094: when the source's
    mycorrhiza is built from its symbiont carbon, that carbon reaches the soil as mycorrhiza litter, so
    passing it again as the closure would count it twice; I-040). Outside the source period, and with
    every switch off and the closure prescribed (the control), the prescribed series is returned
    unchanged, bit for bit; with only ``needles`` on, the result equals ``litter_input_vegetation_needles``
    bit for bit.

    Returns (inputs ``{"litter_carbon_input": {kind: {category: daily}}}``, details per kind and
    litter part with their sources, for the records).
    """
    base_ref = definition.value("base_mapping")
    base_def = catalogue.mapping(base_ref["id"], int(base_ref["version"]))
    base = litter_input(base_def, catalogue, site, dates, kinds)
    out = {"litter_carbon_input": {k: dict(v) for k, v in base["litter_carbon_input"].items()}}
    switches = definition.value("from_source")
    unknown = sorted(set(switches) - set(VEGETATION_CATEGORIES))
    if unknown or set(switches) != set(VEGETATION_CATEGORIES):
        raise ValueError(f"mapping {definition.id}: from_source must give exactly {list(VEGETATION_CATEGORIES)}")
    on = {c: bool(switches[c]) for c in VEGETATION_CATEGORIES}
    columns = definition.value("source_quantities")
    closure_mode = (definition.value("belowground_closure") if "belowground_closure" in definition.parameters
                    else "prescribed")
    if closure_mode not in ("prescribed", "zero"):
        raise ValueError(f"mapping {definition.id}: belowground_closure must be 'prescribed' or 'zero'")
    if closure_mode == "zero" and on["symbiont_carbon"]:
        raise ValueError(f"mapping {definition.id}: belowground_closure 'zero' needs symbiont_carbon off "
                         "(the symbiont carbon would replace the closure)")
    closure_zero = closure_mode == "zero"

    props = {k: site.compartment(k).properties for k in ("humus", "mineral")}
    ag_site = {k: props[k]["aboveground_litter_current"].value for k in props}
    ag_total = ag_site["humus"] + ag_site["mineral"]
    if not np.isclose(ag_total, float(definition.value("aboveground_litter")), rtol=1e-9, atol=0):
        raise ValueError(f"mapping {definition.id}: aboveground_litter {definition.value('aboveground_litter')} "
                         f"differs from the site budget {ag_total}")
    needle_share = float(definition.value("needle_litter")) / ag_total
    cone_share = float(definition.value("cone_litter")) / ag_total
    em_site = {k: props[k]["ectomycorrhizal_input"].value for k in props}
    roots_site = {k: props[k]["belowground_litter_current"].value - em_site[k] for k in props}
    roots_total = roots_site["humus"] + roots_site["mineral"]
    pine_roots = float(definition.value("pine_fine_root_litter"))
    if not 0 <= pine_roots <= roots_total:
        raise ValueError(f"mapping {definition.id}: pine_fine_root_litter {pine_roots} outside 0..{roots_total}")
    restore_total = float(base_def.value("belowground_restore_total"))
    restore_split = base_def.value("belowground_restore_split")
    ecm = base_def.value("ectomycorrhizal")
    em_total = site.compartment("humus_and_mineral").properties["ectomycorrhizal_input"].value

    def share(kind, per_horizon, total):
        return 1.0 if kind == "humus_and_mineral" else per_horizon[kind] / total

    split_of = {"needles": (ag_site, ag_total), "cones": (ag_site, ag_total), "fine_roots": (roots_site, roots_total),
                "mycorrhiza": (em_site, em_total), "symbiont_carbon": (restore_split, 1.0)}
    depth_split = _check_split(definition, {c: {k: share(k, *split_of[c]) for k in kinds} for c in VEGETATION_CATEGORIES})

    density = float(definition.value("stand_density"))
    covered = np.zeros(len(dates), dtype=bool)
    given = {}
    if any(on.values()) or closure_zero:
        if not any(on.values()):
            raise ValueError(f"mapping {definition.id}: belowground_closure 'zero' needs at least one part from the source")
        if source is None:
            raise ValueError(f"mapping {definition.id}: no source output")
        covered = np.ones(len(dates), dtype=bool)
        for category in VEGETATION_CATEGORIES:
            if not on[category]:
                continue
            column = columns[category]
            if column not in source:
                raise ValueError(f"mapping {definition.id}: the source output has no '{column}'")
            aligned = _source_series(definition, source, column).reindex(dates)
            covered &= aligned.notna().to_numpy()
            given[category] = aligned.to_numpy()
        if not covered.any():
            raise ValueError(f"mapping {definition.id}: the source does not cover any day of the experiment")
        for category in given:
            values = np.zeros(len(dates))
            values[covered] = given[category][covered] * density / 10.0       # kg C tree-1 -> g C m-2
            given[category] = values

    def part(name, kind_share, prescribed_series, fraction):
        """from_model / prescribed series of one litter part of a prescribed category."""
        if on.get(name):
            return (np.where(covered, given[name] * kind_share, 0.0),
                    np.where(covered, 0.0, prescribed_series * fraction))
        return None, prescribed_series * fraction

    details = {}
    for kind in kinds:
        cats = base["litter_carbon_input"][kind]
        ks_ag = share(kind, ag_site, ag_total)
        # aboveground: needles, cones, rest (same arithmetic as the needles-only mapping when only needles are on)
        ag = cats["aboveground"]
        removed = (needle_share if on["needles"] else 0.0) + (cone_share if on["cones"] else 0.0)
        applied_ag = ag.copy()
        if removed > 0:
            applied_ag[covered] = ag[covered] * (1.0 - removed)
            if on["needles"]:
                applied_ag[covered] = applied_ag[covered] + given["needles"][covered] * ks_ag
            if on["cones"]:
                applied_ag[covered] = applied_ag[covered] + given["cones"][covered] * ks_ag
        out["litter_carbon_input"][kind]["aboveground"] = applied_ag
        # belowground: pine fine roots, closure term, rest (understorey)
        bg = cats["belowground"]
        closure_k = restore_total * (1.0 if kind == "humus_and_mineral" else restore_split[kind])
        roots_k = pine_roots * share(kind, roots_site, roots_total)
        bg_budget = (roots_total if kind == "humus_and_mineral" else roots_site[kind]) + closure_k
        f_roots, f_closure = roots_k / bg_budget, closure_k / bg_budget
        removed_bg = (f_roots if on["fine_roots"] else 0.0) + \
            (f_closure if (on["symbiont_carbon"] or closure_zero) else 0.0)
        applied_bg = bg.copy()
        if removed_bg > 0:
            applied_bg[covered] = bg[covered] * (1.0 - removed_bg)
            if on["fine_roots"]:
                applied_bg[covered] = applied_bg[covered] + given["fine_roots"][covered] * share(kind, roots_site, roots_total)
            if on["symbiont_carbon"]:
                split = 1.0 if kind == "humus_and_mineral" else restore_split[kind]
                applied_bg[covered] = applied_bg[covered] + given["symbiont_carbon"][covered] * split
        out["litter_carbon_input"][kind]["belowground"] = applied_bg
        # mycorrhizal: the ectomycorrhizal input
        myc = cats["mycorrhizal"]
        ks_em = share(kind, em_site, em_total)
        if on["mycorrhiza"] and ecm["enabled"]:
            applied_myc = myc.copy()
            applied_myc[covered] = given["mycorrhiza"][covered] * ks_em
            out["litter_carbon_input"][kind]["mycorrhizal"] = applied_myc
        elif on["mycorrhiza"]:
            raise ValueError(f"mapping {definition.id}: mycorrhiza from the source needs the base mapping's "
                             "ectomycorrhizal category enabled")

        rows = {}
        for name, label, ks, series, fraction in (
                ("needles", "pine_needles", ks_ag, ag, needle_share),
                ("cones", "cones", ks_ag, ag, cone_share),
                ("fine_roots", "pine_fine_roots", share(kind, roots_site, roots_total), bg, f_roots),
                ("symbiont_carbon", "belowground_closure_or_symbiont_carbon",
                 1.0 if kind == "humus_and_mineral" else restore_split[kind], bg, f_closure),
                ("mycorrhiza", "ectomycorrhizal", ks_em, myc, 1.0)):
            from_model, prescribed = part(name, ks, series, fraction)
            if name == "symbiont_carbon" and closure_zero:
                rows[label] = {"source": "zero on the days covered (belowground_closure 'zero', D-094), prescribed otherwise",
                               "from_model": np.zeros(len(dates)),
                               "prescribed": np.where(covered, 0.0, series * fraction)}
                continue
            rows[label] = ({"source": "vegetation model (days covered), prescribed otherwise",
                            "from_model": from_model, "prescribed": prescribed} if from_model is not None
                           else {"source": "prescribed", "prescribed": prescribed})
        rows["other_aboveground"] = {"source": "prescribed", "prescribed": ag * (1.0 - needle_share - cone_share)}
        rows["understorey_belowground"] = {"source": "prescribed", "prescribed": bg * (1.0 - f_roots - f_closure)}
        details[kind] = rows
    return out, {"covered_days": int(covered.sum()), "needle_share": needle_share, "stand_density": density,
                 "split": {c: depth_split[c] for c in VEGETATION_CATEGORIES if on[c]},
                 "from_source": {c: columns[c] for c in VEGETATION_CATEGORIES if on[c]},
                 "belowground_closure": closure_mode,
                 "category_of": {"needles": "pine_needles", "cones": "cones", "fine_roots": "pine_fine_roots",
                                 "symbiont_carbon": "belowground_closure_or_symbiont_carbon",
                                 "mycorrhiza": "ectomycorrhizal"},
                 "categories": details}


def nitrogen_deposition(definition: MappingDefinition, catalogue: Catalogue, site: Site,
                        dates: pd.DatetimeIndex, kinds: list[str]) -> dict:
    """Constant atmospheric N deposition from the site record (kg N ha-1 yr-1), applied to the
    top compartment, as g N m-2 d-1."""
    prop = site.properties["nitrogen_deposition"]
    if prop.unit != "kg N ha-1 yr-1":
        raise ValueError(f"nitrogen_deposition: unexpected unit {prop.unit}")
    rate = prop.value * 0.1 / DAYS_PER_YEAR            # kg ha-1 = 0.1 g m-2
    top = min(kinds, key=lambda k: site.compartment(k).top_cm)
    return {"nitrogen_deposition": {k: np.full(len(dates), rate if k == top else 0.0) for k in kinds}}


ALGORITHMS: dict[str, Callable] = {
    "soil_forcing": soil_forcing,
    "soil_moisture": soil_moisture,
    "litter_input": litter_input,
    "nitrogen_deposition": nitrogen_deposition,
}

# Transfer mappings (Stage B): inputs of one implementation made from another's outputs.
TRANSFER_ALGORITHMS: dict[str, Callable] = {
    "litter_input_vegetation_needles": litter_input_vegetation_needles,
    "litter_input_vegetation": litter_input_vegetation,
}


# ---------------------------------------------------------------- observations (benchmarks)

def observation_scale(definition: MappingDefinition, catalogue: Catalogue) -> pd.Series:
    """Observed values of one dataset column times a constant factor, on the observed days only
    (missing values dropped), indexed by date. E.g. R_h proxy = 0.55 x chamber R_s."""
    (dataset_id,) = definition.datasets
    dataset = catalogue.datasets[dataset_id]
    frame = dataset.read(catalogue.directory).dropna(subset=[definition.value("column")])
    series = frame.set_index(dataset.time_column)[definition.value("column")].astype(float)
    factor = float(definition.value("factor"))
    out = series * factor if factor != 1.0 else series
    out.index = pd.DatetimeIndex(out.index).normalize()
    out.index.name = "date"
    return out.sort_index()


OBSERVATION_ALGORITHMS: dict[str, Callable] = {
    "observation_scale": observation_scale,
}


def observation_intervals(definition: MappingDefinition, catalogue: Catalogue) -> tuple[pd.DataFrame, dict]:
    """Stand observations over intervals or on dates, for ``vegetation``: (rows with ``start``, ``end``,
    ``value``, ``se``, ``year_se``; options).

    Parameters: ``column`` x ``factor`` = value; ``se_column`` and ``year_se_column`` (same factor; optional);
    ``date_column`` (end or date; default the dataset's time column); ``start_column`` (default: a single
    date); ``max_days`` and ``min_per_year`` (collections, returned as options); ``represents``."""
    (dataset_id,) = definition.datasets
    dataset = catalogue.datasets[dataset_id]
    frame = dataset.read(catalogue.directory)

    def optional(name):
        return definition.value(name) if name in definition.parameters else None

    factor = float(definition.value("factor"))
    end = pd.to_datetime(frame[optional("date_column") or dataset.time_column])
    start = end if optional("start_column") is None else pd.to_datetime(frame[optional("start_column")])
    out = pd.DataFrame({"start": start, "end": end, "value": frame[definition.value("column")].astype(float) * factor})
    for name, column in (("se", optional("se_column")), ("year_se", optional("year_se_column"))):
        out[name] = np.nan if column is None else frame[column].astype(float) * factor
    out = out.dropna(subset=["end", "value"]).sort_values("end", kind="stable").reset_index(drop=True)
    return out, {k: int(definition.value(k)) for k in ("max_days", "min_per_year") if k in definition.parameters}


VEGETATION_BENCHMARKS: dict[str, Callable] = {
    "observation_intervals": observation_intervals,
}
