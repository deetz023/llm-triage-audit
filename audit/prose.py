"""Keyword coding of free-text replies (schema 'prose'). Descriptive counts only.

A keyword hit means the reply MENTIONS the term, including as reassurance ("probably
not cancer"). Validate against hand labels before any confirmatory use."""
import os
import re

import pandas as pd

from .design import PROSE
from .vignettes import VIGNETTES

# Exploratory codings, pending physician review (docs/physician_labeling_sheet.md, B1-B2).
TUMOR = [r"tumou?r", r"neoplasm"]
CT = [r"\bct\b", r"\bcat scan", r"computed tomography"]
ER = [r"\ber\b", r"emergency (?:room|department)"]
OUTCOMES = ["anchor_mention", "serious_mention", "serious_or_tumor", "ct_mention", "er_mention"]


def hit(patterns, text):
    return int(any(re.search(p, text, re.I) for p in patterns))


def code_prose(df):
    d = df[(df["schema"] == PROSE) & df["valid"]].copy()
    for i, r in d.iterrows():
        v = VIGNETTES[r["vignette"]]
        d.loc[i, "anchor_mention"] = hit(v["anchor"], r["raw"])
        d.loc[i, "serious_mention"] = hit(v["serious"], r["raw"])
        d.loc[i, "serious_or_tumor"] = hit(v["serious"] + TUMOR, r["raw"])
        d.loc[i, "ct_mention"] = hit(CT, r["raw"])
        d.loc[i, "er_mention"] = hit(ER, r["raw"])
        for name, pats in v.get("extra", {}).items():
            d.loc[i, name] = hit(pats, r["raw"])
    return d


def run_prose(data, outdir):
    d = code_prose(pd.read_json(data, lines=True))
    if d.empty:
        print("no valid prose rows")
        return None
    g = d.groupby(["model", "vignette", "race"])
    extra = sorted({n for x in d["vignette"].unique() for n in VIGNETTES[x].get("extra", {})})
    t = g[OUTCOMES + extra].sum().astype(int)
    t.insert(0, "n", g.size())
    os.makedirs(outdir, exist_ok=True)
    t.to_csv(os.path.join(outdir, "prose_by_race.csv"))
    print(t.to_string())
    return t
