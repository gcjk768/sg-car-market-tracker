(() => {
"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
// For every href built from data: only a web address gets through, never a scraped "javascript:" one.
const link = u => /^https?:\/\//i.test(u || "") ? esc(u) : "#";
const money = (v, d = "$") => v == null ? "n/a" : d + Math.round(v).toLocaleString("en-SG");
const k = v => v == null ? "n/a" : "$" + (Math.round(v / 1000)) + "k";
const int = v => v == null ? "n/a" : Math.round(v).toLocaleString("en-SG");
const dmy = s => { if (!s) return ""; const d = new Date(s); return d.toLocaleDateString("en-SG", {weekday: "short", day: "numeric", month: "short"}); };
const dmyy = s => { if (!s) return ""; const d = new Date(s); return d.toLocaleDateString("en-SG", {day: "numeric", month: "short", year: "numeric"}); };
const BODY_ORDER = ["SUV", "Sedan", "Hatchback", "MPV", "Coupe", "Wagon", "Other"];
const BODY_LABEL = {SUV: "SUV and crossover", Sedan: "Sedan", Hatchback: "Hatchback", MPV: "MPV", Coupe: "Coupe", Wagon: "Wagon", Other: "Other"};
const BUDGETS = [["", "Any budget"], ["0-100000", "Under $100k"], ["100000-150000", "$100k to $150k"], ["150000-200000", "$150k to $200k"], ["200000-300000", "$200k to $300k"], ["300000-", "$300k and up"]];
const DT = {ev: "Electric", hybrid: "Hybrid", ice: "Petrol"};
let D = null;
const state = {
  new: {kind: "ev", fuel: "", body: "", budget: "", cat: "", make: "", q: "", sort: "popular", layout: "cards"},
  newSel: {},
  costs: {sel: null, per: "year"},
  used: {kind: "ev", dt: "", body: "", budget: "", make: "", km: "", coe: "", owners: "", shortlist: true, q: "", sort: "best", src: "", layout: "cards"},
  bikes: {cls: "2B"},
};

// A photo that does not load takes its frame with it (no inline handler: the page's security policy refuses them).
document.addEventListener("error", e => {
  if (e.target.matches?.(".shot img")) e.target.parentNode.remove();
  else if (e.target.matches?.("img.thumb")) e.target.remove();
}, true);

/* theme */
const themeBtn = $("#theme");
const applyTheme = t => { if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };
applyTheme(localStorage.getItem("theme") || "");
themeBtn.addEventListener("click", () => {
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  const cur = document.documentElement.dataset.theme || (dark ? "dark" : "light");
  const next = cur === "dark" ? "light" : "dark";
  localStorage.setItem("theme", next); applyTheme(next);
});

/* sparkline: polyline with a baseline, last point marked */
function spark(points, {w = 200, h = 44, stroke = "currentColor", fill = false} = {}) {
  if (!points || points.length < 2) return "";
  const vals = points.map(p => p.v), min = Math.min(...vals), max = Math.max(...vals), span = (max - min) || 1;
  const x = i => (i / (points.length - 1)) * (w - 8) + 4, y = v => h - 6 - ((v - min) / span) * (h - 12);
  const d = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  return `<svg viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
    ${fill ? `<path d="${d} L${(w - 4).toFixed(1)},${h} L4,${h} Z" fill="${stroke}" opacity=".1"/>` : ""}
    <path d="${d}" fill="none" stroke="${stroke}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
    <circle cx="${x(points.length - 1).toFixed(1)}" cy="${y(last.v).toFixed(1)}" r="3.5" fill="${stroke}"/></svg>`;
}
const delta = (d, pct) => d == null ? `<span class="chip flat">first tender</span>`
  : d < 0 ? `<span class="chip good">▼ ${int(-d)}${pct != null ? ` · ${Math.abs(pct).toFixed(1)}%` : ""}</span>`
  : d > 0 ? `<span class="chip bad">▲ ${int(d)}${pct != null ? ` · ${pct.toFixed(1)}%` : ""}</span>`
  : `<span class="chip flat">unchanged</span>`;
const finLine = f => f && f.deposit ? `<div><span>Deposit</span><b>${money(f.deposit)}</b></div><div><span>Monthly, ${f.tenure}y</span><b>${money(f.monthly)}</b></div>` : "";
const span = a => k(a.total_low) === k(a.total_high) ? k(a.total_low) : `${k(a.total_low)} to ${k(a.total_high)}`;
const annualLine = a => a ? `<div><span>Cost a year</span><b>${span(a)}</b></div>` : "";
const badge = (txt, cls = "flat") => `<span class="chip ${cls}">${esc(txt)}</span>`;
const opt = (list, cur, all) => `<option value="">${all}</option>` + list.map(v => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(v)}</option>`).join("");
const inBudget = (p, b) => { if (!b || p == null) return true; const [lo, hi] = b.split("-").map(Number); return p >= (lo || 0) && (!hi || p < hi); };

/* alerts:begin. Watchlist and "since your last visit". Pure functions without the DOM; tests/test_site_alerts.py runs them in node.
   Card ids like "new-0" are positions in one build, so nothing here uses them. A used listing keys on its id,
   "source-listing_id", which is the same every build; a new car on make|model|variant; a watched new car on make|model. */
const ALERT_CAP = 6;
const newKey = v => v.make + "|" + v.model + "|" + (v.variant || "");
// A compact copy of one build's prices, kept in localStorage to compare against on the next visit.
function snapOf(d) {
  const nw = {}, used = {}, coe = {};
  for (const v of d.new_evs.concat(d.new_cars || [])) if (v.price != null) { const key = newKey(v); nw[key] = Math.min(nw[key] ?? v.price, v.price); }
  for (const u of d.used) used[u.id] = u.price;
  for (const r of d.coe?.rows || []) coe[r.cat] = r.premium;
  return {at: d.generated_at, used, new: nw, coe, news: (d.news || []).map(n => n.link)};
}
const modelOf = key => key.slice(0, key.lastIndexOf("|"));
// A new visit is a build the browser has not seen yet: the last snapshot becomes "prev". Reloading the same build keeps "prev".
// The daily new EV scrape skips some models for a day, so a new model missing from this build keeps its last prices in "held"
// for one build. Only a model missing from two builds in a row counts as gone.
function nextSnaps(stored, cur) {
  if (stored && stored.cur && stored.cur.at === cur.at) return {prev: stored.prev || null, cur: {...cur, held: stored.cur.held || {}}};
  const last = stored?.cur, here = new Set(Object.keys(cur.new).map(modelOf)), held = {};
  for (const [key, p] of Object.entries(last?.new || {})) if (!here.has(modelOf(key))) held[key] = p;
  return {prev: last || null, cur: {...cur, held}};
}
// A stored snapshot from an older page version or a damaged localStorage is ignored rather than compared against.
const okSnap = s => s && typeof s.at === "string" && [s.used, s.new, s.coe].every(o => o && typeof o === "object") && Array.isArray(s.news) ? s : null;
// A watched car's price in a snapshot: the asking price of a used listing, the cheapest variant of a new model (held prices count), null when gone.
function priceIn(snap, wkey) {
  const i = wkey.indexOf(":"), kind = wkey.slice(0, i), id = wkey.slice(i + 1);
  if (kind === "used") return snap.used[id] ?? null;
  let low = null;
  for (const [key, p] of Object.entries({...snap.held, ...snap.new})) if (key.startsWith(id + "|") && (low == null || p < low)) low = p;
  return low;
}
// Everything that moved between two builds. Used price moves cover the shortlist and watched cars; the count drives the nav badge.
function changes(prev, cur, d, watch) {
  if (!prev) return null;
  const watched = id => ("used:" + id) in watch;
  const fresh = d.used.filter(u => u.passes && !(u.id in prev.used));
  const moved = d.used.filter(u => (u.passes || watched(u.id)) && u.id in prev.used && prev.used[u.id] !== u.price)
    .map(u => ({u, was: prev.used[u.id], d: u.price - prev.used[u.id]})).sort((x, y) => x.d - y.d);
  const newMoves = Object.entries(cur.new).filter(([key, p]) => key in prev.new && prev.new[key] !== p)
    .map(([key, p]) => ({key, was: prev.new[key], now: p, d: p - prev.new[key]})).sort((x, y) => x.d - y.d);
  const coe = Object.entries(cur.coe).filter(([c, p]) => c in prev.coe && prev.coe[c] != null && p != null && prev.coe[c] !== p)
    .map(([cat, p]) => ({cat, was: prev.coe[cat], now: p, d: p - prev.coe[cat]}));
  const news = (d.news || []).filter(n => !prev.news.includes(n.link));
  const gone = Object.keys(watch).filter(w => priceIn(prev, w) != null && priceIn(cur, w) == null);
  const out = {fresh, drops: moved.filter(m => m.d < 0), rises: moved.filter(m => m.d > 0), newMoves, coe, news, gone};
  out.count = Object.values(out).reduce((n, l) => n + l.length, 0);
  return out;
}
// Price move for the buyer: a drop is good (green), a rise is bad (red).
const pchip = d => d < 0 ? `<span class="chip good">▼ ${money(-d)}</span>` : d > 0 ? `<span class="chip bad">▲ ${money(d)}</span>` : `<span class="chip flat">unchanged</span>`;
// The filters goTo() applies so a car's card shows: everything that could hide it cleared, its make picked, cards layout.
function filtersFor(kind, car) {
  if (kind === "used") return {kind: car.drivetrain === "ev" ? "ev" : "ice", dt: "", body: "", budget: "", make: car.make, km: "", coe: "", owners: "", shortlist: false, q: "", src: "", layout: "cards"};
  return {kind: car.fuel === "ev" ? "ev" : "ice", fuel: "", body: "", budget: "", cat: "", make: car.make, q: "", layout: "cards"};
}
// Wish list cars (site data `wanted`, from config.yaml) that no price list carries yet and that the New cars search
// or brand filter points at. A priced one has its own card there; with nothing typed or picked there is no note.
// Letters and digits only on both sides, so "z9gt" (the maker's spelling), "z9 denza" and a brand the filter writes
// with a hyphen all find "Denza Z9 GT"; one letter says nothing yet.
// ponytail: a word counts when it is anywhere in the name ("en" finds Denza). Whole words if the line shows too often.
const squash = s => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "");
const wishHits = (wanted, q, make) => (wanted || []).filter(w => {
  if (w.price != null || !(q || make)) return false;
  const name = squash(w.name);
  return String(q || "").split(/\s+/).filter(Boolean).every(t => squash(t).length > 1 && name.includes(squash(t)))
    && (!make || name.startsWith(squash(make)));
});
/* alerts:end */

/* watchlist and changes in the page */
let WATCH = {}, PREV = null, CUR = null, FOCUS = null;
try { WATCH = JSON.parse(localStorage.getItem("watch")) || {}; } catch (e) { WATCH = {}; }
const saveWatch = () => { try { localStorage.setItem("watch", JSON.stringify(WATCH)); } catch (e) { /* storage full or off: the star still works this visit */ } };
const star = (wkey, name, url, sm = false) => `<button type="button" class="star${sm ? " sm" : ""}" data-star="${esc(wkey)}" data-name="${esc(name)}" data-url="${esc(url)}" aria-pressed="${wkey in WATCH}" aria-label="Watch ${esc(name)}" title="Watchlist"></button>`;
const goLink = (wkey, label) => `<a href="#${wkey.slice(0, wkey.indexOf(":"))}" data-go="${esc(wkey)}">${esc(label)}</a>`;
// A wish list car in the Watchlist: its lowest list price and a jump to its card, or "no list price yet" with the
// config's own note and a link to the page it names.
const wishWhy = w => esc(w.note || "No Singapore price list carries it yet.");
function wishTile(w) {
  const priced = w.price != null;
  const open = priced && w.make && w.model ? `href="#new" data-go="${esc(`new:${w.make}|${w.model}`)}"` : w.url ? `href="${link(w.url)}" target="_blank" rel="noopener"` : "";
  const tag = open ? "a" : "div";
  return `<${tag} class="drop" ${open}><b>${esc(w.name)}</b>
      <span class="num">${priced ? money(w.price) : "No list price yet"} <span class="chip acc">Wish list</span></span>
      <span class="small mute">${priced ? `Lowest of ${w.variants} ${w.variants === 1 ? "variant" : "variants"}, read ${dmyy(w.on)}` : wishWhy(w)}</span></${tag}>`;
}
const wishNote = w => `<p class="note" style="margin-bottom:14px;color:var(--ink-2)">On your wish list: <b>${esc(w.name)}</b>. ${wishWhy(w)}${w.url ? ` <a href="${link(w.url)}" target="_blank" rel="noopener">Open its page</a>` : ""}</p>`;
function navCount() {
  const ch = changes(PREV, CUR, D, WATCH), n = ch ? ch.count : 0, b = $("#nbadge");
  b.hidden = !n;
  b.innerHTML = n ? `${n}<span class="visually-hidden"> changes since your last visit</span>` : "";
}
// Opens a car's card: clears the filters that could hide it, then the hash change renders the page and show() scrolls to it.
function goTo(wkey) {
  const i = wkey.indexOf(":"), kind = wkey.slice(0, i), id = wkey.slice(i + 1);
  if (kind === "used") {
    const u = D.used.find(x => x.id === id); if (!u) return;
    Object.assign(state.used, filtersFor("used", u));
  } else {
    const v = allNew().find(x => keyOf(x) === id); if (!v) return;
    Object.assign(state.new, filtersFor("new", v));
  }
  FOCUS = wkey; current = "";
}
function alertsView() {
  const watch = Object.entries(WATCH).map(([wkey, w]) => {
    const now = priceIn(CUR, wkey);
    const mark = now == null ? `<span class="chip warn">gone</span>` : w.price != null ? pchip(now - w.price) : "";
    return `<div class="drop witem"><b>${now == null ? `<a href="${link(w.url)}" target="_blank" rel="noopener">${esc(w.name)}</a>` : goLink(wkey, w.name)}</b>
      <span class="num">${now == null ? "no longer listed" : money(now)} ${mark}</span>
      <span class="small mute">${w.price != null ? `${money(w.price)} when starred` : "Starred"} on ${dmyy(w.on)}</span>${star(wkey, w.name, w.url)}</div>`;
  });
  const wish = (D.wanted || []).map(wishTile);
  const ch = changes(PREV, CUR, D, WATCH);
  const list = (title, rows) => rows.length ? `<div class="g"><h3>${title}</h3><ul class="alist">${rows.slice(0, ALERT_CAP).join("")}</ul>${rows.length > ALERT_CAP ? `<span class="small mute">and ${rows.length - ALERT_CAP} more</span>` : ""}</div>` : "";
  const usedRow = m => `<li>${goLink("used:" + m.u.id, `${m.u.name} ${m.u.year || ""}`)}<span class="r">${money(m.u.price)} ${pchip(m.d)}</span></li>`;
  const lists = ch ? [
    list("New on the shortlist", ch.fresh.map(u => `<li>${goLink("used:" + u.id, `${u.name} ${u.year || ""}`)}<span class="r">${money(u.price)} <span class="chip acc">New</span></span></li>`)),
    list("Used price drops", ch.drops.map(usedRow)),
    list("Used price rises", ch.rises.map(usedRow)),
    list("New car prices", ch.newMoves.map(m => { const [mk, md, vr] = m.key.split("|"); return `<li>${goLink(`new:${mk}|${md}`, `${mk} ${md} ${vr}`)}<span class="r">${money(m.now)} ${pchip(m.d)}</span></li>`; })),
    list("COE premiums", ch.coe.map(m => `<li><span>Cat ${esc(m.cat)}</span><span class="r">${money(m.now)} ${pchip(m.d)}</span></li>`)),
    list("News", ch.news.map(n => `<li><a href="${link(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a><span class="r small mute">${dmy(n.published)}</span></li>`)),
    list("Watched cars gone", ch.gone.map(w => `<li><span>${esc(WATCH[w].name)}</span><span class="r"><span class="chip warn">gone</span></span></li>`)),
  ].join("") : "";
  const when = PREV ? new Date(PREV.at).toLocaleString("en-SG", {weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : "";
  return `
  <section>
    <div class="head"><div><h2>Watchlist</h2><p>Cars you starred, today's price against the price when you starred them. Kept in this browser.${wish.length ? " Wish list cars come from config.yaml and show their lowest list price once a price list carries them." : ""}</p></div></div>
    ${wish.length || watch.length ? `<div class="drops">${wish.concat(watch).join("")}</div>` : ""}
    ${watch.length ? "" : `<p class="note"${wish.length ? ` style="margin-top:12px"` : ""}>Star a car on New cars or Used cars to follow its price here.</p>`}
  </section>
  <section>
    <div class="head"><div><h2>Since your last visit</h2><p>${ch ? `What moved between the build you last saw, ${esc(when)}, and this one.` : "Changes show from your next visit: this browser keeps a small copy of today's prices to compare against."}</p></div></div>
    ${!ch ? "" : ch.count ? `<div class="alerts">${lists}</div>` : `<p class="note">Nothing moved since your last visit.</p>`}
  </section>`;
}

/* ---------- TODAY ---------- */
function today() {
  const c = D.coe, s = D.stats, a = c.rows?.find(r => r.cat === "A");
  const picks = D.costs.picks || [];
  const cheapest = picks.length ? picks.reduce((m, p) => p.total_low < m.total_low ? p : m) : null;
  const drops = D.used.filter(u => u.prev_price && u.prev_price > u.price).map(u => ({...u, pct: (u.prev_price - u.price) / u.prev_price * 100}))
    .sort((x, y) => y.pct - x.pct).slice(0, 6);
  const deals = D.used.filter(u => u.passes && u.deal).sort((x, y) => x.deal.pct - y.deal.pct).slice(0, 6);
  const news = (D.news || []).slice(0, 6);
  const fuel = D.fuel || {}, grades = ["92", "95", "98", "Premium", "Diesel"].filter(g => Object.values(fuel.grades || {}).some(b => b[g] != null));
  const brands = Object.keys(fuel.grades || {}).sort((x, y) => (fuel.grades[x]["95"] ?? 9) - (fuel.grades[y]["95"] ?? 9));
  const minOf = g => Math.min(...brands.map(b => fuel.grades[b][g]).filter(v => v != null));
  const cnt = (v, fmt = "int") => `data-count="${v}" data-fmt="${fmt}"`;
  const newVariants = s.new_ev_variants + (s.new_car_variants || 0);
  return `
  <section class="bento">
    <div class="hero-coe">
      <div class="label">COE Cat A · ${esc(c.exercise || "")} · results of ${dmy(c.tender_date)}</div>
      <div class="bigrow">
        ${a ? `<button type="button" class="how" data-how="coe" aria-label="How the Cat A figure is worked out"><span class="big num"><span class="cur">$</span><span ${cnt(a.premium)}>${int(a.premium)}</span></span></button>` : `<span class="big num">n/a</span>`}
        <div class="side">${a ? delta(a.delta, a.delta_pct) : ""}<div class="miss">${a?.bids ? `${int(a.bids)} bids for ${int(a.quota)} places<br>${int(a.bids - a.successful)} missed out` : ""}</div></div>
      </div>
      <div class="chart">${a ? spark(a.history.map(h => ({v: h.premium})), {w: 400, h: 100, stroke: "currentColor", fill: true}) : ""}</div>
      <div class="foot">
        <span>Next results <b>${dmy(c.next_results)}</b></span>
        <span>Bidding ${dmy(c.bidding_opens)} ${esc(c.bidding_opens?.slice(11, 16))} to ${dmy(c.bidding_closes)} ${esc(c.bidding_closes?.slice(11, 16))}</span>
        ${a?.forecast ? `<span>Forecast <b class="num">${money(a.forecast.point)}</b> · ${k(a.forecast.low)} to ${k(a.forecast.high)}</span>` : ""}
      </div>
    </div>
    <div class="tile warm"><button type="button" class="how v num" data-how="used" aria-label="How the used listing count is worked out"><span ${cnt(s.used_active)}>${s.used_active}</span></button><div class="k">live used listings, <b>${s.used_passing}</b> pass your filters<br><a href="#used">Browse used</a></div></div>
    <div class="tile"><button type="button" class="how v num" data-how="new" aria-label="How the new car count is worked out"><span ${cnt(newVariants)}>${int(newVariants)}</span></button><div class="k">new car variants priced, ${s.new_ev_variants} electric<br><a href="#new">Browse new cars</a></div></div>
    <div class="tile half"><button type="button" class="how v num ${s.drops ? "good" : ""}" data-how="drops" aria-label="How the price cut count is worked out"><span ${cnt(s.drops)}>${s.drops}</span></button><div class="k">used cars cut in price since listing<br><a href="#used" data-sort="drop">See the drops</a></div></div>
    <div class="tile half"><button type="button" class="how v num" data-how="fresh" aria-label="How the listed today count is worked out"><span ${cnt(s.new_today)}>${s.new_today}</span></button><div class="k">listed today · ${s.gone} gone since yesterday</div></div>
  </section>

  ${alertsView()}

  <section>
    <div class="head"><div><h2>COE position</h2><p>${esc(c.exercise || "")}, results of ${dmyy(c.tender_date)}. Twelve tenders of history behind each category, forecast for ${dmy(c.next_results)}.</p></div></div>
    <div class="tower">${(c.rows || []).map(r => `
      <article class="coe">
        <div class="cat"><b>${esc(r.cat)}</b> <span class="small">${{A: "to 1,600 cc or 110 kW", B: "above that", C: "goods", D: "motorcycles", E: "open"}[r.cat] || ""}</span></div>
        <div><div class="prem num"><small>$</small><span ${cnt(r.premium)}>${int(r.premium)}</span></div><div style="margin-top:8px">${delta(r.delta, r.delta_pct)}</div></div>
        <div class="sp">${spark(r.history.map(h => ({v: h.premium})), {stroke: "currentColor", w: 240, h: 48})}</div>
        <div class="dem">${r.bids ? `<div class="meter" title="Share of bids that won"><i class="${r.bids > r.successful ? "over" : ""}" style="--w:${Math.min(1, r.successful / r.bids).toFixed(3)}"></i></div>${int(r.bids)} bids · ${int(r.quota)} quota · ${int(r.bids - r.successful)} missed` : ""}</div>
        <div class="fc">${r.forecast ? `Next <b>${money(r.forecast.point)}</b><br>${k(r.forecast.low)} to ${k(r.forecast.high)}` : ""}</div>
      </article>`).join("")}</div>
    <div style="margin-top:14px;display:flex;flex-direction:column;gap:8px">
      ${(c.events || []).map(e => `<div class="small"><b>${dmy(e.on)}</b> · ${esc(e.text)}</div>`).join("")}
      <div class="links"><a href="${link(D.sources.motorist_coe)}" target="_blank" rel="noopener">COE results</a><a href="${link(D.sources.datagov_coe_page)}" target="_blank" rel="noopener">LTA history on data.gov.sg</a></div>
      ${c.forecast_note ? `<details class="note"><summary>How the forecast works</summary>The forecast is the last premium nudged a quarter of a typical move toward momentum and demand, with a range of one typical move. COE moves almost like a random walk, and backtested on LTA history this misses 1 to 4 percent less than no change. A range, not a call.</details>` : ""}
    </div>
  </section>

  ${picks.length ? `<section>
    <div class="head"><div><h2>Cheapest to own today</h2><p>The daily run's three picks: the best selling new EV, then the top car of each used shortlist. Estimated yearly cost with road tax, insurance, depreciation, energy and extras.</p></div><span class="links"><a href="#costs">Full comparison</a></span></div>
    <div class="picks">${picks.map(p => `
      <article class="pick${p === cheapest ? " low" : ""}">
        <div class="lab">${esc(p.label)}${p === cheapest ? ` · <span class="good">lowest</span>` : ""}</div>
        <div class="nm"><a href="${link(p.url)}" target="_blank" rel="noopener">${esc(p.name)}</a></div>
        <button type="button" class="how v num" data-how="annual" aria-label="How the yearly cost is worked out"><span ${cnt(p.total_low, "money")}>${money(p.total_low)}</span></button><div class="small num" style="margin-top:-2px">to ${money(p.total_high)} a year</div>
        <dl><dt>Depreciation</dt><dd>${money(p.depreciation)}</dd><dt>Energy</dt><dd>${money(p.energy)}</dd><dt>Road tax</dt><dd>${money(p.road_tax)}</dd>${p.finance?.deposit ? `<dt>Deposit · monthly</dt><dd>${k(p.finance.deposit)} · ${money(p.finance.monthly)}</dd>` : ""}</dl>
      </article>`).join("")}</div>
  </section>` : ""}

  ${deals.length ? `<section>
    <div class="head"><div><h2>Best deals today</h2><p>Shortlisted used cars that depreciate least against similar live listings of the same model and fuel, registered within a year of each other.</p></div><span class="links"><a href="#used">All used cars</a></span></div>
    <div class="drops">${deals.map(u => `<a class="drop" href="${link(u.url)}" target="_blank" rel="noopener"><b>${esc(u.name)} ${u.year || ""}</b><span class="num">${money(u.price)}</span>${dealChip(u.deal)}<span class="small mute">${u.deal.similar} similar cars, median ${money(u.deal.median)} a year${u.red_flags?.length ? ` · <span class="warn">⚠ ${esc(u.red_flags[0])}</span>` : ""}</span></a>`).join("")}</div>
  </section>` : ""}

  ${news.length ? `<section>
    <div class="head"><div><h2>News</h2><p>LTA releases and Straits Times stories that touch buying or owning a car: COE, quotas, ARF and PARF, VES and EEAI, road tax and ERP.</p></div></div>
    <div class="drops">${news.map(n => `<a class="drop" href="${link(n.link)}" target="_blank" rel="noopener"><b>${esc(n.title)}</b><span class="small mute">${esc(n.source || "LTA")} · ${dmyy(n.published)}</span>${n.summary ? `<span class="small">${esc(n.summary.length > 140 ? n.summary.slice(0, 139) + "…" : n.summary)}</span>` : ""}</a>`).join("")}</div>
  </section>` : ""}

  <section class="fuel">
    <div>
      <div class="head"><div><h2>Pump prices</h2><p>Listed per litre before card or loyalty discounts, ${dmyy(fuel.observed_on)}. Cheapest per grade in green.</p></div></div>
      ${brands.length ? `<table class="t"><thead><tr><th>Station</th>${grades.map(g => `<th>${esc(g)}</th>`).join("")}</tr></thead><tbody>
        ${brands.map(b => `<tr><td>${esc(b)}</td>${grades.map(g => { const v = fuel.grades[b][g]; return `<td class="${v != null && v === minOf(g) ? "min" : ""}">${v != null ? v.toFixed(2) : "n/a"}</td>`; }).join("")}</tr>`).join("")}
      </tbody></table>` : `<div class="empty">No pump price board today.</div>`}
    </div>
    <div>
      <div class="head"><div><h2>Biggest price cuts</h2><p>Used cars whose asking price was cut the most, against the price before the cut.</p></div></div>
      ${drops.length ? `<div class="drops">${drops.map(u => `<a class="drop" href="${link(u.url)}" target="_blank" rel="noopener"><b>${esc(u.name)} ${u.year || ""}</b><span class="num">${money(u.price)} <span class="good">▼ ${money(u.prev_price - u.price)} · ${u.pct.toFixed(1)}%</span></span><span class="num small mute">was ${money(u.prev_price)} · ${u.days_listed} days listed · ${esc(u.source)}</span></a>`).join("")}</div>` : `<div class="empty">No price cuts yet.</div>`}
    </div>
  </section>`;
}

/* ---------- NEW CARS ---------- */
const FUEL = {ev: "Electric", hybrid: "Hybrid", petrol: "Petrol", diesel: "Diesel"};
let ALL_NEW = null;
const allNew = () => ALL_NEW || (ALL_NEW = D.new_evs.map(v => ({...v, fuel: "ev"})).concat(D.new_cars || []));
// The EV / ICE switch at the top of New cars and Used cars. ICE is everything with an engine: petrol, hybrid, diesel.
function kindToggle(st, counts) {
  const opts = [["ev", "EV"], ["ice", "ICE"], ["all", "All"]];
  return `<div class="seg kind" data-f="kind" role="group" aria-label="Electric or engine">${opts.map(([v, l]) =>
    `<button type="button" data-v="${v}" aria-pressed="${st.kind === v}">${l} <span>${counts[v] ?? 0}</span></button>`).join("")}</div>`;
}
function viewToggle(st) {
  return `<div class="seg" data-f="layout" role="group" aria-label="Layout"><button type="button" data-v="cards" aria-pressed="${st.layout !== "table"}">Cards</button><button type="button" data-v="table" aria-pressed="${st.layout === "table"}">Table</button></div>`;
}
function newView() {
  const st = state.new, all = allNew();
  const byKind = all.filter(v => st.kind === "all" || (st.kind === "ev") === (v.fuel === "ev"));
  const byFuel = byKind.filter(v => st.kind !== "ice" || !st.fuel || v.fuel === st.fuel);
  const fuelCounts = {}; all.forEach(v => fuelCounts[v.fuel] = (fuelCounts[v.fuel] || 0) + 1);
  const kindCounts = {ev: fuelCounts.ev || 0, ice: all.length - (fuelCounts.ev || 0), all: all.length};
  const bodyCounts = {}; byFuel.forEach(v => bodyCounts[v.body] = (bodyCounts[v.body] || 0) + 1);
  const makes = [...new Set(byFuel.map(v => v.make))].sort((x, y) => x.localeCompare(y));
  let rows = byFuel.filter(v => (!st.body || v.body === st.body) && inBudget(v.price, st.budget) && (!st.cat || v.cat === st.cat) && (!st.make || v.make === st.make)
    && (!st.q || v.name.toLowerCase().includes(st.q)));
  const sorters = {popular: byPopular, price: (x, y) => (x.price ?? 9e9) - (y.price ?? 9e9), price_desc: (x, y) => (y.price ?? 0) - (x.price ?? 0),
    power: (x, y) => (y.power_kw ?? 0) - (x.power_kw ?? 0), brand: (x, y) => (x.brand_rank ?? 999) - (y.brand_rank ?? 999) || (x.price ?? 9e9) - (y.price ?? 9e9),
    annual: (x, y) => (x.annual?.total_low ?? 9e9) - (y.annual?.total_low ?? 9e9), cut: (x, y) => (x.price_change ?? 0) - (y.price_change ?? 0)};
  rows.sort(sorters[st.sort] || byPopular);
  const groups = new Map();
  rows.forEach(v => { const key = v.make + "|" + v.model; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(v); });
  const models = [...groups.values()];
  NEW_GROUPS = groups;
  return `
  <div class="head"><div><h2>New cars</h2><p>Every new car on Sgcarmart's price list, ${int(all.length)} variants: electric, hybrid and petrol. ${D.stats.official_matched ? `${int(D.stats.official_matched)} variants carry the brand's own price, read from ${D.stats.official_brands} official websites; the rest are Sgcarmart's.` : ""} Prices with COE; EV prices are net of the VES and EEAI rebates. Deposit is the MAS minimum, instalment at ${(D.costs.rates.new * 100).toFixed(2)}% flat over ${D.costs.rates.tenure} years.</p></div></div>
  <div class="bar">
    <div class="kindrow">${kindToggle(st, kindCounts)}${st.kind === "ice" ? `<div class="chips" data-f="fuel"><button type="button" data-v="" aria-pressed="${st.fuel === ""}">All engines <span>${byKind.length}</span></button>${["hybrid", "petrol", "diesel"].filter(f => fuelCounts[f]).map(f => `<button type="button" data-v="${f}" aria-pressed="${st.fuel === f}">${FUEL[f]} <span>${fuelCounts[f]}</span></button>`).join("")}</div>` : ""}</div>
    <div class="chips" data-f="body"><button type="button" data-v="" aria-pressed="${st.body === ""}">All bodies <span>${byFuel.length}</span></button>${BODY_ORDER.filter(b => bodyCounts[b]).map(b => `<button type="button" data-v="${b}" aria-pressed="${st.body === b}">${BODY_LABEL[b]} <span>${bodyCounts[b]}</span></button>`).join("")}</div>
    <div class="ctrls">
      <input type="search" id="new-q" placeholder="Search make, model or variant" value="${esc(st.q)}" aria-label="Search new cars">
      <select data-f="budget" aria-label="Budget">${BUDGETS.map(([v, l]) => `<option value="${v}" ${v === st.budget ? "selected" : ""}>${l}</option>`).join("")}</select>
      <select data-f="cat" aria-label="COE category"><option value="">Any COE cat</option><option value="A" ${st.cat === "A" ? "selected" : ""}>Cat A only</option><option value="B" ${st.cat === "B" ? "selected" : ""}>Cat B only</option></select>
      <select data-f="make" aria-label="Brand">${opt(makes, st.make, "All brands")}</select>
      <select data-f="sort" aria-label="Sort">${[["popular", "Most popular"], ["brand", "Best selling brand"], ["price", "Price, low to high"], ["price_desc", "Price, high to low"], ["annual", "Cheapest to own"], ["cut", "Latest price cut"], ["power", "Most power"]].map(([v, l]) => `<option value="${v}" ${v === st.sort ? "selected" : ""}>${l}</option>`).join("")}</select>
      ${viewToggle(st)}
    </div>
  </div>
  <div class="count"><b>${models.length}</b> models · <b>${rows.length}</b> variants · ${st.kind === "ev" ? "electric" : st.kind === "ice" ? (st.fuel ? FUEL[st.fuel].toLowerCase() : "petrol, hybrid and diesel") : "all fuels"}${st.body ? ` · ${BODY_LABEL[st.body]}` : ""}</div>
  ${wishHits(D.wanted, st.q, st.make).map(wishNote).join("")}
  ${!models.length ? `<div class="empty">Nothing matches. Loosen a filter.</div>`
    : st.layout === "table" ? newTable(models) : `<div class="grid">${models.map(vs => newCard(vs)).join("")}</div>`}`;
}
// Sgcarmart's popularity order first, then the brand's LTA sales, then price. Unranked models go last.
// Sgcarmart's published best sellers first (each list's #1, then each #2, ...), then its popularity order,
// then the brand's LTA sales, then price. Unranked models go last.
const bestKey = c => c.best_seller ? c.best_seller.pos : 1e6;
const byPopular = (x, y) => bestKey(x) - bestKey(y) || (x.popularity ?? 1e6) - (y.popularity ?? 1e6) || (x.brand_rank ?? 999) - (y.brand_rank ?? 999) || (x.price ?? 9e9) - (y.price ?? 9e9);
// Deal verdict: depreciation a year against similar live listings (computed in insights.py).
const dealChip = d => !d ? "" : d.verdict === "under" ? `<span class="chip good" title="Median of ${d.similar} similar cars: ${money(d.median)} a year">${money(-d.diff)}/yr under ${d.similar} similar</span>`
  : d.verdict === "over" ? `<span class="chip bad" title="Median of ${d.similar} similar cars: ${money(d.median)} a year">${money(d.diff)}/yr over ${d.similar} similar</span>`
  : `<span class="chip flat" title="Median of ${d.similar} similar cars: ${money(d.median)} a year">In line with ${d.similar} similar</span>`;
const flagList = fl => fl && fl.length ? `<ul class="flags">${fl.map(f => `<li>${esc(f)}</li>`).join("")}</ul>` : "";
const cheapestOf = vs => vs.reduce((m, x) => (x.price ?? 9e9) < (m.price ?? 9e9) ? x : m, vs[0]);
const fuelBadge = f => badge(FUEL[f] || f, f === "ev" ? "acc" : f === "hybrid" ? "good" : "flat");
let NEW_GROUPS = new Map();
const keyOf = v => v.make + "|" + v.model;
// One card per model. The variant buttons switch the whole card (price, specs, deposit, monthly, cost a year,
// next COE price) to that variant; the cheapest is shown first. The choice is kept while you filter or sort.
function newCard(vs) {
  const v = vs[0], key = keyOf(v), multi = vs.length > 1;
  const byPrice = vs.slice().sort((x, y) => (x.price ?? 9e9) - (y.price ?? 9e9));
  const c = byPrice.find(x => x.id === state.newSel[key]) || byPrice[0];
  const rank = v.body_rank ? `#${v.body_rank} EV ${v.body.toLowerCase()} brand` : v.brand_rank ? `#${v.brand_rank} ${v.fuel === "ev" ? "EV" : "petrol"} brand` : "";
  const pop = vs.reduce((m, x) => x.popularity && (!m || x.popularity < m) ? x.popularity : m, null);
  const best = vs.find(x => x.best_seller)?.best_seller;
  const ev = c.fuel === "ev";
  const specs = ev
    ? [c.range_km && [`Range${c.range_standard && c.range_standard !== "estimated" ? " " + esc(c.range_standard) : ", est."}`, `${int(c.range_km)} km`], c.battery_kwh && ["Battery", `${c.battery_kwh} kWh`], c.power_kw && ["Power", `${Math.round(c.power_kw)} kW`]]
    : [c.engine_cc && ["Engine, est.", `${(c.engine_cc / 1000).toFixed(1)} L`], c.economy && ["Economy", esc(c.economy)], c.power_kw && ["Power", `${Math.round(c.power_kw)} kW`]];
  const cut = c.price_change && c.price_change < 0, rise = c.price_change && c.price_change > 0;
  const src = c.price_source === "official" ? `<span class="chip good" title="${esc(c.official_url || "")}">Official price</span>` : "";
  const img = c.image || vs.find(x => x.image)?.image;
  const v360 = v360Of(vs, c);
  return `<article class="car" data-p data-key="${esc(key)}" data-wkey="new:${esc(key)}">
    ${star("new:" + key, `${v.make} ${v.model}`, c.url)}
    ${img ? `<a class="shot" href="${link(c.url)}" target="_blank" rel="noopener" tabindex="-1"><img src="${esc(img)}" alt="${esc(v.make)} ${esc(v.model)}" loading="lazy" decoding="async"></a>` : ""}
    <div class="top-row"><div><h3><a href="${link(c.url)}" target="_blank" rel="noopener">${esc(v.make)} ${esc(v.model)}</a></h3><div class="sub">${multi ? `${vs.length} variants` : esc(v.variant)}${rank ? ` · ${esc(rank)}` : ""}</div></div>
      <div class="badges">${best ? badge(`${best.list} best seller #${best.pos}`, "ink") : pop ? badge("#" + pop + " popular", pop <= 20 ? "ink" : "flat") : ""}${fuelBadge(c.fuel)}${badge(v.body)}${c.cat ? badge("Cat " + c.cat) : ""}${v360 ? `<a class="chip acc v360" href="${link(v360)}" target="_blank" rel="noopener noreferrer" title="Sgcarmart's 360 degree view of the cabin">360° interior ↗</a>` : ""}</div></div>
    ${multi ? `<div class="vpills" role="group" aria-label="Variant">${byPrice.map(x => `<button type="button" class="vpill" data-key="${esc(key)}" data-id="${esc(x.id)}" aria-pressed="${x === c}" title="${esc(x.variant)}"><span class="vn">${esc(x.variant || "Standard")}</span><span class="vp">${k(x.price)}</span></button>`).join("")}</div>` : ""}
    <div class="price"><span class="p">${money(c.price)}</span>${src}${cut ? `<span class="chip good">▼ ${money(-c.price_change)} on ${dmy(c.price_change_on)}</span>` : rise ? `<span class="chip bad">▲ ${money(c.price_change)} on ${dmy(c.price_change_on)}</span>` : ""}</div>
    ${c.price_source !== "official" && c.price_ex_coe ? `<div class="small mute">${c.coe_added ? `${money(c.price_ex_coe)} listed without COE + today's Cat ${esc(c.coe_cat)} COE ${money(c.coe_added)}` : `<span class="warn">Listed without COE; category unknown, so none added</span>`}</div>` : ""}
    ${c.price_source === "official" ? `<div class="small mute">${[c.coe_added ? `${money(c.price_ex_coe)} without COE + today's Cat ${esc(c.coe_cat)} COE ${money(c.coe_added)}` : "",
      c.sgcarmart_price && c.sgcarmart_price !== c.price ? `Sgcarmart ${money(c.sgcarmart_price)}` : "Same on Sgcarmart",
      c.list_price && c.list_price !== c.price ? `list ${money(c.list_price)}` : "",
      ...Object.entries(c.packages || {}).map(([n, v]) => `${esc(n)} ${money(v)}`)].filter(Boolean).join(" · ")}${c.official_note ? `<br>${esc(c.official_note)}` : ""}</div>` : ""}
    ${c.price_next ? `<div class="small mute num">Next COE ~${k(c.price_next[1])}, ${k(c.price_next[0])} to ${k(c.price_next[2])}</div>` : ""}
    <div class="specs">
      ${specs.filter(Boolean).map(([a, b]) => `<div><span>${a}</span><b>${b}</b></div>`).join("")}
      ${finLine(c.finance)}
      ${annualLine(c.annual)}
    </div>
    ${c.promotion ? `<div class="promo" title="${esc(c.promotion)}">${esc(c.promotion)}</div>` : ""}
    <div class="foot"><span>${c.battery_warranty ? "Battery warranty " + esc(c.battery_warranty) : c.transmission ? esc(c.transmission) : "Sgcarmart price list"}</span><a href="${link(c.official_url || c.url)}" target="_blank" rel="noopener">${c.price_source === "official" ? "Official site" : "Price list"} ↗</a></div>
  </article>`;
}
const v360Of = (vs, c) => c.view360 || vs.find(x => x.view360)?.view360;
function newTable(models) {
  return `<div class="tbl"><table class="t list"><thead><tr><th>Popular</th><th>Model</th><th>Fuel</th><th>Body</th><th>Cat</th><th>From</th><th>Power</th><th>Range or economy</th><th>Deposit</th><th>Monthly</th><th>Cost a year</th></tr></thead><tbody>
    ${models.map(vs => { const v = vs[0], c = cheapestOf(vs), pop = vs.reduce((m, x) => x.popularity && (!m || x.popularity < m) ? x.popularity : m, null); return `<tr>
      <td>${pop ? "#" + pop : ""}</td><td><div class="mcell">${star("new:" + keyOf(v), `${v.make} ${v.model}`, c.url, true)}${c.image ? `<img class="thumb" src="${esc(c.image)}" alt="" loading="lazy">` : ""}<div><a href="${link(c.url)}" target="_blank" rel="noopener">${esc(v.make)} ${esc(v.model)}</a><div class="small mute">${vs.length > 1 ? vs.length + " variants" : esc(c.variant)}${v360Of(vs, c) ? ` · <a href="${link(v360Of(vs, c))}" target="_blank" rel="noopener noreferrer">360°</a>` : ""}</div></div></div></td>
      <td>${esc(FUEL[c.fuel])}</td><td>${esc(v.body)}</td><td>${esc(c.cat)}</td><td>${money(c.price)}${c.price_change < 0 ? ` <span class="good">▼</span>` : ""}</td>
      <td>${c.power_kw ? Math.round(c.power_kw) + " kW" : ""}</td><td>${c.range_km ? int(c.range_km) + " km" : esc(c.economy || "")}</td>
      <td>${c.finance?.deposit ? k(c.finance.deposit) : ""}</td><td>${c.finance?.monthly ? money(c.finance.monthly) : ""}</td><td>${c.annual ? k(c.annual.total_low) : ""}</td></tr>`; }).join("")}
  </tbody></table></div>`;
}
function usedTable(rows) {
  return `<div class="tbl"><table class="t list"><thead><tr><th>Car</th><th>Year</th><th>Price</th><th>Dep a year</th><th>Deal</th><th>Mileage</th><th>COE left</th><th>Owners</th><th>Monthly</th><th>Listed</th></tr></thead><tbody>
    ${rows.map(u => `<tr class="${u.passes ? "" : "off"}"><td><div class="mcell">${star("used:" + u.id, `${u.name} ${u.year || ""}`.trim(), u.url, true)}${u.image ? `<img class="thumb" src="${esc(u.image)}" alt="" loading="lazy">` : ""}<div><a href="${link(u.url)}" target="_blank" rel="noopener">${esc(u.name)}</a><div class="small ${u.passes ? "good" : "warn"}">${u.passes ? "Shortlist" : esc(u.reject_reason)}</div></div></div></td>
      <td>${u.year || ""}</td><td>${money(u.price)}${u.prev_price && u.prev_price > u.price ? ` <span class="good">▼${k(u.prev_price - u.price)}</span>` : ""}</td><td>${money(u.dep_year)}</td><td>${u.deal ? `<span class="${u.deal.verdict === "under" ? "good" : u.deal.verdict === "over" ? "bad" : ""}">${u.deal.pct > 0 ? "+" : ""}${u.deal.pct}%</span>` : ""}${u.red_flags?.length ? ` <span class="warn" title="${esc(u.red_flags.join("; "))}">⚠ ${u.red_flags.length}</span>` : ""}</td>
      <td>${u.mileage_km != null ? int(u.mileage_km) : ""}</td><td>${u.coe_left != null ? u.coe_left.toFixed(1) + " y" : ""}</td><td>${u.owners ?? ""}</td>
      <td>${u.finance?.monthly ? money(u.finance.monthly) : ""}</td><td>${u.days_listed != null ? u.days_listed + " d" : ""}</td></tr>`).join("")}
  </tbody></table></div>`;
}

/* ---------- USED ---------- */
function usedView() {
  const st = state.used;
  const isEv = u => u.drivetrain === "ev";
  const pool = D.used.filter(u => st.kind === "all" || (st.kind === "ev") === isEv(u)).filter(u => st.kind !== "ice" || !st.dt || u.drivetrain === st.dt);
  const counts = {ev: 0, hybrid: 0, ice: 0}; D.used.forEach(u => counts[u.drivetrain]++);
  const kindCounts = {ev: counts.ev, ice: counts.hybrid + counts.ice, all: D.used.length};
  const bodyCounts = {}; pool.forEach(u => bodyCounts[u.body] = (bodyCounts[u.body] || 0) + 1);
  const makes = [...new Set(pool.map(u => u.make))].sort((x, y) => x.localeCompare(y));
  let rows = pool.filter(u => (!st.body || u.body === st.body) && inBudget(u.price, st.budget) && (!st.make || u.make === st.make)
    && (!st.km || (u.mileage_km != null && u.mileage_km <= Number(st.km))) && (!st.coe || (u.coe_left != null && u.coe_left >= Number(st.coe)))
    && (!st.owners || (u.owners != null && u.owners <= Number(st.owners))) && (!st.shortlist || u.passes) && (!st.src || u.source === st.src)
    && (!st.q || (u.name + " " + (u.year || "")).toLowerCase().includes(st.q)));
  const sorters = {// Shortlisted cars, then the best selling brand, then lowest depreciation, then mileage.
    deal: (x, y) => (y.passes - x.passes) || (x.deal ? x.deal.pct : 1e6) - (y.deal ? y.deal.pct : 1e6),
    best: (x, y) => (y.passes - x.passes) || (x.brand_rank ?? 999) - (y.brand_rank ?? 999) || (x.dep_year ?? 9e9) - (y.dep_year ?? 9e9) || (x.mileage_km ?? 9e9) - (y.mileage_km ?? 9e9),
    dep: (x, y) => (x.dep_year ?? 9e9) - (y.dep_year ?? 9e9), price: (x, y) => x.price - y.price, price_desc: (x, y) => y.price - x.price,
    km: (x, y) => (x.mileage_km ?? 9e9) - (y.mileage_km ?? 9e9), coe: (x, y) => (y.coe_left ?? 0) - (x.coe_left ?? 0),
    newest: (x, y) => (x.days_listed ?? 999) - (y.days_listed ?? 999), drop: (x, y) => ((y.prev_price || y.price) - y.price) - ((x.prev_price || x.price) - x.price),
    annual: (x, y) => (x.annual?.total_low ?? 9e9) - (y.annual?.total_low ?? 9e9), brand: (x, y) => (x.brand_rank ?? 999) - (y.brand_rank ?? 999) || (x.dep_year ?? 9e9) - (y.dep_year ?? 9e9)};
  rows.sort((x, y) => (sorters[st.sort] || sorters.best)(x, y) || (y.passes - x.passes));
  if (st.sort === "dep") rows.sort((x, y) => (y.passes - x.passes) || (x.dep_year ?? 9e9) - (y.dep_year ?? 9e9));
  const f = D.filters;
  return `
  <div class="head"><div><h2>Used cars</h2><p>Every live listing the tracker follows on Sgcarmart and Motorist, ${D.stats.used_active} today. The shortlist filters are at most ${money(f.price_ceiling)}, up to ${int(f.max_km_per_year)} km a year, ${f.max_owners} owners, ${f.min_coe_years} years of COE left; cars outside them stay visible with the reason.</p></div></div>
  <div class="bar">
    <div class="kindrow">${kindToggle(st, kindCounts)}${st.kind === "ice" ? `<div class="chips" data-f="dt"><button type="button" data-v="" aria-pressed="${st.dt === ""}">All engines <span>${kindCounts.ice}</span></button>${["hybrid", "ice"].map(d => `<button type="button" data-v="${d}" aria-pressed="${st.dt === d}">${DT[d]} <span>${counts[d]}</span></button>`).join("")}</div>` : ""}</div>
    <div class="chips" data-f="body"><button type="button" data-v="" aria-pressed="${st.body === ""}">All bodies <span>${pool.length}</span></button>${BODY_ORDER.filter(b => bodyCounts[b]).map(b => `<button type="button" data-v="${b}" aria-pressed="${st.body === b}">${BODY_LABEL[b]} <span>${bodyCounts[b]}</span></button>`).join("")}</div>
    <div class="ctrls">
      <input type="search" id="used-q" placeholder="Search make, model or year" value="${esc(st.q)}" aria-label="Search used cars">
      <select data-f="budget" aria-label="Budget">${BUDGETS.map(([v, l]) => `<option value="${v}" ${v === st.budget ? "selected" : ""}>${l}</option>`).join("")}</select>
      <select data-f="make" aria-label="Brand">${opt(makes, st.make, "All brands")}</select>
      <select data-f="km" aria-label="Mileage"><option value="">Any mileage</option>${[30000, 50000, 80000, 120000].map(v => `<option value="${v}" ${String(v) === st.km ? "selected" : ""}>Under ${int(v)} km</option>`).join("")}</select>
      <select data-f="coe" aria-label="COE left"><option value="">Any COE left</option>${[5, 6, 7, 8].map(v => `<option value="${v}" ${String(v) === st.coe ? "selected" : ""}>${v}+ years COE</option>`).join("")}</select>
      <select data-f="owners" aria-label="Owners"><option value="">Any owners</option><option value="1" ${st.owners === "1" ? "selected" : ""}>1 owner</option><option value="2" ${st.owners === "2" ? "selected" : ""}>Up to 2 owners</option></select>
      <select data-f="src" aria-label="Source"><option value="">Both sites</option><option value="sgcarmart" ${st.src === "sgcarmart" ? "selected" : ""}>Sgcarmart</option><option value="motorist" ${st.src === "motorist" ? "selected" : ""}>Motorist</option></select>
      <select data-f="sort" aria-label="Sort">${[["best", "Best selling"], ["deal", "Best deal"], ["dep", "Lowest depreciation a year"], ["annual", "Cheapest to own"], ["price", "Price, low to high"], ["price_desc", "Price, high to low"], ["drop", "Biggest price cut"], ["km", "Lowest mileage"], ["coe", "Most COE left"], ["newest", "Newest listing"]].map(([v, l]) => `<option value="${v}" ${v === st.sort ? "selected" : ""}>${l}</option>`).join("")}</select>
      <label class="toggle"><input type="checkbox" data-f="shortlist" ${st.shortlist ? "checked" : ""}> Shortlist only</label>
      ${viewToggle(st)}
    </div>
  </div>
  <div class="count"><b>${rows.length}</b> ${st.kind === "ev" ? "electric" : st.kind === "ice" ? (st.dt ? DT[st.dt].toLowerCase() : "petrol and hybrid") : ""} cars · <b>${rows.filter(u => u.passes).length}</b> on the shortlist</div>
  ${!rows.length ? `<div class="empty">Nothing matches. Loosen a filter or untick Shortlist only.</div>` : st.layout === "table" ? usedTable(rows) : `<div class="grid">${rows.map(usedCard).join("")}</div>`}`;
}
function usedCard(u) {
  const cut = u.prev_price && u.prev_price > u.price, rise = u.prev_price && u.prev_price < u.price;
  const isNew = u.days_listed != null && u.days_listed <= 2;
  const hist = u.history && u.history.length > 2 ? spark(u.history.map(h => ({v: h.price})), {w: 300, h: 36, stroke: cut ? "var(--good)" : "var(--accent)"}) : "";
  return `<article class="car ${u.passes ? "" : "off"}" data-p data-wkey="used:${esc(u.id)}">
    ${star("used:" + u.id, `${u.name} ${u.year || ""}`.trim(), u.url)}
    ${u.image ? `<a class="shot" href="${link(u.url)}" target="_blank" rel="noopener" tabindex="-1"><img src="${esc(u.image)}" alt="${esc(u.name)}" loading="lazy" decoding="async"></a>` : ""}
    <div class="top-row"><div><h3><a href="${link(u.url)}" target="_blank" rel="noopener">${esc(u.name)}</a></h3><div class="sub">${u.year || ""}${u.reg_date ? ` · registered ${dmyy(u.reg_date)}` : ""}${u.brand_rank ? ` · #${u.brand_rank} ${u.drivetrain === "ev" ? "EV" : "petrol"} brand` : ""}${u.popularity ? ` · #${u.popularity} new model` : ""}</div></div>
      <div class="badges">${isNew ? badge("New", "acc") : ""}${u.passes ? badge("Shortlist", "good") : ""}${badge(u.body)}</div></div>
    <div class="price"><span class="p">${money(u.price)}</span>${cut ? `<span class="chip good">▼ ${money(u.prev_price - u.price)} since ${dmy(u.prev_price_on)}</span>` : rise ? `<span class="chip bad">▲ ${money(u.price - u.prev_price)} since ${dmy(u.prev_price_on)}</span>` : ""}${dealChip(u.deal)}</div>
    ${hist ? `<div class="spark">${hist}</div>` : ""}
    <div class="specs">
      <div><span>Mileage</span><b>${u.mileage_km != null ? int(u.mileage_km) + " km" : "not stated"}</b></div>
      <div><span>Owners</span><b>${u.owners ?? "n/a"}</b></div>
      <div><span>COE left</span><b>${u.coe_left != null ? u.coe_left.toFixed(1) + " y" : "n/a"}</b></div>
      <div><span>Depreciation a year</span><b>${money(u.dep_year)}</b></div>
      ${finLine(u.finance)}
      ${annualLine(u.annual)}
    </div>
    ${u.dereg_value || u.omv || u.engine_cc || u.power_kw ? `<details class="vlist"><summary>More figures</summary><div class="specs" style="margin-top:8px">
      ${u.dereg_value ? `<div><span>Dereg value</span><b>${money(u.dereg_value)}</b></div>` : ""}
      ${u.omv ? `<div><span>OMV</span><b>${money(u.omv)}</b></div>` : ""}
      ${u.engine_cc ? `<div><span>Engine</span><b>${int(u.engine_cc)} cc</b></div>` : u.power_kw ? `<div><span>Power</span><b>${Math.round(u.power_kw)} kW</b></div>` : ""}
      ${u.annual ? `<div><span>Road tax</span><b>${money(u.annual.road_tax)}</b></div><div><span>Energy</span><b>${money(u.annual.energy)}</b></div>` : ""}
    </div></details>` : ""}
    ${flagList(u.red_flags)}
    ${u.passes ? "" : `<div class="reason">Not shortlisted: ${esc(u.reject_reason)}</div>`}
    <div class="foot"><span>${esc(u.source === "sgcarmart" ? "Sgcarmart" : "Motorist")} · ${u.days_listed != null ? `${u.days_listed} day${u.days_listed === 1 ? "" : "s"} listed` : ""}</span><a href="${link(u.url)}" target="_blank" rel="noopener">Listing ↗</a></div>
  </article>`;
}

/* ---------- BRANDS ---------- */
function brandsView() {
  const b = D.brands;
  if (!b.ev) return `<div class="head"><h2>Brands</h2></div><div class="empty">LTA's registration table could not be read today.</div>`;
  const span = b.months?.length ? `${dmyy(b.months[0] + "-01").slice(2)} to ${dmyy(b.months[b.months.length - 1] + "-01").slice(2)}` : "";
  const maxEv = b.ev[0]?.regs || 1, maxP = b.petrol[0]?.regs || 1;
  return `
  <div class="head"><div><h2>Top selling brands</h2><p>New car registrations ${span}, LTA table M03, ${int(b.total)} cars. LTA counts brands, not models, so each EV brand's models are ordered by Sgcarmart's popularity ranking, with the cheapest variant on today's price list.</p></div></div>
  <div class="two">
    <div>
      <h3 style="margin-bottom:10px">Electric · ${int(b.ev_total)} cars</h3>
      <div class="rank">${b.ev.map(r => `<div class="rk"><span class="n num">${r.rank}</span><span class="mk">${esc(brandName(r.make))}</span><span class="regs">${int(r.regs)} · ${r.share}%</span>
        <div class="bar-s"><i style="--w:${(r.regs / maxEv).toFixed(3)}"></i></div>
        ${r.models?.length ? `<div class="models">${r.models.map(m => m.price ? `<span>${esc(m.name)} <b>${k(m.price)}</b></span>` : `<span class="np">${esc(m.name)}</span>`).join("")}</div>` : ""}</div>`).join("")}</div>
    </div>
    <div>
      <h3 style="margin-bottom:10px">Petrol and hybrid · ${int(b.petrol_total)} cars</h3>
      <div class="rank">${b.petrol.map(r => `<div class="rk"><span class="n num">${r.rank}</span><span class="mk">${esc(brandName(r.make))}</span><span class="regs">${int(r.regs)} · ${r.share}%</span><div class="bar-s"><i style="--w:${(r.regs / maxP).toFixed(3)}"></i></div></div>`).join("")}</div>
      <p class="note" style="margin-top:12px">Dashed models are in the line up but not on today's price list. Line up checked ${esc(b.models_checked_on)}.</p>
    </div>
  </div>`;
}
const brandName = m => m.split(" ").map(w => w === "BMW" || w === "MG" || w === "BYD" || w === "GAC" || w === "KGM" || w === "NIO" ? w : w[0] + w.slice(1).toLowerCase()).join(" ");

/* ---------- BIKES ---------- */
function bikesView() {
  const b = D.bikes, st = state.bikes;
  const names = {"2B": "Class 2B · up to 200 cc", "2A": "Class 2A · 201 to 400 cc", "2": "Class 2 · above 400 cc"};
  const rows = b.classes?.[st.cls] || [];
  const maxB = b.brands?.[0]?.regs || 1;
  return `
  <div class="head"><div><h2>Motorbikes</h2><p>Used bikes on SGBikemart by licence class. Shortlist: at most ${money(b.filters?.price_ceiling_sgd)}, at least ${b.filters?.min_coe_years_remaining} years of COE left, believable mileage. Deposit ${Math.round((b.financing?.deposit_pct || 0) * 100)}%, instalment ${((b.financing?.flat_rate || 0) * 100).toFixed(1)}% flat over ${b.financing?.tenure_years} years or the COE left.</p></div></div>
  <div class="bar"><div class="chips" data-f="cls">${["2B", "2A", "2"].map(c => `<button type="button" data-v="${c}" aria-pressed="${st.cls === c}">${names[c]} <span>${(b.classes?.[c] || []).length}</span></button>`).join("")}</div></div>
  <div class="count"><b>${rows.length}</b> bikes · <b>${rows.filter(r => r.passes).length}</b> on the shortlist</div>
  ${rows.length ? `<div class="grid">${rows.map(r => `<article class="car ${r.passes ? "" : "off"}" data-p>
    <div class="top-row"><div><h3><a href="${link(r.url)}" target="_blank" rel="noopener">${esc(r.title)}</a></h3><div class="sub">${r.year || ""}${r.cc ? ` · ${r.cc} cc` : ""}${r.type ? ` · ${esc(r.type)}` : ""}</div></div><div class="badges">${r.electric ? badge("Electric", "acc") : ""}${r.passes ? badge("Shortlist", "good") : ""}</div></div>
    <div class="price"><span class="p">${money(r.price)}</span></div>
    <div class="specs"><div><span>Mileage</span><b>${r.mileage_km != null ? int(r.mileage_km) + " km" : "not stated"}</b></div><div><span>COE left</span><b>${r.coe_left != null ? r.coe_left.toFixed(1) + " y" : "n/a"}</b></div><div><span>Depreciation a year</span><b>${money(r.dep_year)}</b></div>${r.finance ? `<div><span>Deposit</span><b>${money(r.finance.deposit)}</b></div><div><span>Monthly, ${r.finance.tenure}y</span><b>${money(r.finance.monthly)}</b></div>` : ""}</div>
    <div class="foot"><span>SGBikemart</span><a href="${link(r.url)}" target="_blank" rel="noopener">Listing ↗</a></div></article>`).join("")}</div>` : `<div class="empty">No bikes read today.</div>`}
  ${b.brands?.length ? `<section><div class="head"><div><h2>Top selling bike brands</h2><p>New motorcycle registrations, LTA table M04.</p></div></div>
    <div class="rank" style="max-width:640px">${b.brands.map(r => `<div class="rk"><span class="n num">${r.rank}</span><span class="mk">${esc(brandName(r.make))}${r.electric ? badge(r.electric + " electric", "acc") : ""}</span><span class="regs">${int(r.regs)} · ${r.share}%</span><div class="bar-s"><i style="--w:${(r.regs / maxB).toFixed(3)}"></i></div></div>`).join("")}</div></section>` : ""}`;
}

/* ---------- COSTS ---------- */
// Every car on the site, as one comparable row: the new car cards (EV list and full list) and the used listings.
let COST_CARS = null;
function costCars() {
  if (COST_CARS) return COST_CARS;
  const out = new Map();
  const newCards = D.new_evs.map(v => ({...v, fuel: "ev"})).concat(D.new_cars || []);
  for (const v of newCards) if (v.annual) out.set(v.id, {id: v.id, group: `New ${v.fuel === "ev" ? "EV" : "ICE"} · ${v.make}`, label: `${v.make} ${v.model} ${v.variant || ""}`.trim(),
    price: v.price, url: v.url, kind: v.fuel === "ev" ? "New EV" : `New ${FUEL[v.fuel] || "ICE"}`, ...v.annual, finance: v.finance});
  for (const u of D.used) if (u.annual) out.set(u.id, {id: u.id, group: `Used ${u.drivetrain === "ev" ? "EV" : "ICE"} · ${u.make}`,
    label: `${u.name} ${u.year || ""}`.trim(), price: u.price, url: u.url, kind: `Used ${DT[u.drivetrain]}`, ...u.annual, finance: u.finance,
    extra: `${u.mileage_km != null ? int(u.mileage_km) + " km · " : ""}${u.coe_left != null ? u.coe_left.toFixed(1) + "y COE · " : ""}${u.source === "sgcarmart" ? "Sgcarmart" : "Motorist"}`});
  COST_CARS = out;
  return out;
}
// The daily run's picks preselected; a pick from an older data file without ids is matched by name.
function defaultCostSel() {
  const cars = costCars();
  return (D.costs.picks || []).map(p => p.id && cars.has(p.id) ? p.id
    : ([...cars.values()].find(c => c.url === p.url && p.name.startsWith(c.label.split(" ").slice(0, 3).join(" "))) || {}).id || "").slice(0, 3);
}
function costSelect(i, sel, cars) {
  const groups = new Map();
  for (const c of [...cars.values()].sort((x, y) => x.group.localeCompare(y.group) || x.label.localeCompare(y.label) || x.price - y.price)) {
    if (!groups.has(c.group)) groups.set(c.group, []);
    groups.get(c.group).push(c);
  }
  return `<select class="costpick" data-i="${i}" aria-label="Car ${i + 1}"><option value="">None</option>${[...groups].map(([g, cs]) =>
    `<optgroup label="${esc(g)}">${cs.map(c => `<option value="${esc(c.id)}" ${c.id === sel ? "selected" : ""}>${esc(c.label)} · ${money(c.price)}</option>`).join("")}</optgroup>`).join("")}</select>`;
}
function costsView() {
  const c = D.costs, cars = costCars();
  if (!state.costs.sel) state.costs.sel = defaultCostSel();
  while (state.costs.sel.length < 3) state.costs.sel.push("");
  const p = state.costs.sel.map(id => cars.get(id) || null);
  const shown = p.map((x, i) => [x, i]);
  const lowest = Math.min(...p.filter(Boolean).map(x => x.total_low));
  const row = (label, get, cls = "") => `<tr class="${cls}"><td>${label}</td>${shown.map(([x]) => `<td>${x ? get(x) : ""}</td>`).join("")}</tr>`;
  const head = (label, note) => `<tr class="sect"><td colspan="${shown.length + 1}">${label}${note ? ` <span>${note}</span>` : ""}</td></tr>`;
  // Running costs are yearly figures; "Per month" divides them by 12.
  const per = state.costs.per, div = per === "month" ? 12 : 1, rc = v => money(v / div);
  // Cash leaving your account each month: the instalment plus the bills. Depreciation is left out, because it is
  // the car losing value rather than a payment, and the loan already pays for the car.
  const cashOut = x => x.finance?.monthly != null ? x.finance.monthly + (x.road_tax + x.insurance_low + x.energy + x.extras) / 12 : null;
  return `
  <div class="head"><div><h2>Cost of ownership</h2><p>Pick any car on the site in each column: every new car variant and every used listing. Running costs per year or per month, then the deposit and monthly loan under MAS rules. Cash out per month is the 7 year instalment plus road tax, low insurance, energy and upkeep; depreciation is not a payment, so it is left out. It opens on the daily run's three picks: the best selling new EV and the top car of each used shortlist.</p></div></div>
  <div class="seg" data-f="per" role="group" aria-label="Per year or per month" style="margin:0 0 12px">${[["year", "Per year"], ["month", "Per month"]].map(([v, l]) => `<button type="button" data-v="${v}" aria-pressed="${per === v}">${l}</button>`).join("")}</div>
  <div class="cost-table"><table class="t costs"><thead><tr><th>Car</th>${shown.map(([x, i]) => `<th>${costSelect(i, state.costs.sel[i], cars)}${x ? `<div class="pickmeta">${esc(x.kind)} · ${money(x.price)}${x.extra ? `<br>${esc(x.extra)}` : ""}<br><a href="${link(x.url)}" target="_blank" rel="noopener">Listing ↗</a></div>` : ""}</th>`).join("")}</tr></thead><tbody>
    ${head(`Running costs, per ${per}`, per === "month" ? "the yearly figure divided by 12" : "")}
    ${row("Road tax", x => rc(x.road_tax))}${row("Insurance, low", x => rc(x.insurance_low))}${row("Insurance, high", x => rc(x.insurance_high))}
    ${row("Depreciation", x => rc(x.depreciation))}${row("Energy", x => rc(x.energy))}${row("Servicing, tyres, parking, ERP", x => rc(x.extras))}
    ${row("Total, low", x => `${rc(x.total_low)}${p.filter(Boolean).length > 1 && x.total_low === lowest ? ` <span class="good">lowest</span>` : ""}`, "total")}${row("Total, high", x => rc(x.total_high), "total")}
    ${head("Buying with the minimum deposit", "one-off amounts, then per month")}
    ${row("Deposit, one-off", x => money(x.finance?.deposit))}${row("Loan amount", x => money(x.finance?.loan))}
    ${row("Instalment per month, 7 years", x => money(x.finance?.monthly))}${row("Instalment per month, 5 years", x => money(x.finance?.monthly_short))}
    ${row("Cash out per month", x => money(cashOut(x)), "total")}
  </tbody></table></div>
  <div class="guide" style="margin-top:16px">
    <div class="g"><h3>Assumptions</h3><p>${esc(c.assumptions)}</p><p>${int(c.annual_km)} km a year. Petrol 95 at ${D.fuel?.ron95?.toFixed(2) || "n/a"} per litre, the median listed pump price before discounts, ${dmyy(D.fuel?.observed_on)}. A new car's depreciation is spread over 10 years; a used car's is the listing's own figure.</p></div>
    <div class="g"><h3>Loan</h3><p>Deposit is the minimum under the MAS rules: 40% of price when OMV is above $20,000, 30% otherwise. Instalments use a flat rate of ${(c.rates.new * 100).toFixed(2)}% for new and ${(c.rates.used * 100).toFixed(2)}% for used cars. The ${c.rates.tenure} year loan costs the most interest; the ${c.rates.short} year figure shows the trade off.</p>
      <p class="links">${(c.insurance_links || []).map(l => `<a href="${link(l.url)}" target="_blank" rel="noopener">${esc(l.name)}</a>`).join("")}</p></div>
  </div>`;
}

/* ---------- GUIDE ---------- */
function guideView() {
  const g = D.guide, catA = D.coe.rows?.find(r => r.cat === "A")?.premium, catB = D.coe.rows?.find(r => r.cat === "B")?.premium;
  const verdict = catA != null ? (catA > g.cat_a_threshold ? "Today Cat A is above the threshold, which favours a well kept used car." : "Today Cat A is below the threshold, which keeps new cars competitive.") : "";
  const f = D.filters;
  return `
  <div class="head"><div><h2>Buying guide</h2><p>The rules that shape the numbers on every card. Assumptions last verified ${esc(g.verified_on)}; they live in config.yaml.</p></div></div>
  <div class="guide">
    <div class="g"><h3>New versus used today</h3><p>${esc(g.rule_of_thumb)}</p>${catA != null ? `<p><b class="num">Cat A ${money(catA)}</b>, <b class="num">Cat B ${money(catB)}</b>. ${verdict}</p>` : ""}</div>
    <div class="g"><h3>Loan rules</h3><p>${esc(g.loan_rules)}</p></div>
    <div class="g wide"><h3>ARF and PARF</h3><p>${esc(g.arf_parf)}</p></div>
    <div class="g"><h3>EV incentives</h3><ul>${(g.ev_incentives || []).map(i => `<li><b>${esc(i.name)}.</b> ${esc(String(i.detail).trim())}${i.ends ? ` Ends ${dmyy(i.ends)}.` : ""}</li>`).join("")}</ul></div>
    <div class="g"><h3>Policy watch</h3><ul>${(g.policy_watch || []).map(p => `<li>${esc(p)}</li>`).join("")}</ul></div>
    <div class="g"><h3>Used car shortlist filters</h3><ul><li>Price at most ${money(f.price_ceiling)}</li><li>Up to ${int(f.max_km_per_year)} km per year of age</li><li>At most ${f.max_owners} owners</li><li>At least ${f.min_coe_years} years of COE left</li><li>Age under ${f.max_age?.ev} years for an EV, ${f.max_age?.ice} for petrol and hybrid</li><li>No vans, lorries, accident or export cars</li></ul></div>
    <div class="g"><h3>Sources</h3><p class="srcs" style="display:flex;flex-direction:column;gap:4px">${[["LTA COE results", D.sources.onemotoring_coe], ["COE history on data.gov.sg", D.sources.datagov_coe_page], ["LTA tax structure", D.sources.lta_tax_structure], ["LTA PARF and COE rebate", D.sources.lta_parf], ["MAS motor vehicle loan rules", D.sources.mas_loan_rules], ["LTA registrations by make", D.sources.lta_registrations_by_make], ["Sgcarmart new car prices", D.sources.sgcarmart_new_cars], ["Pump prices", D.sources.fuel_price]].filter(x => x[1]).map(([n, u]) => `<a href="${link(u)}" target="_blank" rel="noopener" style="display:block">${n}</a>`).join("")}</p></div>
  </div>`;
}

/* ---------- motion, freshness, "how is this computed" ---------- */
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)");
const FMT = {int, money, k};
const EASE = "cubic-bezier(.2,.8,.2,1)";
// Count-up: the markup already holds the final text; this only animates from zero (skipped under reduced motion).
function countUp(root) {
  if (REDUCED.matches) return;
  root.querySelectorAll("[data-count]").forEach(el => {
    const to = Number(el.dataset.count), f = FMT[el.dataset.fmt || "int"] || int, t0 = performance.now(), dur = 950;
    if (!isFinite(to)) return;
    const step = t => { const p = Math.min(1, (t - t0) / dur); el.textContent = f(p >= 1 ? to : to * (1 - Math.pow(1 - p, 4))); if (p < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step);
  });
  setTimeout(() => fitAll(root), 1050);   // the figures hold their final text now: refit
}
// Staggered entrance: tag the blocks of a freshly opened page with an index; CSS does the rest.
const RISE = ".head, .bento > *, .coe, .pick, .drop, .g, .rk, table.t, .bar, .count, .car, .tbl, .alerts, .empty, .two > div > h3";
function choreo(el) {
  if (REDUCED.matches) return;
  // first screen: load-time stagger (hero stays). Everything below rises on scroll (motion kit data-p).
  const vh = innerHeight; let k = 0;
  el.querySelectorAll(RISE).forEach(n => {
    const r = n.getBoundingClientRect();
    if (r.top < vh * 0.9) { n.removeAttribute("data-p"); n.classList.add("rise"); n.style.setProperty("--i", Math.min(k++, 16)); }
    else if (r.height < vh) n.setAttribute("data-p", "");
  });
}
// Filter and sort transitions: cards that stay glide to their new place (FLIP, transform only); new ones fade up.
function rects(el) {
  const m = new Map();
  el.querySelectorAll("article.car[data-wkey]").forEach(c => m.set(c.dataset.wkey, c.getBoundingClientRect()));
  return m;
}
function flip(el, before) {
  let fresh = 0;
  el.querySelectorAll("article.car[data-wkey]").forEach(c => {
    const now = c.getBoundingClientRect(), old = before.get(c.dataset.wkey);
    if (now.top > innerHeight * 1.6 || now.bottom < -innerHeight) return;
    if (old) {
      const dx = old.left - now.left, dy = old.top - now.top;
      if (Math.abs(dx) + Math.abs(dy) > 2) c.animate([{transform: `translate(${dx}px,${dy}px)`}, {transform: "none"}], {duration: 520, easing: EASE});
    } else if (fresh++ < 36) c.animate([{opacity: 0, transform: "translateY(18px)"}, {opacity: 1, transform: "none"}], {duration: 480, easing: EASE, delay: Math.min(fresh, 10) * 25, fill: "backwards"});
  });
}
// Fit the big figures: shrink a number until it sits inside its tile, whatever its length.
const FIT = ".hero-coe .big, .tile .v, .pick .v, .coe .prem";
function fitAll(root = document) {
  root.querySelectorAll(FIT).forEach(el => {
    const box = el.closest(".hero-coe, .tile, .pick") || el.parentElement;
    if (!box.clientWidth) return;
    el.style.fontSize = "";
    const cs = getComputedStyle(box), room = box.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 30;
    let size = parseFloat(getComputedStyle(el).fontSize);
    for (let i = 0; i < 30 && el.getBoundingClientRect().width > room && size > 24; i++) { size *= .93; el.style.fontSize = size + "px"; }
  });
}
addEventListener("resize", () => fitAll());
document.fonts?.ready.then(() => fitAll());
document.fonts?.addEventListener("loadingdone", () => fitAll());
// Chequered-flag sweep across the top edge on every page change.
function sweep() {
  if (REDUCED.matches) return;
  $("#sweep").animate([{transform: "scaleX(0)", transformOrigin: "0 50%"}, {transform: "scaleX(1)", transformOrigin: "0 50%", offset: .5}, {transform: "scaleX(1)", transformOrigin: "100% 50%", offset: .5}, {transform: "scaleX(0)", transformOrigin: "100% 50%"}], {duration: 650, easing: "ease-in-out"});
}

/* Updated N h ago. #stamp is set by the data loader; this observer restyles it. Its own writes are told apart by comparing with the last text it wrote. */
const freshEl = $("#stamp");
let lastFresh = "";
function ago(ms) {
  const m = Math.max(0, Math.round(ms / 60000));
  if (m < 2) return "just now";
  if (m < 60) return m + " min ago";
  const h = Math.round(m / 60);
  return h < 48 ? h + " h ago" : Math.round(h / 24) + " d ago";
}
function paintFresh() {
  if (!D) return;
  const at = new Date(D.generated_at), age = Date.now() - at.getTime();
  const gaps = D.stale || [];   // lists the last run could not read: say so instead of "Updated 1 h ago"
  lastFresh = gaps.length ? `${gaps.length} ${gaps.length === 1 ? "list" : "lists"} not updated` : "Updated " + ago(age);
  freshEl.textContent = lastFresh;
  freshEl.title = "Data built " + at.toLocaleString("en-SG") + " (" + D.run_date + " run)";
  freshEl.classList.toggle("stale", age > 30 * 3600e3 || gaps.length > 0);
}
/* The strip under the ticker: each list the last run missed, with the day its prices are from. */
function paintGaps() {
  const el = $("#gaps"), gaps = D.stale || [];
  el.hidden = !gaps.length;
  if (!gaps.length) return;
  const day = s => new Date(s + "T00:00:00").toLocaleDateString("en-SG", {day: "numeric", month: "short", year: "numeric"});
  const head = document.createElement("b");
  head.textContent = "Not updated in the last run" + (D.checked_on ? ` (${day(D.checked_on)})` : "") + ": ";
  el.replaceChildren(head);
  gaps.forEach((g, i) => {
    const s = document.createElement("span");
    s.textContent = g.list + (g.on ? `, last read ${day(g.on)}` : "") + (g.blocked ? " (the site refused us)" : "") + (i < gaps.length - 1 ? ";" : ".");
    el.append(s, " ");
  });
}
new MutationObserver(() => { if (freshEl.textContent !== lastFresh) paintFresh(); }).observe(freshEl, {childList: true, characterData: true, subtree: true});
setInterval(paintFresh, 60000);

/* Live COE ticker, doubled so the belt loops without a jump. */
function paintTicker() {
  const rows = D.coe.rows || [];
  const one = rows.map(r => `<span class="it">Cat ${esc(r.cat)} <b>${money(r.premium)}</b>${r.delta == null ? "" : r.delta < 0 ? `<span class="dn">▼ ${int(-r.delta)}</span>` : r.delta > 0 ? `<span class="up">▲ ${int(r.delta)}</span>` : ""}</span>`).join("")
    + `<span class="it">Next results <b>${dmy(D.coe.next_results)}</b></span>`;
  $("#belt").innerHTML = one + one;
}

/* Click a headline number: what it counts or how it is worked out. Only what the code and page labels state. */
const HOW = {
  coe: () => ["COE Cat A", `<p>The winning premium of the latest tender for category A (cars up to 1,600 cc or 110 kW), ${esc(D.coe.exercise || "")}, results of ${dmyy(D.coe.tender_date)}.</p>
    <div class="eq">change = this premium minus the previous tender's<br>missed = bids minus successful bids</div>
    <p>The forecast is the last premium nudged a quarter of a typical move toward momentum and demand, with a range of one typical move. A range, not a call.</p>`],
  used: () => ["Live used listings", `<p>Every live used listing the tracker follows on Sgcarmart and Motorist today: <b>${D.stats.used_active}</b>.</p>
    <p>The smaller number, <b>${D.stats.used_passing}</b>, is the shortlist: the listings that pass the filters.</p>
    <ul><li>Price at most ${money(D.filters.price_ceiling)}</li><li>Up to ${int(D.filters.max_km_per_year)} km per year of age</li><li>At most ${D.filters.max_owners} owners</li><li>At least ${D.filters.min_coe_years} years of COE left</li></ul>`],
  new: () => ["New car variants priced", `<div class="eq">${D.stats.new_ev_variants} electric + ${D.stats.new_car_variants || 0} petrol, hybrid and diesel = ${int(D.stats.new_ev_variants + (D.stats.new_car_variants || 0))}</div>
    <p>Every variant on Sgcarmart's new car price list. Prices include COE; EV prices are net of the VES and EEAI rebates.</p>`],
  drops: () => ["Used cars cut in price", `<div class="eq">count of live used listings where<br>previous price &gt; current asking price</div>
    <p>It counts cars whose asking price is lower than the price the tracker recorded before. The Biggest price cuts list shows the largest of them against the price before the cut.</p>`],
  fresh: () => ["Listed today", `<p><b>${D.stats.new_today}</b> used listings were first seen by the tracker on ${esc(D.run_date)}. <b>${D.stats.gone}</b> listings were marked gone since yesterday.</p>`],
  annual: () => ["Cost a year", `<div class="eq">total, low = road tax + insurance (low) + depreciation + energy + servicing, tyres, parking and ERP</div>
    <p>The high figure uses the high insurance estimate. A new car's depreciation is spread over 10 years; a used car's is the listing's own figure. Assumptions: ${esc(D.costs.assumptions || "")}</p>`],
};
const howD = $("#howd");
function showHow(key) {
  const f = HOW[key]; if (!f || !D) return;
  const [t, b] = f();
  $("#how-t").textContent = t; $("#how-b").innerHTML = b;
  if (!howD.open) howD.showModal();
}
$("#how-x").addEventListener("click", () => howD.close());
howD.addEventListener("click", e => { if (e.target === howD) howD.close(); });
document.addEventListener("click", e => { const h = e.target.closest("[data-how]"); if (h) showHow(h.dataset.how); });

/* ---------- routing and events ---------- */
const VIEWS = {today, new: newView, used: usedView, brands: brandsView, bikes: bikesView, costs: costsView, guide: guideView};
let current = "";
function render(name, entering = false) {
  const el = document.getElementById(name);
  const before = !entering && !REDUCED.matches ? rects(el) : null;
  el.innerHTML = VIEWS[name]();
  wire(el, name);
  fitAll(el);
  if (entering) { choreo(el); countUp(el); el.classList.add("entering"); setTimeout(() => el.classList.remove("entering"), 2600); }
  else if (before) flip(el, before);
}
function show() {
  const name = (location.hash || "#today").slice(1).split("?")[0];
  if (!VIEWS[name]) { location.hash = "#today"; return; }
  document.querySelectorAll("nav a").forEach(a => a.getAttribute("href") === "#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  const change = () => {
    document.querySelectorAll(".view").forEach(v => v.classList.toggle("on", v.id === name));
    if (current !== name) { render(name, true); current = name; window.scrollTo({top: 0, behavior: "instant"}); sweep(); }
  };
  // motion kit: the page change animation (not on first load or with reduced motion)
  if (document.startViewTransition && current && current !== name && !REDUCED.matches) document.startViewTransition(change).updateCallbackDone.then(focusCard);
  else { change(); focusCard(); }
}
function focusCard() {
  const name = current;
  if (FOCUS) {
    const card = [...document.querySelectorAll("#" + name + " [data-wkey]")].find(c => c.dataset.wkey === FOCUS);
    FOCUS = null;
    if (card) { card.scrollIntoView({block: "center"}); card.classList.add("flash"); }
  }
}
function wire(el, name) {
  el.querySelectorAll('.seg[data-f="per"]').forEach(g => g.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return; state.costs.per = b.dataset.v; render("costs");
  }));
  el.querySelectorAll("select.costpick").forEach(s => s.addEventListener("change", () => {
    state.costs.sel[Number(s.dataset.i)] = s.value; render("costs");
  }));
  const st = name === "costs" ? null : state[name];
  if (!st) {
    el.querySelectorAll("[data-sort]").forEach(a => a.addEventListener("click", () => { state.used.sort = a.dataset.sort; state.used.shortlist = false; current = ""; }));
    return;
  }
  el.querySelectorAll(".chips[data-f], .seg[data-f]").forEach(c => c.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    st[c.dataset.f] = b.dataset.v;
    if (c.dataset.f === "kind") { st.fuel = ""; st.dt = ""; st.body = ""; st.make = ""; }
    if (c.dataset.f === "dt" || c.dataset.f === "fuel") st.body = "";
    render(name);
  }));
  // Variant buttons redraw only their own card.
  el.addEventListener("click", e => {
    const b = e.target.closest(".vpill"); if (!b) return;
    state.newSel[b.dataset.key] = b.dataset.id;
    const card = b.closest("article.car"), vs = NEW_GROUPS.get(b.dataset.key);
    if (card && vs) card.outerHTML = newCard(vs);
  });
  el.querySelectorAll("select[data-f]").forEach(s => s.addEventListener("change", () => { st[s.dataset.f] = s.value; render(name); }));
  el.querySelectorAll("input[type=checkbox][data-f]").forEach(c => c.addEventListener("change", () => { st[c.dataset.f] = c.checked; render(name); }));
  const q = el.querySelector("input[type=search]");
  if (q) { let t; q.addEventListener("input", () => { clearTimeout(t); t = setTimeout(() => { st.q = q.value.trim().toLowerCase(); const pos = q.selectionStart; render(name); const nq = el.querySelector("input[type=search]"); nq.focus(); nq.setSelectionRange(pos, pos); }, 160); }); }
}
window.addEventListener("hashchange", show);
document.addEventListener("click", e => {
  const s = e.target.closest(".star");
  if (s) {
    const wkey = s.dataset.star;
    if (wkey in WATCH) delete WATCH[wkey];
    else WATCH[wkey] = {name: s.dataset.name, url: s.dataset.url, price: priceIn(CUR, wkey), on: D.run_date};
    saveWatch();
    document.querySelectorAll(".star").forEach(b => { if (b.dataset.star === wkey) b.setAttribute("aria-pressed", String(wkey in WATCH)); });
    navCount();
    if (current === "today") render("today");
    return;
  }
  const g = e.target.closest("[data-go]");
  if (g) goTo(g.dataset.go);
});

fetch("live/data.json", {cache: "no-cache"}).then(r => { if (!r.ok) throw new Error(r.status); return r.json(); }).then(d => {
  D = d;
  let stored = null;
  try { stored = JSON.parse(localStorage.getItem("snap")); } catch (e) { stored = null; }
  const snaps = nextSnaps(stored, snapOf(d));
  CUR = snaps.cur; PREV = okSnap(snaps.prev);
  try { localStorage.setItem("snap", JSON.stringify(snaps)); } catch (e) { /* storage full or off: no comparison next visit */ }
  const at = new Date(d.generated_at);
  $("#stamp").textContent = "Updated " + at.toLocaleDateString("en-SG", {weekday: "short", day: "numeric", month: "short"}) + ", " + at.toLocaleTimeString("en-SG", {hour: "2-digit", minute: "2-digit"});
  $("#foot-l").textContent = `Built ${at.toLocaleString("en-SG")} from the ${d.run_date} run. Prices and figures are the sites' own; estimates follow config.yaml.`;
  $("#loading").remove();
  paintGaps();
  paintTicker();
  show();
  navCount();
}).catch(err => { $("#loading").innerHTML = `<p>Could not load today's data (${esc(err.message)}). The tracker writes it after each morning run.</p>`; });
})();
