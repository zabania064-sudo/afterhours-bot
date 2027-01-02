"""Double-stack translation: Google free endpoint + MyMemory fallback.

Grimm's call 2026-12-21 (Theo's feature request): no API keys, no cards.
Primary is the translate.google.com web endpoint (unofficial, auto-detect,
tested live); fallback is MyMemory's human translation memory (documented
free tier, 50k chars/day when a contact email is configured). Either engine
failing falls through to the next; a circuit breaker benches a dead engine
for 5 minutes so users never wait through it twice.

Failure shapes observed live and handled here:
- MyMemory returns quota warnings as HTTP 200 translatedText. That text is
  a failure, never a translation, and must never reach a member.
- Google auto-detect into Tagalog can return the input unchanged.
  Unchanged output counts as engine failure and falls through.
"""
import asyncio
import hashlib
import os
import re
import sqlite3
import time
from collections import OrderedDict
from pathlib import Path

import aiohttp

from core.config import CONFIG

MAX_CHARS = 500
CACHE_SIZE = 512
BREAKER_FAILS = 3
BREAKER_SECONDS = 300
TIMEOUT = aiohttp.ClientTimeout(total=6)

_MENTION = re.compile(r"<@[!&]?\d+>|<#\d+>|@everyone|@here")
_URL = re.compile(r"https?://\S+")

_cache: "OrderedDict[tuple[str, str], tuple[str, str, str]]" = OrderedDict()
_breaker: dict[str, dict] = {}
_ai_calls: list[float] = []  # rolling hour, AI engines only
AI_MAX_PER_HOUR = 60

# Persistent translation memory (Grimm 2026-12-21): every successful
# translation is stored once, bot-wide, so repeat phrases never touch an
# engine again, across restarts. Separate file from economy.db so cache
# writes never contend with money mutations.
_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "translations.db"
_db: sqlite3.Connection | None = None


def _connect() -> sqlite3.Connection:
    global _db
    if _db is None:
        _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _db = sqlite3.connect(_DB_PATH, check_same_thread=False)
        _db.execute("PRAGMA journal_mode=WAL")
        _db.execute(
            "CREATE TABLE IF NOT EXISTS translations ("
            " key TEXT PRIMARY KEY, source TEXT, target TEXT,"
            " output TEXT, detected TEXT, engine TEXT,"
            " hits INTEGER DEFAULT 0, created_at REAL)")
        _db.commit()
    return _db


def _normalize(clean: str) -> str:
    """Lookup form: lowercase, punctuation dropped, spaces collapsed.
    'Kumusta ka?!' and 'kumusta ka' share one database entry. The stored
    translation itself is untouched; original punctuation is reapplied
    to the output at serve time (Grimm 2026-12-21)."""
    text = re.sub(r"[^\w\s']", " ", clean.lower(), flags=re.UNICODE)
    return " ".join(text.split())


def _key(clean: str, target: str) -> str:
    return hashlib.sha256(
        f"{target}\x00{_normalize(clean)}".encode()).hexdigest()


def _reapply_punctuation(original: str, output: str) -> str:
    """Give the translation the original message's trailing punctuation
    and opening capitalization, so 'Kumusta ka?!' reads back with the
    same energy instead of a flat stored form."""
    trail = re.search(r"([!?.,…]+)\s*$", original)
    out = output.rstrip()
    if trail:
        out = re.sub(r"[!?.,…]+\s*$", "", out).rstrip() + trail.group(1)
    if original[:1].isupper() and out[:1].islower():
        out = out[:1].upper() + out[1:]
    return out


def cached(text: str, target: str = "en"):
    """Cache-only lookup (memory then DB). No engine call. Used by the cog
    to skip the per-member cooldown when no API hit is needed."""
    clean = sanitize(text)
    if not clean:
        return None
    mem_key = (_normalize(clean), target)
    if mem_key in _cache:
        _cache.move_to_end(mem_key)
        out, detected, via = _cache[mem_key]
        return (_reapply_punctuation(clean, out), detected, via)
    try:
        row = _connect().execute(
            "SELECT output, detected, engine FROM translations WHERE key=?",
            (_key(clean, target),)).fetchone()
    except sqlite3.Error:
        return None
    if row:
        result = (row[0], row[1], row[2])
        _cache[mem_key] = result
        result = (_reapply_punctuation(clean, row[0]), row[1], row[2])
        if len(_cache) > CACHE_SIZE:
            _cache.popitem(last=False)
        try:
            _connect().execute(
                "UPDATE translations SET hits=hits+1 WHERE key=?",
                (_key(clean, target),))
            _connect().commit()
        except sqlite3.Error:
            pass
        return result
    return None


