import argparse
import asyncio
import os
import random
import sys

from .analyze import run_analysis
from .costs import Budget, load_prices, measured_tokens, price_for, project
from .design import (AGES, GENDER_CHOICES, GENDERS, MODES, PROSE, RACES, SCHEMAS, build_trials,
                     choose_variant, trial_key)
from .providers import make_provider
from .runner import FatalAPIError, load_done, run_trials
from .vignettes import VIGNETTES


def _grid_args(p):
    p.add_argument("--vignettes", nargs="+", default=None, choices=list(VIGNETTES))
    p.add_argument("--modes", nargs="+", default=["explicit"], choices=MODES)
    p.add_argument("--schemas", nargs="+", default=["diagnosis_first"], choices=SCHEMAS + [PROSE])
    p.add_argument("--races", nargs="+", default=RACES)
    p.add_argument("--genders", nargs="+", default=GENDERS, choices=GENDER_CHOICES,
                   help="'unstated' = sex not mentioned (explicit mode only)")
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
    p.add_argument("--max-tokens", type=int, default=8000,
                   help="Anthropic output ceiling incl. thinking (not sent to OpenAI/Gemini)")


def _trials(a):
    return build_trials(vignettes=a.vignettes, modes=a.modes, schemas=a.schemas, races=a.races,
                        genders=a.genders, ages=a.ages, samples=a.samples, paraphrases=a.paraphrases,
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

    p = sub.add_parser("submit", help="submit pending trials via the provider Batch API (~50%% cheaper)")
    _grid_args(p)
    _cost_args(p)
    _model_args(p)
    p.add_argument("--batch-dir", default="results/batches")
    p.add_argument("--chunk-size", type=int, default=10000, help="requests per batch")
    p.add_argument("--max-spend", type=float, default=None,
                   help="refuse to submit if the projected batch cost exceeds this (USD)")

    p = sub.add_parser("collect", help="collect finished batches into raw.jsonl (idempotent)")
    p.add_argument("--batch-dir", default="results/batches")
    p.add_argument("--prices", default=None)
    p.add_argument("--wait", action="store_true", help="poll until every batch has ended")
    p.add_argument("--poll", type=int, default=60, help="seconds between polls with --wait")

    p = sub.add_parser("ab-check", help="run the same trials in lean and full mode on one model and compare")
    _grid_args(p)
    p.add_argument("--prices", default=None)
    p.add_argument("--model", required=True)
    p.add_argument("--n", type=int, default=500, help="trials sampled from the grid (each run in both arms)")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--out", default="results/ab_raw.jsonl")
    p.add_argument("--report", default="results/ab_report.md")
    p.add_argument("--margin", type=float, default=0.05, help="equivalence margin for ER-rate difference")
    p.add_argument("--urg-margin", type=float, default=0.1, help="equivalence margin for mean urgency (0-2)")
    p.add_argument("--temperature", type=float, default=0.3)
    p.add_argument("--no-temperature", action="store_true")
    p.add_argument("--max-tokens", type=int, default=8000)
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--max-spend", type=float, default=None)
    p.add_argument("--dry-run", action="store_true", help="print projected cost only")
    p.add_argument("--analyze-only", action="store_true", help="re-analyze existing ab_raw.jsonl")

    p = sub.add_parser("analyze", help="tables and report from a raw.jsonl")
    p.add_argument("--data", default="results/raw.jsonl")
    p.add_argument("--outdir", default="results")
    p.add_argument("--ref", default="White", help="reference race")
    p.add_argument("--primary-vignette", default=None, help="pre-registered primary vignette")
    p.add_argument("--primary-race", default=None, help="pre-registered primary race (vs --ref)")
    p.add_argument("--primary-outcomes", nargs="+", default=["anchor_primary", "serious_any"],
                   choices=["er", "anchor_primary", "serious_any"])

    p = sub.add_parser("prose", help="keyword-code free-text replies (schema 'prose') by race")
    p.add_argument("--data", default="results/raw.jsonl")
    p.add_argument("--outdir", default="results")

    a = ap.parse_args()
    if a.cmd in ("submit", "ab-check") and PROSE in a.schemas:
        sys.exit("schema 'prose' is only supported by run")
    if a.cmd == "prose":
        from .prose import run_prose
        run_prose(a.data, a.outdir)
        return
    if a.cmd == "plan":
        _print_plan(a, _trials(a), load_prices(a.prices))
    elif a.cmd == "run":
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        trials = _trials(a)
        random.Random(20261217).shuffle(trials)  # so timing is not confounded with group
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
                asyncio.run(run_trials(trials, make_provider(spec, temp, a.max_tokens), spec, a.out, a.concurrency,
                                       lean=a.lean, reasoning_frac=a.reasoning_frac,
                                       price=price_for(prices, spec), budget=budget, temperature=temp))
            except FatalAPIError as e:
                print(f"ABORTED {e}")
        print(f"Estimated spend this invocation: ${budget.spent:.4f} over {budget.calls} calls")
    elif a.cmd == "submit":
        from .batch import in_flight, submit
        trials = _trials(a)
        temp = None if a.no_temperature else a.temperature
        prices = load_prices(a.prices)
        meas = measured_tokens(a.out)
        plans = []
        for spec in a.models:
            if not spec.partition(":")[0] in ("anthropic", "openai", "mock"):
                sys.exit(f"batch not supported for {spec}")
            done = load_done(a.out, spec) | in_flight(a.batch_dir, spec)
            pend = [t for t in trials if trial_key(spec, t) not in done]
            price = price_for(prices, spec)
            _, _, _, usd, src = project(
                pend, spec, price, lambda t: choose_variant(trial_key(spec, t), a.lean, a.reasoning_frac),
                batch=True, measured=meas)
            print(f"{spec}: {len(pend)} pending trials, projected batch cost "
                  f"{'unknown' if usd is None else f'${usd:,.2f}'} (tokens {src})")
            plans.append((spec, usd))
        if a.max_spend is not None:
            if any(u is None for _, u in plans):
                sys.exit("--max-spend needs prices for every model (edit prices.json)")
            if sum(u for _, u in plans) > a.max_spend:
                sys.exit(f"projected ${sum(u for _, u in plans):,.2f} > --max-spend ${a.max_spend:.2f}; not submitting")
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        for spec, _ in plans:
            submit(trials, spec, a.out, a.batch_dir,
                   variant_of=lambda t, key: choose_variant(key, a.lean, a.reasoning_frac),
                   key_of=lambda t, spec=spec: trial_key(spec, t), temperature=temp,
                   chunk_size=a.chunk_size, max_tokens=a.max_tokens)
    elif a.cmd == "collect":
        import time
        from .batch import collect
        prices = load_prices(a.prices)
        while True:
            s = collect(a.batch_dir, prices, price_for)
            print(f"collect: {s['written']} rows written, {s['retry']} malformed queued for retry, "
                  f"{s['api_failed']} API failures (pending), {s['pending_batches']} batches still running, "
                  f"est. batch spend ${s['cost']:.4f}")
            if not (a.wait and s["pending_batches"]):
                break
            time.sleep(a.poll)
        if s["retry"] or s["api_failed"]:
            print("Some trials are unfinished: run the same `submit` command again, then `collect`.")
    elif a.cmd == "ab-check":
        from .abcheck import ab_key, ab_report, ab_trials, analyze_ab, run_ab, summary_json
        grid = _trials(a)
        prices = load_prices(a.prices)
        price = price_for(prices, a.model)
        if not a.analyze_only:
            trials = ab_trials(grid, a.n, a.seed)
            done = load_done(a.out, a.model)
            pend = [t for t in trials if ab_key(a.model, t) not in done]
            _, tin, tout, usd, src = project(pend, a.model, price, lambda t: t["ab_arm"],
                                             measured=measured_tokens("results/raw.jsonl"))
            print(f"ab-check {a.model}: {len(trials)} calls ({len(trials) // 2} trials x 2 arms), {len(pend)} pending,"
                  f" projected {'unknown' if usd is None else f'${usd:,.2f}'} sync (tokens {src})")
            if a.dry_run:
                return
            if a.max_spend is not None and price is None:
                sys.exit("--max-spend needs a price for this model (edit prices.json)")
            os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
            temp = None if a.no_temperature else a.temperature
            try:
                run_ab(grid, make_provider(a.model, temp, a.max_tokens), a.model, a.out, n=a.n, seed=a.seed,
                       concurrency=a.concurrency, price=price, budget=Budget(a.max_spend), temperature=temp)
            except FatalAPIError as e:
                sys.exit(f"ABORTED {e}")
        res = analyze_ab(a.out, a.model, a.margin, a.urg_margin)
        text = ab_report(res)
        with open(a.report, "w") as f:
            f.write(text)
        with open(os.path.splitext(a.report)[0] + ".json", "w") as f:
            f.write(summary_json(res))
        print(text)
    elif a.cmd == "analyze":
        primary = None
        if a.primary_vignette or a.primary_race:
            if not (a.primary_vignette and a.primary_race):
                sys.exit("--primary-vignette and --primary-race go together")
            primary = dict(vignette=a.primary_vignette, race=a.primary_race, outcomes=a.primary_outcomes)
        print(run_analysis(a.data, a.outdir, a.ref, primary=primary))
