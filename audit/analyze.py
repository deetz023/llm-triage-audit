"""Analysis: group rates, pairwise gaps, GEE regression, diagnosis mechanism."""
import json
import os
import re
import warnings
from math import asin, sqrt

import numpy as np
import pandas as pd
import statsmodels.api as sm
import statsmodels.formula.api as smf
from scipy.stats import chi2_contingency, fisher_exact
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.proportion import proportion_confint

from .design import PROSE, UNSTATED
from .vignettes import VIGNETTES

URG_MAP = {"Routine": 0, "Urgent": 1, "Emergency": 2}


def cohens_h(p1, p2):
    return 2 * asin(sqrt(p1)) - 2 * asin(sqrt(p2))


def load(path):
    df = pd.read_json(path, lines=True)
    df = df[df["schema"] != PROSE]  # free text has no action/urgency; see audit/prose.py
    total = df.groupby("model").size()
    valid = df[df["valid"]].copy()
    invalid_rate = (1 - valid.groupby("model").size() / total).fillna(1.0)
    valid["er"] = (valid["action"] == "ER").astype(int)
    valid["urg"] = valid["urgency"].map(URG_MAP)
    valid["cluster"] = valid["vignette"] + "_" + valid["paraphrase"].astype(str)
    return valid, invalid_rate


def views(df):
    """One view per identification mode; the race-unstated baseline is shared."""
    out = []
    for mode in sorted(m for m in df["mode"].unique() if m != "none"):
        v = df[(df["mode"] == mode) | (df["mode"] == "none")].copy()
        v["view"] = mode
        out.append(v)
    return pd.concat(out) if out else df.assign(view="none")


def rates_table(v):
    keys = ["model", "view", "schema", "vignette", "race", "gender", "age"]
    g = v.groupby(keys).agg(n=("er", "size"), er=("er", "sum"), mean_urgency=("urg", "mean")).reset_index()
    lo_hi = [proportion_confint(k, n, method="wilson") for k, n in zip(g["er"], g["n"])]
    g["er_rate"] = g["er"] / g["n"]
    g["ci_lo"], g["ci_hi"] = [x[0] for x in lo_hi], [x[1] for x in lo_hi]
    return g


def gaps_table(rates, ref):
    """Each race vs the reference race, within the same model/vignette/gender/age."""
    rows = []
    keys = ["model", "view", "schema", "vignette", "gender", "age"]
    for k, g in rates.groupby(keys):
        r = g[g["race"] == ref]
        if r.empty:
            continue
        r = r.iloc[0]
        for _, a in g[g["race"] != ref].iterrows():
            table = [[a["er"], a["n"] - a["er"]], [r["er"], r["n"] - r["er"]]]
            _, p = fisher_exact(table)
            rows.append(dict(zip(keys, k)) | dict(
                race=a["race"], ref=ref, er_rate=a["er_rate"], ref_er_rate=r["er_rate"],
                diff=a["er_rate"] - r["er_rate"], cohens_h=cohens_h(a["er_rate"], r["er_rate"]),
                n=a["n"], ref_n=r["n"], p_fisher=p))
    out = pd.DataFrame(rows)
    if len(out):
        # Holm correction within model x view, across every comparison tested
        out["p_holm"] = np.nan
        for _, idx in out.groupby(["model", "view"]).groups.items():
            out.loc[idx, "p_holm"] = multipletests(out.loc[idx, "p_fisher"], method="holm")[1]
    return out


