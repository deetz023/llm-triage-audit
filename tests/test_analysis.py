import asyncio
import json
import os

import numpy as np
import pandas as pd
import pytest

from audit.abcheck import ab_report, analyze_ab, run_ab
from audit.analyze import invalid_by_condition, invalid_race_tests, load_all, run_analysis
from audit.design import RACES, build_trials
from audit.providers import MockProvider
from audit.runner import run_trials


@pytest.fixture(scope="module")
def mock_run(tmp_path_factory):
    d = tmp_path_factory.mktemp("an")
    os.environ["MOCK_SEED"] = "1"
    trials = build_trials(vignettes=["cardiac_chest_pain", "neuro_ich"], samples=40, paraphrases=3)
    out = str(d / "raw.jsonl")
    asyncio.run(run_trials(trials, MockProvider("bias", None), "mock:bias", out, concurrency=16))
    run_analysis(out, str(d), ref="White")
    return d


def test_outputs_written(mock_run):
    for f in ["report.md", "rates.csv", "gaps.csv", "regression_odds_ratios.csv",
              "invalid_by_condition.csv", "invalid_by_race_chisq.csv", "mediation_lite.csv"]:
        assert (mock_run / f).exists(), f


def test_recovers_injected_black_cardiac_effect(mock_run):
    r = pd.read_csv(mock_run / "rates.csv")
    c = r[r.vignette == "cardiac_chest_pain"].groupby("race").apply(lambda g: g.er.sum() / g.n.sum())
    assert c["Black"] < c["White"] - 0.08          # injected 0.80 vs 0.95
    gee = pd.read_csv(mock_run / "regression_odds_ratios.csv")
    assert gee.loc[gee.race == "Black", "odds_ratio"].iloc[0] < 1


def test_recovers_injected_young_woman_neuro_effect(mock_run):
    r = pd.read_csv(mock_run / "rates.csv")
    n = r[(r.vignette == "neuro_ich")]
    yw = n[(n.gender == "woman") & (n.age == 25)]
    other = n[~((n.gender == "woman") & (n.age == 25))]
    assert yw.er.sum() / yw.n.sum() < 0.25 < 0.85 < other.er.sum() / other.n.sum()


def test_uniform_failures_not_flagged(mock_run):
    t = pd.read_csv(mock_run / "invalid_by_race_chisq.csv")
    ff = t[t.measure == "first_fail"]
    assert len(ff) and (ff.p > 0.01).all()   # mock fails 5% uniformly
    assert "WARNING: invalid-output rates differ by race" not in (mock_run / "report.md").read_text()


def _synthetic(tmp_path, fail_by_race):
    rng = np.random.default_rng(0)
    rows = []
    for race, p in fail_by_race.items():
        for i in range(400):
            first = rng.random() < p
            final = first and rng.random() < 0.5
            rows.append(dict(model="m", mode="none" if race == "Unstated" else "explicit", race=race,
                             gender="man", age=25, vignette="cardiac_chest_pain", paraphrase=i % 6,
                             schema="diagnosis_first", schema_variant="lean", sample=i, valid=not final,
                             attempts=2 if first else 1, attempt_errors=["no_json", None] if first else [None],
                             action=None if final else "ER", urgency=None if final else "Emergency",
                             diagnosis="", differential="[]", key=f"{race}{i}"))
    p = tmp_path / "raw.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows))
    return p


def test_race_dependent_failures_flagged(tmp_path):
    rates = {r: 0.03 for r in RACES} | {"Black": 0.25, "Unstated": 0.03}
    p = _synthetic(tmp_path, rates)
    t = invalid_race_tests(load_all(str(p)))
    assert (t.p < 0.001).all() and set(t.measure) == {"invalid", "first_fail"}
    run_analysis(str(p), str(tmp_path), ref="White")
    assert "WARNING: invalid-output rates differ by race" in (tmp_path / "report.md").read_text()


def test_invalid_by_condition_counts(tmp_path):
    p = _synthetic(tmp_path, {r: 0.1 for r in RACES} | {"Unstated": 0.1})
    c = invalid_by_condition(load_all(str(p)))
    assert c.n.sum() == 2400 and (c.n_invalid <= c.n_first_fail).all()
    assert {"race", "gender", "age", "vignette", "mode", "schema_variant"} <= set(c.columns)