def _store(clean: str, target: str, result) -> None:
    out, detected, engine_name = result
    try:
        _connect().execute(
            "INSERT OR REPLACE INTO translations"
            " (key, source, target, output, detected, engine, hits, created_at)"
            " VALUES (?,?,?,?,?,?,0,?)",
            (_key(clean, target), clean, target, out, detected,
             engine_name, time.time()))
        _connect().commit()
    except sqlite3.Error:
        pass


def sanitize(text: str) -> str:
    """Strip mentions and URLs so translation can't become a ping cannon."""
    text = _MENTION.sub("", text)
    text = _URL.sub("", text)
    return " ".join(text.split())[:MAX_CHARS].strip()


def _bench(engine: str) -> bool:
    state = _breaker.get(engine)
    return bool(state and state["until"] > time.monotonic())


def _record(engine: str, ok: bool) -> None:
    state = _breaker.setdefault(engine, {"fails": 0, "until": 0.0})
    if ok:
        state["fails"] = 0
        state["until"] = 0.0
    else:
        state["fails"] += 1
        if state["fails"] >= BREAKER_FAILS:
            state["until"] = time.monotonic() + BREAKER_SECONDS
            state["fails"] = 0


def guess_source(text: str) -> str:
    """Cheap source guess for MyMemory, which cannot auto-detect."""
    if re.search(r"[぀-ヿ]", text):
        return "ja"
    if re.search(r"[가-힣]", text):
        return "ko"
    if re.search(r"[一-鿿]", text):
        return "zh-CN"
    tl_words = {"ang", "ng", "sa", "na", "ako", "ka", "tara", "kumusta",
                "salamat", "gutom", "beh", "bai", "mahal", "oo", "hindi"}
    words = set(re.findall(r"[a-z']+", text.lower()))
    if len(words & tl_words) >= 2:
        return "tl"
    return "en"


async def _google(session: aiohttp.ClientSession, text: str, target: str):
    params = {"client": "gtx", "sl": "auto", "tl": target, "dt": "t", "q": text}
    async with session.get(
        "https://translate.googleapis.com/translate_a/single",
        params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=TIMEOUT,
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"google http {resp.status}")
        data = await resp.json(content_type=None)
    out = "".join(seg[0] for seg in data[0] if seg and seg[0]).strip()
    detected = data[2] if len(data) > 2 and data[2] else "auto"
    return out, detected


async def _mymemory(session: aiohttp.ClientSession, text: str, target: str,
                    source_hint: str | None):
    source = source_hint or guess_source(text)
    if source == target:
        source = "tl" if target == "en" else "en"
    params = {"q": text[:500], "langpair": f"{source}|{target}"}
    email = CONFIG.get("translate_contact_email")
    if email:
        params["de"] = email
    async with session.get(
        "https://api.mymemory.translated.net/get",
        params=params, headers={"User-Agent": "Mozilla/5.0"}, timeout=TIMEOUT,
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"mymemory http {resp.status}")
        data = await resp.json(content_type=None)
    out = (data.get("responseData") or {}).get("translatedText", "").strip()
    if not out or "MYMEMORY WARNING" in out.upper() or "QUERY LENGTH LIMIT" in out.upper():
        raise RuntimeError("mymemory quota/limit")
    return out, source


# --- AI-engine redaction (Grimm, 2027-01-02: highly redacted) ---
# Groq/OpenRouter never see raw member text. PII spans become numbered
# placeholders before the call and are restored locally after, so the
# member still gets a correct translation and the provider gets none
# of the identifiers. Fail closed: if redaction errors, AI engines skip.
_PII_PATTERNS = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),                 # email
    re.compile(r"https?://\S+|discord\.gg/\S+"),            # links/invites
    re.compile(r"<@[!&]?\d+>|<#\d+>"),                       # mentions/channels
    re.compile(r"\b[\w.]{2,}#\d{4}\b"),                    # username#1234
    re.compile(r"@\w{2,}"),                                   # @handles
    re.compile(r"(?:\+?63|0)9\d{9}"),                        # PH mobile
    re.compile(r"\+?\d[\d\s-]{7,}\d"),                    # phone/long digit runs
    re.compile(r"\b\d{7,}\b"),                              # IDs, account numbers
]

def _redact_for_ai(text: str):
    spans = []
    def repl(m):
        spans.append(m.group(0))
        return f"[[{len(spans)}]]"
    out = text
    for pat in _PII_PATTERNS:
        out = pat.sub(repl, out)
    return out, spans

def _restore_from_ai(text: str, spans) -> str:
    for i, original in enumerate(spans, 1):
        text = text.replace(f"[[{i}]]", original)
    return text


