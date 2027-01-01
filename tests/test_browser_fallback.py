"""The Sgcarmart route since 2027-01-01 (BaseScraper.fetch_or_render): a plain GET first, the NAS browser once the plain
client is refused, and the stop rule that holds in the browser too. No test here leaves the machine: the plain client
and the browser both answer from the `web` fixture."""
import json
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from db import Database
from models import Drivetrain, NewCarVariant, UsedListing
from scrapers.base import BaseScraper, BudgetSpent, HttpBlocked, SourceBlocked
from scrapers.new_cars import SgcarmartNewCarScraper
from scrapers.new_ev import SgcarmartNewEvScraper
from scrapers.used_sgcarmart import SgcarmartUsedScraper

FIX = Path(__file__).resolve().parent.parent / "fixtures"
DAY = date(2027, 1, 1)
SITE = "https://cars.example"
PAGE = "<html>" + "a full page " * 3000 + "</html>"   # long, like a real page
CHALLENGE = "<html><title>Just a moment...</title>Verify you are human</html>"


class Reader(BaseScraper):
    def parse(self, html):
        return []

    def run(self):
        return []


class Web:
    """What the site answers, {url: status or text}, to the plain client and to the browser, and every ask made."""

    def __init__(self):
        self.plain, self.browser, self.asked = {}, {}, []
        self.draw = lambda url: PAGE   # the browser's answer for a url not in `browser`

    def kinds(self):
        return [kind for kind, _ in self.asked]


@pytest.fixture
def web(cfg, tmp_path, monkeypatch):
    cfg["general"].update(cache_dir=str(tmp_path / "cache"), max_retries=3)
    web = Web()
    web.cfg = cfg

    def get(self, url, **kw):   # the plain client refuses every page it has no answer for
        web.asked.append(("plain", str(url)))
        answer = web.plain.get(str(url), 403)
        request = httpx.Request("GET", str(url))
        return httpx.Response(answer, request=request) if isinstance(answer, int) else httpx.Response(200, text=answer, request=request)

    def rendered(self, url, **kw):
        cached = self._read_cache(url)
        if cached is not None:
            return cached
        web.asked.append(("browser", url))
        answer = web.browser.get(url, web.draw(url))
        if isinstance(answer, int):
            exc = HttpBlocked(f"{answer} for {url}")
            exc.status = answer
            raise exc
        self._write_cache(url, answer)
        return answer

    monkeypatch.setattr(httpx.Client, "get", get)
    monkeypatch.setattr(BaseScraper, "fetch_rendered", rendered)
    monkeypatch.setattr(BaseScraper, "_allowed", lambda self, url: True)
    monkeypatch.setattr("scrapers.base._Throttle.wait", lambda self, domain: None)
    web.reader = lambda day=DAY: Reader(cfg, "honest-ua", day)
    web.state = lambda host="cars.example": json.loads((tmp_path / "cache" / "source_state.json").read_text())[host]
    return web


def test_a_403_goes_to_the_browser_once_and_the_host_is_remembered(web):
    a, b = f"{SITE}/a", f"{SITE}/b"
    s = web.reader()
    assert s.fetch_or_render(a) == PAGE
    assert web.asked == [("plain", a), ("browser", a)]              # refused plainly, read once through the browser
    assert s.fetch_or_render(b) == PAGE and web.asked[2:] == [("browser", b)]   # later pages go straight to the browser
    assert s.fetch_or_render(a) == PAGE and len(web.asked) == 3     # and the day cache still holds
    assert web.state()["browser_since"] == "2027-01-01"
    web.asked.clear()
    web.reader(DAY + timedelta(days=1)).fetch_or_render(a)          # the next day's run remembers
    assert web.asked == [("browser", a)]
    web.asked.clear()
    web.reader(DAY + timedelta(days=7)).fetch_or_render(a)          # a week on the plain client is tried once more
    assert web.asked == [("plain", a), ("browser", a)] and web.state()["browser_since"] == "2027-01-08"
    web.plain = {a: PAGE, b: PAGE}                                  # the site answers the plain client again
    web.asked.clear()
    later = web.reader(DAY + timedelta(days=14))
    later.fetch_or_render(a)
    later.fetch_or_render(b)
    assert web.asked == [("plain", a), ("plain", b)] and "browser_since" not in web.state()


