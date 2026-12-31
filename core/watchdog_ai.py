"""Layer 2: redacted AI verdict via OpenRouter. GLM-5.3 free, Decart pinned,
fallbacks off, data_collection deny. Fail closed: any error -> None."""
import json
import os
import urllib.request

MODEL = "z-ai/glm-5.3:free"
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


def verdict(transcript, heat, signals):
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key or not transcript:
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
        return json.loads(text[start:end + 1])
    except Exception as e:
        print(f"AI verdict failed, software-only: {e!r}", flush=True)
        return None
