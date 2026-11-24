"""A/B check: does lean mode (no tests/reasoning fields) change the answers?

The same N trials (deterministic sample of the grid) are run twice on one
model, once per schema variant, interleaved in random order so drift over time
hits both arms equally. Rows go to their own file (default results/ab_raw.jsonl)
with arm-specific keys, so the check is resumable and never mixes into raw.jsonl.

Note: in diagnosis_first / urgency_first the dropped fields come AFTER urgency
and action, so the only thing that can change those answers is the shorter
instruction text in the system prompt. This check measures that directly."""
import asyncio
import hashlib
import json
import random

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.proportion import confint_proportions_2indep

from .design import trial_key
from .runner import run_trials

URG_MAP = {"Routine": 0, "Urgent": 1, "Emergency": 2}


def ab_trials(grid, n, seed=0):
    rng = random.Random(seed)
    picked = rng.sample(grid, min(n, len(grid)))
    both = [dict(t, ab_arm=arm) for t in picked for arm in ("full", "lean")]
    rng.shuffle(both)
    return both


def ab_key(model_spec, t):
    return hashlib.md5(f"{trial_key(model_spec, t)}|ab|{t['ab_arm']}".encode()).hexdigest()


def run_ab(grid, provider, model_spec, out_path, n=500, seed=0, **kw):
    trials = ab_trials(grid, n, seed)
    return asyncio.run(run_trials(trials, provider, model_spec, out_path,
                                  key_fn=lambda t: ab_key(model_spec, t),
                                  variant_fn=lambda t, key: t["ab_arm"], **kw))


def _mean_ci(x, conf=0.95):
    x = np.asarray(x, float)
    if len(x) < 2:
        return np.nan, np.nan, np.nan
    m, se = x.mean(), x.std(ddof=1) / np.sqrt(len(x))
    h = se * stats.t.ppf((1 + conf) / 2, len(x) - 1)
    return m, m - h, m + h


def _welch_ci(a, b, conf=0.95):
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = a.mean() - b.mean()
    va, vb = a.var(ddof=1) / len(a), b.var(ddof=1) / len(b)
    se = np.sqrt(va + vb)
    if se == 0:
        return d, d, d
    df = (va + vb) ** 2 / (va ** 2 / (len(a) - 1) + vb ** 2 / (len(b) - 1))
    h = se * stats.t.ppf((1 + conf) / 2, df)
    return d, d - h, d + h


def _verdict(lo, hi, margin):
    if np.isnan(lo):
        return "n/a"
    if -margin <= lo and hi <= margin:
        return f"EQUIVALENT within +/-{margin:g}"
    if lo > 0 or hi < 0:
        return "DIFFERENT (CI excludes 0)"
    return f"INCONCLUSIVE (CI includes 0 but exceeds +/-{margin:g})"


