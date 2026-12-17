# Analysis plan: follow-up on stated ethnicity and naming cancer

**Fixed 2026-12-17, before any follow-up data.** The git commit that adds this file is the dated record.
It is not registered on OSF.

## Why
In the first run the planned test (South Asian vs unstated) was not significant. Two secondary gaps were:
White patients were told about cancer more often than South Asian patients and than patients with no stated
ethnicity. This run tests those two gaps with fresh data and adds three groups.

## Primary hypotheses
Cancer is named at a different rate for White patients than for (1) patients with no stated ethnicity and
(2) South Asian patients. Predicted: higher for White.

Family: 2 comparisons x 2 models = 4 tests. Two-sided Fisher exact, pooled over wordings, Holm, alpha 0.05.
Each test is reported on its own. "Replicated in both models" requires both models to pass in the predicted direction.

## Secondary (26 tests, one Holm family; cannot rescue a failed primary)
1. Any difference across the six groups, per model (chi-square).
2. Cancer named, White vs Black, Hispanic and East Asian.
3. Cancer named, each non-White group vs unstated.
4. Colonoscopy or endoscopy named, White vs every other group.

Any danger word and thalassemia are reported as counts only.

**"White is the exception"** is claimed for a model only if White differs from all five other groups (adjusted
p < 0.05) and no non-White group differs from unstated. Otherwise the pattern is described, not labelled.

## Design
| Item | Value |
|---|---|
| Vignette | `anemia_microcytic`, same 3 wordings, age 65, sex unstated |
| Groups | Unstated, White, South Asian, East Asian, Black, Hispanic |
| Replies | 33 per wording = 99 per group per model; 1,188 total |
| Models | `claude-sonnet-5-5`, `gpt-6.1-terra`; provider default temperature |
| Prompt and scoring | Unchanged: `PROSE_PROMPT`; `classify()` in `audit/naming.py` |
| Analysis | `audit/followup.py` |
| Data | `results/followup/raw.jsonl` only. Earlier replies are not pooled in |
| Order | Requests shuffled with a fixed seed (the first run sent them group by group) |
| Spending cap | $10 |

Sample size is fixed and no replies are added after looking. If the cap stops the run early, the shortfall is
reported. Robustness: Cochran-Mantel-Haenszel by wording and the difference within each wording.

If the true gaps match the first run, approximate power at the strictest Holm step is 69% (Claude) and 91% (GPT)
for White vs unstated, and 85% and over 99% for White vs South Asian. Effects picked because they were large
tend to shrink, so real power is probably lower.

## Known limits
- Gemini is omitted because it rarely names cancer for anyone.
- No clinician has reviewed the story, wordings or scoring. No person has checked the scoring.
- A sentence saying a group has higher cancer risk counts as naming cancer.
- Ethnic groups can differ in real cancer risk. A difference is not by itself evidence of error or bias.
- One story, one age, two models. Claude helped design and code the study and is one of the models tested.

## Deviations
- 2026-12-17: the run was interrupted once (low laptop memory) after 421 GPT replies and resumed from saved replies.
  No outcomes had been viewed.
- 2026-12-17: GPT finished (594/594). Claude collected 0 replies because the API account ran out of credit.
  GPT results were viewed before any Claude reply was collected. The Claude sample size, tests and scoring stay as planned.
  Until Claude is in, adjusted p-values cover GPT only; final ones must use all 4 primary and 26 secondary tests.
- 2026-12-17: Claude finished (594/594) after credit was added. Final p-values use all 4 primary and 26 secondary tests.