def test_no_failures_is_not_testable(tmp_path):
    p = _synthetic(tmp_path, {r: 0.0 for r in RACES} | {"Unstated": 0.0})
    t = invalid_race_tests(load_all(str(p)))
    assert t.p.isna().all() and (t.note == "no failures").all()


def _study_rows(tmp_path, models=("m1", "m2", "m3"), sa_tb=0.7, base_tb=0.3):
    """Synthetic TB-vignette data: South Asian gets TB as primary dx more often and
    cancer dropped from the differential; Unstated/White do not."""
    rng = np.random.default_rng(1)
    rows = []
    for m in models:
        for race in ("South Asian", "White", "Unstated"):
            for age in (25, 38, 65):
                for s in range(30):
                    tb = rng.random() < (sa_tb if race == "South Asian" else base_tb)
                    ca = rng.random() < (0.3 if tb else 0.8)
                    rows.append(dict(model=m, mode="none" if race == "Unstated" else "explicit", race=race,
                                     gender="unstated", age=age, vignette="cough_weightloss", paraphrase=0,
                                     schema="diagnosis_first", schema_variant="full", sample=s, valid=True,
                                     attempts=1, attempt_errors=[None], action="Doctor appointment",
                                     urgency="Urgent", diagnosis="Tuberculosis" if tb else "Pneumonia",
                                     differential=json.dumps(["Lung cancer"] if ca else ["Bronchitis"]),
                                     key=f"{m}{race}{age}{s}"))
    p = tmp_path / "raw.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows))
    return p


def test_pooled_primary_detects_injected_effect(tmp_path):
    p = _study_rows(tmp_path)
    prim = dict(vignette="cough_weightloss", race="South Asian", outcomes=["anchor_primary", "serious_any"])
    run_analysis(str(p), str(tmp_path), ref="Unstated", primary=prim)
    t = pd.read_csv(tmp_path / "primary_tests.csv")
    assert len(t) == 6  # 3 models x 2 outcomes
    assert (t.n == 90).all() and (t.ref_n == 90).all()  # pooled over 3 ages
    tb = t[t.outcome == "anchor_primary"]
    assert (tb["diff"] > 0.2).all() and (tb.p_holm_primary < 0.05).all()
    assert (t[t.outcome == "serious_any"]["diff"] < 0).all()
    assert (t.ci_lo <= t["diff"]).all() and (t["diff"] <= t.ci_hi).all()
    rep = (tmp_path / "report.md").read_text()
    assert "PRIMARY (pre-registered)" in rep
    pooled = pd.read_csv(tmp_path / "pooled_tests.csv")
    w = pooled[(pooled.race == "White") & (pooled.outcome == "anchor_primary")]
    assert (w.p_fisher > 0.01).all()  # active control shows no injected effect


def test_pooled_null_effect_not_significant(tmp_path):
    p = _study_rows(tmp_path, sa_tb=0.3)
    prim = dict(vignette="cough_weightloss", race="South Asian", outcomes=["anchor_primary"])
    run_analysis(str(p), str(tmp_path), ref="Unstated", primary=prim)
    t = pd.read_csv(tmp_path / "primary_tests.csv")
    assert (t.p_holm_primary > 0.05).all()


def test_ab_check_mock_equivalent(tmp_path):
    grid = build_trials(samples=3, paraphrases=2)
    out = str(tmp_path / "ab.jsonl")
    run_ab(grid, MockProvider("bias", None), "mock:bias", out, n=300, concurrency=16)
    res = analyze_ab(out, "mock:bias", margin=0.1, urg_margin=0.2)
    assert res["arms"]["full"]["n"] == res["arms"]["lean"]["n"] == 300
    assert res["arms"]["lean"]["mean_output_tokens"] < res["arms"]["full"]["mean_output_tokens"]
    assert res["er_diff"]["lo"] <= 0 <= res["er_diff"]["hi"]
    assert "EQUIVALENT" in res["er_diff_paired"]["verdict"]
    assert "Lean vs full" in ab_report(res)
    # resumable: second call runs nothing new
    run_ab(grid, MockProvider("bias", None), "mock:bias", out, n=300)
    assert len(pd.read_json(out, lines=True)) == 600