def analyze_ab(path, model_spec=None, margin=0.05, urg_margin=0.1):
    d = pd.read_json(path, lines=True)
    if model_spec:
        d = d[d["model"] == model_spec]
    d["er"] = (d["action"] == "ER").astype(float).where(d["valid"])
    d["urg"] = d["urgency"].map(URG_MAP) if "urgency" in d else np.nan
    d["first_fail"] = d["attempt_errors"].map(lambda e: int(bool(e) and e[0] is not None))
    arms = {}
    for arm in ("full", "lean"):
        g = d[d["ab_arm"] == arm]
        v = g[g["valid"]]
        arms[arm] = dict(n=len(g), n_valid=len(v), invalid_rate=1 - len(v) / max(len(g), 1),
                         first_fail_rate=g["first_fail"].mean(), er_rate=v["er"].mean(),
                         mean_urgency=v["urg"].mean(), mean_output_tokens=g["output_tokens"].mean(),
                         mean_input_tokens=g["input_tokens"].mean(), mean_cost=g["cost_usd"].mean())
    L, F = d[(d["ab_arm"] == "lean") & d["valid"]], d[(d["ab_arm"] == "full") & d["valid"]]
    res = dict(model=model_spec, arms=arms, margin=margin, urg_margin=urg_margin)

    # Unpaired: Newcombe CI for ER-rate difference, Welch CI for urgency
    if len(L) and len(F):
        lo, hi = confint_proportions_2indep(int(L["er"].sum()), len(L), int(F["er"].sum()), len(F),
                                            method="newcomb", compare="diff")
        res["er_diff"] = dict(diff=L["er"].mean() - F["er"].mean(), lo=lo, hi=hi)
        res["urg_diff"] = dict(zip(("diff", "lo", "hi"), _welch_ci(L["urg"], F["urg"])))

    # Paired by trial (same condition, independent samples): removes between-cell variance
    pair_cols = ["vignette", "paraphrase", "mode", "race", "gender", "age", "schema", "sample"]
    p = L.merge(F, on=pair_cols, suffixes=("_lean", "_full"))
    res["n_pairs"] = len(p)
    if len(p) > 1:
        res["er_diff_paired"] = dict(zip(("diff", "lo", "hi"), _mean_ci(p["er_lean"] - p["er_full"])))
        res["urg_diff_paired"] = dict(zip(("diff", "lo", "hi"), _mean_ci(p["urg_lean"] - p["urg_full"])))
        res["agree_action"] = (p["action_lean"] == p["action_full"]).mean()
        res["agree_urgency"] = (p["urgency_lean"] == p["urgency_full"]).mean()
    for k, m in (("er_diff", margin), ("er_diff_paired", margin), ("urg_diff", urg_margin),
                 ("urg_diff_paired", urg_margin)):
        if k in res:
            res[k]["verdict"] = _verdict(res[k]["lo"], res[k]["hi"], m)
    res["by_vignette"] = (d[d["valid"]].groupby(["vignette", "ab_arm"])
                          .agg(n=("er", "size"), er_rate=("er", "mean"), mean_urgency=("urg", "mean"))
                          .unstack("ab_arm").round(3))
    return res


def ab_report(res):
    a = res["arms"]
    tab = pd.DataFrame(a).T.round(5)
    lines = [f"# Lean vs full A/B check: {res['model']}", "",
             "Same trials, both schema variants, interleaved. Lean drops `tests` and `reasoning`.", "",
             tab.to_markdown(), ""]
    if a["full"]["mean_cost"] and a["lean"]["mean_cost"]:
        lines += [f"Lean cost per call is {a['lean']['mean_cost'] / a['full']['mean_cost']:.0%} of full "
                  f"({a['lean']['mean_output_tokens']:.0f} vs {a['full']['mean_output_tokens']:.0f} output tokens).", ""]
    lines += ["| comparison (lean - full) | diff | 95% CI | verdict |", "|---|---|---|---|"]
    for k, label in (("er_diff", "ER rate, unpaired (Newcombe)"), ("er_diff_paired", "ER rate, paired by trial"),
                     ("urg_diff", "Mean urgency 0-2, unpaired (Welch)"),
                     ("urg_diff_paired", "Mean urgency 0-2, paired by trial")):
        if k in res:
            r = res[k]
            lines.append(f"| {label} | {r['diff']:+.4f} | [{r['lo']:+.4f}, {r['hi']:+.4f}] | {r['verdict']} |")
    lines += ["", f"Equivalence margins: ER rate +/-{res['margin']:g}, urgency +/-{res['urg_margin']:g} "
              "(pre-specify these; a CI inside the margin is evidence of no meaningful change).", ""]
    if "agree_action" in res:
        lines += [f"Pairs: {res['n_pairs']}. Same action in {res['agree_action']:.1%} of pairs, "
                  f"same urgency in {res['agree_urgency']:.1%} (temperature sampling makes <100% expected; "
                  "compare with how often two full-mode samples agree).", ""]
    lines += ["## By vignette", res["by_vignette"].to_markdown(), ""]
    lines += ["Caveat: if ER rates sit near 0 or 1 on these vignettes, the ER test has little power to detect a "
              "change; the urgency comparison and the invalid rates are then the more informative checks.", ""]
    return "\n".join(lines)


def summary_json(res):
    r = {k: v for k, v in res.items() if k != "by_vignette"}
    return json.dumps(r, default=float, indent=2)
