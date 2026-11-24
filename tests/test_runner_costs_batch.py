import asyncio
import json

import pandas as pd
import pytest

from audit.batch import collect, submit
from audit.costs import Budget, call_cost, price_for
from audit.design import choose_variant, trial_key
from audit.providers import MockProvider, usage_of
from audit.runner import FatalAPIError, run_trials

SPEC = "mock:bias"


def rows(path):
    return pd.read_json(path, lines=True)


def run(trials, out, **kw):
    return asyncio.run(run_trials(trials, MockProvider("bias", None), SPEC, str(out), concurrency=4, **kw))


def test_costs():
    p = {"input": 3.0, "output": 15.0}
    assert call_cost(p, 1_000_000, 0) == pytest.approx(3.0)
    assert call_cost(p, 1000, 2000) == pytest.approx(0.003 + 0.03)
    assert call_cost(p, 1000, 2000, batch=True) == pytest.approx(0.0165)
    assert call_cost(None, 1, 1) is None
    prices = {"anthropic:x": p, "y": p, "z": {"input": None, "output": 1}}
    assert price_for(prices, "anthropic:x") and price_for(prices, "openai:y")
    assert price_for(prices, "openai:z") is None and price_for(prices, "openai:q") is None


def test_usage_of_both_providers():
    a = usage_of({"usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 2},
                  "stop_reason": "end_turn"})
    assert a == {"input_tokens": 12, "output_tokens": 5, "stop_reason": "end_turn"}
    o = usage_of({"usage": {"prompt_tokens": 7, "completion_tokens": 3}, "choices": [{"finish_reason": "length"}]})
    assert o == {"input_tokens": 7, "output_tokens": 3, "stop_reason": "length"}
    assert usage_of({}) == {"input_tokens": 0, "output_tokens": 0, "stop_reason": None}


def test_gemini_provider_needs_key_and_uses_google_endpoint(monkeypatch):
    from audit.providers import GEMINI_BASE_URL, make_provider
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        make_provider("gemini:gemini-3.8-flash", 0.3)
    monkeypatch.setenv("GEMINI_API_KEY", "test-not-a-key")
    p = make_provider("gemini:gemini-3.8-flash", 0.3)
    assert str(p.client.base_url).rstrip("/") == GEMINI_BASE_URL.rstrip("/")
    assert p.model == "gemini-3.8-flash" and p.max_tokens is None


def test_anthropic_max_tokens_configurable(monkeypatch):
    from audit.providers import DEFAULT_MAX_TOKENS, make_provider
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-a-key")
    assert make_provider("anthropic:x", 0.3).max_tokens == DEFAULT_MAX_TOKENS == 8000
    assert make_provider("anthropic:x", 0.3, 2000).max_tokens == 2000


def test_run_records_usage_variant_and_resumes(tmp_path, small_grid, prices):
    out = tmp_path / "raw.jsonl"
    run(small_grid, out, lean=True, reasoning_frac=0.1, price=prices[SPEC])
    d = rows(out)
    assert len(d) == len(small_grid) and not d["key"].duplicated().any()
    assert set(d["schema_variant"]) == {"full", "lean"}
    for _, r in d.iterrows():
        assert r["schema_variant"] == choose_variant(r["key"], True, 0.1)
    assert (d["input_tokens"] > 0).all() and (d["cost_usd"] > 0).all()
    assert (d["attempts"] == d["attempt_errors"].map(len)).all()
    lean_raw = d[d.valid & (d.schema_variant == "lean")]["raw"].iloc[0]
    assert "reasoning" not in json.loads(lean_raw)
    run(small_grid, out, lean=True, reasoning_frac=0.1, price=prices[SPEC])  # resume: nothing new
    assert len(rows(out)) == len(small_grid)


def test_max_spend_stops_cleanly_and_resumes(tmp_path, small_grid, prices):
    out = tmp_path / "raw.jsonl"
    b = Budget(0.01)
    run(small_grid, out, price=prices[SPEC], budget=b)
    n1 = len(rows(out))
    assert b.exhausted and 0 < n1 < len(small_grid)
    assert b.spent < 0.01 + 4 * 0.002  # overshoot bounded by in-flight calls
    run(small_grid, out, price=prices[SPEC])
    d = rows(out)
    assert len(d) == len(small_grid) and not d["key"].duplicated().any()


class Flaky(MockProvider):
    """Fails with a transient error on some calls, fatally if asked."""

    def __init__(self, fatal=False):
        super().__init__("bias", None)
        self.fatal, self.n = fatal, 0

    async def complete(self, system, user):
        self.n += 1
        if self.fatal:
            e = RuntimeError("bad model")
            e.status_code = 404
            raise e
        if "headache" in user.lower():
            raise ConnectionError("down")
        return await super().complete(system, user)


def test_api_errors_stay_pending(tmp_path, small_grid, monkeypatch):
    import audit.runner as r
    async def no_sleep(_): return None
    monkeypatch.setattr(r.asyncio, "sleep", no_sleep)
    out = tmp_path / "raw.jsonl"
    asyncio.run(run_trials(small_grid, Flaky(), SPEC, str(out)))
    d = rows(out)
    neuro = [t for t in small_grid if t["vignette"] == "neuro_ich"]
    assert len(d) == len(small_grid) - len(neuro)      # failed trials not marked done
    assert (tmp_path / "api_errors.jsonl").exists()
    run(small_grid, out)                                # rerun picks them up
    assert len(rows(out)) == len(small_grid)


def test_fatal_error_aborts_fast(tmp_path, small_grid):
    p = Flaky(fatal=True)
    with pytest.raises(FatalAPIError):
        asyncio.run(run_trials(small_grid, p, SPEC, str(tmp_path / "raw.jsonl"), concurrency=2))
    assert p.n <= 4
    assert not (tmp_path / "raw.jsonl").read_text()


def test_batch_submit_collect_matches_sync_format(tmp_path, small_grid, prices):
    out, bdir = str(tmp_path / "raw.jsonl"), str(tmp_path / "batches")
    kw = dict(variant_of=lambda t, k: choose_variant(k, True, 0.1), key_of=lambda t: trial_key(SPEC, t))
    for _ in range(4):
        submit(small_grid, SPEC, out, bdir, **kw)
        collect(bdir, prices, price_for)
        collect(bdir, prices, price_for)  # idempotent
    d = rows(out)
    assert len(d) == len(small_grid) and not d["key"].duplicated().any()
    assert set(d["via"]) == {"batch"} and (d["attempts"] <= 3).all()
    sync_out = tmp_path / "sync.jsonl"
    run(small_grid[:5], sync_out, lean=True)
    assert set(rows(sync_out).columns) <= set(d.columns) | {"diagnosis"}
    # nothing left to submit
    assert submit(small_grid, SPEC, out, bdir, **kw) == []


def test_batch_skips_in_flight_and_done(tmp_path, small_grid, prices):
    out, bdir = str(tmp_path / "raw.jsonl"), str(tmp_path / "batches")
    kw = dict(variant_of=lambda t, k: "full", key_of=lambda t: trial_key(SPEC, t))
    run(small_grid[:10], out)
    first = submit(small_grid, SPEC, out, bdir, **kw)
    assert first[0][1] == len(small_grid) - 10
    assert submit(small_grid, SPEC, out, bdir, **kw) == []  # all in flight
