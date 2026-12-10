"""Versioned JSON Schemas of the framework records.

The schema files in this folder are generated from the record models by ``export()`` and
shipped with the package, so a specification can be validated with any JSON Schema tool.
Regenerate them only together with a schema version change.
"""

from __future__ import annotations

import json
from pathlib import Path

from tessera_aei.calibration import CalibrationRecord, CalibrationSpecification, ResolvedCalibration
from tessera_aei.records import ExecutionRecord, ResolvedExperiment
from tessera_aei.specification import SCHEMA_VERSION, ExperimentSpecification

SCHEMA_DIR = Path(__file__).resolve().parent
JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

MODELS = {
    "experiment-specification": ExperimentSpecification,
    "resolved-experiment": ResolvedExperiment,
    "execution-record": ExecutionRecord,
    "calibration-specification": CalibrationSpecification,
    "resolved-calibration": ResolvedCalibration,
    "calibration-record": CalibrationRecord,
}


def filename(name: str, version: str = SCHEMA_VERSION) -> str:
    return f"{name}-{version}.json"


def build(name: str) -> dict:
    """JSON Schema of one record type, generated from its model."""
    schema = MODELS[name].model_json_schema()
    return {"$schema": JSON_SCHEMA_DIALECT, "$id": f"tessera-aei/{filename(name)}", **schema}


def text(name: str) -> str:
    return json.dumps(build(name), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def load(name: str, version: str = SCHEMA_VERSION) -> dict:
    """Read a shipped schema file."""
    return json.loads((SCHEMA_DIR / filename(name, version)).read_text(encoding="utf-8"))


def export(directory: Path = SCHEMA_DIR) -> list[Path]:
    """Write all schema files; returns their paths."""
    paths = []
    for name in MODELS:
        path = Path(directory) / filename(name)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text(name))
        paths.append(path)
    return paths
