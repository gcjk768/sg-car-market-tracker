"""Shared logic for the used car scrapers.

Each site scraper only has to say how to recognise a listing link on a results page and how
its detail page labels the fields. Everything else (paging, detail fetching, label mapping,
make and model splitting, drivetrain detection) lives here.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any, ClassVar, Optional
from urllib.parse import urljoin

from selectolax.parser import HTMLParser, Node

from models import Drivetrain, UsedListing
from scrapers.base import BaseScraper, BudgetSpent, ScraperUnavailable, SourceBlocked
from scrapers.parse_utils import (
    clean,
    contains_any,
    first_match,
    label_values,
    parse_date,
    parse_int,
    parse_km,
    parse_money,
    parse_number,
    parse_years,
    text_of,
)

log = logging.getLogger(__name__)

KNOWN_MAKES = [
    "Alfa Romeo", "Aston Martin", "Audi", "BMW", "BYD", "Bentley", "Chery", "Citroen", "Cupra",
    "Deepal", "DS", "Ferrari", "Fiat", "Ford", "GAC Aion", "Aion", "Geely", "Genesis", "Honda",
    "Hyundai", "Jaguar", "Jeep", "Kia", "Lamborghini", "Land Rover", "Lexus", "Lotus", "MG",
    "Maserati", "Mazda", "Mercedes-Benz", "Mercedes", "Mini", "Mitsubishi", "Nissan", "Omoda",
    "Opel", "Peugeot", "Polestar", "Porsche", "Renault", "Rolls-Royce", "Seat", "Skoda", "Smart",
    "Subaru", "Suzuki", "Tesla", "Toyota", "Volkswagen", "Volvo", "Xpeng", "Zeekr", "Ora", "Lynk & Co",
    "Jaecoo", "Leapmotor", "Nio", "Maxus", "Perodua", "Proton", "Infiniti", "Rover", "Saab",
]
_MAKES_LOWER = sorted(((m.lower(), m) for m in KNOWN_MAKES), key=lambda t: -len(t[0]))

_INT_FIELDS = {"price", "depreciation_per_year", "mileage_km", "owners", "omv", "arf", "dereg_value", "engine_cc"}
_FLOAT_FIELDS = {"power_kw", "coe_years_remaining"}

# "ev" is matched as a whole word in detect_drivetrain: a bare " ev" also matched Suzuki "Every".
EV_WORDS = ("electric", "bev", "kwh")
HYBRID_WORDS = ("hybrid", "phev", "plug-in", "e:hev", "e-power", "mild hybrid", "mhev", "petrol-electric", "diesel-electric")
ICE_WORDS = (" petrol ", " diesel ")


def split_make_model(title: str) -> tuple[str, str, str]:
    """'BYD Atto 3 Electric Dynamic 60.5kWh' becomes ('BYD', 'Atto 3', 'Electric Dynamic 60.5kWh')."""
    t = clean(title)
    low = t.lower()
    make = ""
    for lm, m in _MAKES_LOWER:
        if low.startswith(lm + " ") or low == lm:
            make = m
            t = t[len(lm):].strip()
            break
    tokens = t.split()
    if not make:
        make = tokens[0] if tokens else ""
        tokens = tokens[1:]
    # Model is the first token plus a second one when it is short or numeric (Atto 3, Model 3, Ioniq 5).
    if not tokens:
        return make, "", ""
    model = tokens[0]
    rest = tokens[1:]
    if rest and (len(rest[0]) <= 2 or rest[0][0].isdigit() and len(rest[0]) <= 3):
        model += " " + rest[0]
        rest = rest[1:]
    return make, model, " ".join(rest)


def _coe_left_years(text: str) -> Optional[float]:
    """'7yrs 10mths 24days' or the short card form '5y 8m'."""
    years = parse_years(text)
    if years is not None:
        return years
    y = re.search(r"(\d+)\s*y\b", text)
    m = re.search(r"(\d+)\s*m\b", text)
    if not y and not m:
        return None
    return (int(y.group(1)) if y else 0) + (int(m.group(1)) / 12 if m else 0)


def detect_drivetrain(text: str, default: Drivetrain) -> Drivetrain:
    """Hybrid, then EV, then petrol or diesel words; the search's default only when the text names
    no fuel. A petrol van found by the electric car search must not land in the EV list."""
    low = " " + text.lower() + " "
    if any(w in low for w in HYBRID_WORDS):
        return Drivetrain.hybrid
    if any(w in low for w in EV_WORDS) or re.search(r"\bev\b", low):
        return Drivetrain.ev
    if any(w in low for w in ICE_WORDS):
        return Drivetrain.ice
    return default


def is_commercial_model(title: str, models: list[str]) -> bool:
    """True when a goods vehicle model name (Town Ace, N-Van) appears as whole words in the title."""
    low = " " + re.sub(r"[^a-z0-9]+", " ", title.lower()) + " "
    return any(f" {re.sub(r'[^a-z0-9]+', ' ', m.lower()).strip()} " in low for m in models)


class UsedScraperBase(BaseScraper):
    """Walk result pages, open detail pages, return UsedListing models."""

    name: ClassVar[str] = "used"
    listing_href: ClassVar[re.Pattern] = re.compile(r"$^")
    needs_js: ClassVar[bool] = False
    # Marks a sold car on the detail page. Sold pages show no price, so the unlabelled price
    # fallback would read the COE premium instead.
    sold_marker: ClassVar[Optional[re.Pattern]] = None
    # Site specific label synonyms, lower case, checked before the generic ones.
    labels: ClassVar[dict[str, tuple[str, ...]]] = {}
    # The listing's main photo on its detail page: CSS selector and the attribute holding the link.
    photo: ClassVar[tuple[str, str]] = ('meta[property="og:image"]', "content")

    GENERIC_LABELS: ClassVar[dict[str, tuple[str, ...]]] = {
        "price": ("price", "asking"),
        "depreciation": ("depreciation", "depre"),
        "reg_date": ("reg date", "registration date", "registered", "reg. date", "original reg"),
        "mileage": ("mileage", "odometer"),
        "owners": ("owner",),
        "coe": ("coe expiry", "coe left", "coe", "certificate of entitlement"),
        "omv": ("omv", "open market"),
        "arf": ("arf", "additional registration"),
        "dereg": ("dereg value", "deregistration value", "paper value", "dereg"),
        "engine_cc": ("engine cap", "engine capacity", "engine", "displacement"),
        "power": ("power", "motor power", "max power"),
        "fuel": ("fuel type", "fuel", "drivetrain"),
        "seller": ("seller type", "seller", "listed by", "sold by", "dealer"),
        "battery": ("battery health", "state of health", "soh", "battery report", "battery"),
        "year": ("manufactured", "year of manufacture", "year"),
        "vehicle_type": ("type of vehicle", "vehicle type", "body type", "category"),
        "description": ("description", "features", "remarks", "accessories", "vehicle description"),
    }

    def __init__(self, cfg: dict[str, Any], user_agent: str, run_date: date | None = None, force: bool = False, group: str = "ev", ai=None):
        super().__init__(cfg, user_agent, run_date, force)
        self.ai = ai
        self.group = group
        self.default_drivetrain = Drivetrain.ev if group == "ev" else Drivetrain.ice
        used_cfg = cfg["used"]
        self.max_list_pages = used_cfg.get("max_list_pages", 3)
        self.max_details = used_cfg.get("max_detail_pages_per_search", 40)
        self.search_url = used_cfg["searches"][group]["urls"][self.name]
        # Search URLs take {price_max} and {year_min} from the filters, so the sites only list
        # cars that can pass. year_min is the stricter of the age limit and the COE left rule.
        f = used_cfg["filters"]
        ages = f["max_age_years"]
        max_age = ages["ev"] if group == "ev" else max(ages["ice"], ages["hybrid"])
        coe_age = int(f.get("coe_term_years", 10) - f.get("min_coe_years_remaining", 0))
        self.url_params = {"price_max": f.get("price_ceiling_sgd", ""), "year_min": self.run_date.year - min(max_age, coe_age)}
        self.flag_keywords = used_cfg["filters"]["exclude_keywords"]
        # What run() tells the pipeline besides the listings: cars on today's results pages whose own page could not
        # be read (still listed, so never marked gone), whether a results page was missed, and the block that stopped it.
        self.unread: list[str] = []
        self.pages_missed = False
        self.blocked: Optional[SourceBlocked] = None

    # Result pages

    def _get(self, url: str) -> str:
        return self.fetch_rendered(url) if self.needs_js else self.fetch(url)

    def parse(self, html: str) -> list[dict[str, Any]]:
        """Cards from a results page: listing_id, url, title, price and any inline fields."""
        tree = HTMLParser(html)
        cards: dict[str, dict[str, Any]] = {}
        for a in tree.css("a[href]"):
            href = a.attributes.get("href") or ""  # a bare <a href> gives None
            m = self.listing_href.search(href)
            if not m:
                continue
            listing_id = m.group("id")
            if listing_id in cards:
                continue
            container = self._card_container(a, listing_id)
            title = text_of(a) or text_of(container.css_first("h1, h2, h3, h4, .title"))
            card_text = text_of(container)
            card: dict[str, Any] = {
                "listing_id": listing_id,
                "url": urljoin(self.search_url, href),
                "title": title if len(title) > 3 else card_text[:80],
                "price": self._price_from_text(card_text),
                "text": card_text,
            }
            cards[listing_id] = card
        return list(cards.values())

    def _card_container(self, a: Node, listing_id: str) -> Node:
        """Climb from the link to its card, never into a parent that holds another listing.

        A sold card shows no price, so climbing until a "$" appears would reach the whole list
        and give every sold card its neighbour's text and price.
        """
        node = a
        for _ in range(6):
            parent = node.parent
            if parent is None or parent.tag in ("body", "html"):
                break
            ids = {m.group("id") for x in parent.css("a[href]") if (m := self.listing_href.search(x.attributes.get("href") or ""))}
            if ids - {listing_id}:
                break
            node = parent
            if "$" in text_of(node):
                return node
        return node

    @staticmethod
    def _depre_from_text(text: str) -> Optional[int]:
        """Unlabelled depreciation written as "$18,681/yr"."""
        m = re.search(r"\$\s*(\d[\d,]{3,})\s*/\s*yr", text)
        return parse_money(m.group(1)) if m else None

    @staticmethod
    def _price_from_text(text: str) -> Optional[int]:
        # Skip "$18,681/yr" depreciation and "$1,376/mth" instalments that sit next to the price.
        m = re.search(r"S?\$\s*\d[\d,]{4,}(?![\d,]|\s*/)", text)
        return parse_money(m.group(0)) if m else None

    # Detail pages

    def _label(self, values: dict[str, str], key: str) -> Optional[str]:
        needles = self.labels.get(key, ()) + self.GENERIC_LABELS.get(key, ())
        return first_match(values, *needles)

    def parse_detail(self, html: str, card: dict[str, Any]) -> UsedListing:
        if self.sold_marker is not None and self.sold_marker.search(html):
            raise ScraperUnavailable(f"{self.name}: {card['url']} is sold")
        tree = HTMLParser(html)
        # Site menus carry words like "Scrap / Export" that would flag every car.
        for node in tree.css("script, style, noscript, nav, header, footer"):
            node.decompose()
        values = label_values(tree)
        page_text = text_of(tree.body) if tree.body else clean(html)
        title = text_of(tree.css_first("h1")) or card["title"]
        make, model, variant = split_make_model(title)

        # An unlabelled price is the first plain amount after the title, before the spec table,
        # where the next amounts are the COE premium, OMV and road tax.
        after_title = page_text[page_text.find(title):] if title in page_text else ""
        specs = re.search(r"\b(?:Registration Date|Reg Date)\b", after_title)
        if specs:
            after_title = after_title[: specs.start()]
        price = parse_money(self._label(values, "price")) or self._price_from_text(after_title) or card.get("price")
        if not price:
            raise ScraperUnavailable(f"{self.name}: no price for {card['url']}")
        reg_date = parse_date(self._label(values, "reg_date"))
        year = reg_date.year if reg_date else parse_int(self._label(values, "year"))
        if year and (year < 1990 or year > self.run_date.year + 1):
            year = None
        coe_text = self._label(values, "coe") or ""
        coe_expiry = parse_date(coe_text)
        coe_years = parse_years(coe_text)
        if coe_expiry is None and coe_years is None:
            # Sgcarmart's "COE" field is the premium paid; the time left sits in the reg date
            # line as "(7yrs 10mths 24days COE left)".
            left = re.search(r"\(([^()]*COE left)\)", page_text, re.I)
            coe_years = parse_years(left.group(1)) if left else None
        if coe_expiry and coe_years is None:
            coe_years = round((coe_expiry - self.run_date).days / 365.25, 2)
        if coe_expiry is None and coe_years is not None:
            coe_expiry = self.run_date.fromordinal(self.run_date.toordinal() + int(coe_years * 365.25))
        fuel_text = (self._label(values, "fuel") or "") + " " + title
        drivetrain = detect_drivetrain(fuel_text, self.default_drivetrain)
        power_text = self._label(values, "power")
        power_kw = parse_number(power_text) if power_text and "kw" in power_text.lower() else None
        if power_text and power_kw is None:
            bhp = parse_number(power_text)
            power_kw = round(bhp * 0.7457, 1) if bhp and "bhp" in power_text.lower() else None
        seller_text = (self._label(values, "seller") or "").lower()
        seller = "direct owner" if any(w in seller_text for w in ("direct", "owner", "private")) else ("dealer" if seller_text else None)
        description = self._label(values, "description") or ""
        from filters import strip_negated

        # Only the car's own words: page promos such as "Best Export Value" would flag every car.
        own_text = " ".join([title, description, *values.values()])
        flags = contains_any(strip_negated(own_text), self.flag_keywords)
        vehicle_type = (self._label(values, "vehicle_type") or "").lower()
        f = self.cfg["used"]["filters"]
        if (any(w in vehicle_type for w in f.get("exclude_vehicle_types", []))
                or is_commercial_model(title, f.get("exclude_models", []))):
            flags.append("commercial vehicle")
        battery = self._label(values, "battery") if drivetrain == Drivetrain.ev else None
        photo = tree.css_first(self.photo[0])
        src = photo.attributes.get(self.photo[1]) if photo else None
        image_url = urljoin(card["url"], src) if src else None

        listing = UsedListing(
            source=self.name,
            listing_id=card["listing_id"],
            url=card["url"],
            make=make,
            model=model,
            variant=variant,
            drivetrain=drivetrain,
            year=year,
            reg_date=reg_date,
            mileage_km=parse_km(self._label(values, "mileage")),
            owners=parse_int(self._label(values, "owners")),
            price=price,
            depreciation_per_year=parse_money(self._label(values, "depreciation")) or self._depre_from_text(after_title),
            coe_expiry=coe_expiry,
            coe_years_remaining=coe_years,
            omv=parse_money(self._label(values, "omv")),
            arf=parse_money(self._label(values, "arf")),
            dereg_value=parse_money(self._label(values, "dereg")),
            engine_cc=parse_int(self._label(values, "engine_cc")) if drivetrain != Drivetrain.ev else None,
            power_kw=power_kw,
            seller_type=seller,
            battery_health=battery,
            flags=flags,
            description=description[:2000],
            image_url=image_url if image_url and image_url.startswith("http") else None,
        )
        # A field the page labels but leaves blank ("Mileage N.A.") is not a parser miss, and the
        # model cannot find it either.
        stated = {f for f, key in (("price", "price"), ("mileage_km", "mileage"), ("coe_years_remaining", "coe")) if self._label(values, key)}
        return self._ai_fill(listing, page_text, stated)

    def _ai_fill(self, listing: UsedListing, page_text: str, stated: set[str] = frozenset()) -> UsedListing:
        """When enabled, ask the Claude CLI for the fields the label parser missed."""
        if self.ai is None or not self.ai.available():
            return listing
        wanted = self.cfg.get("ai", {}).get("fallback_when_missing", [])
        if not any(getattr(listing, f, None) in (None, 0) and f not in stated for f in wanted):
            return listing
        from ai import extract_listing_fields

        found = extract_listing_fields(self.ai, page_text)
        if not found:
            return listing
        log.info("%s %s: ai filled %s", self.name, listing.listing_id, ", ".join(sorted(found)))
        for key, value in found.items():
            if key == "fuel_type":
                listing.drivetrain = detect_drivetrain(str(value), listing.drivetrain)
            elif key == "flags":
                listing.flags = list(dict.fromkeys(listing.flags + [str(v) for v in value]))
            elif key in ("reg_date", "coe_expiry"):
                if getattr(listing, key) is None:
                    parsed = parse_date(str(value))
                    if parsed:
                        setattr(listing, key, parsed)
            elif hasattr(listing, key) and getattr(listing, key) in (None, 0, ""):
                try:
                    if key in _INT_FIELDS:
                        value = int(round(float(str(value).replace(",", ""))))
                    elif key in _FLOAT_FIELDS:
                        value = float(str(value).replace(",", ""))
                    else:
                        value = str(value)
                except (TypeError, ValueError):
                    continue
                setattr(listing, key, value)
        if listing.coe_expiry and listing.coe_years_remaining is None:
            listing.coe_years_remaining = round((listing.coe_expiry - self.run_date).days / 365.25, 2)
        if listing.reg_date and listing.year is None:
            listing.year = listing.reg_date.year
        return listing

    # Orchestration

    def run(self) -> list[UsedListing]:
        cards: list[dict[str, Any]] = []
        for page in range(1, self.max_list_pages + 1):
            url = self.search_url.format(page=page, **self.url_params)
            try:
                page_cards = self.parse(self._get(url))
            except SourceBlocked:
                raise
            except Exception as exc:
                if page == 1:
                    raise ScraperUnavailable(f"{self.name} results page failed: {exc}") from exc
                # Motorist answers a page past the last one with 404, which just means no more pages.
                past_the_end = "404" in str(exc)
                self.pages_missed = self.pages_missed or not past_the_end
                log.log(logging.INFO if past_the_end else logging.WARNING, "%s page %d failed: %s", self.name, page, exc)
                break
            if not page_cards:
                break
            cards.extend(page_cards)
        if not cards:
            raise ScraperUnavailable(f"{self.name}: no listings found on the results page, layout may have changed")
        # Opening a detail page costs up to a Crawl-delay (30 s on Sgcarmart), so skip cars the
        # price filter will reject anyway.
        filters = self.cfg["used"]["filters"]
        ceiling = filters.get("price_ceiling_sgd")
        min_coe = filters.get("min_coe_years_remaining")

        def worth_opening(c: dict[str, Any]) -> bool:
            # Motorist keeps sold cars in its results, marked "SOLD" on the card.
            if re.search(r"\bSOLD\b", c.get("text", "")):
                return False
            if ceiling and c.get("price") and c["price"] > ceiling:
                return False
            left = re.search(r"\(([^()]*COE left)\)", c.get("text", ""), re.I)
            years = _coe_left_years(left.group(1)) if left else None
            return not (min_coe and years is not None and years < min_coe)

        cards = [c for c in cards if worth_opening(c)]
        listings: list[UsedListing] = []
        todo = cards[: self.max_details]
        waiting = False   # the day's page budget was read before the first car page: nothing to parse, no fault
        for n, card in enumerate(todo):
            try:
                html = self._get(card["url"])
            except SourceBlocked as exc:   # no more requests today: keep what was read, the rest stay as they were
                self.blocked = exc
                self.unread += [c["listing_id"] for c in todo[n:]]
                break
            except BudgetSpent as exc:     # our own daily page budget: the rest wait for tomorrow
                waiting = n == 0
                self.unread += [c["listing_id"] for c in todo[n:]]
                log.info("%s: %d car pages not opened today: %s", self.name, len(todo) - n, exc)
                break
            except Exception as exc:
                self.unread.append(card["listing_id"])
                log.warning("%s detail %s failed: %s", self.name, card["url"], exc)
                continue
            try:
                listings.append(self.parse_detail(html, card))
            except Exception as exc:   # sold, or a page the parser cannot read: not a failed fetch
                log.warning("%s detail %s failed: %s", self.name, card["url"], exc)
        if not listings and self.blocked:
            raise self.blocked
        if not listings and not waiting:
            raise ScraperUnavailable(f"{self.name}: every detail page failed to parse")
        return listings
