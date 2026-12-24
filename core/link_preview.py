"""core/link_preview.py — what a link says about itself, read by code and with no model (ADR-0075, section 5).

`preview(url)` gives the site, the title, the description, og:type and the price when the page states them, or an honest
"not opened" with the words of the address. Opening somebody's link is a risk, so: http and https on ports 80 and 443 only;
only public addresses, checked by the resolver the connection itself uses and again on the connected peer, after every
redirect; 5 seconds for the whole chain, 1 MB, 3 redirects; no cookies, no tokens, no proxy from the environment. A link
with a secret in it is not opened. Neither the full address nor the page text goes to the log: the site and an error class.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from typing import Awaitable, Callable, List, Optional
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

import aiohttp
from aiohttp.abc import AbstractResolver
from aiohttp.helpers import is_ip_address
from yarl import URL

logger = logging.getLogger("core.link_preview")

TIMEOUT = 5.0
MAX_BYTES = 1_000_000
MAX_REDIRECTS = 3
PORTS = (80, 443)

_URL_RE = re.compile(r"""https?://[^\s<>"'«»]+""", re.IGNORECASE)
_TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|yclid|ysclid|igshid|mc_cid|mc_eid|_openstat)$", re.IGNORECASE)
_SECRET_PARAM = re.compile(
    r"token|secret|passw|pwd|session|signature|^sig$|^key$|api_?key|auth|^code$|otp|^hash$|invite|ticket|magic|reset|^jwt$",
    re.IGNORECASE)
_SECRET_PATH = re.compile(
    r"(^|/)(log-?in|sign-?in|sso|oauth2?|auth|reset|password|recover|confirm|verify|activate|unsubscribe|magic|invite|"
    r"ical|icalendar|calendar-feed)(/|$|[-_.])|\.ics$", re.IGNORECASE)
_LONG_RANDOM = re.compile(r"(?=[^/]*\d)(?=[^/]*[A-Za-z])[A-Za-z0-9_=~.]{32,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                          re.IGNORECASE)
_BOT_CHECK = re.compile(r"captcha|just a moment|are you a robot|access denied|вы не робот|проверка браузера", re.IGNORECASE)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_SIXTOFOUR = ipaddress.ip_network("2002::/16")


@dataclass
class Preview:
    url: str
    key: str                              # the same page without tracking tails: how a repeat is recognised
    site: str
    opened: bool = False
    title: str = ""
    description: str = ""
    type: str = ""
    price: str = ""
    currency: str = ""
    words: List[str] = field(default_factory=list)
    reason: str = ""                      # why it was not opened

    def as_dict(self) -> dict:
        return asdict(self)


def find_urls(text: str) -> List[str]:
    out: List[str] = []
    for raw in _URL_RE.findall(text or ""):
        url = raw.rstrip(".,;:!?)]}")
        if url not in out:
            out.append(url)
    return out


def _site(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def link_key(url: str) -> str:
    try:
        p = urlsplit(url)
        query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k)))
        port = f":{p.port}" if p.port and p.port not in PORTS else ""
        return urlunsplit(("https", _site(url) + port, p.path.rstrip("/"), query, ""))
    except ValueError:
        return url


def has_secret(url: str) -> bool:
    """A login or reset link, a calendar feed, a token in the address: such a link is not opened."""
    p = urlsplit(url)
    if p.username or p.password:
        return True
    params = parse_qsl(p.query, keep_blank_values=True) + parse_qsl(p.fragment, keep_blank_values=True)
    if any(_SECRET_PARAM.search(k) or _LONG_RANDOM.search(v) for k, v in params if not _TRACKING.match(k)):
        return True
    path = unquote(p.path)
    return bool(_SECRET_PATH.search(path) or _LONG_RANDOM.search(path))


def address_words(url: str) -> List[str]:
    """The words of the path, for a page that did not open. Numbers and random strings are left out."""
    words: List[str] = []
    for part in re.split(r"[/\-_+.]+", unquote(urlsplit(url).path)):
        if 2 <= len(part) <= 30 and part.isalpha() and part.lower() not in ("html", "htm", "php", "aspx"):
            words.append(part)
    return words[:12]


def is_public(ip: str, port: int) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        elif addr in _NAT64 or addr in _SIXTOFOUR:
            return False
    return port in PORTS and addr.is_global and not addr.is_multicast and not addr.is_reserved