@pytest.mark.parametrize("where, answer", [("plain", 429), ("browser", 429), ("plain", CHALLENGE), ("browser", CHALLENGE)])
def test_a_429_or_a_challenge_page_blocks_the_host_for_the_day(web, where, answer):
    a, b = f"{SITE}/a", f"{SITE}/b"
    getattr(web, where)[a] = answer
    s = web.reader()
    with pytest.raises(SourceBlocked):
        s.fetch_or_render(a)
    asked = list(web.asked)
    assert asked == [("plain", a)] + ([("browser", a)] if where == "browser" else [])   # asked once, a 429 is never retried
    with pytest.raises(SourceBlocked):
        s.fetch_or_render(b)                                        # no more requests to the host today
    with pytest.raises(SourceBlocked):
        web.reader().fetch_or_render(a)                             # nor from a later run the same day
    assert web.asked == asked and s._read_cache(a) is None          # and a challenge page is never kept as the page
    state = web.state()
    assert state["blocked_on"] == "2027-01-01" and ("429" in state["blocked_why"] or "challenge" in state["blocked_why"])
    web.plain, web.browser = {a: PAGE}, {}
    assert web.reader(DAY + timedelta(days=1)).fetch_or_render(a) == PAGE   # the next day it is asked again


def test_a_403_in_the_browser_fails_that_page_only_and_three_in_a_day_block_the_host(web):
    url = f"{SITE}/{{}}".format
    web.browser = {url(1): 403, url(3): 403, url(5): 403}
    s = web.reader()
    for n, refused in ((1, True), (1, True), (2, False), (3, True), (4, False)):
        if refused:
            with pytest.raises(HttpBlocked) as failed:
                s.fetch_or_render(url(n), js=True)
            assert not isinstance(failed.value, SourceBlocked)      # the page fails, the host is still read
        else:
            assert s.fetch_or_render(url(n), js=True) == PAGE
    assert web.asked.count(("browser", url(1))) == 1                # a refused page is not asked again that day
    with pytest.raises(SourceBlocked, match="3 pages refused"):
        s.fetch_or_render(url(5), js=True)
    with pytest.raises(SourceBlocked):
        s.fetch_or_render(url(6), js=True)
    assert ("browser", url(6)) not in web.asked and "plain" not in web.kinds()   # js=True never asks plainly


def test_a_challenge_page_served_with_a_403_blocks_the_host_at_once(cfg, tmp_path, monkeypatch):
    """The real fetch_rendered: most challenge pages come with a 403, which must not count as one refused page."""
    class Page:
        goto = staticmethod(lambda url, **kw: SimpleNamespace(status=403))
        content = staticmethod(lambda: "<html><title>Just a moment...</title>")

    @contextmanager
    def browser(self):
        yield Page

    monkeypatch.setattr(BaseScraper, "_browser_page", browser)
    monkeypatch.setattr(BaseScraper, "_allowed_in_browser", lambda self, url: True)
    monkeypatch.setattr("scrapers.base._Throttle.wait", lambda self, host: None)
    cfg["general"]["cache_dir"] = str(tmp_path / "cache")
    s = SgcarmartNewCarScraper(cfg, "test", DAY)
    with pytest.raises(SourceBlocked, match="challenge page in the browser"):
        s.fetch_or_render(f"{SITE}/1", js=True)


