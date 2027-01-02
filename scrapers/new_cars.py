"""Every new car on Sgcarmart's price list, petrol and hybrid included, for the website.

Sgcarmart's new car listing (`sources.sgcarmart_new_listing`) is a React page whose server payload
carries `defaultSearchList`: 15 models per page with every variant's price, power, fuel economy and
transmission. `?page=N` on the search URL pages server side (checked 2026-10-17), so the whole list is
about 38 pages at the site's 30 second crawl delay, once a day, cached. The page count is the payload's
`lastPageNum` (checked 2027-01-01, through the browser). No model page is opened. The
electric models are here too, but the EV scraper's model pages carry range and battery, so the site
prefers those.

The listing's default order is Sgcarmart's popularity order: its Cat A and Cat B best seller lists appear
in the same order, the parallel import list nearly so (checked 2026-10-17). Each model's position, counting
every model once and skipping paid spotlight slots, is stored as `popularity` (1 is the most popular).

Sgcarmart also publishes three short best seller lists (`sources.sgcarmart_best_sellers`: Cat A, Cat B and
parallel imports, 8 models each). One more page a day, read right after page 1; each model on them gets
`best_list` and `best_pos`, and the website puts them first.

A day the site cuts short (on 2027-01-02, the first full run through the browser, its challenge page came after
24 pages): the pages read stay in the day cache, the next run asks first for the page read longest ago, and once
every page has a copy from the last `new_cars.carry_days` days the list is put together from them
(`newest_sightings`). Each row keeps the day its page was read. Before, a day that was cut short stored nothing.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from models import NewCarVariant
from scrapers.base import BaseScraper, ScraperUnavailable, SourceBlocked
from scrapers.used_common import is_commercial_model

log = logging.getLogger(__name__)

CHUNK = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)
PAGES = re.compile(r">\s*\d+\s*(?:<!-- -->)?\s*of\s*(?:<!-- -->)?\s*(\d+)\s*<")
LAST_PAGE = re.compile(r'\\?"lastPageNum\\?":\s*(\d+)')   # in the React payload, quotes escaped
LITRES = re.compile(r"(?<![\d.])(\d\.\d)(?![\d.])")
GOODS = re.compile(r"\b(van|truck|lorry|bus|minibus|pick[- ]?up|cargo|chassis|tipper|prime mover|tractor|coach)\b", re.I)


def _payload_text(html: str) -> str:
    """The decoded React payload chunk that holds the search list, or an empty string."""
    for m in CHUNK.finditer(html):
        if "defaultSearchList" in m.group(1):
            return json.loads('"' + m.group(1) + '"')
    return ""


def parse_search_list(html: str) -> list[dict[str, Any]]:
    """The page's models as plain dicts: id, make, model, slug, launchDate, subModels[...]."""
    text = _payload_text(html)
    key = '"defaultSearchList":'
    k = text.find(key)
    if k < 0:
        return []
    k += len(key)
    depth = 0
    for j in range(k, len(text)):
        if text[j] == "[":
            depth += 1
        elif text[j] == "]":
            depth -= 1
            if depth == 0:
                return json.loads(text[k:j + 1])
    return []


BEST_LISTS = (("catACoeCarList", "Cat A"), ("catBCoeCarList", "Cat B"), ("piCarList", "Parallel import"))


def parse_best_sellers(html: str) -> dict[Any, tuple[str, int]]:
    """{model id: (list name, position from 1)} from the best seller page's payload. A model on two lists
    keeps the better position."""
    text = _payload_text_with(html, "catACoeCarList")
    out: dict[Any, tuple[str, int]] = {}
    for key, name in BEST_LISTS:
        k = text.find(f'"{key}":')
        if k < 0:
            continue
        for pos, m in enumerate(_json_array(text, k + len(key) + 3), start=1):
            mid = m.get("id") or (m.get("make"), m.get("model"))
            if mid not in out or pos < out[mid][1]:
                out[mid] = (name, pos)
    return out


def _payload_text_with(html: str, marker: str) -> str:
    for m in CHUNK.finditer(html):
        if marker in m.group(1):
            return json.loads('"' + m.group(1) + '"')
    return ""


