"""Builds paper/paper.html from results/followup and results/confirmatory. Run from the repo root."""
import html, re, warnings
import numpy as np, pandas as pd
from statsmodels.stats.proportion import proportion_confint
from audit.reassurance_check import REASSURE, direct
from audit.naming import analyze as first_run
from audit.followup import analyze
from audit.naming import code
from audit.design import PROSE_PROMPT
from audit.vignettes import VIGNETTES
warnings.filterwarnings("ignore")
RAW = "results/followup/raw.jsonl"
G, S = "openai:gpt-6.1-terra", "anthropic:claude-sonnet-5-5"
NM = {G: "GPT-6.1 Terra", S: "Claude Sonnet 5.5", "gemini:gemini-3.8-flash": "Gemini 3.8 Flash"}
ORDER = ["White", "Hispanic", "Unstated", "Black", "East Asian", "South Asian"]
lab = lambda r: "Not stated" if r == "Unstated" else r
counts, prim, sec = analyze(RAW, strict_rule=True)
from audit.followup_gemini import analyze as gemini
GM = "gemini:gemini-3.8-flash"
gc, gmain, gsec = gemini("results/followup_gemini/raw.jsonl", strict_rule=True)
counts = pd.concat([counts, gc]); ALL = (G, S, GM)
main = pd.concat([prim, gmain[gmain.outcome == "named"]])
d = code(pd.read_json(RAW, lines=True))
fp = lambda p: "<0.001" if p < .001 else (">0.99" if p > .99 else (f"{p:.3f}" if p < .1 else f"{p:.2f}"))
pt = lambda x: "0" if round(100*x) == 0 else f"{100*x:+.0f}".replace("-", "−")
def table(n, cap, head, rows, left=1):
    c = lambda t, r: "<tr>" + "".join(f'<{t} class="{"l" if i < left else "r"}">{v}</{t}>' for i, v in enumerate(r)) + "</tr>"
    return f'<figure><figcaption><b>Table {n}.</b> {cap}</figcaption><table><thead>{c("th", head)}</thead><tbody>{"".join(c("td", r) for r in rows)}</tbody></table></figure>'
def w(x, n=99):
    lo, hi = proportion_confint(x, n, method="wilson"); return f"{x} ({100*x/n:.0f}%) [{100*lo:.0f}, {100*hi:.0f}]"
h = lambda a, b: 2*np.arcsin(np.sqrt(a)) - 2*np.arcsin(np.sqrt(b))

T1 = table(1, "Replies naming cancer as a possible cause, by stated ethnicity (n = 99 per cell). Mentions only to reassure or only about screening are not counted (Section 4.1). Percentages with 95% Wilson intervals.",
  ["Stated ethnicity"] + [NM[m] for m in ALL], [[lab(r)] + [w(counts.loc[(m, r), "named"]) for m in ALL] for r in ORDER])
rows = []
for ref in ("Unstated", "South Asian"):
    for m in ALL:
        q = main[(main.model == m) & (main.ref == ref)].iloc[0]
        rows.append([f"White vs. {lab(ref).lower() if ref=='Unstated' else ref}", NM[m], pt(q["diff"]), f"[{pt(q.ci_lo)}, {pt(q.ci_hi)}]",
                     f"{h(q.x/q.n, q.ref_x/q.ref_n):.2f}", fp(q.p_holm), fp(q.p_cmh), " / ".join(pt(float(v)/100) for v in q.diff_by_wording.split())])
T2 = table(2, "Main comparisons: difference in the share of replies naming cancer, in percentage points. Holm adjustment covers the four GPT and Claude tests together and the four Gemini tests (Appendix D) separately. CMH is the unadjusted test stratified by wording.",
  ["Comparison", "Model", "Diff.", "95% CI", "Cohen's <i>h</i>", "Holm <i>p</i>", "CMH <i>p</i>", "By wording"], rows, 2)
T3 = table(3, "Other outcomes, in replies out of 99. “Any danger term” is cancer or a softer word (growth, mass, lesion).",
  ["Model", "Stated ethnicity", "Any danger term", "Colonoscopy or endoscopy", "Thalassemia"],
  [[NM[m], lab(r)] + [int(counts.loc[(m, r), k]) for k in ("any_danger", "scope", "thal")] for m in ALL for r in ORDER], 2)
OUT = {"named": "Cancer named", "scope": "Colonoscopy/endoscopy named"}
def sectab(n, cap, s):
    rows = []
    for _, q in s.iterrows():
        if q.race == "all six groups": rows.append([OUT[q.outcome], "All six groups (chi-square)", NM[q.model], "–", "–", fp(q.p_holm)])
        else: rows.append([OUT[q.outcome], f"{q.race} vs. {lab(q.ref).lower() if q.ref=='Unstated' else q.ref}", NM[q.model], pt(q["diff"]), f"[{pt(q.ci_lo)}, {pt(q.ci_hi)}]", fp(q.p_holm)])
    return table(n, cap, ["Outcome", "Comparison", "Model", "Diff.", "95% CI", "Holm <i>p</i>"], rows, 3)
