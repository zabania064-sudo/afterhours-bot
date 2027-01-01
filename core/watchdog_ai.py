"""Layer 2: redacted AI verdict via OpenRouter. GLM-5.3 free, Decart pinned,
fallbacks off, data_collection deny. Fail closed: any error -> None."""
import json
import os
import time
import urllib.request

MODEL = "z-ai/glm-5.3:free"
GROQ_MODEL = "openai/gpt-oss-120b"
PROMPT = (
    "You judge a redacted Discord argument transcript. Identities are labels "
    "like I1-U1. Reply JSON only: {\"score\": 0-10, \"verdict\": "
    "\"fight|heated|joke|vent|threat\", \"mutual\": bool, "
    "\"escalated_by\": \"I1-U1\", \"flagged\": [\"exact sentences\"], "
    "\"category\": \"argument|doxxing|directed-hate|scam|none\", "
    "\"translated\": \"English translation if not English, else empty\", "
    "\"reason\": \"one line\"}. Messages may be Tagalog, Bisaya, or "
    "other languages: translate mentally first, then judge. A disclosure "
    "of someone's address, school, number, or identity in ANY language "
    "is category doxxing. Joke/roast with mutual laughter scores low."
)


def _parse(text):
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def _groq(transcript, heat, signals):
    """Primary: Groq free tier, ZDR enabled in console Data Controls
    (Grimm, 2027-01-01). No retention, no training by contract."""
    key = os.environ.get("GROQ_API_KEY", "")
    if not key:
        return None
    body = json.dumps({
        "model": GROQ_MODEL,
        "messages": [{"role": "system", "content": PROMPT},
                     {"role": "user", "content":
                      f"Heat {heat:.0f}. Signals: {', '.join(signals)}\n\n{transcript}"}],
        "max_tokens": 500, "temperature": 0,
    }).encode()
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"})
    with urllib.request.urlopen(req, timeout=45) as r:
        data = json.loads(r.read())
    return _parse(data["choices"][0]["message"]["content"])


_calls = []          # timestamps, rolling hour
_cache = {}          # transcript hash -> (verdict, ts)
MAX_PER_HOUR = 60
CACHE_TTL = 600


def verdict(transcript, heat, signals):
    """Guardrails (Grimm, 2027-01-01): never flood the AI providers.
    Rolling cap 60 calls/hour, 10-minute verdict cache on identical
    transcripts, Groq primary, OpenRouter secondary fallback,
    software-only when capped or both providers fail."""
    if not transcript:
        return None
    import hashlib
    key_hash = hashlib.sha256(transcript.encode()).hexdigest()
    hit = _cache.get(key_hash)
    if hit and time.time() - hit[1] < CACHE_TTL:
        return hit[0]
    now = time.time()
    _calls[:] = [t for t in _calls if now - t < 3600]
    if len(_calls) >= MAX_PER_HOUR:
        from core.logring import log as _log; _log("AI verdict capped: 60/hour guardrail, software-only")
        return None
    _calls.append(now)
    try:
        v = _groq(transcript, heat, signals)
        if v:
            _cache[key_hash] = (v, time.time())
            return v
    except Exception as e:
        from core.logring import log as _log; _log(f"Groq verdict failed, trying OpenRouter: {e!r}")
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        return None
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "system", "content": PROMPT},
                     {"role": "user", "content":
                      f"Heat {heat:.0f}. Signals: {', '.join(signals)}\n\n{transcript}"}],
        "provider": {"order": ["Decart"], "allow_fallbacks": False,
                     "data_collection": "deny", "zdr": True},
        "max_tokens": 500,
    }).encode()
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=45) as r:
            data = json.loads(r.read())
        text = data["choices"][0]["message"]["content"]
        start, end = text.find("{"), text.rfind("}")
        v = json.loads(text[start:end + 1])
        _cache[key_hash] = (v, time.time())
        return v
    except Exception as e:
        from core.logring import log as _log; _log(f"AI verdict failed, software-only: {e!r}")
        return None
