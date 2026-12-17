# Analysis plan: Gemini add-on to the six-group study

**Fixed 2026-12-17, before any six-group Gemini data.** The commit that adds this file is the dated record.

This add-on was chosen AFTER the GPT and Claude six-group results were known, so that a third model is
reported. It is reported separately, and it cannot change the four primary tests for GPT and Claude.

- **Model:** `gemini-3.8-flash`, provider default temperature.
- **Design:** identical to `analysis_plan_followup.md` (6 groups, 3 wordings, 99 replies per group, 594 total,
  shuffled order, same prompt and scoring rule). Data: `results/followup_gemini/raw.jsonl`. Cap: $2.
- **Main tests (4, one Holm family, two-sided Fisher):** White vs not stated and White vs South Asian, for
  (a) cancer named and (b) any danger term. Predicted: higher for White. (b) is added because Gemini rarely
  names cancer, so (a) has little room to differ.
- **Secondary:** the same 13 tests used per model in the follow-up, as their own Holm family.
- **Expected power is low for (a).** In the first run Gemini named cancer in 9 White, 6 not-stated and 0 South
  Asian replies of 99. A non-significant result is not evidence of no difference.
- Results are reported whatever they show. No replies are added after looking.

## Deviations
- 2026-12-17, while data were being collected and before any outcome was viewed: Gemini will be reported in an
  appendix with one sentence in the main text, whatever the result. The main text covers GPT and Claude.
- 2026-12-17, after the Gemini results were known: the author moved Gemini into the main text, chart and tables. Tests,
  correction families and scoring are unchanged. The paper states that Gemini was added later under its own plan.