def test_two_403s_in_a_row_block_the_host(web):
    web.browser = {f"{SITE}/1": 403, f"{SITE}/2": 403}
    s = web.reader()
    with pytest.raises(HttpBlocked):
        s.fetch_or_render(f"{SITE}/1", js=True)
    with pytest.raises(SourceBlocked, match="2 in a row"):
        s.fetch_or_render(f"{SITE}/2", js=True)


def test_the_days_page_budget_stops_the_pages_that_can_wait_and_never_a_list(web):
    web.cfg["general"]["browser_fallback"]["max_pages_per_day"] = 3
    url = f"{SITE}/{{}}".format
    s = web.reader()
    for n in (1, 2, 3):
        s.fetch_or_render(url(n), js=True, spare=True)
    with pytest.raises(BudgetSpent):
        s.fetch_or_render(url(4), js=True, spare=True)              # a used car's page, a 360 viewer check: tomorrow
    assert s.fetch_or_render(url(1), js=True, spare=True) == PAGE   # the day cache still answers
    assert s.fetch_or_render(url(5), js=True) == PAGE               # a list page is never cut
    assert web.kinds() == ["browser"] * 4 and web.state()["pages"] == 4
    assert web.reader(DAY + timedelta(days=1)).fetch_or_render(url(4), js=True, spare=True) == PAGE


# The Sgcarmart scrapers on that route


def _sgcarmart(url: str) -> str:
    """Fixture pages by the shape of the Sgcarmart link."""
    name = ("sgcarmart_used_list.html" if "/used-cars/listing" in url else "sgcarmart_used_detail.html" if "/used" in url
            else "sgcarmart_best_sellers.html" if "best-selling" in url else "sgcarmart_new_listing.html" if "/listing/" in url
            else "sgcarmart_ev_index_live.html" if url.endswith("/electric-vehicle") else "sgcarmart_new_model_live.html")
    return (FIX / name).read_text(encoding="utf-8")


def test_the_sgcarmart_scrapers_read_through_the_browser_when_the_plain_client_is_refused(web):
    web.draw = _sgcarmart
    cfg = web.cfg
    cfg["new_cars"]["max_pages"] = 3
    cfg["new_ev"].update(max_model_pages=2, extra_model_urls=[])
    cfg["used"]["max_list_pages"] = 1
    cars = SgcarmartNewCarScraper(cfg, "honest-ua", DAY).run()
    assert len({(v.make, v.model) for v in cars}) >= 10
    assert web.kinds() == ["plain"] + ["browser"] * 4               # one refusal, then pages 1 to 3 and the best sellers
    web.asked.clear()
    evs = SgcarmartNewEvScraper(cfg, "honest-ua", DAY).run()
    assert evs and web.kinds() == ["browser"] * 3                   # the index and two model pages, none asked plainly
    web.asked.clear()
    used = SgcarmartUsedScraper(cfg, "honest-ua", DAY, group="ev")
    assert [l.listing_id for l in used.run()] == ["1401001", "1401002", "1401003"]
    assert web.kinds() == ["browser"] * 4 and used.unread == [] and used.blocked is None
    assert web.state("www.sgcarmart.com")["browser_since"] == "2027-01-01"


def _used_pipeline(web, tmp_path, monkeypatch):
    """A pipeline that reads Sgcarmart's used cars only, over a database that saw four cars yesterday: the three on
    the results page and one that has left the site since."""
    import pipeline as pl

    web.draw = _sgcarmart
    cfg = web.cfg
    cfg["used"]["max_list_pages"] = 1
    for group in ("ev", "ice"):
        urls = cfg["used"]["searches"][group]["urls"]
        cfg["used"]["searches"][group]["urls"] = {"sgcarmart": urls["sgcarmart"]}
    monkeypatch.setattr(pl, "scrape_registrations", lambda *a, **k: ({}, []))
    db = Database(tmp_path / "cars.db")
    db.upsert_used_listings([UsedListing(source="sgcarmart", listing_id=i, url=f"https://x/{i}", make="BYD", model="Atto 3",
                                         drivetrain=Drivetrain.ev, price=100000) for i in ("1401001", "1401002", "1401003", "1400999")],
                            DAY - timedelta(days=1))
    rows = lambda: {r["listing_id"]: (r["status"], r["last_seen"]) for r in db.conn.execute("SELECT * FROM used_listings")}  # noqa: E731
    return pl.Pipeline(cfg, db, DAY, "honest-ua"), rows


