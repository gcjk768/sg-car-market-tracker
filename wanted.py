"""Cars the owner is thinking of buying (config `wanted`). After every site build one small page per car is written
to data/site/wanted/<slug>.html, which the car-site container serves at /live/wanted/<slug>.html. The page states
the lowest current list price as a schema.org offer, so a price watcher reads it like a shop page: the watch
hunter's `price_watch` list does, and sends the Telegram card. The tracker itself still sends nothing.

A car that is not on the new car lists, or whose row was last read more than MAX_AGE_DAYS ago, gets a page with no price.
A watcher then keeps its last figure and stays quiet, so an old price is never reported as today's. For a car that
no price list carries yet, the first price that appears is how its arrival is noticed.

The website shows the same cars (status(), key `wanted` of the site data): a tile in the Watchlist on Today, priced
or with the config's own `note` and `url`, and a line on New cars when a search or the brand filter points at a car
that has no price yet. Until 2027-01-02 the list had no place on the website, so such a car could not be found there.

After a config edit `python website.py` rebuilds the site data and these pages together. `python wanted.py` rewrites
only the pages, from the data file the site already has.
"""
from __future__ import annotations

import html
import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

MAX_AGE_DAYS = 7   # the lists are read daily; a week covers a few missed runs, three weeks of a block does not
LISTS = (("new_evs", "new_ev"), ("new_cars", "new_cars"))   # key in the site data, key of its day in list_dates


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def find(data: dict[str, Any], words: list[str], max_age: int | None = MAX_AGE_DAYS) -> tuple[list[dict[str, Any]], str | None]:
    """(cars whose name has every word as a whole word, cheapest first; the day the oldest of them was read).
    max_age None takes a row of any age: the website prints the day beside the price, a price watcher cannot."""
    # ponytail: the site data hides an EV from new_cars once it is on the EV list, whatever that list's age. If the EV
    # list alone goes unread for more than MAX_AGE_DAYS, an EV on it has no row here and its page shows no price until
    # the EV list is read again (the site's strip names the stale list). Upgrade path: hand this the new car rows
    # from before website.ev_duplicates.
    today = date.fromisoformat(data["run_date"])
    rows: list[dict[str, Any]] = []
    on = None
    for key, dated in LISTS:
        day = (data.get("list_dates") or {}).get(dated)
        if not day:
            continue
        for r in data.get(key) or []:
            # A new car row says the day its page was read (read_on): on a day the site cut short, part of the list
            # comes from earlier days, and such a row is judged by its own day, not by the list's.
            read = r.get("read_on") or day
            if not r.get("price") or (max_age is not None and (today - date.fromisoformat(read)).days > max_age):
                continue
            if all(re.search(rf"\b{re.escape(str(w))}\b", r.get("name") or "", re.I) for w in words):
                rows.append(r)
                on = min(on or read, read)
    return sorted(rows, key=lambda r: r["price"]), on


def status(data: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The site data's `wanted` list: for each car its cheapest row, or no price with the owner's own note and link.
    The rows come through find(), the same match as the watcher's page, but of any age: New cars shows a card from a
    list that stood still, so the tile shows that price with the day it was read and never says "no price" above it."""
    out = []
    for item in items:
        if not item.get("name") or not item.get("match"):
            continue
        rows, on = find(data, list(item["match"]), max_age=None)
        best = rows[0] if rows else {}
        url = str(item.get("url") or "")
        out.append({"name": str(item["name"]), "price": best.get("price"), "on": on, "variants": len(rows),
                    "make": best.get("make"), "model": best.get("model"),
                    "url": url if url.startswith("https://") else None, "note": str(item.get("note") or "")})
    return out


def page(item: dict[str, Any], data: dict[str, Any]) -> str:
    name = str(item["name"])
    rows, on = find(data, list(item["match"]))
    offer, link, text = "", "/", f"{name}: no current Singapore list price."
    if rows:
        best = rows[0]
        url = best.get("url") if str(best.get("url") or "").startswith("https://") else None
        text = "; ".join(f"{r['name']} ${r['price']:,}" for r in rows) + f". List price with COE, read {on}."
        ld = {"@context": "https://schema.org", "@type": "Product", "name": name, "description": text,
              "offers": {"@type": "Offer", "price": best["price"], "priceCurrency": "SGD",
                         "availability": "https://schema.org/InStock", **({"url": url} if url else {})}}
        # a car name is scraped text: with every "<" escaped it cannot close the script block
        offer = '<script type="application/ld+json">' + json.dumps(ld).replace("<", "\\u003c") + "</script>"
        link = url or "/"
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex">'
            f'<meta name="color-scheme" content="light dark"><title>{html.escape(name)}</title>{offer}</head>'
            f'<body><p>{html.escape(text)}</p><p><a href="{html.escape(link, quote=True)}">Open</a></p></body></html>\n')


def write(data: dict[str, Any], items: list[dict[str, Any]], out_dir: Path | str) -> list[Path]:
    """One page per wanted car, each written whole (tmp then rename). The page of a car taken off the list is removed."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    done = []
    for item in items:
        if not item.get("name") or not item.get("match"):
            continue   # with no words every car on the list would match
        path = out / f"{slug(str(item['name']))}.html"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(page(item, data), encoding="utf-8")
        os.replace(tmp, path)
        done.append(path)
    for old in set(out.glob("*.html")) - set(done):
        old.unlink()
    return done


if __name__ == "__main__":
    from settings import load_config

    cfg = load_config()
    src = Path(cfg.get("site", {}).get("output", "data/site/data.json"))
    for p in write(json.loads(src.read_text(encoding="utf-8")), cfg.get("wanted") or [], src.parent / "wanted"):
        print(p)
