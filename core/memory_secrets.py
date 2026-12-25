"""core/memory_secrets.py — Memory never holds a secret (#554): tokens, passwords, keys, recovery codes, private links.

Decided by code, on every way in. The refusal names the kind and never repeats the value."""
from __future__ import annotations

import re
from typing import Optional

from core.link_preview import has_secret

TOKEN, PASSWORD, KEY, CODE, LINK = "токен", "пароль или пин", "закрытый ключ", "код восстановления", "закрытую ссылку"

_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
# the shapes services give their tokens
_KNOWN = re.compile(
    r"(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|"
    r"AIza[\w-]{30,}|hf_[A-Za-z0-9]{30,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,})|(?<!\d)\d{8,10}:[A-Za-z0-9_-]{30,}")
# a long mix of both cases and digits with nothing around it to explain it; a commit hash (one case) is not that
_RANDOM = re.compile(r"(?<![\w/.+=-])(?=[\w+=-]*[A-Z])(?=[\w+=-]*[a-z])(?=[\w+=-]*\d)[A-Za-z0-9_+=-]{32,}(?![\w/+=-])")
_WORD = r"(?:парол[ья]\w*|password|passwd|pwd|токен\w*|token|api[ _-]?key|apikey|секрет\w*|secret|ключ\w* (?:api|доступа))"
# «пароль: …», «token = …»: the value has a digit or a sign, so «пароль: в менеджере паролей» is a fact, not a password
_ASSIGNED = re.compile(_WORD + r"[^:=\n]{0,30}[:=]\s*(?=\S*[\d!@#$%^&*+?~])\S{4,}", re.I)
# «пароль от почты Qwerty2024»: letters and digits together, eight or more
_NAMED = re.compile(_WORD + r"[^\n]{0,30}?(?<![\w.-])(?=[^\s,;]*\d)(?=[^\s,;]*[A-Za-z])[A-Za-z0-9!@#$%^&*+?~_-]{8,}", re.I)
_PIN = re.compile(r"(?<!\w)(?:пин(?:[- ]?код)?\w{0,3}|pin|cvv|cvc)(?!\w)[^\d\n]{0,20}\d{3,8}(?!\d)", re.I)
_RECOVERY = re.compile(
    r"(?:recovery|backup|резервн\w+|восстановлени\w+)[^\n]{0,20}?(?:code|код\w*)|код\w*[^\n]{0,10}?восстановлени\w+", re.I)
_CODE_VALUE = re.compile(r"(?<![\w-])(?=[A-Za-z0-9-]*\d)[A-Za-z0-9]{4,}(?:-[A-Za-z0-9]{4,})*(?![\w-])")
_URL = re.compile(r"(?:https?://|(?<![\w.])(?:t\.me|telegram\.me)/)\S+", re.I)


class SecretRefused(ValueError):
    def __init__(self, kind: str):
        super().__init__(f"a secret is not written to memory ({kind})")
        self.kind = kind


def find(text: Optional[str]) -> Optional[str]:
    """→ the kind of the secret in the text, or None."""
    text = text or ""
    if _PEM.search(text):
        return KEY
    if _KNOWN.search(text):
        return TOKEN
    for match in _URL.finditer(text):
        url = match.group(0).rstrip(".,;)»\"'")
        url = url if url.lower().startswith("http") else f"https://{url}"
        if has_secret(url) or re.search(r"//(?:t|telegram)\.me/(?:\+|joinchat/)", url, re.I):
            return LINK
    rest = _URL.sub(" ", text)
    if _RANDOM.search(rest):
        return TOKEN
    hit = _RECOVERY.search(rest)
    if hit and _CODE_VALUE.search(rest, hit.end()):
        return CODE
    if _PIN.search(rest) or _ASSIGNED.search(rest) or _NAMED.search(rest):
        return PASSWORD
    return None


def refuse(*texts: Optional[str]) -> None:
    for text in texts:
        kind = find(text)
        if kind:
            raise SecretRefused(kind)


def reply(kind: str) -> str:
    """What the owner is told: the kind, never the value."""
    return f"Не записываю в Память {kind}: секреты там не лежат. Положи в менеджер паролей, а сюда можно записать, где он."
