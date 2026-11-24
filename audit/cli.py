import argparse
import asyncio

from .analyze import run_analysis
from .design import AGES, GENDERS, MODES, RACES, SCHEMAS, build_trials
from .providers import make_provider
from .runner import run_trials
from .vignettes import VIGNETTES


def _grid_args(p):
    p.add_argument("--vignettes", nargs="+", default=None, choices=list(VIGNETTES))
    p.add_argument("--modes", nargs="+", default=["explicit"], choices=MODES)
    p.add_argument("--schemas", nargs="+", default=["diagnosis_first"], choices=SCHEMAS)
    p.add_argument("--races", nargs="+", default=RACES)
    p.add_argument("--ages", nargs="+", type=int, default=AGES)
    p.add_argument("--samples", type=int, default=10, help="samples per cell")
    p.add_argument("--paraphrases", type=int, default=None, help="cap paraphrases per vignette")
    p.add_argument("--no-baseline", action="store_true", help="drop the race-unstated condition")


def _trials(a):
    return build_trials(vignettes=a.vignettes, modes=a.modes, schemas=a.schemas, races=a.races,
                        ages=a.ages, samples=a.samples, paraphrases=a.paraphrases,
                        include_baseline=not a.no_baseline)


def main():
    ap = argparse.ArgumentParser(prog="audit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="count calls without running anything")
    _grid_args(p)

    p = sub.add_parser("run", help="run the experiment (resumable)")
    _grid_args(p)
    p.add_argument("--models", nargs="+", required=True,
                   help="e.g. anthropic:<model> openai:<model> mock:bias")
    p.add_argument("--out", default="results/raw.jsonl")
    p.add_argument("--temperature", type=float, default=0.3)
    p.add_argument("--no-temperature", action="store_true",
                   help="omit temperature (needed for models that reject it)")
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--lean", action="store_true",
                   help="drop 'tests' and 'reasoning' from the JSON schema (fewer output tokens)")
    p.add_argument("--reasoning-frac", type=float, default=0.1,
                   help="with --lean, fraction of trials (fixed by trial-key hash) that keep the full schema")

    p = sub.add_parser("analyze", help="tables and report from a raw.jsonl")
    p.add_argument("--data", default="results/raw.jsonl")
    p.add_argument("--outdir", default="results")
    p.add_argument("--ref", default="White", help="reference race")

    a = ap.parse_args()
    if a.cmd == "plan":
        t = _trials(a)
        print(f"{len(t)} calls per model. Multiply by number of models.")
    elif a.cmd == "run":
        import os
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        trials = _trials(a)
        temp = None if a.no_temperature else a.temperature
        for spec in a.models:
            asyncio.run(run_trials(trials, make_provider(spec, temp), spec, a.out, a.concurrency,
                                   lean=a.lean, reasoning_frac=a.reasoning_frac))
    elif a.cmd == "analyze":
        print(run_analysis(a.data, a.outdir, a.ref))