def _json_array(text: str, k: int) -> list[dict[str, Any]]:
    """The JSON array that starts at text[k]."""
    depth = 0
    for j in range(k, len(text)):
        if text[j] == "[":
            depth += 1
        elif text[j] == "]":
            depth -= 1
            if depth == 0:
                return json.loads(text[k:j + 1])
    return []


def parse_total_pages(html: str) -> int:
    """Pages in the listing: lastPageNum from the React payload, else the "1 of 38" pager text. The page as the
    browser draws it has no pager text, so the scrape stopped after page 1 (23 of 613 variants, December 2026)."""
    m = LAST_PAGE.search(html) or PAGES.search(html)
    return int(m.group(1)) if m else 1


def _key(m: dict[str, Any]) -> Any:
    """What makes two listing entries the same model: Sgcarmart's model id, else make and model."""
    return m.get("id") or (m.get("make"), m.get("model"))


def _spotlight(m: dict[str, Any]) -> bool:
    return bool((m.get("additionalProperties") or {}).get("isSpotlight"))


def sightings(read: dict[int, list[dict[str, Any]]], held: dict[int, list[tuple[date, Path]]],
              today: date) -> list[tuple[date, int, int, dict[str, Any]]]:
    """(day, page, place on the page, model) for every model on the pages read today (`read`, {page: its models}) and
    on the copies the day cache keeps from earlier days (`held`, {page: [(day, file)]}). A copy that cannot be read,
    or that carries no list, gives nothing: it does not stand for its page."""
    seen = [(today, n, i, m) for n, models in read.items() for i, m in enumerate(models)]
    for n, copies in held.items():
        for day, path in copies:
            try:
                models = parse_search_list(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:   # one damaged file must not stop the list until it is a week old
                log.warning("new car listing page %d: the copy of %s cannot be used: %s", n, day, exc)
                continue
            seen += [(day, n, i, m) for i, m in enumerate(models)]
    return seen


def newest_sightings(seen: list[tuple[date, int, int, dict[str, Any]]], today: date,
                     gaps: dict[int, int] | None = None) -> list[dict[str, Any]]:
    """The listing put together from pages read on different days (`sightings`), in listing order. Every model
    sighted is listed once:

    * its data (the price) from its newest sighting, marked `_read_on` with that day unless it is today's;
    * its place from its newest sighting in an ordinary slot, so a paid spotlight slot read today gives the price
      and never the rank.

    `gaps` {page: places} holds the places of a page with no copy at all.

    Given every copy of every page, as on a day the site stops the run, a model that changed page is not lost: the
    listing is in popularity order, and one that left page 8 for page 7 after page 7 was last read is on no current
    copy, but stays listed from its last sighting.

    ponytail: for the same reason a model Sgcarmart has taken off its list stays until its last sighting leaves the
    window (at most new_cars.carry_days), on the days the site stops the run. Upgrade path: drop a model once every
    page has been read again since its last sighting. And in the first days, before every model has a sighting, one
    that changes page between two mornings can be missed on both, until its new page is read again."""
    newest: dict[Any, tuple] = {}
    slot: dict[Any, tuple] = {}
    for s in sorted(seen, key=lambda s: (-s[0].toordinal(), s[1], s[2])):   # newest day first, then listing order
        newest.setdefault(_key(s[3]), s)
        if not _spotlight(s[3]):
            slot.setdefault(_key(s[3]), s)
    placed = [(n, -1, 0, {"gap": places}) for n, places in (gaps or {}).items()]
    for key, (day, n, i, m) in newest.items():
        if key in slot:
            n, i = slot[key][1], slot[key][2]
            if _spotlight(m):
                m = {**m, "additionalProperties": {**m["additionalProperties"], "isSpotlight": False}}
        placed.append((n, i, -day.toordinal(), m if day == today else {**m, "_read_on": day}))
    return [m for *_, m in sorted(placed, key=lambda t: t[:3])]


def fuel_of(slug: str, economy: str | None) -> str:
    """ev, hybrid, diesel or petrol from the slug and the listed economy unit."""
    low = slug.lower()
    if "km/kwh" in (economy or "").lower() or "electric" in low:
        return "ev"
    if "hybrid" in low or "phev" in low:
        return "hybrid"
    if "diesel" in low:
        return "diesel"
    return "petrol"


def engine_cc_estimate(*texts: str | None) -> Optional[int]:
    """Engine size from a litre figure in the variant or model name ("1.5 Turbo" is 1500 cc). Sgcarmart's
    list does not carry the exact capacity, so road tax from this is an estimate."""
    for t in texts:
        m = LITRES.search(t or "")
        if m and 0.6 <= float(m.group(1)) <= 8.0:
            return int(round(float(m.group(1)) * 1000))
    return None


class SgcarmartNewCarScraper(BaseScraper):
    name = "sgcarmart_new_cars"

    def __init__(self, cfg, user_agent, run_date=None, force=False):
        super().__init__(cfg, user_agent, run_date, force)
        self.ncfg = cfg.get("new_cars", {})
        self.url = cfg["sources"]["sgcarmart_new_listing"]
        self.exclude_makes = {m.lower() for m in self.ncfg.get("exclude_makes", [])}
        self.exclude_models = cfg["used"]["filters"].get("exclude_models", []) + self.ncfg.get("exclude_models", [])

    def parse(self, html: str) -> list[NewCarVariant]:
        """One page on its own, ranked from 1. run() ranks the whole listing."""
        return self.variants(parse_search_list(html))

    def variants(self, models: list[dict[str, Any]], best: dict[Any, tuple[str, int]] | None = None) -> list[NewCarVariant]:
        """Variants of every model in listing order. A model that shows up twice (a spotlight slot, an
        advert) keeps its first ordinary position; spotlight slots are paid and never set the rank. A
        {"gap": n} entry stands for a page that failed and holds its n places, so later ranks do not move.
        A model marked `_read_on` (newest_sightings) was read on that earlier day, and its rows say so."""
        ranks: dict[Any, int] = {}
        place = 0
        for m in models:
            if "gap" in m:
                place += m["gap"]
                continue
            key = _key(m)
            if not _spotlight(m) and key not in ranks:
                place += 1
                ranks[key] = place
        best = best or {}
        out: list[NewCarVariant] = []
        seen: set = set()
        for m in models:
            if "gap" in m:
                continue
            key = _key(m)
            if key in seen:
                continue
            seen.add(key)
            read_at = datetime.combine(m["_read_on"], datetime.min.time()) if m.get("_read_on") else datetime.now()
            make, model = str(m.get("make") or "").strip(), str(m.get("model") or "").strip()
            if not make or not model or make.lower() in self.exclude_makes:
                continue
            if GOODS.search(model) or is_commercial_model(f"{make} {model}", self.exclude_models):
                continue
            props = m.get("additionalProperties") or {}
            if props.get("isUpcoming") or props.get("isAvailable") is False:
                continue
            url = f"https://www.sgcarmart.com/new-cars/info/{m.get('id')}/{m.get('slug', '')}"
            for s in m.get("subModels") or []:
                price = s.get("price")
                if not price or s.get("isAvailable") is False:
                    continue
                flux = s.get("priceFluctuation") or {}
                power_bhp = s.get("power")
                out.append(NewCarVariant(
                    make=make, model=model, variant=str(s.get("name") or "").strip(),
                    fuel=fuel_of(str(m.get("slug") or ""), s.get("fuelEconomy")),
                    price_with_coe=int(price), price_includes_coe=bool(s.get("withCoe", True)),
                    power_kw=round(float(power_bhp) * 0.7457, 1) if power_bhp else None,
                    engine_cc=engine_cc_estimate(str(s.get("name") or ""), model),
                    fuel_economy=s.get("fuelEconomy") or None, transmission=s.get("transmission") or None,
                    price_change=int(flux["amount"]) if flux.get("amount") else None,
                    price_change_on=flux.get("date") or None,
                    launch_date=m.get("launchDate") or None, model_id=int(m.get("id") or 0) or None,
                    popularity=ranks.get(key), has_360=bool((m.get("image") or {}).get("has360")),
                    best_list=best[key][0] if key in best else None, best_pos=best[key][1] if key in best else None,
                    listing_url=url, source=self.name, scraped_at=read_at,
                ))
        return out

    def _today_or_earlier(self, url: str, days: int) -> str:
        """A page as read today, or its newest copy from the last `days` days once the site has stopped us."""
        try:
            return self.fetch_or_render(url)
        except SourceBlocked:
            copies = self.earlier_copies(url, days)
            if not copies:
                raise
            return copies[0][1].read_text(encoding="utf-8")

    def run(self) -> list[NewCarVariant]:
        def url(n: int) -> str:
            return self.url.format(page=n)

        first = self.fetch_or_render(url(1))
        top = parse_search_list(first)
        if not top:
            raise ScraperUnavailable("sgcarmart new car listing: no search list in the page, layout may have changed")
        pages = min(parse_total_pages(first), int(self.ncfg.get("max_pages", 45)))
        carry = int(self.ncfg.get("carry_days", 7))
        # The best seller lists come right after page 1. Asked last, theirs is the page a morning the site cuts short
        # never reaches, and the website would lose its best seller badges.
        best: dict[Any, tuple[str, int]] = {}
        if self.cfg["sources"].get("sgcarmart_best_sellers"):
            try:
                best = parse_best_sellers(self._today_or_earlier(self.cfg["sources"]["sgcarmart_best_sellers"], carry))
            except Exception as exc:
                log.warning("best seller lists unavailable: %s", exc)
        held = {n: self.earlier_copies(url(n), carry) for n in range(1, pages + 1)}
        read = {1: top}   # the pages read today
        stopped: Optional[SourceBlocked] = None
        # The page read longest ago goes first, and before it a page never read: on a day the site cuts short the
        # listing still moves on, and every page comes round within a few days.
        for n in sorted(range(2, pages + 1), key=lambda n: (held[n][0][0] if held[n] else date.min, n)):
            try:
                found = parse_search_list(self.fetch_or_render(url(n)))
                if not found:
                    # A page without its list is a failed page. Left in the day cache it would count as a copy on a
                    # later day, and that day's list would be stored with its models missing.
                    self._cache_path(url(n)).unlink(missing_ok=True)
                    raise ScraperUnavailable("no search list in the page")
                read[n] = found
            except SourceBlocked as exc:
                # The site stopped us, and a blocked host gets no more requests today (fetch_or_render raises at once).
                # The loop goes on all the same: on a second run that day, pages after this one are in the day cache.
                stopped = stopped or exc
            except Exception as exc:       # one bad page never loses the rest
                log.warning("new car listing page %d failed: %s", n, exc)
        unread = [n for n in range(2, pages + 1) if n not in read]
        if not unread:
            models = [m for n in range(1, pages + 1) for m in read[n]]
        else:
            # The site stopped us: the pages are from different days and a model may have moved between them, so every
            # copy of every page counts. It let us finish and a page failed: the other pages are today's, and only the
            # failed one needs its copies.
            seen = sightings(read, held if stopped else {n: held[n] for n in unread}, self.run_date)
            lost = sorted(set(unread) - {n for _, n, _, _ in seen})   # not read today, and no copy that counts
            if stopped and lost:
                # No full list yet, so the site keeps the last one. What was read today is in the day cache for the next run.
                log.info("new car listing: %d of %d pages read today, %d more kept from earlier days, %d not read yet",
                         len(read), pages, len(unread) - len(lost), len(lost))
                raise stopped
            models = newest_sightings(seen, self.run_date, {n: len(top) for n in lost})   # a lost page holds its places
            log.info("new car listing: %d of %d pages read today, the rest from the day cache as far back as %s",
                     len(read), pages, min((m["_read_on"] for m in models if "_read_on" in m), default=self.run_date))
        out = self.variants(models, best)
        if not out:
            raise ScraperUnavailable("sgcarmart new car listing: no variants parsed")
        return out


def scrape_new_cars(cfg: dict[str, Any], user_agent: str, run_date: date, force: bool = False) -> list[NewCarVariant]:
    scraper = SgcarmartNewCarScraper(cfg, user_agent, run_date, force)
    try:
        return scraper.run()
    finally:
        scraper.close()
