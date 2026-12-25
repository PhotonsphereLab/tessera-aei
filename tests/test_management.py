"""Management module and dead-wood pool, on a synthetic stand (tree density 1000 ha-1: kg C tree-1 x 100 = g C m-2)."""

import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError
from test_compatibility import orchimic_spec, spec_of

from tessera_aei import dead_wood, identity, management
from tessera_aei.catalogue import Catalogue, ManagementRecord, MappingDefinition

DAYS = pd.date_range("2018-01-01", "2021-12-31")
SPLIT = {"humus": 0.75, "mineral": 0.25}
RATES = {"stumps": {"k": 0.06, "low": 0.05, "high": 0.07}, "stems": {"k": 0.09, "low": 0.04, "high": 0.13}}


def record(**thinning):
    return ManagementRecord.model_validate({"id": "stand", "version": 2, "site": "s", "source": "x", "events": [
        {"id": "clearing", "kind": "understorey_clearing", "trigger": "date", "start": "2019-05-01", "end": "2019-05-10", "description": "x",
         "living_carbon_removed": {"value": 200, "source": "x"},
         "materials": [
             {"id": "leaves", "substance": "foliage", "source_pool": "p", "position": "aboveground", "destination": "litter", "carbon": 40, "source": "x"},
             {"id": "stems", "substance": "wood", "source_pool": "p", "position": "aboveground", "destination": "dead_wood", "carbon": 160, "source": "x"}]},
        {"id": "thinning", "kind": "thinning", "trigger": "date", "start": "2020-02-01", "end": "2020-02-20", "description": "x",
         "stand_reduction": {"basis": "foliage", "value": 0.4, "source": "x"}, "living_carbon_removed": {"value": 1000, "source": "x"},
         "materials": [
             {"id": "timber", "substance": "wood", "source_pool": "p", "position": "aboveground", "destination": "exported", "carbon": 600, "source": "x"},
             {"id": "needles", "substance": "foliage", "source_pool": "p", "position": "aboveground", "destination": "litter", "carbon": 90, "source": "x"},
             {"id": "stumps", "substance": "wood", "source_pool": "p", "position": "belowground", "destination": "dead_wood", "carbon": 300, "source": "x"}],
         **thinning}]})


def mapping(**changes):
    values = {"record": {"id": "stand", "version": 2},
              "reduce_stand": {"needles": True, "cones": True, "fine_roots": True, "mycorrhiza": True, "other_aboveground": False},
              "fine_residue": True, "woody_residue": "release", "foliage_residue_delay_days": None, "dead_wood_decay": RATES} | changes
    return MappingDefinition(id="m", version=1, algorithm="management", title="t", provides=["litter_carbon_input"],
                             parameters={k: {"value": v, "source": "test"} for k, v in values.items()})


def catalogue(m=None, r=None):
    r, m = r or record(), m or mapping()
    return Catalogue(directory=Path("."), datasets={}, sites={}, mappings={(m.id, 1): m}, parameterisations={},
                     management={(r.id, r.version): r})


LABELS = {"needles": "pine_needles", "cones": "cones", "fine_roots": "pine_fine_roots", "mycorrhiza": "ectomycorrhizal"}


def stand():
    """Litter that varies from day to day, with the parts it is made of; the vegetation model covers 2018-2020."""
    rng = np.random.default_rng(1)
    parts = {n: rng.uniform(0.1, 1, len(DAYS)) for n in (*LABELS.values(), "other_aboveground", "understorey_belowground")}
    model = np.asarray(DAYS.year <= 2020)
    litter, categories = {}, {}
    for kind, s in SPLIT.items():
        p = {n: v * s for n, v in parts.items()}
        litter[kind] = {"aboveground": p["pine_needles"] + p["cones"] + p["other_aboveground"],
                        "belowground": p["pine_fine_roots"] + p["understorey_belowground"], "mycorrhizal": p["ectomycorrhizal"].copy()}
        categories[kind] = {n: ({"prescribed": v} if n in ("other_aboveground", "understorey_belowground") else
                                {"from_model": v * model, "prescribed": v * ~model}) for n, v in p.items()}
    details = {"stand_density": 1000.0, "category_of": LABELS, "split": {c: SPLIT for c in LABELS}, "categories": categories}
    source = pd.DataFrame({"date": DAYS[model], "needle_carbon_per_tree": 2.0, "fine_root_carbon_per_tree": 1.0,
                           "mycorrhiza_carbon_per_tree": 0.5})
    return parts, litter, details, source


