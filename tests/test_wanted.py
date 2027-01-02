"""Wanted cars: one page per car with the lowest current list price as a schema.org offer, and no price at all when
the list is old or the car is not on it."""
import json
import re

import wanted

SGCM = "https://www.sgcarmart.com/new-cars/info/21928/denza-d9-electric"
DATA = {"run_date": "2027-01-02", "list_dates": {"new_ev": "2027-01-02", "new_cars": "2027-01-02"}, "new_evs": [],
        "new_cars": [{"name": "DENZA D9 Electric Grandeur 103.36 kWh", "price": 352388, "url": SGCM},
                     {"name": "DENZA D9 Electric Elite 103.36 kWh", "price": 304888, "url": SGCM},
                     {"name": "DENZA D90 Concept", "price": 1, "url": "https://x/d90"},   # "d9" is a whole word: not this one
                     {"name": "DENZA B5 Plug-in Hybrid 1.5 Orion", "price": 341888, "url": "https://x/b5"}]}
D9 = {"name": "Denza D9", "match": ["denza", "d9"]}


def offer(page: str):
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)
    return json.loads(m.group(1))["offers"] if m else None


def test_the_page_states_the_cheapest_matching_variant_as_an_sgd_offer():
    o = offer(wanted.page(D9, DATA))
    assert (o["price"], o["priceCurrency"], o["url"]) == (304888, "SGD", SGCM)


def test_no_price_when_the_list_is_old_or_the_car_is_not_on_it():
    old = {**DATA, "list_dates": {"new_ev": "2026-12-11", "new_cars": "2026-12-11"}}   # three weeks old: not today's price
    assert offer(wanted.page(D9, old)) is None
    z9gt = {"name": "Denza Z9 GT", "match": ["denza", "z9", "gt"]}
    assert offer(wanted.page(z9gt, DATA)) is None                                     # not sold here yet
    saloon = {**DATA, "new_cars": [{"name": "DENZA Z9 Electric 100 kWh", "price": 280000, "url": "https://x/z9"}]}
    assert offer(wanted.page(z9gt, saloon)) is None                                   # the Z9 saloon is another car


def test_a_row_the_listing_carried_over_is_judged_by_the_day_it_was_read():
    row = {"name": "DENZA D9 Electric Elite 103.36 kWh", "price": 304888, "url": SGCM}
    recent = wanted.page(D9, {**DATA, "new_cars": [{**row, "read_on": "2026-12-28"}]})   # five days before the run
    assert offer(recent)["price"] == 304888 and "read 2026-12-28" in recent               # and the page says which day
    assert offer(wanted.page(D9, {**DATA, "new_cars": [{**row, "read_on": "2026-12-20"}]})) is None   # 13 days: no price


def test_a_scraped_name_cannot_close_the_script_block_and_only_an_https_link_is_used():
    rows = [{"name": "DENZA D9 </script><script>alert(1)</script>", "price": 300000, "url": "javascript:alert(1)"}]
    page = wanted.page(D9, {**DATA, "new_cars": rows})
    assert page.count("<script") == 1 and "javascript:" not in page
    assert offer(page)["price"] == 300000 and "url" not in offer(page)


def test_the_site_is_told_what_each_wanted_car_has_priced_or_not():
    """The wish list had no place on the website: a car that no price list carried could not be found there at all."""
    rows = [{**r, "make": "DENZA", "model": "D9 Electric"} for r in DATA["new_cars"][:2]]
    z9gt = {"name": "Denza Z9 GT", "match": ["denza", "z9", "gt"], "url": "https://denza.sg/product/denza-z9gt/",
            "note": "Launched as a pre-order."}
    d9, z9, odd = wanted.status({**DATA, "new_cars": rows}, [D9, z9gt, {"name": "No words", "match": []},
                                                            {"name": "Odd Link", "match": ["odd"], "url": "javascript:alert(1)"}])
    assert (d9["price"], d9["variants"], d9["on"], d9["make"], d9["model"]) == (304888, 2, "2027-01-02", "DENZA", "D9 Electric")
    assert (z9["price"], z9["variants"], z9["on"], z9["note"]) == (None, 0, None, "Launched as a pre-order.")
    assert z9["url"] == "https://denza.sg/product/denza-z9gt/" and odd["url"] is None   # only an https link reaches the page
    old = {**DATA, "new_cars": [{**r, "read_on": "2026-12-11"} for r in rows]}           # a list that stood still for three weeks
    stale = wanted.status(old, [D9])[0]
    assert (stale["price"], stale["on"], stale["model"]) == (304888, "2026-12-11", "D9 Electric")   # New cars still shows that card,
    assert offer(wanted.page(D9, old)) is None                 # so the tile shows it with its day; the watcher's page still refuses it


def test_write_makes_one_page_per_car_and_removes_a_car_taken_off_the_list(tmp_path):
    (tmp_path / "old-car.html").write_text("x")
    done = wanted.write(DATA, [D9, {"name": "No words", "match": []}], tmp_path)
    assert [p.name for p in done] == ["denza-d9.html"] and [p.name for p in tmp_path.iterdir()] == ["denza-d9.html"]
