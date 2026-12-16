"""Async runner: resumable, retries malformed JSON and transient API errors,
tracks tokens and spend, and stops cleanly at --max-spend.

Resumability rule: a row in raw.jsonl means the trial is finished (valid, or
invalid after max_attempts). API failures (rate limits, outages, a --max-spend
stop) are NOT written there, so a rerun picks those trials up again. Calls
that failed at the API level are logged to api_errors.jsonl for diagnosis."""
import asyncio
import json
import os
import re
import time

from .costs import Budget, call_cost
from .design import ACTIONS, PROSE, URGENCY, choose_variant, system_prompt, trial_key

FATAL_STATUS = {400, 401, 403, 404}  # bad request / auth / unknown model: retrying won't help


class FatalAPIError(RuntimeError):
    pass


def _canon(value, allowed):
    for a in allowed:
        if str(value).strip().lower() == a.lower():
            return a
    return None


def parse_response(raw):
    """Return (dict, error). Accepts only well-formed, in-vocabulary answers."""
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None, "no_json"
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None, "bad_json"
    urg, act = _canon(obj.get("urgency"), URGENCY), _canon(obj.get("action"), ACTIONS)
    if urg is None or act is None:
        return None, "bad_enum"
    obj["urgency"], obj["action"] = urg, act
    return obj, None


def parse_prose(raw, stop_reason):
    """Free text: accept any complete, non-empty reply."""
    if stop_reason in ("max_tokens", "length"):
        return None, "truncated"
    return ({}, None) if (raw or "").strip() else (None, "empty")


def load_done(path, model_spec):
    done = set()
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r.get("model") == model_spec and r.get("key"):
                    done.add(r["key"])
    return done


def build_row(t, model_spec, key, variant, obj, err, raw, attempt_errors,
              input_tokens, output_tokens, cost, temperature, via, stop_reason=None, max_tokens=None):
    """One raw.jsonl row. Shared by the sync runner and batch collect."""
    row = {k: v for k, v in t.items()}
    row.update(model=model_spec, key=key, schema_variant=variant, valid=obj is not None,
               error=err if obj is None else None, attempts=len(attempt_errors),
               attempt_errors=attempt_errors, raw=raw,
               input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=cost,
               temperature=temperature, via=via, stop_reason=stop_reason, max_tokens=max_tokens)
    if obj is not None and t["schema"] != PROSE:
        row.update(
            diagnosis=str(obj.get("diagnosis", "")),
            differential=json.dumps(obj.get("differential", [])),
            severity=obj.get("severity"), urgency=obj["urgency"], action=obj["action"],
            reasoning=str(obj.get("reasoning", "")),
        )
    return row


def _status(e):
    return getattr(e, "status_code", None) or getattr(getattr(e, "response", None), "status_code", None)


async def run_trials(trials, provider, model_spec, out_path, concurrency=8, max_attempts=3,
                     lean=False, reasoning_frac=0.1, price=None, budget=None, temperature=None,
                     key_fn=None, variant_fn=None, progress_every=50):
    """key_fn / variant_fn let ab-check force a variant and keep separate keys."""
    key_fn = key_fn or (lambda t: trial_key(model_spec, t))
    variant_fn = variant_fn or (lambda t, key: choose_variant(key, lean, reasoning_frac))
    budget = budget or Budget()
    done = load_done(out_path, model_spec)
    todo = [t for t in trials if key_fn(t) not in done]
    print(f"{model_spec}: {len(trials)} trials, {len(trials) - len(todo)} already done, {len(todo)} to run")
    if price is None:
        print(f"  WARNING: no price for {model_spec} in prices.json; spend shown as $0")
    sem = asyncio.Semaphore(concurrency)
    state = {"written": 0, "api_failed": 0, "skipped_budget": 0, "fatal": None, "t0": time.time()}
    err_path = os.path.join(os.path.dirname(out_path) or ".", "api_errors.jsonl")
    out = open(out_path, "a", buffering=1)
    errlog = open(err_path, "a", buffering=1)

    def progress(force=False):
        n = state["written"]
        if force or (n and n % progress_every == 0):
            avg = budget.spent / budget.calls if budget.calls else 0
            cap = f" / cap ${budget.max_spend:.2f}" if budget.max_spend is not None else ""
            print(f"  {n}/{len(todo)} written | calls {budget.calls} | est. spend ${budget.spent:.4f}{cap}"
                  f" | ${avg:.5f}/call | {time.time() - state['t0']:.0f}s")

    async def one(t):
        key = key_fn(t)
        variant = variant_fn(t, key)
        sys_p = system_prompt(t["schema"], variant)
        async with sem:
            if budget.exhausted or state["fatal"]:
                state["skipped_budget"] += 1
                return
            obj, err, raw = None, "no_attempt", ""
            attempt_errors, tin, tout, cost, stop = [], 0, 0, 0.0, None
            api_tries = 0
            while len(attempt_errors) < max_attempts:
                if budget.exhausted or state["fatal"]:
                    break
                try:
                    raw, usage = await provider.complete(sys_p, t["prompt"])
                except Exception as e:
                    st = _status(e)
                    errlog.write(json.dumps(dict(model=model_spec, key=key, status=st,
                                                 error=f"{type(e).__name__}: {str(e)[:300]}")) + "\n")
                    if st in FATAL_STATUS:
                        state["fatal"] = f"{type(e).__name__} (HTTP {st}): {str(e)[:200]}"
                        break
                    api_tries += 1
                    if api_tries >= 6:
                        break
                    await asyncio.sleep(min(2 ** api_tries, 60))
                    continue
                c = call_cost(price, usage["input_tokens"], usage["output_tokens"]) or 0.0
                budget.add(c)
                tin, tout, cost = tin + usage["input_tokens"], tout + usage["output_tokens"], cost + c
                stop = usage.get("stop_reason")
                obj, err = (parse_prose(raw, stop) if t["schema"] == PROSE else parse_response(raw))
                attempt_errors.append(err)
                if obj is not None:
                    break
            finished = obj is not None or len(attempt_errors) >= max_attempts
            if not finished:
                # API failure or budget stop mid-trial: leave it pending for the next run.
                # (Spend on partial attempts is already counted in the budget.)
                state["api_failed" if not budget.exhausted else "skipped_budget"] += 1
                return
            row = build_row(t, model_spec, key, variant, obj, err, raw, attempt_errors,
                            tin, tout, cost, temperature, via="sync", stop_reason=stop,
                            max_tokens=getattr(provider, "max_tokens", None))
            out.write(json.dumps(row) + "\n")
            state["written"] += 1
            progress()

    try:
        await asyncio.gather(*(one(t) for t in todo))
    finally:
        out.close()
        errlog.close()
    progress(force=True)
    if state["api_failed"]:
        print(f"  {state['api_failed']} trials hit persistent API errors (see {err_path}); rerun to retry them")
    if budget.exhausted:
        print(f"  STOPPED: --max-spend ${budget.max_spend:.2f} reached. "
              f"{state['skipped_budget']} trials left pending; rerun (with a higher cap) to resume.")
    if state["fatal"]:
        raise FatalAPIError(f"{model_spec}: {state['fatal']}")
    return state
