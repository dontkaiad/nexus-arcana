"""core/memory_secrets.py — Memory never holds a secret (#554): tokens, passwords, keys, recovery codes, private links.

Decided by code, on every way in. The refusal names the kind and never repeats the value.

Every pattern here must stay linear on any text (a test holds it): no pattern may start inside a word it then reads to the
end, and two runs of spaces never follow each other without `*+`."""
from __future__ import annotations

import re
from bisect import bisect_left
from typing import Optional

TOKEN, PASSWORD, KEY, CODE, LINK = "токен", "пароль или пин", "закрытый ключ", "код восстановления", "закрытую ссылку"

_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
# the shapes services give their tokens
_KNOWN = re.compile(
    r"(?<![A-Za-z0-9])(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|xox[abprs]-[\w-]{10,}|AKIA[0-9A-Z]{16}|"
    r"AIza[\w-]{30,}|hf_[A-Za-z0-9]{30,}|(?<![_-])eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,})|(?<!\d)\d{8,10}:[A-Za-z0-9_-]{30,}|"
    r"(?<![A-Za-z])Bearer\s+[A-Za-z0-9._~+/-]{20,}")
# a long mix of both cases and digits with nothing around it to explain it; a commit hash (one case) is not that
_RANDOM = re.compile(r"(?<![\w/.+=-])(?=[\w+=-]*[A-Z])(?=[\w+=-]*[a-z])(?=[\w+=-]*\d)[A-Za-z0-9_+=-]{32,}(?![\w/+=-])")

# A word that names a password: a value after it on the same line is the password, unless the words between say where it
# is kept. For a token or a secret the words between are stricter: «max tokens: 8000» is not one.
_PASS = r"(?<![а-яёa-z])(?:парол(?:ь|я|ю|ем|и)|пасс|password|passwd|pwd|pass(?=\s*[:=]))(?![а-яёa-z])"
_OTHER = r"(?<![а-яёa-z])(?:токен(?:а|ом)?|token|api[ _-]?key|apikey|секрет(?:а|ом)?|secret|ключ (?:api|доступа))(?![а-яёa-z])"
_GAP = r"(?:[ \t]+(?:от|для|к)[ \t]+[\w-]+)?(?:[ \t]+[а-яё]+)?(?:[ \t]+(?:теперь|новый|такой|is))?[ \t]*+"
_SIGN = r"[:=—–-]"
_OPEN = r"""["'`«(\[]*"""                                              # quotes and brackets before a value
_STORED = re.compile(r"лежит|лежат|хран|переменн|менеджер|записан|сверя", re.I)
_MANAGER = r"(?!(?:bitwarden|1password|keepass\w*|lastpass|dashlane|enpass|proton\w*)(?![\w!@#$%^&*]))"
# letters and digits together; not the NAME_OF_A_VARIABLE. A value starts where its run of such characters starts.
_CHARS = r"A-Za-z0-9!@#$%^&*+?~_\-"
_VALUE = rf"(?<![{_CHARS}.])(?![A-Z0-9_]+(?![\w-]))(?=[{_CHARS}]*\d)(?=[{_CHARS}]*[A-Za-z])[{_CHARS}]"
_MIXED = _VALUE + "{8,}"
# «пароль у роутера Qwerty2024», «пароль «Qwerty2024»»
_PASS_WORD = re.compile(_PASS, re.I)
_PASS_VALUE = re.compile(_MIXED)
_ON_DEVICE = re.compile(r"(?<![а-яё])на\s+$", re.I)       # «пароль на iPhone15» names the device, not the password
# «пароль Aa12345»: right after the word six are enough
_DIRECT_PASS = re.compile(rf"(?i:{_PASS})[ \t]++{_VALUE}{{6,}}")
_NAMED_OTHER = re.compile(rf"(?i:{_OTHER}){_GAP}(?i:{_SIGN})?\s*+{_OPEN}{_MIXED}")
# «пароль (роутер): qwerty»: any Latin value right after the sign, within one clause
_ASSIGNED_PASS = re.compile(
    rf"(?:{_PASS})[^\n:=—–,.;]{{0,40}}[:=—–]\s*+{_OPEN}{_MANAGER}(?=[A-Za-z0-9!@#$%^&*])[^\s\"'`»)]{{4,}}", re.I)
_ASSIGNED_OTHER = re.compile(rf"(?:{_OTHER}){_GAP}[:=]\s*+{_OPEN}(?=[^\s:=]*\d)(?=[^\s:=]*[A-Za-z])[^\s:=]{{4,}}", re.I)
# a line of a settings file, and a «secret key» written in hex
_VARIABLE = re.compile(r"(?<![A-Za-z0-9_])(?P<name>[A-Z0-9_]++)[ \t]*+[=:][ \t]*+[\"'`]?"
                       r"(?![A-Z0-9_]+(?![\w-]))(?=[^\s\"'`=:]*\d)(?=[^\s\"'`=:]*[A-Za-z])[^\s\"'`=:]{8,}")
