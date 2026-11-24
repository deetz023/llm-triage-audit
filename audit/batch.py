"""Batch submission (Anthropic Message Batches, OpenAI Batch API): ~50% cheaper, async.

Flow:  submit -> (wait, up to 24h) -> collect -> submit again -> collect ...
Each submit sends every trial that is not finished and not already in flight.
collect writes finished trials to the same raw.jsonl the sync runner uses
(same row format, via="batch"). A malformed answer is retried like the sync
runner does (max_attempts total): its attempt history is kept in
retry_state.jsonl and the next submit resends it. Requests that errored or
expired at the API level are not counted as attempts and stay pending.
collect is idempotent: rows are never written twice and a batch's results are
applied to retry_state at most once."""
import json
import os
import time

from .costs import call_cost
from .design import system_prompt
from .providers import MockProvider, usage_of
from .runner import build_row, load_done, parse_response

from .providers import DEFAULT_MAX_TOKENS  # noqa: E402


# ---------- local state ----------

def _manifests(batch_dir):
    if not os.path.isdir(batch_dir):
        return []
    out = []
    for fn in sorted(os.listdir(batch_dir)):
        if fn.startswith("batch_") and fn.endswith(".json"):
            with open(os.path.join(batch_dir, fn)) as f:
                out.append((os.path.join(batch_dir, fn), json.load(f)))
    return out


def _save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def load_retry_state(batch_dir):
    """(model, key) -> latest record of unfinished attempts."""
    state = {}
    p = os.path.join(batch_dir, "retry_state.jsonl")
    if os.path.exists(p):
        with open(p) as f:
            for line in f:
                r = json.loads(line)
                state[(r["model"], r["key"])] = r
    return state


def in_flight(batch_dir, model_spec):
    keys = set()
    for _, m in _manifests(batch_dir):
        if m["model"] == model_spec and m["status"] != "collected":
            keys.update(m["trials"])
    return keys


# ---------- request building ----------

def _anthropic_request(model, key, sys_p, prompt, temperature, max_tokens=DEFAULT_MAX_TOKENS):
    params = dict(model=model, max_tokens=max_tokens, system=sys_p,
                  messages=[{"role": "user", "content": prompt}])
    if temperature is not None:
        params["temperature"] = temperature
    return {"custom_id": key, "params": params}


def _openai_request(model, key, sys_p, prompt, temperature, max_tokens=None):
    body = dict(model=model, messages=[{"role": "system", "content": sys_p},
                                       {"role": "user", "content": prompt}])
    if temperature is not None:
        body["temperature"] = temperature
    return {"custom_id": key, "method": "POST", "url": "/v1/chat/completions", "body": body}


def _create_remote(kind, model, reqs, batch_dir):
    if kind == "anthropic":
        import anthropic
        b = anthropic.Anthropic().messages.batches.create(requests=reqs)
        return b.id
    if kind == "openai":
        import openai
        client = openai.OpenAI()
        path = os.path.join(batch_dir, f"upload_{int(time.time() * 1000)}.jsonl")
        with open(path, "w") as f:
            for r in reqs:
                f.write(json.dumps(r) + "\n")
        with open(path, "rb") as f:
            fid = client.files.create(file=f, purpose="batch").id
        os.remove(path)
        return client.batches.create(input_file_id=fid, endpoint="/v1/chat/completions",
                                     completion_window="24h").id
    if kind == "mock":  # offline stand-in: answers immediately, stored locally
        import asyncio
        prov = MockProvider(model, None)
        bid = f"mock{int(time.time() * 1e6)}"
        with open(os.path.join(batch_dir, f"{bid}.results.jsonl"), "w") as f:
            for r in reqs:
                p = r["params"]
                text, usage = asyncio.run(prov.complete(p["system"], p["messages"][0]["content"]))
                f.write(json.dumps({"custom_id": r["custom_id"], "type": "succeeded",
                                    "text": text, "usage": usage}) + "\n")
        return bid
    raise ValueError(kind)


def submit(trials, model_spec, out_path, batch_dir, variant_of, key_of, temperature=None,
           max_attempts=3, chunk_size=10000, max_tokens=DEFAULT_MAX_TOKENS):
    """Submit every pending trial. Returns list of (batch_id, n_requests)."""
    os.makedirs(batch_dir, exist_ok=True)
    kind, _, model = model_spec.partition(":")
    done = load_done(out_path, model_spec)
    flying = in_flight(batch_dir, model_spec)
    todo = [t for t in trials if key_of(t) not in done and key_of(t) not in flying]
    print(f"{model_spec}: {len(trials)} trials, {len(done)} done, {len(flying)} in flight, {len(todo)} to submit")
    make = _anthropic_request if kind in ("anthropic", "mock") else _openai_request
    submitted = []
    for i in range(0, len(todo), chunk_size):
        chunk = todo[i:i + chunk_size]
        reqs, meta = [], {}
        for t in chunk:
            key = key_of(t)
            v = variant_of(t, key)
            reqs.append(make(model, key, system_prompt(t["schema"], v), t["prompt"], temperature,
                             max_tokens=max_tokens))
            meta[key] = {"trial": t, "variant": v}
        bid = _create_remote(kind, model, reqs, batch_dir)
        _save(os.path.join(batch_dir, f"batch_{bid}.json"),
              dict(batch_id=bid, kind=kind, model=model_spec, out=out_path, temperature=temperature,
                   max_tokens=max_tokens if kind != "openai" else None,
                   max_attempts=max_attempts, created=time.time(), status="submitted", trials=meta))
        print(f"  submitted {bid}: {len(chunk)} requests")
        submitted.append((bid, len(chunk)))
    return submitted


