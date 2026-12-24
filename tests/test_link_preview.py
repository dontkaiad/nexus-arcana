"""Opening a link (#552): a fake server on the loopback, no network. `inner.test` stands for an address inside."""
from __future__ import annotations

import asyncio

import pytest
from aiohttp import web

from core import link_preview as lp

PAGE = """<html><head><title>запасной</title><meta property="og:title" content="Лежанка для кота">
<meta property="og:description" content="Мягкая"><meta property="og:type" content="product">
<script type="application/ld+json">{"@graph":[{"@type":"Product","offers":{"price":"990","priceCurrency":"RUB"}}]}</script>
</head><body>x</body></html>"""


@pytest.fixture()
async def site():
    seen = {"cookies": [], "paths": []}

    async def page(request):
        seen["paths"].append(request.path)
        seen["cookies"].append(request.headers.get("Cookie"))
        p = request.path
        if p == "/closed":
            return web.Response(status=403, text="no")
        if p == "/to-inner":
            raise web.HTTPFound(f"http://inner.test:{request.url.port}/admin")
        if p == "/to-number":
            raise web.HTTPFound("http://127.0.0.2/admin")
        if p == "/to-login":
            raise web.HTTPFound("/login?next=1")
        if p == "/loop":
            raise web.HTTPFound("/loop")
        if p == "/cookie":
            answer = web.HTTPFound("/bed")
            answer.set_cookie("sid", "1")
            raise answer
        if p == "/huge":
            return web.Response(text="<title>Большая</title>" + "a" * 5_000_000, content_type="text/html")
        if p == "/slow":
            await asyncio.sleep(1)
        if p == "/check":
            return web.Response(text="<title>Just a moment...</title>", content_type="text/html")
        if p == "/file":
            return web.Response(body=b"%PDF", content_type="application/pdf")
        return web.Response(text=PAGE, content_type="text/html")

    app = web.Application()
    app.router.add_get("/{tail:.*}", page)
    runner = web.AppRunner(app)
    await runner.setup()
    server = web.TCPSite(runner, "127.0.0.1", 0)
    await server.start()
    port = runner.addresses[0][1]

    async def resolve(host):
        return {"shop.test": ["127.0.0.1"], "inner.test": ["10.0.0.5"], "both.test": ["127.0.0.1", "10.0.0.5"]}[host]

    opener = lp.Opener(resolve=resolve, allowed=lambda ip, p: ip == "127.0.0.1" and p == port, timeout=0.5)
    yield opener, f"http://shop.test:{port}", seen
    await runner.cleanup()


async def test_what_the_page_says_about_itself(site):
    opener, base, _ = site
    got = await opener.preview(base + "/bed")
    assert (got.opened, got.title, got.description, got.type, got.price, got.currency) == \
        (True, "Лежанка для кота", "Мягкая", "product", "990", "RUB")


async def test_a_closed_page_is_said_so_with_the_words_of_the_address(site):
    opener, base, _ = site
    got = await opener.preview(base + "/closed")
    assert not got.opened and got.reason == "status 403" and got.words == ["closed"] and got.title == ""


@pytest.mark.parametrize("path,reason", [
    ("/to-inner", "address"), ("/to-number", "address"), ("/to-login", "secret"), ("/loop", "redirects"),
    ("/slow", "timeout"), ("/check", "bot check"), ("/file", "not a page"),
])
async def test_refusals(site, path, reason):
    opener, base, seen = site
    got = await opener.preview(base + path)
    assert (got.opened, got.reason) == (False, reason)
    assert "/admin" not in seen["paths"] and "/login" not in seen["paths"]


async def test_a_name_with_one_inner_address_is_refused(site):
    opener, base, seen = site
    got = await opener.preview(base.replace("shop.test", "both.test") + "/bed")
    assert got.reason == "address" and seen["paths"] == []


async def test_a_huge_page_is_cut_and_still_read(site):
    opener, base, _ = site
    got = await opener.preview(base + "/huge")
    assert got.opened and got.title == "Большая"


async def test_no_cookie_goes_back(site):
    opener, base, seen = site
    assert (await opener.preview(base + "/cookie")).opened
    assert seen["cookies"] == [None, None]


@pytest.mark.parametrize("url", [
    "https://site.test/reset-password/abc", "https://site.test/x?token=1", "https://site.test/f/basic.ics",
    "https://user:pw@site.test/", "https://site.test/s/9f1c2a7b4d6e8f0a1b3c5d7e9f2a4b6c",
    "https://site.test/#access_token=abc",
])
async def test_a_link_with_a_secret_is_not_opened(url):
    async def never(host):
        raise AssertionError("resolved")

    got = await lp.Opener(resolve=never).preview(url)
    assert got.reason == "secret" and not got.opened and got.words == []


@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "192.168.0.1", "172.16.0.9", "169.254.169.254", "100.64.0.1",
                                "0.0.0.0", "::1", "fd00::1", "fe80::1", "::ffff:10.0.0.1", "64:ff9b::a00:1",
                                "2002:a00:1::", "224.0.0.1"])
def test_addresses_inside_are_not_public(ip):
    assert not lp.is_public(ip, 443)


def test_public_addresses_and_ports():
    assert lp.is_public("93.184.216.34", 443) and lp.is_public("93.184.216.34", 80)
    assert not lp.is_public("93.184.216.34", 5432)


async def test_only_http_and_numbers_inside():
    for url in ("ftp://site.test/a", "file:///etc/passwd", "http://127.0.0.1/", "http://[::1]/", "http://2130706433/"):
        got = await lp.Opener().preview(url)
        assert not got.opened, url


async def test_neither_address_nor_page_goes_to_the_log(site, caplog):
    import logging
    caplog.set_level(logging.DEBUG, logger="core.link_preview")
    opener, base, _ = site
    await opener.preview(base.replace("shop.test", "nowhere.test") + "/very-private-path")
    assert "private" not in caplog.text


def test_tracking_tails_do_not_make_a_new_link():
    assert lp.link_key("http://www.shop.test/bed/?utm_source=x&fbclid=1#top") == lp.link_key("https://shop.test/bed")
    assert lp.link_key("https://shop.test/bed?size=2") != lp.link_key("https://shop.test/bed?size=3")


def test_links_are_found_without_the_punctuation_around():
    assert lp.find_urls("вот (https://shop.test/a), и https://shop.test/a.") == ["https://shop.test/a"]


@pytest.mark.parametrize("host", ["127.1", "2130706433", "127.0.0.1.", "１２７.0.0.1", "0x7f.0.0.1", "[::ffff:127.0.0.1]"])
async def test_an_inner_address_in_an_unusual_spelling_is_never_connected_to(host):
    hits = []

    async def handle(reader, writer):
        hits.append(1)
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        for url in (f"http://{host}:{port}/x", f"http://{host}/x"):
            got = await lp.Opener().preview(url)
            assert (got.opened, got.reason) == (False, "address"), url
    finally:
        server.close()
    assert hits == []


async def test_the_connected_address_is_checked_before_the_request_leaves():
    """A name whose address passed the resolver and whose peer does not: nothing of the request is written."""
    got_bytes = []

    async def handle(reader, writer):
        got_bytes.append(await reader.read(100))
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    calls = []

    async def resolve(host):
        return ["127.0.0.1"]

    def allowed(ip, p):
        calls.append(ip)
        return len(calls) == 1                    # the resolver is let through, the peer is not

    try:
        got = await lp.Opener(resolve=resolve, allowed=allowed).preview(f"http://shop.test:{port}/x")
        await asyncio.sleep(0.1)
    finally:
        server.close()
    assert got.reason == "address" and not any(got_bytes)