async def _system_resolve(host: str) -> List[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [i[4][0] for i in infos]


class Refused(Exception):
    pass


class _GuardedResolver(AbstractResolver):
    """The addresses the connection will use: checked here, so there is no second lookup to swap them."""

    def __init__(self, resolve, allowed):
        self._resolve, self._allowed = resolve, allowed

    async def resolve(self, host, port=0, family=socket.AF_INET):
        ips = await self._resolve(host)
        if not ips or not all(self._allowed(ip, port) for ip in ips):
            raise Refused("address")
        return [{"hostname": host, "host": ip, "port": port, "proto": 0, "flags": socket.AI_NUMERICHOST,
                 "family": socket.AF_INET6 if ":" in ip else socket.AF_INET} for ip in ips]

    async def close(self) -> None:
        return None


class _GuardedConnector(aiohttp.TCPConnector):
    """The address really connected to is checked before a byte of the request leaves. No peer name is a refusal too."""

    def __init__(self, allowed, **kwargs):
        super().__init__(**kwargs)
        self._allowed = allowed

    async def _wrap_create_connection(self, *args, **kwargs):
        transport, protocol = await super()._wrap_create_connection(*args, **kwargs)
        peer = transport.get_extra_info("peername")
        if not peer or not self._allowed(peer[0], peer[1]):
            transport.close()
            raise Refused("address")
        return transport, protocol


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict = {}
        self.title = ""
        self.ld: List[str] = []
        self._in = ""

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "meta":
            name = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if name and a.get("content"):
                self.meta.setdefault(name, a["content"])
        elif tag == "title" and not self.title:
            self._in = "title"
        elif tag == "script" and a.get("type", "").lower() == "application/ld+json":
            self._in = "ld"
            self.ld.append("")

    def handle_endtag(self, tag):
        if tag in ("title", "script"):
            self._in = ""

    def handle_data(self, data):
        if self._in == "title":
            self.title += data
        elif self._in == "ld":
            self.ld[-1] += data


def _ld_price(blocks: List[str]):
    def walk(node, depth=0):
        if depth > 6:
            return None
        if isinstance(node, list):
            return next((r for r in (walk(n, depth + 1) for n in node) if r), None)
        if not isinstance(node, dict):
            return None
        offers = node.get("offers")
        for o in offers if isinstance(offers, list) else [offers]:
            if isinstance(o, dict):
                price = o.get("price") or o.get("lowPrice")
                if price:
                    return str(price), str(o.get("priceCurrency") or "")
        return walk(node.get("@graph"), depth + 1)

    for block in blocks:
        try:
            found = walk(json.loads(block))
        except (ValueError, RecursionError):
            continue
        if found:
            return found
    return "", ""


def _clean(text: str, limit: int) -> str:
    return " ".join((text or "").split()).replace("\x00", "")[:limit]


def read_page(html: str, result: Preview) -> None:
    page = _Page()
    try:
        page.feed(html)
    except Exception as e:  # noqa: BLE001 — a broken page gives what was read before the break
        logger.info("page parse stopped (%s), site=%s", type(e).__name__, result.site)
    m = page.meta
    result.title = _clean(m.get("og:title") or page.title, 300)
    result.description = _clean(m.get("og:description") or m.get("description"), 1000)
    result.type = _clean(m.get("og:type"), 60)
    price = m.get("product:price:amount") or m.get("og:price:amount") or m.get("price")
    currency = m.get("product:price:currency") or m.get("og:price:currency") or m.get("pricecurrency") or ""
    if not price:
        price, currency = _ld_price(page.ld)
    result.price, result.currency = _clean(price, 30), _clean(currency, 10)


class Opener:
    """`resolve` and `allowed` are replaced only by tests, which have no network and a server on the loopback."""

    def __init__(self, resolve: Callable[[str], Awaitable[List[str]]] = _system_resolve,
                 allowed: Callable[[str, int], bool] = is_public, timeout: float = TIMEOUT):
        self.resolve, self.allowed, self.timeout = resolve, allowed, timeout

    def _check(self, url: str) -> URL:
        """The address as aiohttp will see it: `127.1`, `2130706433` and full-width digits are numbers to it too."""
        p = urlsplit(url)
        if p.scheme.lower() not in ("http", "https") or not p.hostname:
            raise Refused("scheme")
        if has_secret(url):
            raise Refused("secret")
        try:
            target = URL(url)
            host, port = target.raw_host or "", target.port
        except (ValueError, UnicodeError):
            raise Refused("scheme") from None
        last = host.rstrip(".").rsplit(".", 1)[-1]
        if is_ip_address(host) or ":" in host or last.isdigit() or last.lower().startswith("0x"):
            # a number never reaches the resolver; only the usual spelling of an allowed address passes
            try:
                ipaddress.ip_address(host)
            except ValueError:
                raise Refused("address") from None
            if not self.allowed(host, port):
                raise Refused("address")
        return target

    async def _fetch(self, url: str) -> str:
        connector = _GuardedConnector(self.allowed, resolver=_GuardedResolver(self.resolve, self.allowed),
                                      use_dns_cache=False, force_close=True)
        async with aiohttp.ClientSession(connector=connector, cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
                                         headers={"User-Agent": "Mozilla/5.0 (compatible; link-preview)",
                                                  "Accept": "text/html,application/xhtml+xml"}) as session:
            for _ in range(MAX_REDIRECTS + 1):
                async with session.get(self._check(url), allow_redirects=False) as resp:
                    if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("Location"):
                        url = urljoin(url, resp.headers["Location"])
                        continue
                    if resp.status >= 400:
                        raise Refused(f"status {resp.status}")
                    if "html" not in resp.headers.get("Content-Type", "").lower():
                        raise Refused("not a page")
                    body = b""
                    async for chunk in resp.content.iter_chunked(65536):
                        body += chunk
                        if len(body) >= MAX_BYTES:
                            break
                    charset = resp.charset or "utf-8"
                    try:
                        return body[:MAX_BYTES].decode(charset, errors="replace")
                    except LookupError:
                        return body[:MAX_BYTES].decode("utf-8", errors="replace")
            raise Refused("redirects")

    async def preview(self, url: str) -> Preview:
        result = Preview(url=url, key=link_key(url), site=_site(url))
        try:
            secret = has_secret(url)
            if not secret:
                result.words = address_words(url)
            html = await asyncio.wait_for(self._fetch(url), self.timeout)
            await asyncio.to_thread(read_page, html, result)
            if _BOT_CHECK.search(result.title):
                result.title = result.description = ""
                result.reason = "bot check"
            else:
                result.opened = True
        except Refused as e:
            result.reason = str(e)
        except asyncio.TimeoutError:
            result.reason = "timeout"
        except Exception as e:  # noqa: BLE001 — a closed page is an answer, not a crash
            # aiohttp wraps what the resolver raised
            result.reason = "address" if isinstance(getattr(e, "os_error", None), Refused) else "no answer"
            logger.info("link not opened (%s), site=%s", type(e).__name__, result.site)
        return result


async def preview(url: str) -> Preview:
    return await Opener().preview(url)