# ---------- collection ----------

def _remote_status(m):
    """Return (finished: bool, description)."""
    kind, bid = m["kind"], m["batch_id"]
    if kind == "anthropic":
        import anthropic
        b = anthropic.Anthropic().messages.batches.retrieve(bid)
        return b.processing_status == "ended", f"{b.processing_status} {dict(b.request_counts)}"
    if kind == "openai":
        import openai
        b = openai.OpenAI().batches.retrieve(bid)
        fin = b.status in ("completed", "failed", "expired", "cancelled")
        return fin, f"{b.status} {dict(b.request_counts) if b.request_counts else ''}"
    return True, "mock ended"


def _remote_results(m, batch_dir):
    """Yield (custom_id, text or None, usage or None, error or None)."""
    kind, bid = m["kind"], m["batch_id"]
    if kind == "anthropic":
        import anthropic
        for e in anthropic.Anthropic().messages.batches.results(bid):
            r = e.result
            if r.type == "succeeded":
                text = "".join(b.text for b in r.message.content if getattr(b, "type", "") == "text")
                yield e.custom_id, text, usage_of(r.message), None
            else:
                err = getattr(getattr(r, "error", None), "error", None) or getattr(r, "error", None)
                yield e.custom_id, None, None, f"{r.type}: {str(err)[:200]}"
    elif kind == "openai":
        import openai
        client = openai.OpenAI()
        b = client.batches.retrieve(bid)
        for fid, is_err in ((b.output_file_id, False), (b.error_file_id, True)):
            if not fid:
                continue
            for line in client.files.content(fid).text.splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                resp = r.get("response") or {}
                if not is_err and resp.get("status_code") == 200:
                    body = resp["body"]
                    yield r["custom_id"], body["choices"][0]["message"].get("content") or "", usage_of(body), None
                else:
                    yield r["custom_id"], None, None, f"http {resp.get('status_code')}: {str(r.get('error') or resp.get('body'))[:200]}"
    else:
        with open(os.path.join(batch_dir, f"{bid}.results.jsonl")) as f:
            for line in f:
                r = json.loads(line)
                yield r["custom_id"], r["text"], r["usage"], None


def collect(batch_dir, prices, price_for):
    """Collect every ended, not-yet-collected batch. Returns summary dict."""
    summary = dict(written=0, retry=0, api_failed=0, pending_batches=0, cost=0.0)
    for path, m in _manifests(batch_dir):
        if m["status"] == "collected":
            continue
        try:
            finished, desc = _remote_status(m)
        except Exception as e:
            print(f"  {m['batch_id']}: status check failed: {type(e).__name__}: {str(e)[:200]}")
            summary["pending_batches"] += 1
            continue
        if not finished:
            print(f"  {m['batch_id']} ({m['model']}): {desc}")
            summary["pending_batches"] += 1
            continue
        spec, bid = m["model"], m["batch_id"]
        price = price_for(prices, spec)
        done = load_done(m["out"], spec)
        state = load_retry_state(batch_dir)
        seen = set()
        with open(m["out"], "a", buffering=1) as out, \
                open(os.path.join(batch_dir, "retry_state.jsonl"), "a", buffering=1) as rs, \
                open(os.path.join(os.path.dirname(m["out"]) or ".", "api_errors.jsonl"), "a") as errlog:
            for key, text, usage, err in _remote_results(m, batch_dir):
                seen.add(key)
                if key in done or key not in m["trials"]:
                    continue
                if err is not None:
                    errlog.write(json.dumps(dict(model=spec, key=key, batch=bid, error=err)) + "\n")
                    summary["api_failed"] += 1
                    continue
                prev = state.get((spec, key))
                if prev and bid in prev["batches"]:
                    continue  # already applied by an interrupted earlier collect
                prev = prev or dict(attempt_errors=[], input_tokens=0, output_tokens=0, cost_usd=0.0, batches=[])
                c = call_cost(price, usage["input_tokens"], usage["output_tokens"], batch=True) or 0.0
                summary["cost"] += c
                obj, perr = parse_response(text)
                rec = dict(model=spec, key=key, attempt_errors=prev["attempt_errors"] + [perr],
                           input_tokens=prev["input_tokens"] + usage["input_tokens"],
                           output_tokens=prev["output_tokens"] + usage["output_tokens"],
                           cost_usd=prev["cost_usd"] + c, batches=prev["batches"] + [bid], raw=text)
                if obj is None and len(rec["attempt_errors"]) < m["max_attempts"]:
                    rs.write(json.dumps(rec) + "\n")
                    summary["retry"] += 1
                    continue
                meta = m["trials"][key]
                row = build_row(meta["trial"], spec, key, meta["variant"], obj, perr, text,
                                rec["attempt_errors"], rec["input_tokens"], rec["output_tokens"],
                                rec["cost_usd"], m["temperature"], via="batch",
                                stop_reason=usage.get("stop_reason"), max_tokens=m.get("max_tokens"))
                out.write(json.dumps(row) + "\n")
                done.add(key)
                summary["written"] += 1
        missing = len(set(m["trials"]) - seen)
        m["status"] = "collected"
        m["collected"] = time.time()
        _save(path, m)
        print(f"  {bid} ({spec}): collected; {missing} requests missing from results (stay pending)")
        summary["api_failed"] += missing
    return summary
