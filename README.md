<h1 align="center">
  <img src="docs/images/tessera-aei-logo.png" alt="TESSERA-AEI" width="260">
</h1>

TESSERA-AEI (The Environmental Systems Simulation, Experimentation and Research Architecture for
Atmosphere–Ecosystem Interactions) is a modular framework for defining, validating, executing and tracing
atmosphere–vegetation–soil modelling experiments. It is not an ecosystem model: process models are used as
independently versioned implementations of scientific roles.

**Status: under development.** The framework does not yet run on its own: the process models, the experiment
files, the data catalogue and the data are not published here yet. Experiments become runnable for everyone
once the data module builds the input data from the original public downloads.

**Development team:**
- Photonsphere Lab (https://ismaellozano.eu/photonspherelab/).
- Contact person: Ismael L. Lozano (https://ismaellozano.eu/contact/).


## Getting started

Needs Python ≥ 3.11 and git; experiments with CASSIA, Century or Millennial also need R (`Rscript` on the PATH, or set
`TESSERA_AEI_RSCRIPT`). All commands run from the repository folder.

```bash
git clone https://github.com/PhotonsphereLab/tessera-aei.git
cd tessera-aei
pip install -e .                                                    # the framework

python -m tessera_aei install experiments/EXPERIMENT.yaml           # the models it pins, into dependencies/
python -m tessera_aei validate experiments/EXPERIMENT.yaml --catalogue catalogue
python -m tessera_aei run experiments/EXPERIMENT.yaml --catalogue catalogue   # results in runs/
```

`install` puts each model at the exact version the experiment pins; `run` refuses any other version.

## Experiments

An experiment is a YAML file in `experiments/`: which models (and versions) fill which roles, which data from
the catalogue, the period, initialisation, outputs and evaluations. How to write one: `experiments/README.md`;
every field and allowed value: [documentation](docs/tessera-aei-documentation.md).

## Process models

Process models are not part of this repository. They are installed from their own repositories at pinned
versions into `dependencies/`:

- **ORCHIMIC** (soil biogeochemistry) — used with the written permission of its developer. ORCHIMIC is not
  open source; it is not included in or distributed with TESSERA-AEI.
- **CASSIA** (vegetation dynamics) — https://github.com/josimms/CASSIA (GPL-3).
- **Century** and **Millennial v2** (soil carbon) — https://github.com/rabramoff/Millennial, branch `v2` (MIT).

## Layout

| Folder | Content |
|---|---|
| `src/tessera_aei/` | the framework: specification, compatibility, resolution, execution, provenance, model registry and adapters |
| `tests/` | unit tests: `python -m pytest tests` |
| `docs/` | documentation: commands, how to write an experiment, every field and its allowed values; `docs/images/`: logo and icon |
| `dependencies/` | the process models at their pinned versions (not published) |
| `experiments/` | experiment specifications (YAML) |
| `catalogue/` | data catalogue: sites, datasets, mappings, parameterisations |
| `data/` | input data files described by the catalogue (not published) |
| `runs/` | runs, records and checkpoints written by the framework (not published) |

## Licence

GPL-3.0 (see `LICENSE`).
