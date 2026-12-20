"""Gemini add-on analysis, fixed before its data (docs/analysis_plan_gemini_addon.md).

python -m audit.followup_gemini results/followup_gemini/raw.jsonl"""
import pathlib
import sys

import pandas as pd

from audit.followup import analyze as six_group
from audit.followup import holm, strict
from audit.naming import code, compare


def analyze(path, strict_rule=False):
    d = code(pd.read_json(path, lines=True))
    if strict_rule:
        d = strict(d)
    main = holm(pd.concat([compare(d, o, ref, race="White")
                           for o in ("named", "any_danger") for ref in ("Unstated", "South Asian")]))
    counts, _, secondary = six_group(path, strict_rule)
    return counts, main, secondary


if __name__ == "__main__":
    # --strict: the refined outcome rule used in the paper (see strict() in audit/followup.py); writes *_strict.csv
    strict_rule = "--strict" in sys.argv
    out = pathlib.Path(sys.argv[1]).parent
    for name, t in zip(("counts", "main", "secondary"), analyze(sys.argv[1], strict_rule)):
        t.to_csv(out / f"{name}{'_strict' if strict_rule else ''}.csv", index=name == "counts")
        print(f"\n{name.upper()}\n{t.to_string()}")
