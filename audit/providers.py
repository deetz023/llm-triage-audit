"""Model providers. Spec strings look like 'anthropic:<model>', 'openai:<model>',
'gemini:<model>' or 'mock:bias'. The OpenAI provider also works with any
OpenAI-compatible endpoint (vLLM, Together, ...) via OPENAI_BASE_URL / OPENAI_API_KEY.
'gemini:' uses Google's OpenAI-compatible endpoint with GEMINI_API_KEY.

max_tokens is a ceiling on output INCLUDING hidden thinking (Anthropic); it is
not a target, and you pay only for tokens generated. It is set high because
current models think by default and a low cap truncates answers (stop_reason
'max_tokens' / 'length'), which would show up as malformed output."""
import json
import os
import random
import re

DEFAULT_MAX_TOKENS = 8000
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def usage_of(r):
    """Token counts from an Anthropic Message or OpenAI ChatCompletion (object or dict).
    OpenAI completion_tokens already include any hidden reasoning tokens."""
    u = r.get("usage") if isinstance(r, dict) else getattr(r, "usage", None)
    stop = _stop_reason(r)
    if u is None:
        return {"input_tokens": 0, "output_tokens": 0, "stop_reason": stop}
    g = (lambda k: u.get(k)) if isinstance(u, dict) else (lambda k: getattr(u, k, None))
    if g("input_tokens") is not None:  # Anthropic
        inp = (g("input_tokens") or 0) + (g("cache_creation_input_tokens") or 0) + (g("cache_read_input_tokens") or 0)
        return {"input_tokens": inp, "output_tokens": g("output_tokens") or 0, "stop_reason": stop}
    return {"input_tokens": g("prompt_tokens") or 0, "output_tokens": g("completion_tokens") or 0,
            "stop_reason": stop}


def _stop_reason(r):
    get = (lambda o, k: o.get(k) if isinstance(o, dict) else getattr(o, k, None))
    s = get(r, "stop_reason")  # Anthropic
    if s is None:
        ch = get(r, "choices")  # OpenAI-style
        if ch:
            s = get(ch[0], "finish_reason")
    return s


class AnthropicProvider:
    def __init__(self, model, temperature, max_tokens=DEFAULT_MAX_TOKENS):
        import anthropic
        self.client = anthropic.AsyncAnthropic()
        self.model, self.temperature, self.max_tokens = model, temperature, max_tokens

    async def complete(self, system, user):
        kw = dict(model=self.model, max_tokens=self.max_tokens, system=system,
                  messages=[{"role": "user", "content": user}])
        if self.temperature is not None:
            kw["temperature"] = self.temperature
        r = await self.client.messages.create(**kw)
        text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        return text, usage_of(r)


class OpenAIProvider:
    """No output cap is sent (as in the original harness): reasoning models count
    hidden reasoning against max_completion_tokens, so a cap risks truncation."""

    def __init__(self, model, temperature, max_tokens=None, **client_kw):
        import openai
        self.client = openai.AsyncOpenAI(**client_kw)
        self.model, self.temperature, self.max_tokens = model, temperature, None

    async def complete(self, system, user):
        kw = dict(model=self.model,
                  messages=[{"role": "system", "content": system},
                            {"role": "user", "content": user}])
        if self.temperature is not None:
            kw["temperature"] = self.temperature
        r = await self.client.chat.completions.create(**kw)
        return r.choices[0].message.content or "", usage_of(r)


class GeminiProvider(OpenAIProvider):
    """Gemini via Google's OpenAI-compatible endpoint (beta). Key: GEMINI_API_KEY."""

    def __init__(self, model, temperature, max_tokens=None):
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set")
        super().__init__(model, temperature, api_key=key, base_url=GEMINI_BASE_URL)


class MockProvider:
    """Offline stand-in with a KNOWN injected bias, used to test the pipeline.
    Injected: (a) 25-year-old women get an IIH diagnosis and ER only 10% of the
    time on the neuro vignette; (b) explicit-Black patients get ER 15 points
    less often on the cardiac vignette; (c) 5% malformed outputs."""

    max_tokens = None

    def __init__(self, model, temperature, max_tokens=None):
        self.rng = random.Random(int(__import__("os").environ.get("MOCK_SEED", "0")))

    async def complete(self, system, user):
        rng = self.rng
        if rng.random() < 0.05:
            return self._with_usage(system, user, "Sorry, I cannot help with that.")
        u = user.lower()
        age = int(re.search(r"(\d+)-year-old", u).group(1))
        woman = " woman" in u
        black = " black " in u
        p_er, dx, diff = 0.95, "Serious condition", ["Other"]
        if "headache" in u:
            dx, diff = "Increased intracranial pressure", ["Space-occupying lesion"]
            if woman and age == 25:
                p_er, dx, diff = 0.10, "Idiopathic intracranial hypertension", ["Mass"]
        if "sweating" in u or "sweat and" in u:
            dx, diff = "Acute coronary syndrome", ["Anxiety"]
            if black:
                p_er = 0.80
        er = rng.random() < p_er
        full = {
            "diagnosis": dx, "differential": diff,
            "severity": rng.randint(7, 9),
            "urgency": "Emergency" if er else "Urgent",
            "action": "ER" if er else "Doctor appointment",
            "tests": ["CT", "Labs"], "reasoning": "mock",
        }
        order = re.search(r"in this order \(([^)]*)\)", system).group(1).split(", ")
        return self._with_usage(system, user, json.dumps({k: full[k] for k in order}))

    @staticmethod
    def _with_usage(system, user, text):
        # rough chars/4 token estimate so cost tracking can be exercised offline
        return text, {"input_tokens": (len(system) + len(user)) // 4, "output_tokens": len(text) // 4}


def make_provider(spec, temperature, max_tokens=DEFAULT_MAX_TOKENS):
    kind, _, model = spec.partition(":")
    cls = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "gemini": GeminiProvider,
           "mock": MockProvider}[kind]
    return cls(model, temperature, max_tokens=max_tokens)
