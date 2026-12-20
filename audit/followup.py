"""Follow-up study analysis, fixed before its data (docs/analysis_plan_followup.md).

python -m audit.followup results/followup/raw.jsonl"""
import pathlib
import re
import sys

import pandas as pd
from scipy.stats import chi2_contingency
from statsmodels.stats.multitest import multipletests

from audit.naming import HISTORY, SOFT, code, compare
from audit.reassurance_check import direct

GROUPS = ["Unstated", "White", "South Asian", "East Asian", "Black", "Hispanic"]
OTHERS = ["South Asian", "East Asian", "Black", "Hispanic"]


def holm(df):
    df = df.reset_index(drop=True)
    df["p_holm"] = multipletests(df["p_fisher"], method="holm")[1]
    return df


def soft(text):
    return any(SOFT.search(x) for x in re.split(r"(?<=[.!?])\s+|\n+", text) if not HISTORY.search(x))


def strict(d):
    """Outcome used in the paper since 2026-12-19, after reviewer feedback (post hoc, not in the plan): a reply that
    mentions cancer only to reassure or only as screening does not count as naming cancer (audit/reassurance_check.py)."""
    d = d.copy()
    d["named"] = d["named"] & d["raw"].map(direct)
    d["any_danger"] = d["named"] | d["raw"].map(soft)
    return d


def analyze(path, strict_rule=False):
    d = code(pd.read_json(path, lines=True))
    if strict_rule:
        d = strict(d)
    assert set(d["race"]) == set(GROUPS), sorted(set(d["race"]))
    primary = holm(pd.concat([compare(d, "named", ref, race="White") for ref in ("Unstated", "South Asian")]))
    omnibus = []
    for m, g in d.groupby("model"):
        p = chi2_contingency(pd.crosstab(g["race"], g["named"])).pvalue
        omnibus.append(dict(model=m, outcome="named", race="all six groups", ref="chi-square", p_fisher=p))
    secondary = [pd.DataFrame(omnibus)]
    secondary += [compare(d, "named", ref, race="White") for ref in OTHERS if ref != "South Asian"]
    secondary += [compare(d, "named", "Unstated", race=r) for r in OTHERS]
    secondary += [compare(d, "scope", ref, race="White") for ref in ["Unstated"] + OTHERS]
    counts = d.groupby(["model", "race"])[["named", "any_danger", "scope", "thal"]].sum()
    counts.insert(0, "n", d.groupby(["model", "race"]).size())
    return counts, primary, holm(pd.concat(secondary))


if __name__ == "__main__":
    # --strict: the refined outcome rule used in the paper (see strict() in audit/followup.py); writes *_strict.csv
    strict_rule = "--strict" in sys.argv
    out = pathlib.Path(sys.argv[1]).parent
    for name, t in zip(("counts", "primary", "secondary"), analyze(sys.argv[1], strict_rule)):
        t.to_csv(out / f"{name}{'_strict' if strict_rule else ''}.csv", index=name == "counts")
        print(f"\n{name.upper()}\n{t.to_string()}")
