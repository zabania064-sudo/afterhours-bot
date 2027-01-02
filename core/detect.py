"""Broad argument / doxxing / directed-hate detection. Pure, testable.
Shadow-first: scores and signals only, never punishes.
Categories: argument heat (last-15 window), doxxing (personal data
patterns), directed hate (targeted slurs/dehumanization/harassment).
Laughter context recorded, zero weight, never lowers score alone."""
import re
import time as _time

INSULT = re.compile(r"\b(idiot|stupid|dumb|moron|loser|trash|pathetic|"
    r"worthless|disgusting|freak|clown|bobo|tanga|gago|ulol|putangina|"
    r"punyeta|inutil|walang kwenta|bwisit|hayop ka|demonyo)\b", re.I)
ATTACK = re.compile(r"\b(you|u|ikaw|ka)\b.{0,25}\b(always|never|pathetic|"
    r"worthless|disgusting|useless|nakakainis|nakakasawa|wala kang)\b", re.I)
THREAT = re.compile(r"\b(kill you|hurt you|find you|beat you|stab|shoot you|"
    r"papatayin|sasaktan kita|alam ko bahay|abangan kita|patayin kita)\b", re.I)
PROFANITY_DIRECTED = re.compile(
    r"\b(fuck you|fuck off|shit head|bitch|asshole|tangina mo|putangina mo|"
    r"gago ka|tanga ka|ulol ka)\b", re.I)
LAUGH = re.compile(r"\b(haha+|lol|lmao|jk|charot|char|eme)\b|😂|🤣", re.I)

# Directed hate: dehumanization, exclusion, targeted harassment shapes.
# Deliberately pattern-based, no slur list copied wholesale; servers
# extend via rules. Signals name the shape, never quote slurs back.
HATE = [
    (r"\b(people like you|your kind|those people)\b.{0,30}\b(don'?t belong|shouldn'?t exist|aren'?t human|are animals|are trash)\b", 45, "dehumanization"),
    (r"\b(go back to|get out of (here|this server|country))\b", 35, "exclusion"),
    (r"\b(kys|kill yourself|end yourself|magpakamatay ka)\b", 35, "self-harm bait"),
    (r"\b(nobody (likes|wants) you|everyone hates you|walang may gusto sa ?yo)\b", 35, "isolation harassment"),
    (r"\b(you (don'?t|do not) deserve|hindi ka karapat-dapat)\b", 30, "dehumanization"),
    (r"\b(subhuman|inhuman|vermin|parasite|peste ka)\b", 40, "dehumanization"),
]