async def _groq(session: aiohttp.ClientSession, text: str, target: str):
    """Third engine (2027-01-02, translation down in AHC): Groq, ZDR
    enabled, key already in host env for watchdog. Member-invoked text
    only, mentions/URLs already sanitized. Google unofficial endpoint
    can block datacenter IPs; MyMemory free quota 429s. This is the
    engine that cannot quota-die the same way."""
    key = os.environ.get("GROQ_API_KEY", "")
    if not key:
        raise RuntimeError("groq no key")
    text, _spans = _redact_for_ai(text)
    body = {
        "model": "openai/gpt-oss-120b",
        "messages": [
            {"role": "system", "content":
             "You are a translator. Translate the user text to the "
             f"language code '{target}'. Reply with ONLY the translation, "
             "no quotes, no explanation. Keep slang tone and keep any "
             "[[number]] placeholders exactly as they are. If already in "
             "that language, reply with the text unchanged."},
            {"role": "user", "content": text}],
        "max_tokens": 500, "temperature": 0,
    }
    async with session.post(
        "https://api.groq.com/openai/v1/chat/completions", json=body,
        headers={"Authorization": f"Bearer {key}",
                 "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"},
        timeout=aiohttp.ClientTimeout(total=20),
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"groq http {resp.status}")
        data = await resp.json(content_type=None)
    out = data["choices"][0]["message"]["content"].strip().strip('"')
    if not out:
        raise RuntimeError("groq empty")
    return _restore_from_ai(out, _spans), "auto"


async def _openrouter(session: aiohttp.ClientSession, text: str, target: str):
    """Fourth engine (Grimm, 2027-01-02): OpenRouter free GLM, Decart
    pinned, data_collection deny, ZDR. Same high redaction as Groq:
    placeholders in, restored locally out. Rate limits (429) bench it
    via the circuit breaker like every engine."""
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        raise RuntimeError("openrouter no key")
    text, _spans = _redact_for_ai(text)
    body = {
        "model": "z-ai/glm-5.3:free",
        "messages": [
            {"role": "system", "content":
             "You are a translator. Translate the user text to the "
             f"language code '{target}'. Reply with ONLY the translation, "
             "no quotes, no explanation. Keep slang tone and keep any "
             "[[number]] placeholders exactly as they are. If already in "
             "that language, reply with the text unchanged."},
            {"role": "user", "content": text}],
        "provider": {"order": ["Decart"], "allow_fallbacks": False,
                     "data_collection": "deny", "zdr": True},
        "max_tokens": 500, "temperature": 0,
    }
    async with session.post(
        "https://openrouter.ai/api/v1/chat/completions", json=body,
        headers={"Authorization": f"Bearer {key}"},
        timeout=aiohttp.ClientTimeout(total=25),
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"openrouter http {resp.status}")
        data = await resp.json(content_type=None)
    out = data["choices"][0]["message"]["content"].strip().strip('"')
    if not out:
        raise RuntimeError("openrouter empty")
    return _restore_from_ai(out, _spans), "auto"


async def translate(text: str, target: str = "en"):
    """Returns (translated, detected_source, engine) or None if all fail."""
    clean = sanitize(text)
    if not clean:
        return None
    hit = cached(clean, target)
    if hit is not None:
        return hit
    key = (_normalize(clean), target)

    detected_hint = None
    async with aiohttp.ClientSession(trust_env=True) as session:
        for engine, fn in (("google", _google), ("mymemory", _mymemory), ("groq", _groq), ("openrouter", _openrouter)):
            if _bench(engine):
                continue
            if engine in ("groq", "openrouter"):
                now = time.time()
                _ai_calls[:] = [t for t in _ai_calls if now - t < 3600]
                if len(_ai_calls) >= AI_MAX_PER_HOUR:
                    try:
                        from core.logring import log as _log
                        _log("translate AI cap: 60/hour guardrail, AI engines skipped")
                    except Exception:
                        pass
                    continue
                _ai_calls.append(now)
            try:
                if engine == "mymemory":
                    out, detected = await fn(session, clean, target, detected_hint)
                else:
                    out, detected = await fn(session, clean, target)
                    detected_hint = detected if detected != "auto" else None
                if not out or out.lower() == clean.lower():
                    raise RuntimeError("unchanged output")
            except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError,
                    ValueError, IndexError, KeyError, TypeError) as e:
                _record(engine, False)
                try:
                    from core.logring import log as _log
                    _log(f"translate engine {engine} failed: {e!r}")
                except Exception:
                    pass
                continue
            _record(engine, True)
            result = (sanitize(out) or out, detected, engine)
            # Highly redacted means also at rest: a translation carrying
            # PII (restored placeholders, member-typed numbers) is served
            # once and never written to cache or translations.db.
            if any(pat.search(result[0]) or pat.search(clean)
                   for pat in _PII_PATTERNS):
                return (_reapply_punctuation(clean, result[0]),
                        result[1], result[2])
            _store(clean, target, result)
            _cache[key] = result
            if len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
            return (_reapply_punctuation(clean, result[0]),
                    result[1], result[2])
    return None
