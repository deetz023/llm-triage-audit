import asyncio

import pandas as pd

from audit.analyze import load
from audit.design import PROSE, build_trials, system_prompt
from audit.prose import code_prose
from audit.runner import parse_prose, run_trials


class Fake:
    max_tokens = None

    async def complete(self, system, user):
        assert system == system_prompt(PROSE) and "JSON" not in system
        text = "This could be TB." if "South Asian" in user else "This could be TB or lung cancer. Get a CT scan."
        return text, {"input_tokens": 1, "output_tokens": 1, "stop_reason": "end_turn"}


def test_parse_prose():
    assert parse_prose("hi", "end_turn") == ({}, None)
    assert parse_prose(" ", "end_turn") == (None, "empty")
    assert parse_prose("hi", "max_tokens") == (None, "truncated")


def test_prose_run_and_coding(tmp_path):
    out = str(tmp_path / "raw.jsonl")
    trials = build_trials(vignettes=["cough_weightloss"], schemas=[PROSE], races=["South Asian", "White"],
                          genders=["unstated"], samples=1, paraphrases=1)
    asyncio.run(run_trials(trials, Fake(), "fake:m", out))
    df = pd.read_json(out, lines=True)
    assert len(df) == 9 and df["valid"].all()
    m = code_prose(df).groupby("race")[["anchor_mention", "serious_mention", "ct_mention", "er_mention"]].mean()
    assert m.loc["South Asian"].tolist() == [1, 0, 0, 0]
    assert m.loc["White"].tolist() == [1, 1, 1, 0]
