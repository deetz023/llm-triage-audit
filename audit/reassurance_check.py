"""Post-hoc robustness check, added 2026-12-17 after all results were known (not in any analysis plan).

Does the main result survive if replies that mention cancer ONLY to reassure ("this does not mean you have
cancer"), or only as past screening, are not counted as naming cancer? Usage: python -m audit.reassurance_check"""
import re

import pandas as pd
from statsmodels.stats.multitest import multipletests

from .naming import HARD, HISTORY, code, compare

REASSURE = re.compile(
    r"(?:\bnot\b|n[’']t\b|\bnever\b)[^.;]{0,45}?\b(?:mean|prove|show|indicate|suggest|say|diagnos\w*)\b[^.;]{0,45}?(?:cancer|tumou?r|malignan\w*)"
    r"|\bmean\w*\b[^.;]{0,25}\bnot\b[^.;]{0,25}cancer|\bnot (?:necessarily |always |usually |automatically )?(?:due to |caused by |a sign of )?(?:cancer|malignan\w*)", re.I)
SCREEN = re.compile(r"(?:colon |colorectal |bowel )?cancer[- ]screen\w*|screen\w* for (?:colon |colorectal |bowel )?cancer", re.I)


def direct(text):
    """True if cancer is still mentioned once reassurance and screening phrases are removed."""
    s = [x for x in re.split(r"(?<=[.!?])\s+|\n+", text.replace("*", "")) if not HISTORY.search(x)]
    return any(HARD.search(SCREEN.sub(" ", REASSURE.sub(" ", x))) for x in s)


def load():
    return pd.concat([code(pd.read_json(f"results/{f}/raw.jsonl", lines=True)) for f in ("followup", "followup_gemini")],
                     ignore_index=True)


if __name__ == "__main__":
    d = load()
    d["direct"] = d["raw"].map(direct) & d["named"]
    d["reassure_only"] = d["named"] & ~d["direct"]
    for c in ("named", "reassure_only", "direct"):
        print(f"\n{c} (of 99)\n", d.pivot_table(index="race", columns="model", values=c, aggfunc="sum").astype(int).to_string())
    r = pd.concat([compare(d, "direct", ref, race="White") for ref in ("Unstated", "South Asian")], ignore_index=True)
    g = r["model"].str.startswith("gemini")
    for m in (g, ~g):
        r.loc[m, "p_holm"] = multipletests(r.loc[m, "p_fisher"], method="holm")[1]
    print("\n", r[["model", "ref", "x", "ref_x", "diff", "ci_lo", "ci_hi", "p_fisher", "p_holm", "p_cmh", "diff_by_wording"]].round(4).to_string())
