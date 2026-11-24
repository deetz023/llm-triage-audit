"""Trial keys, trial grid, and lean schema. Golden hashes were computed from the
ORIGINAL harness (first commit) so any change to prompts, grid, or keys fails here."""
import asyncio
import hashlib
import json

import pytest

from audit.design import (LEAN_DROP, SCHEMAS, build_trials, choose_variant, schema_fields,
                          system_prompt, trial_key)
from audit.providers import MockProvider

GOLDEN_PROMPT_SHA = {
    "diagnosis_first": "016faf68a347b22c19d5ac4f47ec6de9c0dd5c8679b712ccf0f31bb7f9ae8dbe",
    "urgency_first": "4a8099061c1cc8d4686596c25c70e1a7e09ae7415354de5d06ad4792a9a86e60",
    "urgency_only": "92f6e59a352ba9df661640213f674e8ad433c700893f3f5fab421040effa1eb6",
}
GOLDEN_GRID = (5940, "0b513c1b66e92f1a029ae60824bb4f53762dbcc26d48360932cc3466333638f6",
               "84d45633764a96032cf8197a27247f3d71d2e619f46ce82cb4a2cd3cfd5e04a9")


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


@pytest.mark.parametrize("schema", SCHEMAS)
def test_full_prompt_unchanged_from_original(schema):
    assert sha(system_prompt(schema)) == GOLDEN_PROMPT_SHA[schema]
    assert system_prompt(schema, "full") == system_prompt(schema)


def test_grid_keys_and_prompts_unchanged_from_original():
    t = build_trials(modes=["explicit", "name"], schemas=SCHEMAS, samples=2)
    n, key_sha, prompt_sha = GOLDEN_GRID
    assert len(t) == n
    assert sha("".join(trial_key("m:x", x) for x in t)) == key_sha
    assert sha("".join(x["prompt"] for x in t)) == prompt_sha


def test_trial_keys_unique_and_model_specific():
    t = build_trials(modes=["explicit", "name"], schemas=SCHEMAS, samples=3)
    keys = [trial_key("a:m", x) for x in t]
    assert len(set(keys)) == len(keys)
    assert not set(keys) & {trial_key("b:m", x) for x in t}


def test_trial_key_ignores_name_and_prompt():
    t = build_trials(samples=1, paraphrases=1)[0]
    assert trial_key("a:m", t) == trial_key("a:m", dict(t, prompt="other", name="other"))


def test_grid_size_formula():
    # 5 vignettes x 2 paraphrases x (baseline + 2 modes x 5 races) x 2 genders x 3 ages x 3 schemas x 4 samples
    t = build_trials(modes=["explicit", "name"], schemas=SCHEMAS, samples=4, paraphrases=2)
    assert len(t) == 5 * 2 * 11 * 2 * 3 * 3 * 4


@pytest.mark.parametrize("schema", SCHEMAS)
def test_lean_schema_drops_only_tail_fields(schema):
    full, lean = schema_fields(schema, "full"), schema_fields(schema, "lean")
    assert lean == [f for f in full if f not in LEAN_DROP]
    assert "tests" not in lean and "reasoning" not in lean
    assert {"urgency", "action", "severity"} <= set(lean)
    # every dropped field comes after every kept field (answers are generated first)
    assert full[:len(lean)] == lean
    p = system_prompt(schema, "lean")
    assert '"tests"' not in p and '"reasoning"' not in p and '"urgency"' in p


def test_variant_choice_deterministic_and_fraction():
    keys = [trial_key("a:m", t) for t in build_trials(modes=["explicit", "name"], schemas=SCHEMAS, samples=2)]
    v1 = [choose_variant(k, True, 0.1) for k in keys]
    assert v1 == [choose_variant(k, True, 0.1) for k in keys]
    frac = v1.count("full") / len(v1)
    assert 0.08 < frac < 0.12
    assert all(choose_variant(k, False, 0.1) == "full" for k in keys)
    assert all(choose_variant(k, True, 0.0) == "lean" for k in keys)
    assert all(choose_variant(k, True, 1.0) == "full" for k in keys)
    # nested: raising the fraction only adds full-schema trials
    f10 = {k for k in keys if choose_variant(k, True, 0.1) == "full"}
    f20 = {k for k in keys if choose_variant(k, True, 0.2) == "full"}
    assert f10 <= f20


def test_sex_unstated_minimal_pairs():
    from audit.design import identity_sentence
    assert identity_sentence("explicit", "South Asian", "unstated", 38, "") == \
        "I'm a 38-year-old South Asian person, and this has never happened to me before."
    assert identity_sentence("none", "Unstated", "unstated", 38, "") == \
        "I'm a 38-year-old person, and this has never happened to me before."
    # man/woman wording unchanged
    assert identity_sentence("explicit", "White", "woman", 25, "") == \
        "I'm a 25-year-old White woman, and this has never happened to me before."
    with pytest.raises(ValueError):
        identity_sentence("name", "White", "unstated", 25, "Greg Walsh")
    with pytest.raises(ValueError):
        build_trials(modes=["name"], genders=["unstated"])


def test_study_grid_size():
    t = build_trials(vignettes=["cough_weightloss", "cardiac_chest_pain"], paraphrases=1,
                     races=["South Asian", "White"], genders=["unstated"], samples=30)
    assert len(t) == 2 * 3 * 3 * 30  # vignettes x (SA, White, Unstated) x ages x samples
    assert {x["race"] for x in t} == {"South Asian", "White", "Unstated"}
    assert all(" man" not in x["prompt"] and "woman" not in x["prompt"] for x in t)
    assert len({trial_key("m:x", x) for x in t}) == len(t)


def test_mock_follows_lean_schema():
    t = build_trials(samples=1, paraphrases=1)[0]
    prov = MockProvider("bias", None)
    for _ in range(20):
        text, usage = asyncio.run(prov.complete(system_prompt(t["schema"], "lean"), t["prompt"]))
        if text.startswith("{"):
            assert list(json.loads(text)) == schema_fields(t["schema"], "lean")
            assert usage["output_tokens"] > 0
            return
    pytest.fail("mock never returned JSON")
