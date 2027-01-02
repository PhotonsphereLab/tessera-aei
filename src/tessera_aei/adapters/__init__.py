"""Adapters connect the framework to model implementations installed from their own repositories.

Each adapter module provides ``source_identity(model_dir)``. A soil-model adapter also provides
``initialise(...)``, ``run_historical(...)``, ``extract(...)`` and ``input_transition(...)``; a
transfer-source adapter (Stage B, run before the soil model) provides ``run(...)``.
"""

from __future__ import annotations

import importlib
from types import ModuleType

MODULES = {"orchimic": "tessera_aei.adapters.orchimic", "cassia": "tessera_aei.adapters.cassia",
           "century": "tessera_aei.adapters.abramoff", "millennial": "tessera_aei.adapters.abramoff"}


def get(implementation: str) -> ModuleType:
    """The adapter module of a registered implementation."""
    try:
        return importlib.import_module(MODULES[implementation])
    except KeyError:
        raise ValueError(f"no adapter for implementation '{implementation}'") from None
