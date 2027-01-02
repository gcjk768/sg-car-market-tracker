"""Daily pipeline: run the scrapers and store what they find. website.py builds the site from the database.

Each scraper is isolated. When one fails its key goes into `unavailable` and the run continues, so a
single site changing layout never blocks the rest. main.py records `unavailable` as the run's health,
which scheduler.py and heal.py read to decide on a retry or a self repair.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

import vault
from ai import ClaudeCli
from coe_forecast import forecast
from db import Database
from models import FuelPrice
from scrapers.base import ScraperUnavailable, SourceBlocked
from scrapers.coe import DataGovCoeScraper, ensure_schedule, scrape_coe
from scrapers.fuel_cnergy import scrape_cnergy
from scrapers.fuel_price import pick_price, scrape_fuel_price
from scrapers.new_cars import scrape_new_cars
from scrapers.new_ev import exact_view360, scrape_new_evs, view360_links
from scrapers.official import scrape_official
from scrapers.registrations import scrape_body_types, scrape_registrations
from scrapers.used_carro import CarroUsedScraper
from scrapers.used_motorist import MotoristUsedScraper
from scrapers.used_sgcarmart import SgcarmartUsedScraper

log = logging.getLogger(__name__)

USED_SCRAPERS = {
    "sgcarmart": SgcarmartUsedScraper,
    "carro": CarroUsedScraper,
    "motorist": MotoristUsedScraper,
}

# Scrape steps per --section, in run order. The two Sgcarmart price lists come before its used cars and the 360
# viewer checks: those pages can wait, and only use what the lists leave of the day's page budget
# (general.browser_fallback.max_pages_per_day). The full listing comes before the EV model pages: its 38 pages carry
# every model on sale, an EV page carries one, and on a day the site cuts short the pages it allows must go to the
# listing. On 2027-01-02, the first full run through the browser, the EV pages ran first, the challenge page came
# after 24 of them, and the listing was never asked: a car launched on 2026-12-28 could not appear.
SECTION_STEPS = {
    "coe": ("coe",),
    "new": ("new_cars", "new_ev", "view360", "official"),
    "used": ("fuel", "used"),
    "all": ("fuel", "coe", "new_cars", "new_ev", "used", "view360", "official"),
}


class Pipeline:
    def __init__(self, cfg: dict[str, Any], db: Database, run_date: date, user_agent: str, force: bool = False):
        self.cfg = cfg
        self.db = db
        self.run_date = run_date
        self.ua = user_agent
        self.force = force
        self.unavailable: dict[str, str] = {}
        # The unavailable sections a site itself stopped (a 429, a captcha, repeated 403s): never retried or repaired.
        self.blocked: dict[str, str] = {}
        self.coe_forecasts: dict = {}
        self.ai = ClaudeCli(cfg)

    def run(self, section: str = "all") -> None:
        """Run the scrape steps of one section and store the results."""
        for step in SECTION_STEPS[section]:
            getattr(self, f"run_{step}")()

    def _down(self, key: str, exc: Exception) -> None:
        self.unavailable[key] = str(exc)
        if isinstance(exc, SourceBlocked):
            self.blocked[key] = str(exc)

    def _check_complete(self, table: str, rows: int) -> None:
        """Refuse a price list much shorter than the last one stored: the site shows the newest list, so a half read
        one would replace a full one (a self repair's dry runs did that in December 2026)."""
        share = float(self.cfg.get("resilience", {}).get("min_list_share", 0.6))
        last, day = self.db.last_list(table, self.run_date)
        if rows < share * last:
            raise ScraperUnavailable(f"only {rows} rows read against {last} on {day}, under {share:.0%}: not stored")

    # Steps

    def run_fuel(self) -> None:
        fp = scrape_fuel_price(self.cfg, self.ua, self.run_date, self.force)
        ice_cfg = self.cfg["costs"]["energy"]["ice"]
        station = ice_cfg.get("preferred_station")
        board = scrape_cnergy(self.cfg, self.ua, self.run_date, self.force) if station and station.lower() == "cnergy" else {}
        if board:
            if fp is None:
                fp = FuelPrice(observed_on=self.run_date, ron95_per_litre=0.0, source=self.cfg["sources"]["cnergy"])
            fp.station_prices = board
            grade95 = board.get("95", {})
            if grade95:
                use_member = ice_cfg.get("preferred_station_use_member_price", True)
                fp.by_brand.setdefault(station, grade95.get("member" if use_member and "member" in grade95 else "public", grade95.get("public")))
            if fp.by_brand:
                fp.ron95_per_litre = round(pick_price(fp.by_brand, ice_cfg.get("price_pick", "median"), ice_cfg.get("price_brand")), 2)
        elif station:
            # Not a failure worth flagging daily: Cnergy stopped publishing prices online in 2026.
            log.info("no %s price board today", station)
        if fp and fp.ron95_per_litre:
            self.db.upsert_fuel_price(fp)

    def run_coe(self) -> None:
        ensure_schedule(self.cfg, self.ua, self.run_date)
        try:
            results = scrape_coe(self.cfg, self.ua, self.run_date, self.force)
            self.db.upsert_coe_results(results)
        except Exception as exc:
            log.error("COE scrape failed: %s", exc)
            self.unavailable["coe"] = str(exc)
        self.backfill_coe_history()
        latest = self.db.latest_coe()
        self.make_coe_forecasts(latest)
        if vault.enabled():
            for r in latest:
                hist = self.db.coe_history(r.category.value, 2)
                vault.coe_result(r, r.quota_premium - hist[1].quota_premium if len(hist) == 2 else None)

    def backfill_coe_history(self) -> None:
        """Official history from data.gov.sg for tenders not stored yet, so the forecast has a window to work on."""
        fc = self.cfg["coe"].get("forecast", {})
        if not fc.get("enabled"):
            return
        scraper = DataGovCoeScraper(self.cfg, self.ua, self.run_date, self.force)
        try:
            self.db.drop_coe_source(scraper.name)  # rebuilt from the official history, so a date fixed by the schedule never doubles
            have = self.db.coe_keys()
            rows = scraper.history(fc["history_exercises"])
            self.db.upsert_coe_results(r for r in rows if (r.tender_date.isoformat(), r.category.value) not in have)
            self.db.fill_coe_details(r for r in rows if (r.tender_date.isoformat(), r.category.value) in have)
        except Exception as exc:
            log.warning("COE history backfill failed: %s", exc)
        finally:
            scraper.close()

    def make_coe_forecasts(self, latest: list) -> None:
        fc = self.cfg["coe"].get("forecast", {})
        self.coe_forecasts = {}
        if not fc.get("enabled"):
            return
        for r in latest:
            f = forecast(self.db.coe_history(r.category.value, fc["window"] + 1), fc)
            if f:
                self.coe_forecasts[f.category] = f
        if self.coe_forecasts:
            vault.event("🔮", "coe forecast", ", ".join(f"Cat {c} {f.point:,} ({f.low:,} to {f.high:,})" for c, f in sorted(self.coe_forecasts.items())))

    def run_used(self) -> None:
        for name, cls in USED_SCRAPERS.items():
            ok = True   # every results page of both searches was read, so a car not seen today is gone
            for group in ("ev", "ice"):
                if name not in self.cfg["used"]["searches"][group]["urls"]:
                    continue  # source switched off in config.yaml
                scraper = cls(self.cfg, self.ua, self.run_date, self.force, group=group, ai=self.ai)
                try:
                    listings = scraper.run()
                    stats = self.db.upsert_used_listings(listings, self.run_date)
                    # On today's results pages but their own page failed or was never asked: still listed, not gone.
                    self.db.seen_today(name, scraper.unread, self.run_date)
                    ok = ok and not scraper.pages_missed
                    log.info("%s %s: %d listings, %d new, %d drops, %d pages not read", name, group, len(listings),
                             stats["new"], stats["drops"], len(scraper.unread))
                    vault.event("🔎", f"scraped {name} {group}", f"{len(listings)} listings, {stats['new']} new, {stats['drops']} drops")
                    if scraper.blocked:
                        self._down(f"used {name} {group}", scraper.blocked)
                        vault.event("⚠️", f"{name} {group} blocked", str(scraper.blocked)[:160])
                except Exception as exc:
                    ok = False
                    log.error("used scraper %s %s failed: %s", name, group, exc)
                    self._down(f"used {name} {group}", exc)
                    vault.event("⚠️", f"{name} {group} unavailable", str(exc)[:160])
                finally:
                    scraper.close()
            if ok:
                vault.cars_gone(self.db, name, self.run_date)
                self.db.mark_gone(name, self.run_date)
        vault.track_cars(self.db.active_listings(), self.run_date)
        # The site ranks used cars by their brand's new registrations (LTA table M03).
        if self.cfg["used"].get("rank_by", "sales") == "sales" and not scrape_registrations(self.cfg, self.ua, self.run_date, self.force):
            self.unavailable["best selling used"] = "LTA registrations could not be read, used cars shown in value order"

    def run_new_ev(self) -> None:
        try:
            variants, notes = scrape_new_evs(self.cfg, self.ua, self.run_date, self.force)
            self._check_complete("new_ev_prices", len(variants))
            self.db.upsert_new_ev(variants, self.run_date)
            self.db.put_view360(view360_links(variants), self.run_date, exact=True)
            if notes:
                log.info("brand page check: %s", "; ".join(f"{k}: {v}" for k, v in sorted(notes.items())))
        except Exception as exc:
            log.error("new EV scrape failed: %s", exc)
            self._down("new_ev", exc)
        # The site ranks new EVs by their brand's registrations per body type (LTA table M03 by body type).
        if (self.db.new_ev_on(self.run_date) and self.cfg["new_ev"].get("rank_by", "sales") == "sales"
                and not scrape_body_types(self.cfg, self.ua, self.run_date, self.force)):
            self.unavailable["best selling EV"] = "LTA registrations by body type could not be read, list shown in value order"

    def run_new_cars(self) -> None:
        """The full Sgcarmart new car list."""
        if not self.cfg.get("new_cars", {}).get("enabled"):
            return
        try:
            variants = scrape_new_cars(self.cfg, self.ua, self.run_date, self.force)
            self._check_complete("new_car_prices", len(variants))
            self.db.upsert_new_cars(variants, self.run_date)
            # the listing says which models have a 360 view; the EV pages give the exact viewer for some
            self.db.put_view360({v.model_id: v.listing_url for v in variants if v.has_360 and v.model_id}, self.run_date, exact=False,
                                gone={v.model_id for v in variants if v.model_id and not v.has_360})
            # On a day the site cut short, part of the list comes from pages read on earlier days (scrapers/new_cars.py).
            earlier = [v.scraped_at.date() for v in variants if v.scraped_at.date() < self.run_date]
            note = f", {len(earlier)} of them read on earlier days, back to {min(earlier)}" if earlier else ""
            log.info("new car listing: %d variants%s", len(variants), note)
            vault.event("🚗", "scraped new car list",
                        f"{len(variants)} variants, {len({(v.make, v.model) for v in variants})} models{note}")
        except Exception as exc:
            log.error("new car listing failed: %s", exc)
            self._down("new_cars", exc)

    def run_view360(self) -> None:
        """Exact 360 viewer links for the models whose page the EV scraper does not open: a capped number of
        model pages a run, oldest check first. A page without a viewer is not opened again for the recheck days."""
        nc = self.cfg.get("new_cars", {})
        if not nc.get("enabled"):
            return
        try:
            todo = self.db.view360_to_check(self.run_date, nc.get("view360_recheck_days", 30), nc.get("view360_pages_per_run", 30))
            if not todo:
                return
            links, checked = exact_view360(self.cfg, self.ua, self.run_date, self.force, todo)
            self.db.put_view360(links, self.run_date, exact=True)
            self.db.view360_checked(checked, self.run_date)
            log.info("360 viewer check: %d model pages, %d exact links", len(checked), len(links))
            vault.event("🔄", "360 viewer check", f"{len(checked)} model pages, {len(links)} exact links")
        except Exception as exc:
            log.error("360 viewer check failed: %s", exc)   # links only; the site keeps the model page link

    def run_official(self) -> None:
        """Prices from the brands' own websites."""
        if not self.cfg.get("official", {}).get("enabled"):
            return
        try:
            prices, status = scrape_official(self.cfg, self.ua, self.run_date, self.force)
            answered = {p.make for p in prices}
            self.db.upsert_official([p.as_row() for p in prices], self.run_date, answered)
            log.info("official prices: %d rows; %s", len(prices), "; ".join(f"{k} {v}" for k, v in sorted(status.items())))
            vault.event("🏷", "official prices", f"{len(prices)} rows from {len(answered)} brands")
        except Exception as exc:
            log.error("official prices failed: %s", exc)
            self.unavailable["official"] = str(exc)