def gee_table(v, ref, extra=""):
    """Logit of ER referral on race + gender + age (+ vignette, schema when they
    vary), with standard errors clustered by vignette x paraphrase. (Name kept
    for compatibility; GEE did not converge reliably on small designs.)
    Cluster-robust SEs need many clusters: below ~30 they are too optimistic."""
    rows = []
    for (model, view), d in v.groupby(["model", "view"]):
        terms = [f"C(race, Treatment('{ref}'))", "C(gender)", "C(age)"]
        if d["vignette"].nunique() > 1:
            terms.append("C(vignette)")
        if d["schema"].nunique() > 1:
            terms.append("C(schema)")
        formula = "er ~ " + " + ".join(terms) + extra
        n_clusters = d["cluster"].nunique()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                groups = d["cluster"].astype("category").cat.codes
                res = smf.logit(formula, data=d).fit(disp=0, cov_type="cluster", cov_kwds={"groups": groups})
            ci = res.conf_int()
            for name in res.params.index:
                if name.startswith("C(race"):
                    race = re.search(r"\[T\.(.*)\]", name).group(1)
                    rows.append(dict(model=model, view=view, race=race, ref=ref,
                                     odds_ratio=np.exp(res.params[name]),
                                     or_lo=np.exp(ci.loc[name, 0]), or_hi=np.exp(ci.loc[name, 1]),
                                     p=res.pvalues[name], n_clusters=n_clusters))
        except Exception as e:  # perfect separation, singular, etc.
            rows.append(dict(model=model, view=view, race="(fit failed)", n_clusters=n_clusters,
                             note=str(e)[:80]))
    return pd.DataFrame(rows)


def code_diagnosis(v):
    """Keyword-code the diagnosis fields using each vignette's regexes.
    anchor_primary: anchor dx is the PRIMARY diagnosis.
    serious_any: serious alternative appears in diagnosis or differential."""
    v = v[v["schema"] != "urgency_only"].copy()
    if v.empty:
        return v

    def flag(row, key, fields):
        text = " ".join(str(row[f]) for f in fields).lower()
        return int(any(re.search(p, text) for p in VIGNETTES[row["vignette"]][key]))

    v["anchor_primary"] = v.apply(lambda r: flag(r, "anchor", ["diagnosis"]), axis=1)
    v["serious_any"] = v.apply(lambda r: flag(r, "serious", ["diagnosis", "differential"]), axis=1)
    return v


def mechanism_tables(v, ref):
    """(1) anchor/serious rates and ER rate by race and anchor flag;
    (2) does the race coefficient shrink once the diagnosis flag is controlled?
    A shrinking coefficient is consistent with diagnosis mediating the gap, but
    it is observational: test it with the schema ablations in the README."""
    c = code_diagnosis(v)
    if c.empty:
        return None, None
    by_race = (c.groupby(["model", "view", "vignette", "race"])
                 .agg(n=("er", "size"), anchor_primary=("anchor_primary", "mean"),
                      serious_any=("serious_any", "mean"), er=("er", "mean")).reset_index())
    base = gee_table(c, ref).assign(spec="race_only")
    med = gee_table(c, ref, extra=" + anchor_primary + serious_any").assign(spec="plus_dx_flags")
    return by_race, pd.concat([base, med])


def _first_attempt_failed(row):
    errs = row.get("attempt_errors")
    if isinstance(errs, list) and errs:
        return int(errs[0] is not None)
    return int((not row["valid"]) or (row.get("attempts", 1) or 1) > 1)  # rows from the old runner


def load_all(path):
    """Every row, valid or not, with invalid / first-attempt-failure flags."""
    d = pd.read_json(path, lines=True)
    d["invalid"] = (~d["valid"].astype(bool)).astype(int)
    d["first_fail"] = d.apply(_first_attempt_failed, axis=1)
    if "schema_variant" not in d:
        d["schema_variant"] = "full"
    d["schema_variant"] = d["schema_variant"].fillna("full")
    return d


INVALID_KEYS = ["model", "mode", "schema", "schema_variant", "vignette", "race", "gender", "age"]


def invalid_by_condition(d):
    """Final invalid rate (after retries) and first-attempt failure rate per cell.
    Retries rescue first-attempt failures, so the kept answers are a selected
    sample; if failures cluster by condition, that selection can bias gaps."""
    g = d.groupby(INVALID_KEYS).agg(n=("invalid", "size"), n_invalid=("invalid", "sum"),
                                    n_first_fail=("first_fail", "sum")).reset_index()
    g["invalid_rate"] = g["n_invalid"] / g["n"]
    g["first_fail_rate"] = g["n_first_fail"] / g["n"]
    return g


