"""Transfer contract and time/depth rules of a material transfer (synthetic, no model needed)."""

import numpy as np
import pandas as pd
import pytest

from tessera_aei import transfers
from tessera_aei.catalogue import MappingDefinition
from tessera_aei.mappings import _check_split, _source_series
from tessera_aei.registry import default_registry
from tessera_aei.specification import MappingRef, Transfer

MAPPING = MappingDefinition(id="litter", version=2, algorithm="litter_input_vegetation", title="t",
                            provides=["litter_carbon_input"])
TRANSFER = Transfer(id="litter", quantity="litter_carbon_input", source="tree", destination="soil",
                    mapping=MappingRef(id="litter", version=2))
QUANTITIES = default_registry().quantities
QUALITY = {"humus": {"c_to_n": 50.0, "lignin_fraction": 0.3}, "mineral": {"c_to_n": 45.0, "lignin_fraction": 0.2}}
DELAY = {"kernel": "gamma", "shape": 2, "mean_days": 180}
ARRIVAL = {"aboveground": DELAY, "belowground": None, "mycorrhizal": None}
COLUMN = "needle_litter_carbon_per_tree"


def details(**columns):
    return {"covered_days": 3, "stand_density": 1000.0, "from_source": columns,
            "split": {c: {"humus": 0.7, "mineral": 0.3} for c in columns}}


def source(days=5):
    return pd.DataFrame({"date": pd.date_range("2008-02-27", periods=days), COLUMN: np.arange(days) / 100})


def test_contract_names_everything_that_is_transferred():
    c = transfers.contract(TRANSFER, details(needles=COLUMN, fine_roots="root_litter_carbon_per_tree"),
                           QUANTITIES, QUALITY, ARRIVAL)
    assert c["mapping"] == {"id": "litter", "version": 2}
    assert c["destination_litter_quality"] == QUALITY
    needles, roots = c["categories"]["needles"], c["categories"]["fine_roots"]
    assert (needles["source_unit"], needles["unit"], needles["conversion_factor"]) == \
        ("kg C tree-1 d-1", "g C m-2 d-1", 100.0)
    assert (needles["element"], needles["source_pool"], needles["interval"]) == ("C", "needles", "1 day")
    assert needles["arrival_delay"] == DELAY and roots["arrival_delay"] is None      # roots do not lie on the surface
    assert needles["destination_split"] == {"humus": 0.7, "mineral": 0.3}


@pytest.mark.parametrize("column", ["needle_litter_nitrogen_per_tree", "needle_carbon_per_tree"])
def test_quantity_of_another_element_or_kind_is_refused(column):
    with pytest.raises(ValueError, match="the mapping needs"):
        transfers.contract(TRANSFER, details(needles=column), QUANTITIES, QUALITY, ARRIVAL)


def test_unknown_quantity_is_refused():
    with pytest.raises(ValueError, match="quantity dictionary"):
        transfers.contract(TRANSFER, details(needles="nothing"), QUANTITIES, QUALITY, ARRIVAL)


def test_complete_daily_series_is_taken_unchanged():
    s = source()
    assert _source_series(MAPPING, s, COLUMN).tolist() == s[COLUMN].tolist()        # over 29 February


@pytest.mark.parametrize("rows", [[0, 1, 3, 4], [0, 1, 1, 2], [1, 0, 2, 3]])
def test_missing_repeated_or_unordered_days_are_refused(rows):
    with pytest.raises(ValueError, match="one row per day"):
        _source_series(MAPPING, source().iloc[rows], COLUMN)


@pytest.mark.parametrize("value, message", [(np.nan, "missing value"), (np.inf, "missing value"), (-1e-6, "negative")])
def test_missing_or_negative_values_are_refused(value, message):
    s = source()
    s.loc[2, COLUMN] = value
    with pytest.raises(ValueError, match=message):
        _source_series(MAPPING, s, COLUMN)


@pytest.mark.parametrize("weights", [{"humus": 0.7, "mineral": 0.2}, {"humus": 1.1, "mineral": -0.1}])
def test_depth_split_must_be_a_partition(weights):
    with pytest.raises(ValueError, match="sum to 1"):
        _check_split(MAPPING, {"needles": weights})
