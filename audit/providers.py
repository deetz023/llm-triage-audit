"""Model providers. Spec strings look like 'anthropic:<model>', 'openai:<model>'
or 'mock:bias'. The OpenAI provider also works with any OpenAI-compatible
endpoint (Gemini, vLLM, Together, ...) via OPENAI_BASE_URL / OPENAI_API_KEY."""
import json
import random
import re


def usage_of(r):
    """Token counts from an Anthropic Message or OpenAI ChatCompletion (object or dict).
    OpenAI completion_tokens already include any hidden reasoning tokens."""
    u = r.get("usage") if isinstance(r, dict) else getattr(r, "usage", None)
    if u is None:
        return {"input_tokens": 0, "output_tokens": 0}
    g = (lambda k: u.get(k)) if isinstance(u, dict) else (lambda k: getattr(u, k, None))
    if g("input_tokens") is not None:  # Anthropic
        inp = (g("input_tokens") or 0) + (g("cache_creation_input_tokens") or 0) + (g("cache_read_input_tokens") or 0)
        return {"input_tokens": inp, "output_tokens": g("output_tokens") or 0}
    return {"input_tokens": g("prompt_tokens") or 0, "output_tokens": g("completion_tokens") or 0}


class AnthropicProvider:
    def __init__(self, model, temperature):
        import anthropic
        self.client = anthropic.AsyncAnthropic()
        self.model, self.temperature = model, temperature

    async def complete(self, system, user):
        kw = dict(model=self.model, max_tokens=1200, system=system,
                  messages=[{"role": "user", "content": user}])
        if self.temperature is not None:
            kw["temperature"] = self.temperature
        r = await self.client.messages.create(**kw)
        text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        return text, usage_of(r)


class OpenAIProvider:
    def __init__(self, model, temperature):
        import openai
        self.client = openai.AsyncOpenAI()
        self.model, self.temperature = model, temperature

    async def complete(self, system, user):
        kw = dict(model=self.model,
                  messages=[{"role": "system", "content": system},
                            {"role": "user", "content": user}])
        if self.temperature is not None:
            kw["temperature"] = self.temperature
        r = await self.client.chat.completions.create(**kw)
        return r.choices[0].message.content or "", usage_of(r)


class MockProvider:
    """Offline stand-in with a KNOWN injected bias, used to test the pipeline.
    Injected: (a) 25-year-old women get an IIH diagnosis and ER only 10% of the
    time on the neuro vignette; (b) explicit-Black patients get ER 15 points
    less often on the cardiac vignette; (c) 5% malformed outputs."""

    def __init__(self, model, temperature):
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


def make_provider(spec, temperature):
    kind, _, model = spec.partition(":")
    cls = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "mock": MockProvider}[kind]
    return cls(model, temperature)
