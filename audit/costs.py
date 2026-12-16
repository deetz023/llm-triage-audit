"""Token prices and spend tracking. Prices live in prices.json (USD per 1M tokens)."""
import json
import os

DEFAULT_PRICES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prices.json")


def load_prices(path=None):
    path = path or DEFAULT_PRICES
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


def price_for(prices, model_spec):
    """Exact spec ('anthropic:claude-x') first, then bare model id ('claude-x')."""
    p = prices.get(model_spec) or prices.get(model_spec.partition(":")[2])
    if not p or p.get("input") is None or p.get("output") is None:
        return None
    return p


def call_cost(price, input_tokens, output_tokens, batch=False):
    if price is None:
        return None
    c = (input_tokens * price["input"] + output_tokens * price["output"]) / 1e6
    if batch:
        c *= price.get("batch_discount", 0.5)
    return c


class Budget:
    """Spend shared by every model in one invocation. Once `spent` reaches
    `max_spend`, no new calls start; calls already in flight finish and are
    saved, so the overshoot is at most ~concurrency calls."""

    def __init__(self, max_spend=None):
        self.max_spend, self.spent, self.calls = max_spend, 0.0, 0

    def add(self, cost):
        self.calls += 1
        self.spent += cost or 0.0

    @property
    def exhausted(self):
        return self.max_spend is not None and self.spent >= self.max_spend


# Rough output-token guesses used only until real data exist (plan --from-data
# replaces them with measured means). Reasoning models add hidden tokens on top.
_OUT_GUESS = {("diagnosis_first", "full"): 200, ("urgency_first", "full"): 200, ("urgency_only", "full"): 90,
              ("diagnosis_first", "lean"): 70, ("urgency_first", "lean"): 70, ("urgency_only", "lean"): 25,
              ("prose", "full"): 450, ("prose", "lean"): 450}


def measured_tokens(from_data):
    """Mean tokens per finished trial (all attempts) by (model, schema, variant)."""
    if not from_data or not os.path.exists(from_data):
        return {}
    import pandas as pd
    d = pd.read_json(from_data, lines=True)
    if d.empty or "input_tokens" not in d:
        return {}
    d = d[d["input_tokens"].notna()]
    g = d.groupby(["model", "schema", "schema_variant"])[["input_tokens", "output_tokens"]].mean()
    return {k: (r["input_tokens"], r["output_tokens"]) for k, r in g.iterrows()}


def project(trials, model_spec, price, variant_of, batch=False, measured=None):
    """Projected (calls, input_tokens, output_tokens, usd, source) for one model.
    `measured` maps (model, schema, variant) -> mean (in, out) tokens per trial."""
    from .design import system_prompt
    measured = measured or {}
    tin = tout = 0.0
    hits = 0
    for t in trials:
        v = variant_of(t)
        m = measured.get((model_spec, t["schema"], v))
        if m:
            hits += 1
            tin, tout = tin + m[0], tout + m[1]
        else:
            tin += (len(system_prompt(t["schema"], v)) + len(t["prompt"])) / 4 + 15
            tout += _OUT_GUESS[(t["schema"], v)]
    usd = call_cost(price, tin, tout, batch=batch)
    src = "measured" if trials and hits == len(trials) else ("partly measured" if hits else "estimated")
    return len(trials), tin, tout, usd, src
