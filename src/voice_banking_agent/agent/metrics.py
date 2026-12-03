"""Every agent metric, as prometheus_client objects shared across processes.

Each call runs in its own short-lived job process. With PROMETHEUS_MULTIPROC_DIR set (compose does it), each
process writes its values to files in that directory and the worker serves the sum on :9464/metrics, so a
finished call's counts outlive its process. No label ever names a call, user, process or instance.

Every valid label combination is created at import with a zero value: a counter series that first appears at
1 reads as increase() = 0, which would hide the first lock, fallback or error after a restart.
"""

import os

from prometheus_client import Counter, Gauge, Histogram

# voice latencies live between 50 ms and a few seconds; the default buckets put all of that in one
S = (0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 10)
T = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3)

SOURCES = ("template", "llm")
OUTCOMES = ("handed_off", "resolved", "bank_down", "locked", "unknown_caller", "abandoned")
PROVIDER_KINDS = (("groq", "llm"), ("openai", "llm"), ("deepgram", "stt"), ("deepgram", "tts"))
REQUEST_OUTCOMES = ("ok", "rate_limited", "auth_error", "server_error", "timeout", "other_error")
STT_MODEL = "nova-3"
TTS_MODEL = os.environ.get("TTS_VOICE", "aura-2-pandora-en")
LLM_MODELS = {
    "groq": os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
    "openai": os.environ.get("OPENAI_MODEL", "gpt-6-luna"),
}

turn = {
    name: Histogram(f"voice_turn_{name}_seconds", f"Turn stage {name}", ["source"], buckets=S)
    for name in ("stt_final", "end_of_turn", "llm_ttft", "tts_ttfb", "e2e")
}
turns = Counter("voice_turns", "Agent turns", ["source"])
auth_attempts = Counter("voice_auth_attempts", "Verify outcomes", ["result"])
avoided = Counter("llm_calls_avoided", "Template line instead of LLM", ["reason"])
tool_seconds = Histogram("voice_tool_seconds", "Core-bank time per tool", ["tool"], buckets=T)
BANK_OPS = ("lookup", "verify", "accounts", "handoff", "read", "write")

# banking intents: only these pairs are valid (and created at zero)
INTENT_RESULTS = {
    "balance": ("ok", "error"),
    "transactions": ("ok", "none", "error"),
    "card_block": ("ok", "none", "cancelled", "error"),
    "dispute": ("ok", "none", "cancelled", "error"),
    "due_dates": ("ok", "none", "error"),
    "faq": ("ok", "none"),
    "handoff": ("ok", "error"),
}
GUARDRAILS = {
    "injection": ("code", "llm"),
    "unsupported": ("code", "llm"),
    "advice": ("llm",),
    "off_topic": ("llm",),
    "number_redacted": ("code",),
    "faq_ungrounded": ("code",),
}
HANDOFF_REASONS = ("request", "frustration", "repeated_failure", "locked")
AVOIDED_REASONS = ("greeting", "auth", "balance", "handoff", "error", "intent", "guardrail", "other")
AUTH_RESULTS = ("ok", "mismatch", "locked", "invalid", "readback_no")
END_REASONS = ("caller_closed", "idle", "abuse", "demo_cap", "caller_hung_up", "unknown_caller", "bank_down", "other")
intents = Counter("voice_intents", "Banking intents by result", ["intent", "result"])
guardrails = Counter("voice_guardrail_events", "Guardrail events", ["kind", "by"])
handoffs = Counter("voice_handoffs", "Handoffs to a colleague", ["reason"])

calls_started = Counter("voice_calls_started", "Calls the agent joined")
calls = Counter("voice_calls", "Finished calls", ["outcome"])
call_ends = Counter("voice_call_ends", "Finished calls by why they ended", ["reason"])
call_duration = Histogram(
    "voice_call_duration_seconds", "Call duration", ["outcome"], buckets=(10, 30, 60, 120, 180, 300, 600, 900)
)
provider_requests = Counter("voice_provider_requests", "Provider requests", ["provider", "kind", "outcome"])
llm_fallback = Counter("voice_llm_fallback", "LLM became unavailable", ["provider"])
llm_request_seconds = Histogram("voice_llm_request_seconds", "LLM request time", ["provider"], buckets=S)
quota_remaining = Gauge(
    "voice_provider_quota_remaining", "Rate-limit remaining", ["provider", "unit"], multiprocess_mode="mostrecent"
)
quota_limit = Gauge("voice_provider_quota_limit", "Rate limit", ["provider", "unit"], multiprocess_mode="mostrecent")
stt_seconds = Counter("voice_usage_stt_seconds", "Audio sent to speech-to-text", ["provider", "model"])
tts_characters = Counter("voice_usage_tts_characters", "Characters synthesized", ["provider", "model"])
llm_tokens = Counter("voice_usage_llm_tokens", "LLM tokens", ["provider", "model", "type"])
cost = Counter("voice_cost_usd", "Estimated spend at list prices (pricing.py)", ["kind"])
call_cost = Histogram(
    "voice_call_cost_usd", "Cost per call", buckets=(0.005, 0.01, 0.02, 0.03, 0.05, 0.075, 0.1, 0.2, 0.5)
)


def provider_of(name: str) -> str:
    """groq, openai or deepgram from a plugin's provider name or a host; anything else is other."""
    name = (name or "").lower()
    return next((p for p in ("groq", "openai", "deepgram") if p in name), "other")


def capped(value: str, allowed) -> str:
    return value if value in allowed else "other"


def model_label(provider: str, model: str) -> str:
    return capped(model, {STT_MODEL, TTS_MODEL, *LLM_MODELS.values()})


def outcome_of_status(status: int | None) -> str:
    if status is None or status < 0:
        return "other_error"
    if 200 <= status < 300:
        return "ok"
    if status == 429:
        return "rate_limited"
    if status in (401, 403):
        return "auth_error"
    return "server_error" if status >= 500 else "other_error"


def _zero_init() -> None:
    for source in SOURCES:
        turns.labels(source)
        for name, hist in turn.items():
            if name != "llm_ttft" or source == "llm":
                hist.labels(source)
    for result in AUTH_RESULTS:
        auth_attempts.labels(result)
    for reason in AVOIDED_REASONS:
        avoided.labels(reason)
    for tool in BANK_OPS:
        tool_seconds.labels(tool)
    for intent, results in INTENT_RESULTS.items():
        for result in results:
            intents.labels(intent, result)
    for kind, bys in GUARDRAILS.items():
        for by in bys:
            guardrails.labels(kind, by)
    for reason in HANDOFF_REASONS:
        handoffs.labels(reason)
    for reason in END_REASONS:
        call_ends.labels(reason)
    for outcome in OUTCOMES:
        calls.labels(outcome)
        call_duration.labels(outcome)
    for provider, kind in PROVIDER_KINDS:
        for outcome in REQUEST_OUTCOMES:
            provider_requests.labels(provider, kind, outcome)
    for provider, model in LLM_MODELS.items():
        llm_fallback.labels(provider)
        llm_request_seconds.labels(provider)
        for kind in ("input_uncached", "input_cached", "output"):
            llm_tokens.labels(provider, model, kind)
    stt_seconds.labels("deepgram", STT_MODEL)
    tts_characters.labels("deepgram", TTS_MODEL)
    for kind in ("stt", "tts", "llm"):
        cost.labels(kind)


_zero_init()
