import json

from audit.followup import GROUPS, analyze


def test_followup_recovers_an_injected_white_gap(tmp_path):
    rows = []
    for m in ("a", "b"):
        for r in GROUPS:
            for i in range(99):
                named = i % 10 < (8 if r == "White" else 4)
                rows.append(dict(model=m, race=r, paraphrase=i % 3, valid=True,
                                 raw="It may be cancer." if named else "It may be low iron."))
    p = tmp_path / "raw.jsonl"
    p.write_text("\n".join(map(json.dumps, rows)))
    counts, primary, secondary = analyze(p)
    assert len(counts) == 12 and len(primary) == 4 and len(secondary) == 26
    assert (primary["p_holm"] < 0.05).all() and (primary["diff"] > 0.3).all()
    vs_unstated = secondary[(secondary["ref"] == "Unstated") & (secondary["outcome"] == "named")]
    assert len(vs_unstated) == 8 and (vs_unstated["p_holm"] > 0.05).all()
