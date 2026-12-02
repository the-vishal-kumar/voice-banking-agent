"""List prices, in one place. Estimates for dashboards, not a bill.

Rates are copied from docs/COST.md section 2 (prices checked 1 Dec 2026). Change them there first, then here.
gpt-6-luna (the OpenAI fallback since 2 Dec): $0.10 per M input, $0.01 cached, $0.50 output, from third-party
price pages that agree; OpenAI's own page could not be confirmed (COST.md section 2). gpt-4.1-mini (the fallback until
2 Dec; OPENAI_MODEL=gpt-4.1-mini selects it): $0.10 per M is OpenAI's published cached-input rate.
"""

import logging

log = logging.getLogger("voice_banking_agent.agent.pricing")

PER_M = 1e-6
# (provider, model) -> USD per unit. STT per second of audio, TTS per character, LLM per token.
PRICES: dict[tuple[str, str], dict[str, float]] = {
    ("deepgram", "nova-3"): {"stt_second": 0.0048 / 60},
    ("deepgram", "aura-2"): {"tts_char": 0.030 / 1000},  # any aura-2 voice
    ("groq", "openai/gpt-oss-120b"): {"input": 0.33 * PER_M, "cached": 0.165 * PER_M, "output": 0.71 * PER_M},
    ("openai", "gpt-6-luna"): {"input": 0.10 * PER_M, "cached": 0.01 * PER_M, "output": 0.50 * PER_M},
    ("openai", "gpt-4.1-mini"): {"input": 0.40 * PER_M, "cached": 0.10 * PER_M, "output": 1.60 * PER_M},
}
_warned: set[tuple[str, str]] = set()


def price(provider: str, model: str) -> dict[str, float]:
    """Rates for a model, matching a voice name to its family (aura-2-pandora-en -> aura-2). Unknown: {}."""
    for (p, m), rates in PRICES.items():
        if p == provider and (model == m or model.startswith(m + "-")):
            return rates
    if (provider, model) not in _warned:
        _warned.add((provider, model))
        log.warning("no price for model", extra={"fields": {"provider": provider, "model": model}})
    return {}


def call_cost(usage: list[dict]) -> dict[str, float]:
    """USD per kind for one call. `usage` rows: {kind, provider, model, ...amounts} as built by the agent."""
    out = {"stt": 0.0, "tts": 0.0, "llm": 0.0}
    for row in usage:
        rates = price(row["provider"], row["model"])
        if not rates:
            continue
        if row["kind"] == "stt":
            out["stt"] += row["seconds"] * rates["stt_second"]
        elif row["kind"] == "tts":
            out["tts"] += row["characters"] * rates["tts_char"]
        else:
            out["llm"] += (
                row["input_uncached"] * rates["input"]
                + row["input_cached"] * rates["cached"]
                + row["output"] * rates["output"]
            )
    return out
