import argparse
import asyncio
import os
import sys

from .analyze import run_analysis
from .costs import Budget, load_prices, measured_tokens, price_for, project
from .design import AGES, MODES, RACES, SCHEMAS, build_trials, choose_variant, trial_key
from .providers import make_provider
from .runner import FatalAPIError, run_trials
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


def _cost_args(p):
    p.add_argument("--lean", action="store_true",
                   help="drop 'tests' and 'reasoning' from the JSON schema (fewer output tokens)")
    p.add_argument("--reasoning-frac", type=float, default=0.1,
                   help="with --lean, fraction of trials (fixed by trial-key hash) that keep the full schema")
    p.add_argument("--prices", default=None, help="prices.json path (default: repo prices.json)")


def _model_args(p):
    p.add_argument("--models", nargs="+", required=True,
                   help="e.g. anthropic:<model> openai:<model> mock:bias")
    p.add_argument("--out", default="results/raw.jsonl")
    p.add_argument("--temperature", type=float, default=0.3)
    p.add_argument("--no-temperature", action="store_true",
                   help="omit temperature (needed for models that reject it)")


def _trials(a):
    return build_trials(vignettes=a.vignettes, modes=a.modes, schemas=a.schemas, races=a.races,
                        ages=a.ages, samples=a.samples, paraphrases=a.paraphrases,
                        include_baseline=not a.no_baseline)


def _print_plan(a, trials, prices):
    print(f"{len(trials)} calls per model (before retries). Multiply by number of models.")
    if not a.models:
        return
    meas = measured_tokens(a.from_data)
    total = 0.0
    for spec in a.models:
        price = price_for(prices, spec)
        n, tin, tout, usd, src = project(
            trials, spec, price, lambda t: choose_variant(trial_key(spec, t), a.lean, a.reasoning_frac),
            batch=a.batch, measured=meas)
        cost = "unknown (add to prices.json)" if usd is None else f"${usd:,.2f}"
        print(f"  {spec}: {n} calls, ~{tin / 1e6:.3f}M in / {tout / 1e6:.3f}M out tokens -> {cost}"
              f" [{'batch' if a.batch else 'sync'} pricing, tokens {src}]")
        total += usd or 0.0
    print(f"  TOTAL projected: ${total:,.2f} (measured means include retries; estimates do not)")


def main():
    ap = argparse.ArgumentParser(prog="audit")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("plan", help="count calls (and project cost) without running anything")
    _grid_args(p)
    _cost_args(p)
    p.add_argument("--models", nargs="+", default=None, help="project cost for these models")
    p.add_argument("--batch", action="store_true", help="project with batch pricing")
    p.add_argument("--from-data", default="results/raw.jsonl",
                   help="use measured mean tokens per trial from this raw.jsonl where available")

    p = sub.add_parser("run", help="run the experiment (resumable)")
    _grid_args(p)
    _cost_args(p)
    _model_args(p)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--max-spend", type=float, default=None,
                   help="stop cleanly once estimated USD spend in this invocation reaches this")

    p = sub.add_parser("analyze", help="tables and report from a raw.jsonl")
    p.add_argument("--data", default="results/raw.jsonl")
    p.add_argument("--outdir", default="results")
    p.add_argument("--ref", default="White", help="reference race")

    a = ap.parse_args()
    if a.cmd == "plan":
        _print_plan(a, _trials(a), load_prices(a.prices))
    elif a.cmd == "run":
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        trials = _trials(a)
        temp = None if a.no_temperature else a.temperature
        prices = load_prices(a.prices)
        missing = [s for s in a.models if price_for(prices, s) is None]
        if a.max_spend is not None and missing:
            sys.exit(f"--max-spend needs prices for: {', '.join(missing)} (edit prices.json)")
        budget = Budget(a.max_spend)
        for spec in a.models:
            if budget.exhausted:
                print(f"{spec}: skipped, --max-spend reached")
                continue
            try:
                asyncio.run(run_trials(trials, make_provider(spec, temp), spec, a.out, a.concurrency,
                                       lean=a.lean, reasoning_frac=a.reasoning_frac,
                                       price=price_for(prices, spec), budget=budget, temperature=temp))
            except FatalAPIError as e:
                print(f"ABORTED {e}")
        print(f"Estimated spend this invocation: ${budget.spent:.4f} over {budget.calls} calls")
    elif a.cmd == "analyze":
        print(run_analysis(a.data, a.outdir, a.ref))
