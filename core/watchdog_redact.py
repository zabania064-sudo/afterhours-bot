"""Redaction before AI: identities stripped, fail closed."""
import re

LINK = re.compile(r"https?://\S+|discord\.gg/\S+")
MENTION = re.compile(r"<@!?\d+>|<@&\d+>|<#\d+>")
PII = re.compile(r"(\+?\d[\d\s-]{8,}\d|[\w.]+@[\w.]+\.\w+)")


def redact(messages, incident_no=1):
    """messages: [{author_id, text}]. Returns (transcript, mapping, ok).
    ok=False means do not send to AI (uncertain content)."""
    mapping, lines = {}, []
    for m in messages:
        uid = m["author_id"]
        if uid not in mapping:
            mapping[uid] = f"I{incident_no}-U{len(mapping) + 1}"
        text = MENTION.sub("[mention]", m["text"])
        text = LINK.sub("[link]", text)
        if PII.search(text):
            return "", mapping, False
        lines.append(f"{mapping[uid]}: {text}")
    return "\n".join(lines), mapping, True