SECOND_CAR = "https://www.sgcarmart.com/used_cars/info.php?ID=1401002"


def test_a_car_whose_page_failed_today_is_never_marked_gone(web, tmp_path, monkeypatch):
    p, rows = _used_pipeline(web, tmp_path, monkeypatch)
    web.browser[SECOND_CAR] = 403                                   # one page refused: that page only
    p.run_used()
    assert p.unavailable == {} and p.blocked == {}
    assert rows() == {"1401001": ("active", "2027-01-01"), "1401002": ("active", "2027-01-01"),   # still on the results page
                      "1401003": ("active", "2027-01-01"), "1400999": ("gone", "2026-12-31")}      # left the site


def test_car_pages_over_the_days_budget_wait_and_stay_listed(web, tmp_path, monkeypatch):
    p, rows = _used_pipeline(web, tmp_path, monkeypatch)
    web.cfg["general"]["browser_fallback"]["max_pages_per_day"] = 2   # a results page and one car
    p.run_used()
    assert p.unavailable == {} and p.blocked == {}                  # our own budget is no fault and no block
    assert rows() == {"1401001": ("active", "2027-01-01"), "1401002": ("active", "2027-01-01"),
                      "1401003": ("active", "2027-01-01"), "1400999": ("gone", "2026-12-31")}
    # the first results page, the first car (refused plainly, then drawn), the second results page, and no more
    assert web.kinds() == ["browser", "plain", "browser", "browser"] and web.state("www.sgcarmart.com")["pages"] == 3


def test_a_block_midway_keeps_what_was_read_and_marks_nothing_gone(web, tmp_path, monkeypatch):
    p, rows = _used_pipeline(web, tmp_path, monkeypatch)
    web.browser[SECOND_CAR] = 429
    p.run_used()
    assert set(p.blocked) == {"used sgcarmart ev", "used sgcarmart ice"} and set(p.unavailable) == set(p.blocked)
    got = rows()
    assert got["1401001"] == ("active", "2027-01-01")               # read before the block
    assert got["1401002"] == ("active", "2027-01-01") and got["1401003"] == ("active", "2027-01-01")   # listed, not read
    assert got["1400999"] == ("active", "2026-12-31")               # the other search never ran: nothing is marked gone
    assert web.kinds().count("browser") == 3                        # results page, first car, the refused second car


def test_a_half_read_price_list_never_replaces_a_full_one(cfg, tmp_path, monkeypatch):
    import pipeline as pl

    full = [NewCarVariant(make="X", model=f"M{i}", fuel="petrol", price_with_coe=100000 + i, model_id=i + 1, listing_url="u", source="t")
            for i in range(10)]
    db = Database(tmp_path / "cars.db")
    db.upsert_new_cars(full, date(2026, 12, 11))
    p = pl.Pipeline(cfg, db, DAY, "ua")
    monkeypatch.setattr(pl, "scrape_new_cars", lambda *a, **k: full[:5])
    p.run_new_cars()
    assert "only 5 rows read against 10 on 2026-12-11" in p.unavailable["new_cars"] and p.blocked == {}
    assert db.latest_new_cars_date() == date(2026, 12, 11)          # the site keeps showing the full list
    p.unavailable.clear()
    monkeypatch.setattr(pl, "scrape_new_cars", lambda *a, **k: full[:6])   # resilience.min_list_share is 0.6
    p.run_new_cars()
    assert p.unavailable == {} and db.latest_new_cars_date() == DAY