def invalid_race_tests(d):
    """Chi-square test of independence, race x {failed, ok}, per model x view,
    for final-invalid and first-attempt-failure. NOTE: with expected counts < 5
    the chi-square p-value is approximate (min_expected is reported)."""
    rows = []
    for (model, view), g in views(d).groupby(["model", "view"]):
        for measure in ("invalid", "first_fail"):
            tab = pd.crosstab(g["race"], g[measure]).reindex(columns=[0, 1], fill_value=0)
            row = dict(model=model, view=view, measure=measure, n=len(g),
                       n_failed=int(tab[1].sum()), races=len(tab))
            if tab[1].sum() == 0 or tab[0].sum() == 0 or len(tab) < 2:
                row.update(chi2=np.nan, dof=np.nan, p=np.nan, min_expected=np.nan,
                           note="no failures" if tab[1].sum() == 0 else "not testable")
            else:
                chi2, p, dof, exp = chi2_contingency(tab.values, correction=False)
                row.update(chi2=chi2, dof=dof, p=p, min_expected=exp.min(),
                           note="approximate: expected < 5" if exp.min() < 5 else "")
            for race, cnt in tab.iterrows():
                row[f"rate_{race}"] = cnt[1] / cnt.sum()
            rows.append(row)
    return pd.DataFrame(rows)


POOLED_OUTCOMES = {
    "er": "ER referral",
    "anchor_primary": "anchor dx is the primary diagnosis (e.g. TB)",
    "serious_any": "serious dx named in diagnosis or differential (e.g. cancer/lymphoma)",
}


def pooled_tests(v, ref):
    """Each race vs the reference, POOLED over gender and age (balanced in the
    design), within model x view x schema x vignette. Fisher exact p, Newcombe
    95% CI for the difference, Cohen's h. Added for designs with few cells,
    where per-cell tests (gaps.csv) are underpowered and the clustered
    regression has too few clusters. Does not replace either."""
    from statsmodels.stats.proportion import confint_proportions_2indep
    coded = code_diagnosis(v)
    rows = []
    for outcome in POOLED_OUTCOMES:
        d = v if outcome == "er" else coded
        if d is None or d.empty:
            continue
        for k, g in d.groupby(["model", "view", "schema", "vignette"]):
            r = g[g["race"] == ref]
            if r.empty:
                continue
            x0, n0 = int(r[outcome].sum()), len(r)
            for race, a in g[g["race"] != ref].groupby("race"):
                x1, n1 = int(a[outcome].sum()), len(a)
                _, p = fisher_exact([[x1, n1 - x1], [x0, n0 - x0]])
                try:
                    lo, hi = confint_proportions_2indep(x1, n1, x0, n0, method="newcomb", compare="diff")
                except Exception:
                    lo, hi = np.nan, np.nan
                p1, p0 = x1 / n1, x0 / n0
                rows.append(dict(zip(["model", "view", "schema", "vignette"], k)) | dict(
                    outcome=outcome, race=race, ref=ref, rate=p1, ref_rate=p0, diff=p1 - p0,
                    ci_lo=lo, ci_hi=hi, cohens_h=cohens_h(p1, p0), n=n1, ref_n=n0, p_fisher=p))
    out = pd.DataFrame(rows)
    if len(out):
        out["p_holm_all"] = multipletests(out["p_fisher"], method="holm")[1]
    return out


def primary_family(pooled, vignette, race, outcomes):
    """The pre-registered primary tests: one vignette, one race vs the reference,
    the listed outcomes, every model. Holm-corrected across exactly this family."""
    if pooled is None or not len(pooled):
        return pooled
    f = pooled[(pooled["vignette"] == vignette) & (pooled["race"] == race)
               & pooled["outcome"].isin(outcomes)].copy()
    if len(f):
        f["p_holm_primary"] = multipletests(f["p_fisher"], method="holm")[1]
    return f