def run(**changes):
    parts, litter, details, source = stand()
    m = mapping(**changes)
    return parts, litter, management.apply(m, catalogue(m), DAYS, litter, details, source)


OFF = {"reduce_stand": dict.fromkeys(management.PARTS, False), "fine_residue": False, "woody_residue": "not_represented"}


def test_all_switches_off_changes_nothing():
    _, litter, m = run(**OFF)
    assert all(np.array_equal(m.litter[k][c], v) for k, p in litter.items() for c, v in p.items()) and not m.wood
    assert {x["destination"] for e in m.record["events"] for x in e["materials"]} == {"not_represented", "exported"}


def test_days_before_the_first_event_are_identical():
    _, litter, m = run()
    before = DAYS < "2019-05-01"
    assert all(np.array_equal(m.litter[k][c][before], v[before]) for k, p in litter.items() for c, v in p.items())
    assert all((w["stock"][before] == 0).all() for w in m.wood.values())


def test_litter_after_the_thinning_loses_the_removed_share_also_when_prescribed_again():
    parts, litter, m = run()
    after = DAYS > "2020-02-20"                                  # 2021: the vegetation model has ended
    for kind, s in SPLIT.items():
        trees = parts["pine_needles"] + parts["cones"]
        np.testing.assert_allclose(m.litter[kind]["aboveground"][after], (s * (0.6 * trees + parts["other_aboveground"]))[after])
        np.testing.assert_allclose(m.litter[kind]["belowground"][after],
                                   (s * (0.6 * parts["pine_fine_roots"] + parts["understorey_belowground"]))[after])
        np.testing.assert_allclose(m.litter[kind]["mycorrhizal"][after], 0.6 * litter[kind]["mycorrhizal"][after])


@pytest.mark.parametrize("on, category", [("needles", "aboveground"), ("other_aboveground", "aboveground"),
                                          ("fine_roots", "belowground"), ("mycorrhiza", "mycorrhizal")])
def test_each_reduction_changes_only_its_own_category(on, category):
    _, litter, m = run(**OFF | {"reduce_stand": dict.fromkeys(management.PARTS, False) | {on: True}})
    changed = {c for p, v in litter.items() for c in v if not np.array_equal(m.litter[p][c], v[c])}
    assert changed == {category}


def test_residue_is_the_removed_share_of_the_pools_and_the_understorey_foliage():
    _, litter, m = run(reduce_stand=OFF["reduce_stand"])
    more = {c: sum((m.litter[k][c] - litter[k][c]) for k in SPLIT) for c in ("aboveground", "belowground", "mycorrhizal")}
    clearing, thinning = np.asarray(DAYS.year == 2019), np.asarray(DAYS.year == 2020)
    assert more["aboveground"][clearing].sum() == pytest.approx(40)
    assert [more[c][thinning].sum() for c in more] == pytest.approx([0.4 * 200, 0.4 * 100, 0.4 * 50])
    assert (more["aboveground"] > 1e-9).sum() == 10 + 20                            # even over the days of the events


def test_balances_close():
    for delay in (None, 700):
        b = run(foliage_residue_delay_days=delay)[2].record["litter_balance"]
        assert abs(b["residual_g_m2"]) < 1e-9
        assert b["residue_added_g_m2"] + b["residue_waiting_at_end_g_m2"] == pytest.approx(40 + 80 + 40 + 20)
    m = run()[2]
    assert [e["station_balance"]["residual_g_m2"] for e in m.record["events"]] == [0, 10]
    for name, w in m.record["dead_wood"].items():
        assert w["released_g_m2"] + w["on_site_at_end_g_m2"] == pytest.approx({"stems": 160, "stumps": 300}[name])


def test_foliage_with_its_own_delay_passes_the_soil_models_delay():
    _, litter, m = run(reduce_stand=OFF["reduce_stand"], foliage_residue_delay_days=700)
    assert all(np.array_equal(m.litter[k]["aboveground"], litter[k]["aboveground"]) for k in SPLIT)
    total = sum(m.litter[k][management.UNDELAYED] for k in SPLIT)
    year = (DAYS >= "2019-05-11") & (DAYS <= "2020-01-31")                          # only the first event, decaying
    np.testing.assert_allclose(total[year][1:] / total[year][:-1], np.exp(-1 / 700))


