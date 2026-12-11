"""Command line: ``python -m tessera_aei <command>``.

Commands:
  validate FILE... [--catalogue DIR]
                     check experiment specifications (structure, compatibility with the
                     registered models and, with --catalogue, with the data catalogue)
                     and print their identity
  install FILE... [--dependencies DIR]
                     install the model versions the experiments pin into DIR (default:
                     dependencies): one managed copy per model repository, plus model-specific
                     steps (CASSIA: R package into DIR/R-library)
  run FILE --catalogue DIR [--model NAME=PATH ...] [--dependencies DIR] [--runs DIR]
      [--allow-uncommitted] [--save-state DATE ...] [--continue-from STATE_FILE]
                     run an experiment: resolve, initialise, simulate, write outputs and
                     records under DIR (default: runs); save the complete state at the start
                     of DATE, or continue the same experiment from such a saved state.
                     Models not given with --model are taken from the dependencies folder
  evaluate RUN_FOLDER --catalogue DIR
                     evaluate a finished run again (its specification's evaluations) without
                     rerunning it; writes RUN_FOLDER/evaluations/<time>/evaluation.json
  calibrate FILE... --catalogue DIR [--model NAME=PATH ...] [--dependencies DIR] [--runs DIR]
            [--workers N] [--resume RUN_FOLDER] [--allow-uncommitted]
                     run calibrations (kind: calibration); several files run in dependency
                     order (shared_from); writes a proposed parameterisation per run
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import yaml
from pydantic import ValidationError

from tessera_aei import __version__, compatibility, inputs
from tessera_aei.catalogue import load_catalogue
from tessera_aei.specification import load_specification


def _validate(files: list[Path], catalogue_dir: Path | None = None) -> int:
    try:
        catalogue = load_catalogue(catalogue_dir) if catalogue_dir else None
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        print(f"INVALID catalogue {catalogue_dir}\n  {exc}")
        return 1
    failures = 0
    for path in files:
        try:
            spec = load_specification(path)
        except (OSError, yaml.YAMLError) as exc:
            failures += 1
            print(f"INVALID {path}\n  {exc}")
        except ValidationError as exc:
            failures += 1
            print(f"INVALID {path}")
            for err in exc.errors():
                where = ".".join(str(part) for part in err["loc"]) or "(specification)"
                print(f"  {where}: {err['msg']}")
        else:
            found = compatibility.problems(spec)
            if not found and catalogue is not None:
                found = inputs.problems(spec, catalogue)
            if found:
                failures += 1
                print(f"INVALID {path}  (not compatible with the registered models)")
                for problem in found:
                    print(f"  {problem}")
                continue
            print(f"OK      {path}\n  id:     {spec.identity.id}\n  digest: {spec.digest()}\n"
                  f"  period: {spec.period.start} .. {spec.period.end} ({spec.period.days()} days)")
            for warning in compatibility.warnings(spec):
                print(f"  WARNING {warning}")
    return 1 if failures else 0


def _parse_models(items: list[str]) -> dict[str, Path]:
    out = {}
    for item in items:
        name, sep, path = item.partition("=")
        if not sep or not name or not path:
            raise SystemExit(f"--model expects NAME=PATH, got '{item}'")
        out[name] = Path(path)
    return out


def _model_dirs(spec, models: list[str], dependencies: Path) -> dict[str, Path]:
    """--model folders, completed from the dependencies folder for the implementations not given."""
    from tessera_aei.install import default_model_dirs
    return {**default_model_dirs(spec, dependencies), **_parse_models(models)}


def _install_hint(problems: list[str], files: list[Path], dependencies: Path) -> None:
    if any("working copy" in p or "not found in the working copy" in p for p in problems):
        target = "" if dependencies == Path("dependencies") else f" --dependencies {dependencies}"
        print(f"  to install the pinned models: python -m tessera_aei install {' '.join(map(str, files))}{target}")


def _install(files: list[Path], dependencies: Path) -> int:
    from tessera_aei.install import InstallError, install
    from tessera_aei import calibration
    specs = []
    try:
        for f in files:
            kind = (yaml.safe_load(Path(f).read_text(encoding="utf-8")) or {}).get("kind")
            specs.append(calibration.load_calibration(f).experiment if kind == "calibration"
                         else load_specification(f))
    except (OSError, ValueError, yaml.YAMLError, ValidationError) as exc:
        print(f"INVALID\n  {exc}")
        return 1
    try:
        install(specs, dependencies, log=print)
    except (InstallError, RuntimeError, OSError, ValueError) as exc:
        print(f"NOT INSTALLED\n  {exc}")
        return 1
    print("DONE")
    return 0


def _run(file: Path, catalogue_dir: Path, models: list[str], runs: Path, allow_uncommitted: bool,
         save_states=(), continue_from: Path | None = None, dependencies: Path = Path("dependencies")) -> int:
    from tessera_aei.resolve import ResolutionError
    from tessera_aei.runner import run_experiment
    try:
        spec = load_specification(file)
        catalogue = load_catalogue(catalogue_dir)
    except (OSError, yaml.YAMLError, ValidationError) as exc:
        print(f"INVALID {file}\n  {exc}")
        return 1
    try:
        run_dir, record = run_experiment(spec, catalogue, _model_dirs(spec, models, dependencies), runs,
                                         allow_uncommitted=allow_uncommitted, save_states=list(save_states),
                                         continue_from=continue_from)
    except (FileNotFoundError, ValueError) as exc:
        if not isinstance(exc, ResolutionError):
            print(f"NOT RUN {file}\n  {exc}")
            return 1
        print(f"NOT RUN {file}  (cannot be resolved)")
        for problem in exc.problems:
            print(f"  {problem}")
        _install_hint(exc.problems, [file], dependencies)
        return 1
    for warning in compatibility.warnings(spec):
        print(f"  WARNING {warning}")
    if record.status == "success":
        print(f"DONE    {file}\n  run:     {run_dir}\n  outputs: {len(record.outputs)} files")
        return 0
    print(f"FAILED  {file}\n  run:   {run_dir}\n  error: {record.error.splitlines()[0]}")
    return 1


def _evaluate(run_dir: Path, catalogue_dir: Path) -> int:
    from tessera_aei.runner import evaluate_existing
    try:
        path = evaluate_existing(run_dir, load_catalogue(catalogue_dir))
    except (OSError, ValueError, yaml.YAMLError, ValidationError) as exc:
        print(f"NOT EVALUATED {run_dir}\n  {exc}")
        return 1
    print(f"DONE    {path}")
    return 0


def _calibrate(files: list[Path], catalogue_dir: Path, models: list[str], runs: Path, workers: int,
               resume: Path | None, allow_uncommitted: bool, dependencies: Path = Path("dependencies")) -> int:
    from tessera_aei import calibration
    from tessera_aei.resolve import ResolutionError
    try:
        cals = [calibration.load_calibration(f) for f in files]
        catalogue = load_catalogue(catalogue_dir)
        ordered = calibration.order_by_dependency(cals)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"INVALID calibration\n  {exc}")
        return 1
    if resume is not None and len(cals) != 1:
        print("--resume takes exactly one calibration file")
        return 1
    for cal in ordered:
        print(f"CALIBRATING {cal.identity.id}")
        try:
            run_dir, record = calibration.calibrate(cal, catalogue, _model_dirs(cal.experiment, models,
                                                                                dependencies), runs,
                                                    allow_uncommitted=allow_uncommitted, workers=workers,
                                                    resume=resume)
        except ResolutionError as exc:
            print(f"NOT RUN {cal.identity.id}  (cannot be resolved)")
            for problem in exc.problems:
                print(f"  {problem}")
            _install_hint(exc.problems, files, dependencies)
            return 1
        if record.status != "success":
            print(f"{record.status.upper()} {cal.identity.id}\n  run:   {run_dir}\n  {record.error.splitlines()[0]}")
            return 1
        print(f"DONE    {cal.identity.id}\n  run:              {run_dir}\n"
              f"  parameterisation: {run_dir / record.parameterisation['file']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tessera_aei",
                                     description=f"TESSERA-AEI {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="check experiment specifications")
    validate.add_argument("files", nargs="+", type=Path)
    validate.add_argument("--catalogue", type=Path, default=None,
                          help="data catalogue folder: also check site, datasets, mappings and fingerprints")
    inst = commands.add_parser("install", help="install the model versions experiments pin")
    inst.add_argument("files", nargs="+", type=Path)
    inst.add_argument("--dependencies", type=Path, default=Path("dependencies"),
                      help="folder for the framework's model copies (default: dependencies)")
    run = commands.add_parser("run", help="run an experiment")
    run.add_argument("file", type=Path)
    run.add_argument("--catalogue", type=Path, required=True, help="data catalogue folder")
    run.add_argument("--model", action="append", default=[], metavar="NAME=PATH",
                     help="working copy of a model's repository (default: its copy in the dependencies folder)")
    run.add_argument("--dependencies", type=Path, default=Path("dependencies"),
                     help="folder of the framework's model copies (default: dependencies)")
    run.add_argument("--runs", type=Path, default=Path("runs"), help="folder for runs and checkpoints")
    run.add_argument("--allow-uncommitted", action="store_true",
                     help="run although a model working copy has uncommitted changes (recorded)")
    run.add_argument("--save-state", action="append", default=[], type=date.fromisoformat, metavar="DATE",
                     help="save the complete state at the start of DATE (YYYY-MM-DD), to continue from later")
    run.add_argument("--continue-from", type=Path, default=None, metavar="STATE_FILE",
                     help="continue the same experiment from a saved state (RUN/states/DATE.npz)")
    evaluate = commands.add_parser("evaluate", help="evaluate a finished run again")
    evaluate.add_argument("run", type=Path, help="run folder (contains execution-record.json)")
    evaluate.add_argument("--catalogue", type=Path, required=True, help="data catalogue folder")
    cal = commands.add_parser("calibrate", help="run calibrations")
    cal.add_argument("files", nargs="+", type=Path)
    cal.add_argument("--catalogue", type=Path, required=True, help="data catalogue folder")
    cal.add_argument("--model", action="append", default=[], metavar="NAME=PATH",
                     help="working copy of a model's repository (default: its copy in the dependencies folder)")
    cal.add_argument("--dependencies", type=Path, default=Path("dependencies"),
                     help="folder of the framework's model copies (default: dependencies)")
    cal.add_argument("--runs", type=Path, default=Path("runs"), help="folder for runs")
    cal.add_argument("--workers", type=int, default=1, help="processes evaluating candidates in parallel")
    cal.add_argument("--resume", type=Path, default=None, help="continue a stopped run folder")
    cal.add_argument("--allow-uncommitted", action="store_true",
                     help="run although a model working copy has uncommitted changes (recorded)")
    args = parser.parse_args(argv)
    if args.command == "validate":
        return _validate(args.files, args.catalogue)
    if args.command == "install":
        return _install(args.files, args.dependencies)
    if args.command == "run":
        return _run(args.file, args.catalogue, args.model, args.runs, args.allow_uncommitted,
                    args.save_state, args.continue_from, args.dependencies)
    if args.command == "evaluate":
        return _evaluate(args.run, args.catalogue)
    if args.command == "calibrate":
        return _calibrate(args.files, args.catalogue, args.model, args.runs, args.workers, args.resume,
                          args.allow_uncommitted, args.dependencies)
    return 2


if __name__ == "__main__":
    sys.exit(main())
