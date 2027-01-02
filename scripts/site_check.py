"""Browser check of the car website: every page opens, and nothing scraped can run as code on it.

    python scripts/site_check.py [URL] [--local DIR]

URL defaults to $CAR_SITE_URL, else http://localhost:8786 (the car-site container on the NAS). --local DIR takes the
page files from DIR (a copy of site/) and only the data from the server, so a change is checked before it is uploaded.
Exit code 1 when a check fails. Needs `pip install playwright` and `playwright install chromium`.

The safety part (`hostile`) gives the page today's data with markup in every text field and a "javascript:" address or
a quote that breaks out of its attribute in every link, in this browser only: nothing is written to the site. Car names,
dealers and headlines come from other people's pages, so they must be printed as text. A new page, tab or dialog that
prints such a field belongs in that walk. Numbers are left alone: models.py and website.py only let numbers through.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import Browser, Page, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import wanted  # noqa: E402  (the wish list pages are written by this module)

args = sys.argv[1:]
LOCAL = None
if "--local" in args:
    i = args.index("--local")
    LOCAL = Path(args[i + 1])
    del args[i:i + 2]
    if not (LOCAL / "index.html").is_file():   # else the deployed page would be the one that is checked
        sys.exit(f"--local {LOCAL}: no index.html there. Point it at a copy of site/.")
URL = (args[0] if args else os.environ.get("CAR_SITE_URL", "http://localhost:8786")).rstrip("/")
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")
VIEWS = ("today", "new", "used", "brands", "bikes", "costs", "guide")

failures: list[str] = []
errors: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail != "" else ""))
    if not ok:
        failures.append(name)


def fetch(rel: str) -> tuple[int, bytes, str]:
    try:
        with urlopen(f"{URL}/{rel}", timeout=60) as r:
            return r.status, r.read(), r.headers.get_content_type()
    except HTTPError as e:
        return e.code, b"", "text/plain"


DATA = fetch("live/data.json")[1]


def open_page(browser: Browser, data: bytes = DATA, store: dict[str, str] | None = None,
              extra: dict[str, str] | None = None) -> Page:
    """A page on its own browser context. `data` stands in for live/data.json, `store` fills localStorage before the
    page runs, `extra` maps a path to an HTML page served from memory. Photos are answered with one pixel, so a check
    does not load the picture hosts."""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()

    def serve(route) -> None:
        rel = urlsplit(route.request.url).path.lstrip("/") or "index.html"
        if rel in (extra or {}):
            route.fulfill(body=(extra or {})[rel], content_type="text/html")
        elif rel == "live/data.json":
            route.fulfill(body=data, content_type="application/json")
        elif LOCAL is None:
            route.continue_()
        elif (LOCAL / rel).is_file():
            route.fulfill(body=(LOCAL / rel).read_bytes(), content_type=TYPES.get(Path(rel).suffix, "application/octet-stream"))
        else:
            route.fulfill(status=404, body="", content_type="text/plain")

    def photo(route) -> None:
        if route.request.resource_type == "image":
            route.fulfill(body=GIF, content_type="image/gif")
        else:
            route.continue_()

    ctx.route(lambda u: not u.startswith(URL + "/"), photo)
    ctx.route(lambda u: u.startswith(URL + "/"), serve)
    if store:
        ctx.add_init_script("".join(f"localStorage.setItem({json.dumps(k)}, {json.dumps(v)});" for k, v in store.items()))
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
    return pg


def load(pg: Page) -> None:
    pg.goto(URL + "/#today", wait_until="load")
    pg.wait_for_selector("#today.on .head", timeout=30000)


def go(pg: Page, name: str) -> None:
    pg.evaluate("n => { location.hash = n; }", name)
    pg.wait_for_selector(f"#{name}.on .head", timeout=15000)
    pg.wait_for_timeout(250)


def normal(browser: Browser) -> None:
    pg = open_page(browser)
    load(pg)
    d = json.loads(DATA)
    seen = {}
    for name in VIEWS:
        go(pg, name)
        seen[name] = len(pg.locator(f"#{name}").inner_text())
    check("every page opens with text on it", min(seen.values()) > 200, seen)
    go(pg, "new")
    pg.click('#new .seg.kind button[data-v="all"]')
    models = len({(v["make"], v["model"]) for v in d["new_evs"] + d["new_cars"]})
    check("new cars: one card per model", pg.locator("#new article.car").count() == models, models)
    # a photo that does not load takes its frame with it
    gone = pg.evaluate("""() => { const a = document.querySelector('#new a.shot');
      a.firstElementChild.dispatchEvent(new Event('error')); return !a.isConnected; }""")
    pg.click('#new .seg[data-f="layout"] button[data-v="table"]')
    thumb = pg.evaluate("""() => { const t = document.querySelector('#new img.thumb');
      t.dispatchEvent(new Event('error')); return !t.isConnected; }""")
    check("a broken photo is removed", gone and thumb, (gone, thumb))
    before = pg.evaluate("document.documentElement.dataset.theme || ''")
    pg.click("#theme")
    check("the theme button works", pg.evaluate("document.documentElement.dataset.theme") != before)
    check("no console errors", not errors, errors[:3])
    pg.context.close()


BAIT = ('"\'><img src=x onerror="window.__pwn=(window.__pwn||0)+1"><script class="pwn">window.__pwn=99</script>'
        '<i class="pwn"></i></script>')
BAD_URLS = ("javascript:window.__pwn=1//", 'https://x.invalid/"onmouseover="window.__pwn=1"><i class="pwn"></i>')
URL_KEYS = {"url", "image", "link", "view360", "official_url"}
KEYED_BY_TEXT = {"packages", "grades"}                     # here the scraped name is the key
CHOICES = {"drivetrain", "fuel", "verdict", "price_source"}   # the page picks a branch on these; website.py sets them


def poison(o, key: str = "", n: list[int] = [0]):
    if isinstance(o, dict):
        return {(k + BAIT if key in KEYED_BY_TEXT else k): poison(v, "url" if key == "sources" else k) for k, v in o.items()}
    if isinstance(o, list):
        return [poison(v, key) for v in o]
    if key in URL_KEYS:
        n[0] += 1
        return BAD_URLS[n[0] % 2]
    return o + BAIT if isinstance(o, str) and key not in CHOICES else o


def hostile_data() -> dict:
    d = json.loads(DATA)
    # fields that are often empty today, so that the page prints them
    first = d["new_evs"][0]
    first.update(promotion="x", battery_warranty="x", official_note="x", official_url="x", price_source="official",
                 packages={"x": 1}, price_ex_coe=1, coe_added=1, coe_cat="x", view360="x", best_seller={"list": "x", "pos": 1})
    d["new_evs"][1].update(price_source="sgcarmart", price_ex_coe=1, coe_added=1, coe_cat="x")
    for u in d["used"][:8]:
        u.update(passes=True, red_flags=["x"], image="x", deal={"verdict": "under", "diff": -1, "pct": -99.0, "similar": 3, "median": 2})
    d["used"][8].update(passes=False, reject_reason="x")
    d["coe"]["events"] = [{"on": d["run_date"], "text": "x"}]
    d["stale"] = [{"list": "x", "on": d["run_date"], "blocked": True}]
    d["news"] = d["news"] or [{"source": "x", "title": "x", "link": "x", "published": d["run_date"], "summary": "x"}]
    # the wish list (wanted.status): one car no price list carries, with its note and link, and one that has a price
    d["wanted"] = [{"name": "x", "price": None, "on": None, "variants": 0, "make": None, "model": None, "url": "x", "note": "x"},
                   {"name": "x", "price": 1, "on": d["run_date"], "variants": 2, "make": "x", "model": "x", "url": None, "note": ""}]
    p = poison(d)
    p["coe"]["rows"][0]["cat"] = "A"        # the headline looks for it; the other rows keep the markup
    p["coe"]["bidding_opens"] = p["coe"]["bidding_closes"] = "2027-01-01T<img>"   # five letters get through its slice
    return p


def last_visit(d: dict) -> dict[str, str]:
    """localStorage of a browser that was here before: prices moved, a starred car is gone, another is still listed."""
    gone = "used:gone" + BAIT
    used = {u["id"]: u["price"] + (1000 if i < 2 else -1000) for i, u in enumerate(d["used"][:4])}
    new = {f"{v['make']}|{v['model']}|{v['variant']}": v["price"] + 1000 for v in d["new_evs"][:4]}
    snap = {"at": "2026-01-01" + BAIT, "used": {**used, gone[5:]: 1}, "new": new, "coe": {r["cat"]: 1 for r in d["coe"]["rows"]}, "news": []}
    star = {"name": "x" + BAIT, "url": BAD_URLS[0], "price": 1, "on": "2026-01-01" + BAIT}
    return {"snap": json.dumps({"prev": None, "cur": snap}), "watch": json.dumps({gone: star, "used:" + d["used"][0]["id"]: star})}


# what the bait leaves behind when it is read as HTML: a script that ran, elements of its own, links that are not web addresses
PWNED = """() => ({ran: window.__pwn || 0, nodes: document.querySelectorAll('.pwn, img[src="x"], img:not([src]), [onmouseover]').length,
  links: [...document.querySelectorAll('a[href]')].filter(a => !/^https?:$/.test(a.protocol)).length})"""
# a handler written into the page, as a missed escape would do it: the page's policy must refuse to run it
INLINE = """() => new Promise(r => { const d = document.createElement('div');
  d.innerHTML = '<img src="x" onerror="window.__inline=1" onload="window.__inline=1">'; document.body.append(d);
  setTimeout(() => { d.remove(); r(window.__inline || 0); }, 500); })"""


def hostile(browser: Browser) -> None:
    mine = len(errors)
    d = hostile_data()
    pg = open_page(browser, json.dumps(d).encode(), last_visit(d))
    load(pg)
    left: dict[str, dict] = {}
    text: dict[str, bool] = {}

    def look(step: str, where: str) -> None:
        pg.wait_for_timeout(300)   # an onerror comes a moment after its element
        left[step] = pg.evaluate(PWNED)
        text[step] = "<img src=x" in (pg.locator(where).text_content() or "")

    look("today", "#today")
    look("lists not updated", "#gaps")
    look("ticker", "#belt")
    look("since last visit", "#today .alerts")
    look("watchlist", "#today .witem >> nth=0")
    look("wish list", "#today .drops >> nth=0")      # its tiles come first in the Watchlist
    for how in ("coe", "fresh", "annual"):
        pg.locator(f'#today [data-how="{how}"]').first.click()
        look(f"dialog {how}", "#howd")
        pg.click("#how-x")
    for name in ("new", "used"):
        go(pg, name)
        if name == "new":
            pg.locator("#new .vpill[aria-pressed=false]").first.click()
            look("new card, other variant", "#new .grid")
        else:
            pg.uncheck('#used input[data-f="shortlist"]')
        pg.click(f'#{name} .seg.kind button[data-v="all"]')
        look(f"{name} cards", f"#{name} .grid")
        pg.locator(f"#{name} .star").first.click()   # the star stores the name and the link for the watchlist
        pg.click(f'#{name} .seg[data-f="layout"] button[data-v="table"]')
        look(f"{name} table", f"#{name} table")
        if name == "new":   # a search that points at a wish list car with no price prints its name, note and link
            pg.fill("#new-q", "img")                       # a word of the bait, so it is in the poisoned name
            look("new, wish list line", "#new p.note")
        pg.fill(f"#{name}-q", '"><img src=x onerror="window.__pwn=1">')
        pg.wait_for_timeout(300)
        left[f"{name} search"] = pg.evaluate(PWNED)
    go(pg, "brands")
    look("brands", "#brands")
    go(pg, "bikes")
    for cls in ("2B", "2A", "2"):
        pg.click(f'#bikes button[data-v="{cls}"]')
        look(f"bikes {cls}", "#bikes")
    go(pg, "costs")
    look("costs", "#costs")
    pg.locator("#costs select.costpick").first.select_option(index=5)
    look("costs, other car", "#costs")
    go(pg, "guide")
    look("guide", "#guide")
    go(pg, "today")
    look("today, after starring", "#today .drops >> nth=0")

    total = {k: max(v[k] for v in left.values()) for k in ("ran", "nodes", "links")}
    dirty = {step: v for step, v in left.items() if any(v.values())}
    check("hostile data: no script run, no element of its own, no unsafe link", not dirty,
          f"{len(left)} views, most in one view: {total}" + (f", {dirty}" if dirty else ""))
    check("hostile data: printed as text in every view", all(text.values()), [s for s, ok in text.items() if not ok] or len(text))
    thrown = [e for e in errors[mine:] if e.startswith("pageerror")]
    check("hostile data: the page does not break on it", not thrown, thrown[:2] or "")
    policy = pg.evaluate("document.querySelector('meta[http-equiv=\"Content-Security-Policy\"]')?.content || ''")
    ran = pg.evaluate(INLINE)
    check("security policy: a handler written into the page does not run", "script-src" in policy and not ran,
          f"policy {'set' if policy else 'missing'}, handler {'ran' if ran else 'refused'}")
    del errors[mine:]   # the bait's own noise
    pg.context.close()


def wish_list(browser: Browser) -> None:
    """The pages wanted.py writes, from a hostile car list: the price must still be readable, the rest only text."""
    day = json.loads(DATA)["run_date"]
    item = {"name": "Denza" + BAIT, "match": ["denza"]}
    found = []
    for url in (*BAD_URLS, None):
        cars = [{"name": "Denza" + BAIT, "price": 300000, "url": url}] if url else []
        html = wanted.page(item, {"run_date": day, "list_dates": {"new_ev": day}, "new_evs": cars})
        pg = open_page(browser, extra={"live/wanted/check.html": html})
        pg.goto(URL + "/live/wanted/check.html", wait_until="load")
        pg.wait_for_timeout(300)
        ld = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        price = json.loads(ld.group(1))["offers"]["price"] if ld else None
        found.append({**pg.evaluate(PWNED), "price ok": price == (300000 if url else None), "text": "<img src=x" in pg.inner_text("body")})
        pg.context.close()
    check("wish list pages: hostile car names and links stay text, the offer stays readable",
          all(f == {"ran": 0, "nodes": 0, "links": 0, "price ok": True, "text": True} for f in found), found)


with sync_playwright() as p:
    b = p.chromium.launch()
    print(f"site: {URL}" + (f"  (page files from {LOCAL})" if LOCAL else ""))
    normal(b)
    hostile(b)
    wish_list(b)
    b.close()
print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(1 if failures else 0)
