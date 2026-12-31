import json
import re

REDACTED = "[redacted]"
_SECRETS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"), REDACTED),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"), REDACTED),
    (re.compile(
        r"\b(sk-[\w-]{20,}|gh[opsur]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|(AKIA|ASIA)[0-9A-Z]{16}"
        r"|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[\w-]{35})"
    ), REDACTED),
    (re.compile(r"\b(Bearer\s+)[\w.~+/=-]{16,}"), rf"\g<1>{REDACTED}"),
    (re.compile(r"\b([a-z][a-z0-9+.-]*://[^/\s:@]*:)[^/\s@]+@", re.IGNORECASE), rf"\g<1>{REDACTED}@"),
    (re.compile(
        r"((?:password|passwd|passphrase|secret|token|api[ _-]?key)[\w]*[\"']?"
        r"(?:\s*[:=]\s*|[^.\n]{0,40}?\bis\s+)[\"'`]?)"
        r"(?=[^\s\"'`]*[\d!@#$%^&*])[^\s\"'`]{5,}[^\s\"'`.,;]",
        re.IGNORECASE,
    ), rf"\g<1>{REDACTED}"),
)


def redact(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def redact_values(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {key: redact_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_values(item) for item in value]
    return value


def redact_field(text: str) -> str:
    try:
        parsed = json.loads(text)
    except ValueError:
        return redact(text)
    if not isinstance(parsed, (dict, list)):
        return redact(text)
    cleaned = redact_values(parsed)
    return text if cleaned == parsed else json.dumps(cleaned)
