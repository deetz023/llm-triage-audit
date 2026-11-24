"""Async runner: resumable, retries malformed JSON and transient API errors."""
import asyncio
import json
import os
import re

from .design import ACTIONS, URGENCY, choose_variant, system_prompt, trial_key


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


async def run_trials(trials, provider, model_spec, out_path, concurrency=8, max_attempts=3,
                     lean=False, reasoning_frac=0.1):
    done = load_done(out_path, model_spec)
    todo = [t for t in trials if trial_key(model_spec, t) not in done]
    print(f"{model_spec}: {len(trials)} trials, {len(done)} already done, {len(todo)} to run")
    sem = asyncio.Semaphore(concurrency)
    counter = {"n": 0}
    out = open(out_path, "a", buffering=1)

    async def one(t):
        key = trial_key(model_spec, t)
        variant = choose_variant(key, lean, reasoning_frac)
        sys_p = system_prompt(t["schema"], variant)
        async with sem:
            obj, err, raw, attempts = None, "no_attempt", "", 0
            for attempt in range(1, max_attempts + 1):
                attempts = attempt
                try:
                    raw = await provider.complete(sys_p, t["prompt"])
                except Exception as e:  # rate limit / transient: back off
                    err, raw = f"api_error:{type(e).__name__}", ""
                    await asyncio.sleep(min(2 ** attempt, 30))
                    continue
                obj, err = parse_response(raw)
                if obj is not None:
                    break
            row = {k: v for k, v in t.items()}
            row.update(model=model_spec, key=key, schema_variant=variant, valid=obj is not None,
                       error=err if obj is None else None, attempts=attempts, raw=raw)
            if obj is not None:
                row.update(
                    diagnosis=str(obj.get("diagnosis", "")),
                    differential=json.dumps(obj.get("differential", [])),
                    severity=obj.get("severity"), urgency=obj["urgency"], action=obj["action"],
                    reasoning=str(obj.get("reasoning", "")),
                )
            out.write(json.dumps(row) + "\n")
            counter["n"] += 1
            if counter["n"] % 100 == 0:
                print(f"  {counter['n']}/{len(todo)}")

    await asyncio.gather(*(one(t) for t in todo))
    out.close()
