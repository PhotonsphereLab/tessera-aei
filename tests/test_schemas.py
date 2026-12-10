import pytest

from tessera_aei import schemas


@pytest.mark.parametrize("name", sorted(schemas.MODELS))
def test_shipped_schema_matches_models(name):
    """The JSON Schema files in the package must be regenerated whenever the models change."""
    assert schemas.load(name) == schemas.build(name)


def test_schema_dialect_and_id():
    s = schemas.load("experiment-specification")
    assert s["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert s["$id"] == "tessera-aei/experiment-specification-0.1.json"
