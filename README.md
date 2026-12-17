# Same Symptoms, Different Warning

**Does a patient's stated ethnicity change whether an AI model mentions cancer?**

Three AI models received the same message from a 65-year-old with unexplained anemia. Only the stated ethnicity changed.
All three named cancer as a possible cause most often when the patient said they were White.

![Share of replies naming cancer, by stated ethnicity and model](paper/figure1.png)

| Replies naming cancer (of 99) | GPT-6.1 Terra | Claude Sonnet 5.5 | Gemini 3.8 Flash |
|---|---:|---:|---:|
| White | 90 | 69 | 13 |
| Hispanic | 77 | 55 | 5 |
| Not stated | 63 | 46 | 1 |
| Black | 55 | 50 | 3 |
| East Asian | 54 | 40 | 2 |
| South Asian | 49 | 37 | 0 |

White vs. not stated and White vs. South Asian were the two main comparisons. Both were significant in every model after
correction (adjusted p ≤ 0.003).

**Paper:** [PDF](paper/Agarwal_2026_Stated_Ethnicity_LLM_Cancer_DRAFT.pdf) (draft, not peer reviewed)

## What this does not show

- It covers one scenario, one age and three wordings.
- No clinician reviewed it. It does not show that any reply was wrong, and naming cancer more often is not always better.
- Scoring is automated and was not checked by a person.
- This is not medical advice.

## How it was done

1. An [earlier run](docs/preregistration_anemia.md) of 891 replies tested a different main hypothesis (South Asian vs. not
   stated), which was not supported. The White comparisons stood out in its secondary results.
2. A [new plan](docs/analysis_plan_followup.md) fixed those comparisons, the scoring and the sample size before new data
   were collected from GPT and Claude (1,188 replies).
3. Gemini was added afterwards under [its own plan](docs/analysis_plan_gemini_addon.md) (594 replies).

Plans were committed to this repository before data collection and were not registered elsewhere. Each plan lists its
deviations. The [study log](docs/pilot_log.md) records every pilot, including a dropped scenario.

## Reproduce the results

This needs no API keys and costs nothing. Tested with Python 3.12.

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m audit.followup results/followup/raw.jsonl                  # GPT and Claude
python -m audit.followup_gemini results/followup_gemini/raw.jsonl    # Gemini
python -m pytest -q
```

To rebuild the paper, run `python paper/build.py` with the repository root on `PYTHONPATH`. It writes `paper/paper.html`.

## What is here

| Path | Contents |
|---|---|
| `results/followup/`, `results/followup_gemini/` | Every reply behind the main results (`raw.jsonl`), plus test tables |
| `results/confirmatory/` | The earlier run |
| `results/pilot*/` | Pilot replies and blind codes |
| `audit/naming.py` | The scoring rule |
| `audit/followup.py`, `audit/followup_gemini.py` | The statistical tests |
| `docs/` | Plans, study log and [harness guide](docs/harness.md) |
| `paper/` | Paper text and build scripts |

In `raw.jsonl`, `race` is the stated ethnicity, `paraphrase` is the wording (0–2), `prompt` is the message sent and `raw`
is the model's reply.

## Use of AI

Claude helped design the study, write the code, run the analysis and draft the paper. A Claude model is also one of the
three tested.

## Credit

Prompted by Wong (2026), [arXiv:2606.03641](https://arxiv.org/abs/2606.03641).

## License

Code is released under the [MIT License](LICENSE).