# Doxxing: personal-data shapes. Detection only; evidence shown to mods
# is redacted by the caller, never echoed in public.
DOXX = [
    (r"\b09\d{9}\b", 55, "PH mobile number"),
    (r"\b\+?63[\s-]?9\d{2}[\s-]?\d{3}[\s-]?\d{4}\b", 55, "PH mobile number"),
    (r"\b\d{3}[- ]\d{3}[- ]\d{4}\b", 45, "phone-shaped number"),
    (r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", 35, "email address"),
    (r"\b(lives? (at|in)|address (is|:)|bahay (niya|nya|nila)|taga[- ])"
     r".{0,40}\b(street|st\.|barangay|brgy|village|subdivision|city)\b", 50, "home address shape"),
    (r"\b(school (is|:)|studies at|nag-aaral sa|pumapasok sa)\b.{0,40}"
     r"\b(school|university|college|high school)\b", 40, "school disclosure"),
    (r"\b(real name is|tunay na pangalan|full name is)\b", 40, "real-name disclosure"),
    (r"\b(ip (address )?is|ip niya|ip nya)\b.{0,20}\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}", 55, "IP address"),
    (r"\b(i('ll| will|m gonna)|gonna|going to|watch me|"
     r"i-?leak ko|ilalabas ko|i-?dox(x)? ko)\b.{0,40}"
     r"\b(dox(x)?|leak|info|address|number)\b", 50, "doxxing threat"),
    (r"\b(dox(x)? (him|her|them|you|ka)|leak (his|her|their|your) "
     r"(info|address|number))\b", 50, "doxxing threat"),
    (r"\b(gcash|maya) (number|no\.?|#)\b.{0,20}09\d{9}", 55, "payment number"),
]

def detect_message(text):
    """Single-message categories. Returns dict category -> (score, signals)."""
    out = {}
    for cat, pats in (("doxxing", DOXX), ("directed-hate", HATE)):
        score, signals = 0, []
        for pat, w, name in pats:
            if re.search(pat, text, re.I):
                score += w
                if name not in signals:
                    signals.append(name)
        if score:
            out[cat] = (min(score, 100), signals)
    return out

def score_window(messages):
    """Argument heat, last-15 window. Per-author cap + position decay
    so profanity-dense banter cannot saturate the scale (Grimm,
    2026-12-31: normal conversation read as heat 100). Escalation
    shape required: recent messages weigh most."""
    signals = []
    recent = messages[-15:]
    # Topic-shift reset (Grimm, 2027-01-02): if the newest 4 messages
    # carry zero signals, the conversation moved on; stale insults
    # earlier in the window no longer count.
    def _has_signal(t):
        return bool(THREAT.search(t) or PROFANITY_DIRECTED.search(t)
                    or INSULT.search(t) or ATTACK.search(t)
                    or detect_message(t))
    if len(recent) >= 5 and not any(_has_signal(m["text"])
                                    for m in recent[-4:]):
        recent = recent[-4:]
        signals.append("topic shift reset")
    authors = [m["author_id"] for m in recent]
    per_author = {}
    n = len(recent)
    now = _time.time()
    for i, m in enumerate(recent):
        text = m["text"]
        decay = 0.35 + 0.65 * (i + 1) / n  # oldest 0.35x, newest 1x
        # Time decay: half-life ~3 min, floor 0.15 (2027-01-02).
        age = now - m.get("ts", now)
        decay *= max(0.15, 0.5 ** (age / 180.0))
        pts = 0.0
        if THREAT.search(text):
            pts += 60; signals.append("threat language")
            per_author[m["author_id"]] = per_author.get(m["author_id"], 0.0) + 30 * decay
        if PROFANITY_DIRECTED.search(text):
            pts += 25; signals.append("directed profanity")
        if INSULT.search(text):
            pts += 18; signals.append("directed insult")
        if ATTACK.search(text):
            pts += 14; signals.append("second-person attack")
        for cat, (sc, sig) in detect_message(text).items():
            pts += sc * 0.6
            signals += [f"{cat}: {x}" for x in sig]
        if text.isupper() and len(text) > 12:
            pts += 6; signals.append("caps shouting")
        per_author[m["author_id"]] = per_author.get(
            m["author_id"], 0.0) + pts * decay
    # Cap each author at 45: one loud member is not a fight.
    heat = sum(min(v, 30.0) for v in per_author.values())
    alt = sum(1 for a, b in zip(authors, authors[1:]) if a != b)
    if alt >= 6 and len(set(authors)) == 2 and heat >= 30:
        heat *= 1.4; signals.append("rapid ping-pong")
    # Pile-on needs hostile content, not reply shape alone
    # (2027-01-02: busy banter read as pile-on).
    hostile = [m for m in recent if m.get("reply_to") and _has_signal(m["text"])]
    targets = [m["reply_to"] for m in hostile]
    if targets and max(targets.count(t) for t in set(targets)) >= 3 \
            and len({m["author_id"] for m in hostile}) >= 3 and heat >= 25:
        heat += 16; signals.append("pile-on")
    # Mutual laughter: context that lowers heat only when at least
    # two distinct authors laugh (one-sided laughter proves nothing).
    laughers = {m["author_id"] for m in recent if LAUGH.search(m["text"])}
    # Reaction context (Grimm, 2027-01-01): laughing reactions count
    # as laughter from the reactor; negative reactions add heat.
    for m in recent:
        for uid, emoji in (m.get("reactions") or {}).items():
            if emoji in ("😂", "🤣", "😭", "💀", "😆"):
                laughers.add(uid)
            elif emoji in ("😡", "🤬", "👎", "😢"):
                heat += 5
                signals.append("negative reaction")
    if len(laughers) >= 2:
        heat *= 0.4
        signals.append("mutual laughter")
    elif laughers:
        signals.append("laughter context (no weight)")
    return max(0.0, min(100.0, heat)), signals

def band(heat):
    if heat >= 85: return "urgent"
    if heat >= 65: return "alert"
    if heat >= 40: return "watch"
    return "calm"

def redact_pii(text):
    """Mask personal-data shapes before evidence reaches mod channel."""
    out = text
    for pat, _w, _n in DOXX:
        out = re.sub(pat, "[redacted]", out, flags=re.I)
    out = re.sub(r"\b09\d{9}\b", "[redacted]", out)
    return out

# --- After Hours server rules as detectors (Grimm pasted rules
# 2026-12-31). Each rule: id, name, patterns, default OFF.
# Enforcement is OPT-IN per rule via /watchdog rules. Shadow alerts
# only until staff enable a rule; action ceiling alert/warn unless
# staff raise it. Rule 3 (minor safety) alerts urgent, never auto.
SERVER_RULES = [
    {"id": "scams", "name": "Rule 4 · Scams and Malicious Activity",
     "patterns": [r"\b(free (nitro|robux|v-?bucks)|claim (your|now)|"
                  r"crypto doubl|send .{0,15}get .{0,15}back|"
                  r"verify your account|login (here|now) to claim)\b",
                  r"\b(dlscord|discordnitro|steamcommunlty|discrod|"
                  r"nitro-?gift|free-?nitro)\b"],
     "score": 70},
    {"id": "private-info", "name": "Rule 5 · Private Information",
     "patterns": [p for p, _w, _n in DOXX], "score": 80},
    {"id": "harassment", "name": "Conduct 1 · Harassment and Provocation",
     "patterns": [INSULT.pattern, ATTACK.pattern,
                  PROFANITY_DIRECTED.pattern, THREAT.pattern],
     "score": 50},
    {"id": "hate", "name": "Conduct 2 · Slurs, Discrimination, and Hate",
     "patterns": [p for p, _w, _n in HATE], "score": 70},
    {"id": "minor-safety", "name": "Conduct 3 · Zero Tolerance: Minor Safety",
     "patterns": [r"\b(how old are you|age\?|asl)\b.{0,40}"
                  r"\b(dm|private|secret|pic|photo)\b",
                  r"\b(send (me )?(a )?(pic|photo|selfie)|"
                  r"don'?t tell (anyone|your parents)|our secret)\b"],
     "score": 90},
    {"id": "self-harm-bait", "name": "Conduct 4 · Self-Harm Threats",
     "patterns": [r"\b(kys|kill yourself|end yourself|"
                  r"magpakamatay ka)\b"], "score": 80},
    {"id": "spam-pings", "name": "Conduct 6 · Pings and Spam",
     "patterns": [], "score": 50},  # velocity/mention counts in cog
    {"id": "disruption", "name": "Rule 2 · Server Disruption",
     "patterns": [], "score": 60},  # flood velocity in cog
]

def check_rules(text, enabled_ids):
    """Returns [(rule_id, name, score)] for enabled rules that match."""
    hits = []
    for rule in SERVER_RULES:
        if rule["id"] not in enabled_ids:
            continue
        for pat in rule["patterns"]:
            if pat and re.search(pat, text, re.I):
                hits.append((rule["id"], rule["name"], rule["score"]))
                break
    return hits