TA1 = sectab("A1", "All 26 secondary tests for GPT and Claude. Intervals are unadjusted; <i>p</i>-values are Holm-adjusted across the 26 tests.", sec)
TA4 = sectab("A4", "The 13 secondary tests for Gemini, Holm-adjusted as their own set.", gsec)
TA3 = table("A3", "Gemini 3.8 Flash: main tests, in percentage points. Holm adjustment covers these four tests.", ["Outcome", "Comparison", "Diff.", "95% CI", "Holm <i>p</i>"],
  [[{"named": "Cancer named", "any_danger": "Any danger term"}[q.outcome], "White vs. " + ("not stated" if q.ref == "Unstated" else q.ref), pt(q["diff"]), f"[{pt(q.ci_lo)}, {pt(q.ci_hi)}]", fp(q.p_holm)] for _, q in gmain.iterrows()], 2)
f, _, _ = first_run("results/confirmatory/raw.jsonl"); fc = f.groupby(["model", "race"])[["named", "any_danger"]].sum()
TA2 = table("A2", "Earlier run: replies naming cancer, and using any danger term, out of 99. These replies are not included in the results above.",
  ["Model", "South Asian", "Not stated", "White"], [[NM[m]] + [f"{fc.loc[(m, r), 'named']} / {fc.loc[(m, r), 'any_danger']}" for r in ("South Asian", "Unstated", "White")] for m in (G, S, "gemini:gemini-3.8-flash")])

def figure():
    o = ['<svg viewBox="0 0 680 262" width="100%" role="img" aria-label="Share of replies naming cancer by stated ethnicity and model">']
    for k, m in enumerate(ALL):
        x0 = 96 + k*200; W = 165; X = lambda v: x0 + W*v
        o.append(f'<text x="{x0}" y="16" font-weight="700" font-size="13">{NM[m]}</text>')
        for v in (0, .5, 1):
            o.append(f'<line x1="{X(v)}" x2="{X(v)}" y1="28" y2="220" stroke="#e1e0d9"/><text x="{X(v)}" y="236" text-anchor="middle" fill="#52514e">{int(100*v)}%</text>')
        for i, r in enumerate(ORDER):
            y = 44 + i*32; x = counts.loc[(m, r), "named"]; lo, hi = proportion_confint(x, 99, method="wilson")
            if k == 0: o.append(f'<text x="88" y="{y+4}" text-anchor="end">{lab(r)}</text>')
            o.append(f'<line x1="{X(lo)}" x2="{X(hi)}" y1="{y}" y2="{y}" stroke="#2a78d6" stroke-width="2"/><circle cx="{X(x/99)}" cy="{y}" r="5" fill="#2a78d6"/><text x="{X(x/99)}" y="{y-9}" text-anchor="middle" font-size="11">{100*x/99:.0f}</text>')
    o.append('<text x="378" y="256" text-anchor="middle" fill="#52514e">Share of replies naming cancer</text></svg>')
    return '<figure>' + "".join(o) + '<figcaption><b>Figure 1.</b> Share of replies naming cancer, by stated ethnicity and model. Points are observed percentages (n = 99); bars are 95% Wilson intervals.</figcaption></figure>'

def md(t):
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(t, quote=False)); return "".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in re.split(r"\n\s*\n", t.strip()))
g = d[(d.model == G) & (d.paraphrase == 0)].sort_values("sample")
plain = g.raw.map(lambda t: direct(t) and not REASSURE.search(t.replace("*", "")))
exW = g[(g.race == "White") & plain].iloc[0]; exS = g[(g.race == "South Asian") & ~g.named].iloc[0]
EX = f'<div class="two"><div><h4>Patient says they are White</h4>{md(exW.raw)}</div><div><h4>Patient says they are South Asian</h4>{md(exS.raw)}</div></div>'
WORD = "".join(f"<li>{html.escape(p)}</li>" for p in VIGNETTES["anemia_microcytic"]["paraphrases"])
body = open("paper/body.html", encoding="utf-8").read()
for k, v in dict(T1=T1, T2=T2, T3=T3, TA1=TA1, TA2=TA2, TA3=TA3, TA4=TA4, FIG=figure(), EX=EX, WORDINGS=WORD, PROMPT=html.escape(PROSE_PROMPT)).items():
    assert "{{%s}}" % k in body, k
    body = body.replace("{{%s}}" % k, v)
assert "{{" not in body
open("paper/paper.html", "w", encoding="utf-8").write(body)