def test_fine_roots_with_their_own_delay_stay_belowground_and_carbon_closes():
    _, litter, m = run(reduce_stand=OFF["reduce_stand"], fine_root_residue_delay_days=700)
    more = {c: sum(m.litter[k][c] - litter[k][c] for k in SPLIT) for c in ("aboveground", "belowground", "mycorrhizal")}
    after = np.asarray(DAYS > "2020-02-20")
    np.testing.assert_allclose(more["belowground"][after][1:] / more["belowground"][after][:-1], np.exp(-1 / 700), rtol=1e-6)
    b = m.record["litter_balance"]
    assert more["belowground"].sum() + b["residue_waiting_at_end_g_m2"] == pytest.approx(0.4 * 100)
    assert more["aboveground"].sum() == pytest.approx(40 + 80) and more["mycorrhizal"].sum() == pytest.approx(20)


def test_first_order_pool():
    stock, lost = dead_wood.first_order(np.r_[100.0, np.zeros(3652)], 0.058 / 365.25)
    assert stock[-1] == pytest.approx(100 * np.exp(-0.058 * 3653 / 365.25)) and stock[-1] + lost.sum() == pytest.approx(100)


def test_records_with_dates_only_keep_their_identity():
    old = {"id": "stand", "version": 1, "site": "s", "source": "x", "events": [
        {"id": "a", "start": "2019-05-01", "end": "2019-06-15", "description": "x"}]}
    assert identity.digest(ManagementRecord.model_validate(old)) == identity.digest(old)


def test_wood_cannot_become_litter():
    d = record().model_dump(mode="json")
    d["events"][1]["materials"][2]["destination"] = "litter"
    with pytest.raises(ValidationError, match="foliage goes to litter"):
        ManagementRecord.model_validate(d)


# ---------------------------------------------------------------- checks of the specification

FORWARD = {"orchimic": {"aboveground_litter_delay": {"calculation": "forward_only", "history_years": 9}}}
TRANSFER = MappingDefinition(id="litter", version=1, algorithm="litter_input_vegetation", title="t", provides=["litter_carbon_input"],
                             parameters={"from_source": {"value": dict.fromkeys(LABELS, True) | {"symbiont_carbon": False}, "source": "t"}})


def check(m=None, r=None, recipes=FORWARD, transfer=TRANSFER):
    d = orchimic_spec()
    d["roles"]["management_disturbance"] = {"mode": "prescribed", "mapping": {"id": "m", "version": 1}}
    spec = spec_of(d)
    r = r or record()
    r = r.model_copy(update={"site": spec.domain.site})
    period = spec.period.model_copy(update={"start": dt.date(1996, 1, 1), "end": dt.date(2026, 4, 30)})
    link = type("T", (), {"quantity": "litter_carbon_input", "mapping": type("R", (), {"id": "litter", "version": 1})})
    spec = spec.model_copy(update={"period": period, "transfers": [link]})
    c = catalogue(m, r)
    c.mappings[("litter", 1)] = transfer
    return management.problems(spec, c, recipes)


def test_valid_management_has_no_problems():
    assert check() == []


@pytest.mark.parametrize("arguments, message", [
    ({"recipes": {"orchimic": {"aboveground_litter_delay": {"kernel": "gamma"}}}}, "needs calculation: forward_only"),
    ({"recipes": {"orchimic": {"aboveground_litter_delay": {"calculation": "forward_only", "history_years": 24}}}}, "after the 24 history years"),
    ({"m": mapping(reduce_stand={"needles": True})}, r"must say true or false for \['cones'"),
    ({"m": mapping(reduce_stand={"leaves": True})}, "unknown litter parts"),
    ({"m": mapping(woody_residue="litter")}, "'release' or 'not_represented'"),
    ({"m": mapping(foliage_residue_delay_days=0)}, "above 0"),
    ({"m": mapping(fine_root_residue_delay_days=-1)}, "fine_root_residue_delay_days must be"),
    ({"m": mapping(dead_wood_decay={"stems": RATES["stems"]})}, "for 'stumps'"),
    ({"r": record(kind=None)}, "cannot be simulated"),
    ({"r": record(end="2027-01-01")}, "not inside the simulated period"),
    ({"transfer": TRANSFER.model_copy(update={"parameters": {}})}, "needs a litter transfer"),
], ids=lambda x: x if isinstance(x, str) else "")
def test_management_problems(arguments, message):
    import re
    found = check(**arguments)
    assert any(re.search(message, p) for p in found), found
