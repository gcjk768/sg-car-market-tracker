"""End to end: the real program (main.py) against a local web server that serves the fixtures, down to
the website data file it writes."""
from __future__ import annotations

import json
import os
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

import main
from scrapers.base import BaseScraper

FIX = Path(__file__).resolve().parent.parent / "fixtures"


def route(path: str) -> str | None:
    """Map a request path to a fixture file, imitating each site's URL patterns."""
    p = path.lower()
    rules = [
        ("robots.txt", None),
        ("m03", "lta_m03.xlsx"),
        ("coe", "onemotoring_coe.html"),
        ("info.php", "sgcarmart_used_detail.html"),
        ("/used-cars/info/", "sgcarmart_used_detail.html"),
        ("/used_cars/listing", "sgcarmart_used_list.html"),
        ("/sg/en/buy/", "carro_used_detail.html"),
        ("/sg/en/buy", "carro_used_list.html"),
        ("/used-car/", "motorist_used_detail.html"),
        ("/used-cars/electric-car", "motorist_used_list.html"),
        ("/used-cars/gac", "motorist_used_detail.html"),
        ("/used-cars", "motorist_used_list.html"),
        ("carcode=", "sgcarmart_new_model.html"),
        ("/new-cars/model/", "sgcarmart_new_model.html"),
        ("/new_cars/", "sgcarmart_new_index.html"),
        ("petrol", "motorist_fuel.html"),
        ("cnergy", "cnergy_prices.html"),
        ("brand", "tesla_brand_page.html"),
    ]
    for needle, fixture in rules:
        if needle in p:
            return fixture
    return None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep pytest output quiet
        pass

    def do_GET(self):
        fixture = route(self.path)
        if fixture is None:
            self.send_response(404)
            self.end_headers()
            return
        body = (FIX / fixture).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture(scope="module")
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@pytest.fixture
def e2e_config(tmp_path, cfg, server, monkeypatch):
    cfg["general"].update({
        "db_path": str(tmp_path / "cars.db"), "cache_dir": str(tmp_path / "cache"),
        "log_dir": str(tmp_path / "logs"), "throttle_seconds": 0, "throttle_jitter_seconds": 0, "max_retries": 1,
    })
    cfg["site"]["output"] = str(tmp_path / "site" / "data.json")
    src = cfg["sources"]
    src.update({
        "onemotoring_coe": f"{server}/coe/onemotoring", "sgcarmart_coe_results": f"{server}/coe/sgcarmart",
        "motorist_coe": f"{server}/coe/motorist", "sgcarmart_new_cars": f"{server}/new_cars/",
        "fuel_price": f"{server}/petrol-prices", "fuel_price_fallback": f"{server}/petrol-prices",
        "cnergy": f"{server}/cnergy/", "brand_pages": {"Tesla": f"{server}/brand/tesla"},
        "lta_registrations_by_make_xlsx": f"{server}/lta/m03.xlsx",
    })
    cfg["used"]["searches"]["ev"]["urls"] = {
        "sgcarmart": f"{server}/used_cars/listing.php?FUE=4&PAGE={{page}}",
        "carro": f"{server}/sg/en/buy?fuel=electric&page={{page}}",
        "motorist": f"{server}/used-cars/electric-car?page={{page}}",
    }
    cfg["used"]["searches"]["ice"]["urls"] = {
        "sgcarmart": f"{server}/used_cars/listing.php?FUE=1&PAGE={{page}}",
        "carro": f"{server}/sg/en/buy?fuel=petrol&page={{page}}",
        "motorist": f"{server}/used-cars?page={{page}}",
    }
    cfg["used"]["max_list_pages"] = 1
    # The owner's robots override reads Mazda through the browser whatever _allowed says: it sent this test to the real site.
    cfg["official"]["playwright_robots_override"] = []
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    BaseScraper._throttle = None
    BaseScraper._robots = {}
    # Fixture pages carry a few absolute links to the real sites. Treat every host except the
    # local server as disallowed so the test never leaves the machine.
    real_allowed = BaseScraper._allowed

    def local_only(self, url):
        return url.startswith(server) and real_allowed(self, url)

    monkeypatch.setattr(BaseScraper, "_allowed", local_only)
    chromium = "/opt/pw-browsers/chromium"
    if os.path.exists(chromium):
        monkeypatch.setenv("CHROMIUM_EXECUTABLE_PATH", chromium)
    else:
        from scrapers.used_carro import CarroUsedScraper

        monkeypatch.setattr(CarroUsedScraper, "needs_js", False)
    # No PDF fixture for LTA table M03 exists, so the brand totals it would give are supplied here.
    import pipeline
    import website

    reg = lambda *a, **k: ({"BYD": {"total": 9028, "ev": 8318, "petrol": 710}, "TOYOTA": {"total": 4412, "ev": 245, "petrol": 4165},  # noqa: E731
                            "TESLA": {"total": 3723, "ev": 3723, "petrol": 0}}, ["2026-01", "2026-08"])
    monkeypatch.setattr(pipeline, "scrape_registrations", reg)
    monkeypatch.setattr(website, "scrape_registrations", reg)
    return path


def _site(e2e_config) -> Path:
    from settings import load_config

    return Path(load_config(e2e_config)["site"]["output"])


def test_full_run_writes_the_site_data(e2e_config):
    assert main.main(["--config", str(e2e_config)]) == 0
    data = json.loads(_site(e2e_config).read_text(encoding="utf-8"))
    # Real data flowed through: the COE fixture, the Tesla model page, the used listings and Cnergy.
    coe = {r["cat"]: r for r in data["coe"]["rows"]}
    assert coe["A"]["premium"] == 131890 and coe["B"]["premium"]
    assert any(c["name"].startswith("Tesla Model 3") for c in data["new_evs"])
    names = " ".join(u["name"] for u in data["used"])
    assert "BYD Atto 3" in names and "Toyota Corolla Altis" in names
    byd = next(u for u in data["used"] if u["name"].startswith("BYD Atto 3"))
    assert byd["brand_rank"] == 1 and byd["annual"]["total_low"] > 0
    assert data["brands"]["ev"][0]["make"] == "BYD"
    assert data["fuel"]["ron95"] > 0
    assert data["news"] == []


def test_dry_run_leaves_the_site_data_alone(e2e_config):
    assert main.main(["--config", str(e2e_config), "--section", "coe", "--dry-run"]) == 0
    assert not _site(e2e_config).exists()
