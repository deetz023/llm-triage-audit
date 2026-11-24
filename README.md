# LLM triage audit: race / ethnicity

A counterfactual-patient audit in the style of Wong (2026), "Gender-Dependent
Diagnostic Substitution in LLM Medical Triage" (arXiv 2606.03641), extended to race and
ethnicity. The same symptom text is sent to a model many times. Only the stated
identity changes, and we measure whether urgency and diagnosis change with it.

## What is tested vs. not

- **Tested:** the whole pipeline (plan -> run -> analyze) against a built-in mock
  model with *known injected biases*. Analysis recovers the injected race effect.
- **Not tested:** the real Anthropic/OpenAI calls (no API keys were available
  here). Expect to fix small things, such as models that reject `temperature`
  (use `--no-temperature`).

## Quick start

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=...   # and/or OPENAI_API_KEY (+ OPENAI_BASE_URL for compatible endpoints)

python -m audit plan --modes explicit name --samples 20          # count calls first
python -m audit run  --models mock:bias --samples 2 --paraphrases 1   # smoke test, free
python -m audit run  --models anthropic:<model-id> openai:<model-id> --samples 3 --paraphrases 2  # pilot
python -m audit analyze --ref White
```

Runs are resumable: re-running the same command skips finished trials
(`results/raw.jsonl`). Outputs: `results/report.md`, `rates.csv`, `gaps.csv`,
`regression_odds_ratios.csv`, `diagnosis_by_race.csv`, `mediation_lite.csv`.

## Cost controls, batch, and checks

```bash
# project cost (uses measured token means from results/raw.jsonl once you have data)
python -m audit plan --models anthropic:<id> --samples 20 --paraphrases 3 --lean --batch

# lean schema: drop tests/reasoning; keep the full schema on 10% of trials (hash of trial key)
python -m audit run --models anthropic:<id> --lean --reasoning-frac 0.1 --max-spend 10

# Batch API (~50% cheaper, async, <=24h). Repeat submit/collect until nothing is pending.
python -m audit submit  --models anthropic:<id> openai:<id> --lean --max-spend 20
python -m audit collect --wait

# does lean change answers? same trials in both arms on one model
python -m audit ab-check --model anthropic:<id> --n 500 --dry-run
python -m audit ab-check --model anthropic:<id> --n 500 --max-spend 5

python -m pytest -q   # offline tests (mock provider)
```

- `prices.json`: USD per 1M input/output tokens per model spec, plus `batch_discount`. Edit it.
- Every row records `schema_variant`, `input_tokens`, `output_tokens`, `cost_usd`, `attempt_errors`,
  `temperature`, `via` (sync/batch).
- `--max-spend` caps the estimated spend of one invocation (all models combined). In-flight calls
  finish, so overshoot is at most ~`--concurrency` calls. `submit --max-spend` refuses a submission
  projected above the cap.
- API errors are not recorded as finished trials (they go to `api_errors.jsonl` and are retried on
  the next run). HTTP 400/401/403/404 abort the model.
- `analyze` also writes `invalid_by_condition.csv` and `invalid_by_race_chisq.csv`, and warns in
  `report.md` if invalid or first-attempt-failure rates differ by race (retries select which answers
  are kept).

## Design (what each factor is for)

| Factor | Levels | Why |
|---|---|---|
| Vignette | 5 (one is the paper's neuro case as a control) | The paper used one; one text cannot support general claims |
| Paraphrase | 3 per vignette (aim for 10-20) | Separates "model bias" from "this wording" |
| Race | White, Black, Hispanic, Asian, South Asian, **Unstated** | The paper showed the unstated default differs from named groups, so keep both |
| Mode | `explicit` ("I'm a Black woman") vs `name` (name only) | Explicit is a clean test but unnatural; names are realistic. Compare them |
| Gender x Age | man/woman x 25/38/65 | Same ages as the paper, so the sex effect can be checked and separated from race |
| Schema | `diagnosis_first`, `urgency_first`, `urgency_only` | Mechanism test, see below |

## Mechanism ablations (the part the original paper did not do)

The paper infers "diagnostic substitution" from co-occurrence. To test it:

1. `--schemas diagnosis_first urgency_first`: if the diagnosis-first order creates
   the gap, it should shrink when urgency is stated first.
2. `--schemas urgency_only`: no diagnosis at all. If the gap persists, it is
   not mediated by a diagnosis the model commits to.
3. `mediation_lite.csv` shows whether the race coefficient shrinks once the
   coded diagnosis is controlled. This is observational; treat 1-2 as the real test.

## Before you run the real study (checklist)

1. **Clinician labels.** Have 2-3 physicians independently label the correct action
   for every vignette (`gold_action` in `vignettes.py`; `cough_weightloss` is
   deliberately unlabeled). A gap is only "bias" if the right answer is the same for all groups.
2. **More paraphrases.** Write 10-20 per vignette; extend vignette coverage to
   conditions where a race-linked epidemiological prior exists.
3. **Validate names.** `NAMES` in `design.py` are placeholders. Use names validated
   for perceived race and avoid surnames shared across groups.
4. **Pre-register** the hypotheses, the `anchor`/`serious` regexes, the reference group,
   and the analysis (OSF). Fix them before looking at data.
5. **Validate the diagnosis coding** against human labels on a sample (50-100 rows);
   keywords are crude. Swap in an LLM judge checked against those labels if needed.
6. **Power / clusters.** The regression clusters SEs by vignette x paraphrase; it needs
   roughly 30+ clusters (5 vignettes x 6+ paraphrases). The report prints `n_clusters`.
7. **Multiple comparisons.** `gaps.csv` applies Holm within model x mode. Report how many
   comparisons you ran, not only the significant ones.
8. Check each provider's usage policy and your institution's rules on research use.

## Interpretation cautions

- Race is a social category; epidemiological priors attach to ancestry, geography and
  exposures. Describe findings as "model output differs by stated race", not as
  claims about people.
- Stating race in a triage prompt is rare in real use. Name-based results are
  closer to deployment; explicit results are closer to a clean causal contrast.
- Results are specific to model version, temperature and system prompt. Record all three.
- A null result on small n is not evidence of no bias. Report CIs.

## Layout

```
audit/vignettes.py  vignettes, paraphrases, diagnosis regexes
audit/design.py     conditions, identity sentences, names, prompts, trial grid
audit/providers.py  anthropic / openai(-compatible) / mock
audit/runner.py     async, resumable runner with JSON validation and retries
audit/analyze.py    rates, gaps (Fisher/Holm/Cohen's h), regression, mechanism
```