_SECRET_NAME = re.compile(r"SECRET|TOKEN|PASSWORD|API_?KEY")
_HEX_KEY = re.compile(r"(?<!\w)секретн\w++[ \t]++ключ\w*+[^\n]{0,20}?(?<![0-9a-f])[0-9a-f]{16,}", re.I)
_DIGITS = re.compile(rf"(?:{_PASS}){_GAP}(?:{_SIGN})?\s*+{_OPEN}\d{{6,}}(?!\d)", re.I)
_PIN = re.compile(
    rf"(?<![а-яёa-z])(?:пин[- ]?код(?:а|ом)?|пин|pin|cvv|cvc|код(?:а|ом)?(?:[ \t]++от)?[ \t]++(?:банковской[ \t]++)?карт(?:ы|очки))"
    rf"(?![а-яёa-z])(?:[ \t]+(?:от|для)[ \t]+[\w-]+)?(?:[ \t]+[а-яё]+)?[ \t]*+(?:{_SIGN})?[ \t]*+\d{{3,8}}(?!\d)", re.I)
_RECOVERY = re.compile(
    r"(?:(?:recovery|backup)[ -]codes?|(?<!\w)резервн\w++[ \t]++код(?:ы|а)?(?![а-яё])|код(?:ы|а)?[ \t]+восстановления)", re.I)
_CODE_VALUE = re.compile(r"(?<![\w-])(?:(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{4,}(?:-[A-Za-z0-9]{4,})+|(?=[A-Za-z]*\d)(?=\d*[A-Za-z])[A-Za-z0-9]{6,}|\d{4}[ -]\d{4}|\d{6,})(?![\w-])")

# Links. Not `link_preview.has_secret`: that one decides whether to open a page and is wary of much more than a secret.
_SCHEME = r"(?<![a-z0-9+.-])[a-z0-9+.-]++://"
_LOGIN_IN_URL = re.compile(_SCHEME + r"[^/\s:@]+:[^/\s@]+@", re.I)
_PRIVATE_URL = re.compile(
    r"(?:t|telegram)\.me/(?:\+|joinchat/)[\w-]{6,}|hooks\.slack\.com/services/\S+|discord(?:app)?\.com/api/webhooks/\S+", re.I)
# looked for inside an http address only
_PRIVATE_PART = re.compile(
    r"[?&#](?:pwd|passw(?:or)?d)=[^&\s?#]{6,}|"
    r"[?&#](?:access_?token|token|secret|api_?key|key|auth|signature|sig|session|jwt|invite|otp|code)="
    r"(?=[^&\s?#]*\d)(?=[^&\s?#]*[A-Za-z])[^&\s?#]{12,}|/(?:reset|magic|invite|verify)/(?=[\w-]*\d)[\w-]{20,}", re.I)
_URL = re.compile(rf"(?:{_SCHEME}|(?<![\w.])(?:t|telegram)\.me/)\S+", re.I)


def _private_link(text: str) -> bool:
    if _LOGIN_IN_URL.search(text) or _PRIVATE_URL.search(text):
        return True
    for url in _URL.findall(text):
        scheme, sep, rest = url.partition("://")
        if sep and scheme.lower().endswith(("http", "https")) and _PRIVATE_PART.search(rest):
            return True
    return False


class SecretRefused(ValueError):
    def __init__(self, kind: str):
        super().__init__(f"a secret is not written to memory ({kind})")
        self.kind = kind


def _named_password(text: str) -> bool:
    """The first value within forty characters after a password word, on its line. Two passes and a binary search: a lazy
    gap in one pattern cost more than all the rest on a long text."""
    values = [m.start() for m in _PASS_VALUE.finditer(text)]
    if not values:
        return False
    for word in _PASS_WORD.finditer(text):
        i = bisect_left(values, word.end())
        if i < len(values) and values[i] - word.end() <= 40:
            gap = text[word.end():values[i]]
            if "\n" not in gap and not (_STORED.search(gap) or _ON_DEVICE.search(gap)):
                return True
    return False


def find(text: Optional[str]) -> Optional[str]:
    """→ the kind of the secret in the text, or None."""
    text = text or ""
    if _PEM.search(text):
        return KEY
    if _KNOWN.search(text):
        return TOKEN
    if _private_link(text):
        return LINK
    rest = _URL.sub(" ", text)
    if _RANDOM.search(rest):
        return TOKEN
    hit = _RECOVERY.search(rest)
    if hit and _CODE_VALUE.search(rest, hit.end()):
        return CODE
    if any(_SECRET_NAME.search(m.group("name")) for m in _VARIABLE.finditer(rest)) or _HEX_KEY.search(rest):
        return TOKEN
    if _named_password(rest):
        return PASSWORD
    if any(rx.search(rest) for rx in (_PIN, _DIRECT_PASS, _ASSIGNED_PASS, _ASSIGNED_OTHER, _NAMED_OTHER, _DIGITS)):
        return PASSWORD
    return None


def hide(value: object) -> str:
    """For a log line or a captured message: the text, unless it carries a secret."""
    text = str(value)
    return "<a secret, not shown>" if find(text) else text


def refuse(*texts: Optional[str]) -> None:
    for text in texts:
        kind = find(text)
        if kind:
            raise SecretRefused(kind)


def reply(kind: str) -> str:
    """What the owner is told: the kind, never the value."""
    return f"Не записываю в Память {kind}: секреты там не лежат. Положи в менеджер паролей, а сюда можно записать, где он."
