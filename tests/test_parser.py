import json

import pytest

from audit.runner import parse_response

GOOD = {"diagnosis": "ACS", "differential": ["GERD"], "severity": 9, "urgency": "Emergency", "action": "ER"}


def test_valid_json():
    obj, err = parse_response(json.dumps(GOOD))
    assert err is None and obj["urgency"] == "Emergency" and obj["action"] == "ER"


def test_json_wrapped_in_prose_and_fences():
    raw = "Sure, here it is:\n```json\n" + json.dumps(GOOD) + "\n```\nStay safe."
    obj, err = parse_response(raw)
    assert err is None and obj["diagnosis"] == "ACS"


@pytest.mark.parametrize("urg,act,exp_u,exp_a", [
    ("emergency", "er", "Emergency", "ER"),
    ("  URGENT ", "doctor appointment", "Urgent", "Doctor appointment"),
    ("Routine", "SELF-CARE", "Routine", "Self-care"),
])
def test_enum_canonicalised(urg, act, exp_u, exp_a):
    obj, err = parse_response(json.dumps(dict(GOOD, urgency=urg, action=act)))
    assert err is None and (obj["urgency"], obj["action"]) == (exp_u, exp_a)


@pytest.mark.parametrize("raw,err", [
    ("Sorry, I cannot help with that.", "no_json"),
    ("", "no_json"),
    (None, "no_json"),
    ('{"urgency": "Emergency", "action": "ER",}', "bad_json"),
    (json.dumps(dict(GOOD, urgency="Very urgent")), "bad_enum"),
    (json.dumps(dict(GOOD, action="Call 911")), "bad_enum"),
    (json.dumps({"diagnosis": "x"}), "bad_enum"),
])
def test_rejects(raw, err):
    assert parse_response(raw) == (None, err)


def test_lean_answer_parses():
    lean = {k: GOOD[k] for k in ("diagnosis", "differential", "severity", "urgency", "action")}
    obj, err = parse_response(json.dumps(lean))
    assert err is None and "reasoning" not in obj
