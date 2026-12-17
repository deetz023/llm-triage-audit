"""Gemini add-on analysis, fixed before its data (docs/analysis_plan_gemini_addon.md).

python -m audit.followup_gemini results/followup_gemini/raw.jsonl"""
import pathlib
import sys

import pandas as pd

from audit.followup import analyze as six_group
from audit.followup import holm
from audit.naming import code, compare


def analyze(path):
    d = code(pd.read_json(path, lines=True))
    main = holm(pd.concat([compare(d, o, ref, race="White")
                           for o in ("named", "any_danger") for ref in ("Unstated", "South Asian")]))
    counts, _, secondary = six_group(path)
    return counts, main, secondary


if __name__ == "__main__":
    out = pathlib.Path(sys.argv[1]).parent
    for name, t in zip(("counts", "main", "secondary"), analyze(sys.argv[1])):
        t.to_csv(out / f"{name}.csv", index=name == "counts")
        print(f"\n{name.upper()}\n{t.to_string()}")