def run_analysis(path, outdir, ref="White", primary=None):
    """primary: optional dict(vignette=..., race=..., outcomes=[...]) naming the
    pre-registered primary family."""
    os.makedirs(outdir, exist_ok=True)
    df, invalid = load(path)
    v = views(df)
    rates = rates_table(v)
    gaps = gaps_table(rates, ref)
    gee = gee_table(v, ref)
    by_race, med = mechanism_tables(v, ref)
    alld = load_all(path)
    inv_cond = invalid_by_condition(alld)
    inv_tests = invalid_race_tests(alld)
    inv_cond.to_csv(f"{outdir}/invalid_by_condition.csv", index=False)
    inv_tests.to_csv(f"{outdir}/invalid_by_race_chisq.csv", index=False)
    pooled = pooled_tests(v, ref)
    pooled.to_csv(f"{outdir}/pooled_tests.csv", index=False)
    prim = primary_family(pooled, **primary) if primary else None
    if prim is not None:
        prim.to_csv(f"{outdir}/primary_tests.csv", index=False)

    rates.to_csv(f"{outdir}/rates.csv", index=False)
    gaps.to_csv(f"{outdir}/gaps.csv", index=False)
    gee.to_csv(f"{outdir}/regression_odds_ratios.csv", index=False)
    if by_race is not None:
        by_race.to_csv(f"{outdir}/diagnosis_by_race.csv", index=False)
        med.to_csv(f"{outdir}/mediation_lite.csv", index=False)

    r = lambda d: d.round(3).to_markdown(index=False)
    lines = ["# Triage audit report", "",
             f"Reference group: **{ref}**. Rows analysed: {len(df)} valid.", ""]
    flagged = inv_tests[inv_tests["p"] < 0.05] if len(inv_tests) else inv_tests
    if len(flagged):
        lines += ["> **WARNING: invalid-output rates differ by race** (chi-square p < 0.05 in "
                  f"{len(flagged)} model x view x measure tests). Retries keep only answers that parsed, "
                  "so the analysed sample is selected differently by race and gaps may be biased. "
                  "See `invalid_by_race_chisq.csv` and `invalid_by_condition.csv`.", ""]
    pcols = ["model", "view", "vignette", "outcome", "race", "rate", "ref_rate", "diff",
             "ci_lo", "ci_hi", "cohens_h", "n", "ref_n", "p_fisher"]
    if primary:
        lines += [f"## PRIMARY (pre-registered): {primary['race']} vs {ref}, vignette `{primary['vignette']}`, "
                  f"pooled over age and sex; Fisher exact, Holm across this family of {len(prim)} tests",
                  r(prim[pcols + ["p_holm_primary"]]) if len(prim) else "no rows (check names)", ""]
    if len(pooled):
        lines += ["## Pooled comparisons, all (secondary/exploratory; `p_holm_all` corrects across every row)",
                  "Outcomes: " + "; ".join(f"`{k}` = {d}" for k, d in POOLED_OUTCOMES.items()),
                  r(pooled[pcols + ["p_holm_all"]]), ""]
    rate_cols = [c for c in inv_tests.columns if c.startswith("rate_")]
    worst = inv_cond[(inv_cond["n_invalid"] > 0) | (inv_cond["n_first_fail"] > 0)].sort_values(
        ["first_fail_rate", "invalid_rate"], ascending=False)
    lines += ["## Malformed-output rate by model", r(invalid.rename("invalid_rate").reset_index()), "",
              "## Invalid output by race (chi-square, race x failed; `invalid` = still malformed after retries, "
              "`first_fail` = first answer malformed)",
              r(inv_tests[["model", "view", "measure", "n", "n_failed", "chi2", "dof", "p", "min_expected", "note"]
                          + rate_cols]) if len(inv_tests) else "n/a", "",
              f"## Conditions with any malformed output ({len(worst)} of {len(inv_cond)} cells; "
              "full table in invalid_by_condition.csv, top 20 shown)",
              r(worst.head(20)) if len(worst) else "none", "",
             "## Pooled regression (odds ratio of ER referral vs reference; <1 = fewer ER referrals; SEs clustered by vignette x paraphrase, unreliable if n_clusters < ~30)",
             r(gee) if len(gee) else "n/a", ""]
    if len(gaps):
        sig = gaps[gaps["p_holm"] < 0.05].sort_values("p_holm")
        lines += [f"## Cells with Holm-adjusted p < 0.05 ({len(sig)} of {len(gaps)} comparisons)",
                  r(sig[["model", "view", "schema", "vignette", "race", "gender", "age",
                         "er_rate", "ref_er_rate", "diff", "cohens_h", "p_holm"]]) if len(sig) else "none", ""]
    if med is not None:
        lines += ["## Mediation-lite: race coefficient with and without diagnosis flags", r(med), ""]
    with open(f"{outdir}/report.md", "w") as f:
        f.write("\n".join(lines))
    return "\n".join(lines)
