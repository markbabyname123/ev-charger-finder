#!/usr/bin/env python3
"""EV Charger Finder static site builder.

Data: U.S. Department of Energy Alternative Fuels Data Center (AFDC) station data via the
NREL/NLR developer API (public domain U.S. Government data). No Open Charge Map key required.

Usage: python build_site.py            # fetch fresh data (falls back to data/stations.json.gz), write dist/
Env:   NREL_API_KEY (optional, free; DEMO_KEY used otherwise)
       SITE_URL     (default https://ev-charger-finder-myk.pages.dev)
       ADSENSE_CLIENT (leave empty: no ad script is ever emitted until a real ca-pub-... id is set)
       GA4_ID       (default from config)
"""
import gzip, html, json, os, re, shutil, sys, time, urllib.request, urllib.error, datetime, collections
from pathlib import Path

ROOT = Path(__file__).parent
DIST = ROOT / "dist"
DATA = ROOT / "data"
CFG = json.loads((ROOT / "site.config.json").read_text())
SITE = os.environ.get("SITE_URL", CFG["site_url"]).rstrip("/")
GA4 = os.environ.get("GA4_ID", CFG.get("ga4_id", ""))
ADSENSE = os.environ.get("ADSENSE_CLIENT", CFG.get("adsense_client", "")).strip()
if not re.fullmatch(r"ca-pub-\d{16}", ADSENSE):
    ADSENSE = ""   # placeholder / fake IDs never produce an ad script
INDEXNOW_KEY = CFG["indexnow_key"]
NAME = CFG["name"]
TODAY = datetime.date.today().isoformat()
MIN_CITY = 5       # city page threshold (stations)
MIN_SUB = 3        # city fast/free subpage threshold
MAX_LIST = 120     # stations listed per page
API = "https://developer.nlr.gov/api/alt-fuel-stations/v1.json"
API_OLD = "https://developer.nrel.gov/api/alt-fuel-stations/v1.json"

STATES = {"AL":"Alabama","AK":"Alaska","AZ":"Arizona","AR":"Arkansas","CA":"California","CO":"Colorado","CT":"Connecticut","DE":"Delaware","DC":"District of Columbia","FL":"Florida","GA":"Georgia","HI":"Hawaii","ID":"Idaho","IL":"Illinois","IN":"Indiana","IA":"Iowa","KS":"Kansas","KY":"Kentucky","LA":"Louisiana","ME":"Maine","MD":"Maryland","MA":"Massachusetts","MI":"Michigan","MN":"Minnesota","MS":"Mississippi","MO":"Missouri","MT":"Montana","NE":"Nebraska","NV":"Nevada","NH":"New Hampshire","NJ":"New Jersey","NM":"New Mexico","NY":"New York","NC":"North Carolina","ND":"North Dakota","OH":"Ohio","OK":"Oklahoma","OR":"Oregon","PA":"Pennsylvania","RI":"Rhode Island","SC":"South Carolina","SD":"South Dakota","TN":"Tennessee","TX":"Texas","UT":"Utah","VT":"Vermont","VA":"Virginia","WA":"Washington","WV":"West Virginia","WI":"Wisconsin","WY":"Wyoming","PR":"Puerto Rico"}
CONN = {"J1772":"J1772 (Level 2)","J1772COMBO":"CCS (fast)","CHADEMO":"CHAdeMO (fast)","TESLA":"Tesla / NACS","NEMA515":"NEMA 5-15","NEMA520":"NEMA 5-20","NEMA1450":"NEMA 14-50","J3271":"NACS / J3271"}

def esc(s): return html.escape(str(s if s is not None else ""), quote=True)
def slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", str(s).lower().replace("&", " and ")).strip("-")
    return s or "x"
def fmt(n): return f"{n:,}"

# ---------------------------------------------------------------- data
def http_get(url, timeout=600):
    req = urllib.request.Request(url, headers={"User-Agent": "ev-charger-finder-build/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def slim(s):
    pricing = (s.get("ev_pricing") or "").strip()
    dc = s.get("ev_dc_fast_num") or 0
    l2 = s.get("ev_level2_evse_num") or 0
    l1 = s.get("ev_level1_evse_num") or 0
    return {
        "id": s["id"], "n": (s.get("station_name") or "").strip(), "a": (s.get("street_address") or "").strip(),
        "c": (s.get("city") or "").strip(), "s": s.get("state"), "z": (s.get("zip") or "")[:5],
        "lat": s.get("latitude"), "lon": s.get("longitude"), "net": (s.get("ev_network") or "Non-Networked").strip(),
        "dc": dc, "l2": l2, "l1": l1, "cn": s.get("ev_connector_types") or [], "p": pricing,
        "h": (s.get("access_days_time") or "").strip(), "ph": (s.get("station_phone") or "").strip(),
        "u": (s.get("updated_at") or "")[:10], "cf": s.get("date_last_confirmed") or "", "fac": s.get("facility_type") or "",
    }

def load_stations():
    if os.environ.get("USE_SNAPSHOT") and (DATA / "stations.json.gz").exists():
        with gzip.open(DATA / "stations.json.gz", "rt", encoding="utf-8") as f: return json.load(f), "snapshot"
    key = os.environ.get("NREL_API_KEY") or "DEMO_KEY"
    q = f"?fuel_type=ELEC&country=US&status=E&access=public&limit=all&api_key={key}"
    last = None
    for base in (API, API_OLD):
        for attempt in range(3):
            try:
                raw = http_get(base + q)
                d = json.loads(raw)
                st = [slim(x) for x in d["fuel_stations"] if x.get("state") in STATES]
                if len(st) < 50000: raise RuntimeError(f"suspiciously few stations: {len(st)}")
                DATA.mkdir(exist_ok=True)
                with gzip.open(DATA / "stations.json.gz", "wt", encoding="utf-8", compresslevel=9) as f:
                    json.dump(st, f, separators=(",", ":"))
                print(f"fetched {len(st)} stations live from {base}")
                return st, "live"
            except Exception as e:
                last = e; print(f"fetch attempt failed ({base}): {e}", file=sys.stderr); time.sleep(5 * (attempt + 1))
    snap = DATA / "stations.json.gz"
    if snap.exists():
        print(f"WARNING: live fetch failed ({last}); using committed snapshot", file=sys.stderr)
        with gzip.open(snap, "rt", encoding="utf-8") as f: return json.load(f), "snapshot"
    raise SystemExit(f"no data available: {last}")

def is_free(s): return s["p"].lower().startswith("free")
def is_fast(s): return s["dc"] > 0
def ports(s): return s["dc"] + s["l2"] + s["l1"]

def sort_key(s): return (-s["dc"], -ports(s), s["n"].lower())

# ---------------------------------------------------------------- html
CSS = """:root{--g:#047857;--d:#064e3b;--b:#e5e7eb;--t:#111827;--m:#4b5563;--bg:#f9fafb}*{box-sizing:border-box}body{margin:0;font:16px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--t);background:var(--bg)}a{color:var(--g)}header{background:var(--d);color:#fff}header .w{display:flex;gap:16px;align-items:center;justify-content:space-between;flex-wrap:wrap}header a{color:#fff;text-decoration:none}.logo{font-weight:800;font-size:1.15rem}nav a{margin-left:14px;font-size:.95rem}.w{max-width:1000px;margin:0 auto;padding:14px 16px}h1{font-size:1.9rem;line-height:1.2;margin:.4em 0}h2{font-size:1.25rem;margin:1.6em 0 .5em}.lead{color:var(--m);font-size:1.05rem}.crumbs{font-size:.85rem;color:var(--m)}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:16px 0}.stat{background:#fff;border:1px solid var(--b);border-radius:10px;padding:12px}.stat b{display:block;font-size:1.5rem;color:var(--g)}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px;padding:0;list-style:none}.grid li{background:#fff;border:1px solid var(--b);border-radius:8px;padding:8px 12px}.grid span{color:var(--m);font-size:.85rem;float:right}.st{background:#fff;border:1px solid var(--b);border-radius:10px;padding:12px 14px;margin:10px 0}.st h3{margin:0 0 2px;font-size:1.05rem}.st p{margin:2px 0;color:var(--m);font-size:.92rem}.tag{display:inline-block;font-size:.75rem;border-radius:99px;padding:1px 8px;margin-right:4px;background:#d1fae5;color:var(--d)}.tag.f{background:#fef3c7;color:#92400e}.pills a{display:inline-block;margin:3px 6px 3px 0;padding:5px 12px;border:1px solid var(--g);border-radius:99px;text-decoration:none;font-size:.92rem;background:#fff}.src{font-size:.85rem;color:var(--m);border-top:1px solid var(--b);margin-top:28px;padding-top:12px}footer{background:#fff;border-top:1px solid var(--b);margin-top:36px;font-size:.88rem;color:var(--m)}footer a{margin-right:12px}input[type=search]{width:100%;padding:12px;border:2px solid var(--g);border-radius:10px;font-size:1rem}#res{list-style:none;padding:0;margin:6px 0}#res li a{display:block;padding:8px 10px;background:#fff;border:1px solid var(--b);margin-top:4px;border-radius:8px;text-decoration:none}table{border-collapse:collapse;width:100%;background:#fff}td,th{border:1px solid var(--b);padding:6px 10px;text-align:left;font-size:.92rem}.ad{min-height:0}"""

def layout(title, desc, path, body, jsonld=None, noindex=False):
    url = SITE + path
    ld = ""
    for obj in (jsonld or []):
        ld += '<script type="application/ld+json">' + json.dumps(obj, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/") + "</script>\n"
    ga = (f'<script async src="https://www.googletagmanager.com/gtag/js?id={GA4}"></script>\n'
          f'<script>window.dataLayer=window.dataLayer||[];function gtag(){{dataLayer.push(arguments);}}gtag("js",new Date());gtag("config","{GA4}");</script>\n') if GA4 else ""
    ads = (f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={ADSENSE}" crossorigin="anonymous"></script>\n') if ADSENSE else "<!-- ads: off until AdSense is approved (set adsense_client in site.config.json to a real ca-pub id) -->\n"
    robots = "noindex,follow" if noindex else "index,follow,max-image-preview:large"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{esc(desc)}">
<meta name="robots" content="{robots}">
<link rel="canonical" href="{esc(url)}">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<meta name="theme-color" content="#064e3b">
<meta property="og:type" content="website"><meta property="og:site_name" content="{esc(NAME)}"><meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(desc)}"><meta property="og:url" content="{esc(url)}">
<meta name="twitter:card" content="summary">
{ld}{ga}{ads}<style>{CSS}</style></head><body>
<header><div class="w"><a class="logo" href="/">&#9889; {esc(NAME)}</a><nav><a href="/fast-charging/">Fast chargers</a><a href="/free-charging/">Free chargers</a><a href="/networks/">Networks</a><a href="/about/">About</a></nav></div></header>
<main class="w">
{body}
<div class="src">Station data: <a href="https://afdc.energy.gov/stations/" rel="noopener">Alternative Fuels Data Center (AFDC) Station Locator</a>, U.S. Department of Energy. Public U.S. Government data, refreshed daily; this site is independent and not endorsed by the DOE. Hours, pricing and availability can change, so confirm with the network or the station before you drive.</div>
</main>
<footer><div class="w"><a href="/about/">About</a><a href="/privacy/">Privacy</a><a href="/contact/">Contact</a><a href="/sitemap.xml">Sitemap</a><br>&copy; {datetime.date.today().year} {esc(CFG["publisher"])}. {esc(NAME)} is an independent directory.</div></footer>
</body></html>"""

def crumbs(items):
    """items: list of (name, path). Last one is current page (no link)."""
    h = '<p class="crumbs">' + " &rsaquo; ".join(
        (f'<a href="{p}">{esc(n)}</a>' if i < len(items) - 1 else esc(n)) for i, (n, p) in enumerate(items)) + "</p>"
    ld = {"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "name": n, "item": SITE + p} for i, (n, p) in enumerate(items)]}
    return h, ld

def station_card(s):
    tags = ""
    if s["dc"]: tags += f'<span class="tag">&#9889; DC fast &times;{s["dc"]}</span>'
    if s["l2"]: tags += f'<span class="tag">Level 2 &times;{s["l2"]}</span>'
    if s["l1"]: tags += f'<span class="tag">Level 1 &times;{s["l1"]}</span>'
    if is_free(s): tags += '<span class="tag f">Free charging</span>'
    addr = ", ".join(x for x in [s["a"], s["c"], f'{s["s"]} {s["z"]}'.strip()] if x)
    dirs = f'https://www.google.com/maps/dir/?api=1&amp;destination={s["lat"]},{s["lon"]}' if s["lat"] and s["lon"] else ""
    conns = ", ".join(CONN.get(c, c) for c in s["cn"])
    out = f'<div class="st"><h3>{esc(s["n"] or "EV charging station")}</h3><p>{esc(addr)}</p><p>{tags}</p>'
    out += f'<p>Network: {esc(s["net"])}' + (f' &middot; Plugs: {esc(conns)}' if conns else "") + "</p>"
    if s["p"]: out += f'<p>Pricing: {esc(s["p"])}</p>'
    if s["h"]: out += f'<p>Hours: {esc(s["h"])}</p>'
    if s["ph"]: out += f'<p>Phone: {esc(s["ph"])}</p>'
    if dirs: out += f'<p><a href="{dirs}" rel="noopener nofollow" target="_blank">Get directions</a></p>'
    return out + "</div>\n"

def station_ld(lst, name, path):
    items = []
    for i, s in enumerate(lst[:20]):
        it = {"@type": "EVChargingStation", "name": s["n"] or "EV charging station",
              "address": {"@type": "PostalAddress", "streetAddress": s["a"], "addressLocality": s["c"], "addressRegion": s["s"], "postalCode": s["z"], "addressCountry": "US"}}
        if s["lat"] and s["lon"]: it["geo"] = {"@type": "GeoCoordinates", "latitude": s["lat"], "longitude": s["lon"]}
        if s["ph"]: it["telephone"] = s["ph"]
        if s["h"]: it["openingHours"] = s["h"]
        items.append({"@type": "ListItem", "position": i + 1, "item": it})
    return {"@context": "https://schema.org", "@type": "ItemList", "name": name, "url": SITE + path, "numberOfItems": len(lst), "itemListElement": items}

def stats_block(lst):
    fast = sum(1 for s in lst if is_fast(s)); free = sum(1 for s in lst if is_free(s))
    dc = sum(s["dc"] for s in lst); l2 = sum(s["l2"] for s in lst)
    return (f'<div class="stats"><div class="stat"><b>{fmt(len(lst))}</b>public stations</div><div class="stat"><b>{fmt(fast)}</b>with DC fast charging</div>'
            f'<div class="stat"><b>{fmt(free)}</b>listed as free</div><div class="stat"><b>{fmt(dc + l2)}</b>DC fast + Level 2 ports</div></div>')

# ---------------------------------------------------------------- build
class Site:
    def __init__(self):
        self.urls = []   # (path, priority)
        self.count = 0
    def write(self, path, content):
        p = DIST / path.lstrip("/")
        if path.endswith("/"): p = p / "index.html"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self.count += 1
    def page(self, path, title, desc, body, jsonld=None, prio="0.6", index=True):
        self.write(path, layout(title, desc, path, body, jsonld, noindex=not index))
        if index: self.urls.append((path, prio))

def list_section(site, path, h2, lst, extra_note=""):
    lst = sorted(lst, key=sort_key)
    shown = lst[:MAX_LIST]
    body = f"<h2>{esc(h2)}</h2>{extra_note}"
    body += "".join(station_card(s) for s in shown)
    if len(lst) > len(shown):
        body += f'<p class="lead">Showing the {len(shown)} largest of {fmt(len(lst))} stations, ranked by DC fast ports, then total ports. Use the links above to narrow by city or charger type.</p>'
    return body

def build(stations, source):
    if DIST.exists(): shutil.rmtree(DIST)
    DIST.mkdir()
    site = Site()
    by_state = collections.defaultdict(list)
    for s in stations: by_state[s["s"]].append(s)
    states = sorted(by_state, key=lambda k: STATES[k])
    total = len(stations); fast_total = sum(1 for s in stations if is_fast(s)); free_total = sum(1 for s in stations if is_free(s))
    latest = max((s["u"] for s in stations if s["u"]), default=TODAY)
    nets = collections.Counter(s["net"] for s in stations)
    net_slugs = {n: slug(n) for n, c in nets.items() if c >= 50 and n.lower() not in ("non-networked",)}
    net_names = sorted(net_slugs, key=lambda n: -nets[n])

    # ---- home
    crumb_h = ""
    home_body = f"""<h1>EV Charging Stations Near You: Find Public, Fast &amp; Free Chargers in All 50 States</h1>
<p class="lead">Browse {fmt(total)} public electric vehicle charging stations across the United States, from the official U.S. Department of Energy database. Pick your state or city to see DC fast chargers, free chargers, networks, plug types and directions.</p>
{stats_block(stations)}
<h2>Search by city or state</h2>
<input type="search" id="q" placeholder="Type a city or state, e.g. Austin, TX" autocomplete="off" aria-label="Search cities and states"><ul id="res"></ul>
<noscript><p>Search needs JavaScript. Use the state list below instead.</p></noscript>
<p class="pills"><a href="/fast-charging/">&#9889; DC fast chargers in the U.S.</a><a href="/free-charging/">Free EV charging in the U.S.</a><a href="/networks/">Charging networks</a></p>
<h2>EV charging stations by state</h2><ul class="grid">""" + "".join(
        f'<li><a href="/{slug(STATES[st])}/">{esc(STATES[st])}</a><span>{fmt(len(by_state[st]))}</span></li>' for st in states) + "</ul>"
    home_body += f"""<h2>Popular charging networks</h2><p class="pills">""" + "".join(
        f'<a href="/network/{net_slugs[n]}/">{esc(n)} ({fmt(nets[n])})</a>' for n in net_names[:12]) + "</p>"
    home_body += f"""<h2>How to find the right EV charger</h2>
<p>DC fast chargers (CCS, CHAdeMO and Tesla / NACS plugs) add hundreds of miles of range in 20 to 40 minutes and are best for road trips. Level 2 chargers (J1772) take several hours and suit workplaces, hotels and overnight stops. Some stations list charging as free, though parking fees can still apply. Every listing here shows its network, plug types, hours and pricing when the operator reports them.</p>
<p>Data last updated by the U.S. DOE database on {esc(latest)}; this site rebuilds every day.</p>"""
    ld_home = [
        {"@context": "https://schema.org", "@type": "WebSite", "name": NAME, "url": SITE + "/",
         "potentialAction": {"@type": "SearchAction", "target": SITE + "/?q={search_term_string}", "query-input": "required name=search_term_string"}},
        {"@context": "https://schema.org", "@type": "Dataset", "name": "U.S. public EV charging stations", "description": f"{total} public EV charging stations in the United States from the U.S. DOE Alternative Fuels Data Center.",
         "url": SITE + "/", "license": "https://www.usa.gov/government-works", "creator": {"@type": "Organization", "name": "U.S. Department of Energy, Alternative Fuels Data Center"},
         "spatialCoverage": "United States", "dateModified": latest}]
    home_body += """<script>(function(){var q=document.getElementById('q'),r=document.getElementById('res'),d=null;
function load(cb){if(d)return cb();fetch('/search.json').then(function(x){return x.json()}).then(function(j){d=j;cb()})}
function run(){var v=q.value.trim().toLowerCase();r.innerHTML='';if(v.length<2)return;load(function(){var n=0;for(var i=0;i<d.length&&n<10;i++){if(d[i][0].toLowerCase().indexOf(v)>-1){var li=document.createElement('li'),a=document.createElement('a');a.href=d[i][1];a.textContent=d[i][0]+' ('+d[i][2]+' stations)';li.appendChild(a);r.appendChild(li);n++}}})}
q.addEventListener('input',run);var m=location.search.match(/[?&]q=([^&]+)/);if(m){q.value=decodeURIComponent(m[1].replace(/\\+/g,' '));run()}})();</script>"""
    site.page("/", f"EV Charging Stations Near Me: Find Public, Fast & Free Chargers | {NAME}",
              f"Find {fmt(total)} public EV charging stations in all 50 states. Browse DC fast chargers, free EV charging, networks and plug types by state and city, from official U.S. DOE data.",
              home_body, ld_home, "1.0")

    search = []

    def nation_page(path, h1, title, desc, filt, blurb):
        lst = [s for s in stations if filt(s)]
        per = collections.Counter(s["s"] for s in lst)
        ch, cl = crumbs([("Home", "/"), (h1, path)])
        body = ch + f"<h1>{esc(h1)}</h1><p class=\"lead\">{blurb}</p>" + stats_block(lst) + "<h2>By state</h2><ul class=\"grid\">" + "".join(
            f'<li><a href="/{slug(STATES[st])}{path}">{esc(STATES[st])}</a><span>{fmt(per[st])}</span></li>' for st in states if per[st]) + "</ul>"
        top = sorted(lst, key=sort_key)[:30]
        body += "<h2>Largest locations</h2>" + "".join(station_card(s) for s in top)
        site.page(path, title, desc, body, [cl, station_ld(top, h1, path)], "0.8")
        return per
    fast_per = nation_page("/fast-charging/", "DC Fast Charging Stations in the United States", f"DC Fast Charging Stations Near Me: {fmt(fast_total)} Fast EV Chargers in the U.S. | {NAME}",
                           f"Find {fmt(fast_total)} DC fast charging stations across the U.S. See CCS, CHAdeMO and Tesla / NACS fast chargers by state and city with networks, ports and directions.", is_fast,
                           f"{fmt(fast_total)} public stations offer DC fast charging, the quickest way to add range on a road trip.")
    free_per = nation_page("/free-charging/", "Free EV Charging Stations in the United States", f"Free EV Charging Stations Near Me: {fmt(free_total)} Free Chargers in the U.S. | {NAME}",
                           f"Find {fmt(free_total)} public EV charging stations that list free charging. Browse free chargers by state and city with plug types, hours and directions.", is_free,
                           f"{fmt(free_total)} public stations report free charging. Parking fees or time limits can still apply, so check the listing details.")

    # ---- networks
    ch, cl = crumbs([("Home", "/"), ("Charging networks", "/networks/")])
    body = ch + "<h1>EV Charging Networks in the United States</h1><p class=\"lead\">Compare the biggest public charging networks by number of stations. Open a network to see where it has chargers.</p><ul class=\"grid\">" + "".join(
        f'<li><a href="/network/{net_slugs[n]}/">{esc(n)}</a><span>{fmt(nets[n])}</span></li>' for n in net_names) + "</ul>"
    site.page("/networks/", f"EV Charging Networks: ChargePoint, Tesla, Electrify America & More | {NAME}",
              f"Compare U.S. EV charging networks by station count, including ChargePoint, Blink, Tesla, Electrify America and EVgo. Find each network's charging stations by state.", body, [cl], "0.7")
    for n in net_names:
        lst = [s for s in stations if s["net"] == n]
        per = collections.Counter(s["s"] for s in lst)
        path = f"/network/{net_slugs[n]}/"
        ch, cl = crumbs([("Home", "/"), ("Charging networks", "/networks/"), (n, path)])
        top = sorted(lst, key=sort_key)[:30]
        fastn = sum(1 for s in lst if is_fast(s))
        body = ch + f"<h1>{esc(n)} Charging Stations in the U.S.</h1><p class=\"lead\">{fmt(len(lst))} public {esc(n)} stations are listed in the U.S. DOE database, {fmt(fastn)} with DC fast charging.</p>" + stats_block(lst)
        body += "<h2>Stations by state</h2><ul class=\"grid\">" + "".join(
            f'<li><a href="/{slug(STATES[st])}/">{esc(STATES[st])}</a><span>{fmt(per[st])}</span></li>' for st in sorted(per, key=lambda k: -per[k])) + "</ul>"
        body += "<h2>Largest locations</h2>" + "".join(station_card(s) for s in top)
        site.page(path, f"{n} Charging Stations Near Me: {fmt(len(lst))} Locations | {NAME}",
                  f"Find {fmt(len(lst))} {n} EV charging stations across the U.S. See locations by state, DC fast charger counts, plug types and directions.", body, [cl, station_ld(top, f"{n} charging stations", path)], "0.5")

    # ---- states and cities
    all_links = []
    for st in states:
        sl = slug(STATES[st]); sname = STATES[st]; lst = by_state[st]
        spath = f"/{sl}/"
        cities = collections.defaultdict(list)
        for s in lst: cities[(s["c"] or "").strip().title() if (s["c"] or "").isupper() else (s["c"] or "").strip()].append(s)
        cities.pop("", None)
        big = {c: v for c, v in cities.items() if len(v) >= MIN_CITY}
        city_slugs = {}
        for c in sorted(big, key=lambda c: -len(big[c])):
            cs = slug(c); 
            if cs in ("fast-charging", "free-charging"): continue
            if cs in city_slugs.values(): continue
            city_slugs[c] = cs
        top_cities = sorted(city_slugs, key=lambda c: -len(big[c]))
        fast_l = [s for s in lst if is_fast(s)]; free_l = [s for s in lst if is_free(s)]
        netc = collections.Counter(s["net"] for s in lst).most_common(6)
        ch, cl = crumbs([("Home", "/"), (sname, spath)])
        body = ch + f"<h1>EV Charging Stations in {esc(sname)}</h1>"
        body += f'<p class="lead">{esc(sname)} has {fmt(len(lst))} public EV charging stations across {fmt(len(cities))} cities and towns, including {fmt(len(fast_l))} with DC fast charging and {fmt(len(free_l))} listed as free. The biggest networks are ' + ", ".join(esc(n) for n, _ in netc[:3]) + ".</p>"
        body += stats_block(lst)
        body += '<p class="pills">' + (f'<a href="{spath}fast-charging/">&#9889; DC fast chargers in {esc(sname)}</a>' if fast_l else "") + (f'<a href="{spath}free-charging/">Free EV charging in {esc(sname)}</a>' if free_l else "") + "</p>"
        if top_cities:
            body += f"<h2>EV charging by city in {esc(sname)}</h2><ul class=\"grid\">" + "".join(
                f'<li><a href="{spath}{city_slugs[c]}/">{esc(c)}</a><span>{fmt(len(big[c]))}</span></li>' for c in top_cities[:120]) + "</ul>"
        body += f"<h2>Charging networks in {esc(sname)}</h2><table><tr><th>Network</th><th>Stations</th></tr>" + "".join(
            f"<tr><td>{esc(n)}</td><td>{fmt(c)}</td></tr>" for n, c in netc) + "</table>"
        body += list_section(site, spath, f"Largest EV charging locations in {sname}", lst)
        site.page(spath, f"EV Charging Stations in {sname}: {fmt(len(lst))} Public Chargers | {NAME}",
                  f"Find {fmt(len(lst))} public EV charging stations in {sname}, including {fmt(len(fast_l))} DC fast chargers and {fmt(len(free_l))} free chargers. Browse by city, network and plug type.",
                  body, [cl, station_ld(sorted(lst, key=sort_key), f"EV charging stations in {sname}", spath)], "0.9")
        search.append([sname, spath, len(lst)])

        for kind, sub, flt, word in (("fast", "fast-charging", fast_l, "DC fast charging"), ("free", "free-charging", free_l, "free EV charging")):
            if not flt: continue
            p = f"{spath}{sub}/"
            ch, cl = crumbs([("Home", "/"), (sname, spath), (word.capitalize() if kind == "free" else "DC fast charging", p)])
            cc = collections.Counter((s["c"] or "").strip() for s in flt)
            links = [(c, n) for c, n in cc.most_common(60) if c in city_slugs and sum(1 for s in big[c] if (is_fast(s) if kind == "fast" else is_free(s))) >= MIN_SUB]
            body = ch + f"<h1>{'DC Fast Charging Stations' if kind == 'fast' else 'Free EV Charging Stations'} in {esc(sname)}</h1>"
            if kind == "fast":
                lead = f"{esc(sname)} has {fmt(len(flt))} public stations with DC fast charging (CCS, CHAdeMO or Tesla / NACS), out of {fmt(len(lst))} public charging stations statewide."
            else:
                lead = f"{fmt(len(flt))} public charging stations in {esc(sname)} list free charging. Parking fees or time limits can still apply, so check each listing."
            body += f'<p class="lead">{lead}</p>' + stats_block(flt)
            if links:
                body += f"<h2>By city</h2><p class=\"pills\">" + "".join(f'<a href="{spath}{city_slugs[c]}/{sub}/">{esc(c)} ({fmt(n)})</a>' for c, n in links[:40]) + "</p>"
            body += list_section(site, p, f"{'Fast chargers' if kind == 'fast' else 'Free chargers'} in {sname}", flt)
            site.page(p, f"{'DC Fast Charging Stations' if kind == 'fast' else 'Free EV Charging Stations'} in {sname} ({fmt(len(flt))}) | {NAME}",
                      f"Find {fmt(len(flt))} {word} stations in {sname}. See networks, plug types, ports, hours and directions, updated daily from official U.S. DOE data.",
                      body, [cl, station_ld(sorted(flt, key=sort_key), f"{word} in {sname}", p)], "0.8")

        for c in top_cities:
            cs = city_slugs[c]; cl_l = big[c]; cpath = f"{spath}{cs}/"
            fast_c = [s for s in cl_l if is_fast(s)]; free_c = [s for s in cl_l if is_free(s)]
            netc2 = collections.Counter(s["net"] for s in cl_l).most_common(4)
            ch, cld = crumbs([("Home", "/"), (sname, spath), (c, cpath)])
            body = ch + f"<h1>EV Charging Stations in {esc(c)}, {esc(st)}</h1>"
            body += f'<p class="lead">{esc(c)}, {esc(sname)} has {fmt(len(cl_l))} public EV charging stations: {fmt(len(fast_c))} with DC fast charging and {fmt(len(free_c))} listed as free. Main networks: ' + ", ".join(esc(n) for n, _ in netc2) + ".</p>"
            body += stats_block(cl_l)
            pills = ""
            if len(fast_c) >= MIN_SUB: pills += f'<a href="{cpath}fast-charging/">&#9889; Fast chargers in {esc(c)}</a>'
            if len(free_c) >= MIN_SUB: pills += f'<a href="{cpath}free-charging/">Free chargers in {esc(c)}</a>'
            pills += f'<a href="{spath}">All of {esc(sname)}</a>'
            body += f'<p class="pills">{pills}</p>'
            body += list_section(site, cpath, f"EV charging stations in {c}", cl_l)
            near = [x for x in top_cities if x != c][:12]
            if near: body += f"<h2>More cities in {esc(sname)}</h2><p class=\"pills\">" + "".join(f'<a href="{spath}{city_slugs[x]}/">{esc(x)}</a>' for x in near) + "</p>"
            site.page(cpath, f"EV Charging Stations in {c}, {st}: {fmt(len(cl_l))} Chargers | {NAME}",
                      f"Find {fmt(len(cl_l))} public EV charging stations in {c}, {sname}, including {fmt(len(fast_c))} DC fast chargers and {fmt(len(free_c))} free chargers. Plug types, networks, hours and directions.",
                      body, [cld, station_ld(sorted(cl_l, key=sort_key), f"EV charging stations in {c}, {st}", cpath)], "0.7")
            search.append([f"{c}, {st}", cpath, len(cl_l)])
            for kind, sub, flt, word in (("fast", "fast-charging", fast_c, "DC fast charging"), ("free", "free-charging", free_c, "free EV charging")):
                if len(flt) < MIN_SUB: continue
                p = f"{cpath}{sub}/"
                label = "DC Fast Charging Stations" if kind == "fast" else "Free EV Charging Stations"
                ch, cld2 = crumbs([("Home", "/"), (sname, spath), (c, cpath), (label, p)])
                body = ch + f"<h1>{label} in {esc(c)}, {esc(st)}</h1>"
                body += f'<p class="lead">{fmt(len(flt))} public stations in {esc(c)}, {esc(sname)} offer {word}' + (", out of " + fmt(len(cl_l)) + " charging stations in the city." if True else ".") + "</p>"
                body += stats_block(flt) + f'<p class="pills"><a href="{cpath}">All EV charging in {esc(c)}</a><a href="{spath}{sub}/">{label} in {esc(sname)}</a></p>'
                body += list_section(site, p, f"{label} in {c}", flt)
                site.page(p, f"{label} in {c}, {st} ({fmt(len(flt))}) | {NAME}",
                          f"Find {fmt(len(flt))} {word} stations in {c}, {sname}. Networks, plug types, ports, hours, pricing and directions from official U.S. DOE data.",
                          body, [cld2, station_ld(sorted(flt, key=sort_key), f"{word} in {c}, {st}", p)], "0.6")

    # ---- static pages
    pub, email = CFG["publisher"], CFG["contact_email"]
    ch, cl = crumbs([("Home", "/"), ("About", "/about/")])
    site.page("/about/", f"About {NAME}: Where Our EV Charging Data Comes From", f"{NAME} is a free directory of public EV charging stations built from the U.S. Department of Energy's Alternative Fuels Data Center, rebuilt every day.",
              ch + f"""<h1>About {esc(NAME)}</h1><p>{esc(NAME)} is a free, independent directory of public electric vehicle charging stations in the United States. It is published by {esc(pub)}.</p>
<h2>Data source</h2><p>All station records come from the <a href="https://afdc.energy.gov/stations/" rel="noopener">Alternative Fuels Data Center (AFDC) Station Locator</a>, a public U.S. Department of Energy dataset (a U.S. Government work in the public domain), via its public API. This site is not affiliated with or endorsed by the DOE. The site is rebuilt every day, and each page reflects the most recent data published by the AFDC.</p>
<h2>What is listed</h2><p>Only open, publicly accessible stations are shown. DC fast chargers are stations that report at least one DC fast port. A station is labeled free when its operator reports pricing that starts with "Free"; parking fees can still apply.</p>
<h2>Accuracy</h2><p>Hours, prices and availability change. Always confirm with the network app or the station before driving. Spotted a problem? <a href="/contact/">Contact us</a> or report it to the AFDC.</p>""", [cl], "0.3")
    ch, cl = crumbs([("Home", "/"), ("Privacy", "/privacy/")])
    site.page("/privacy/", f"Privacy Policy | {NAME}", f"Privacy policy for {NAME}: analytics, cookies and advertising.",
              ch + f"""<h1>Privacy Policy</h1><p>Effective {TODAY}. {esc(NAME)} is published by {esc(pub)}. We do not ask you to create an account and we do not collect personal information directly.</p>
<h2>Analytics</h2><p>We use Google Analytics 4 to understand which pages are visited. It uses cookies and collects anonymized usage data such as pages viewed and approximate location. See <a href="https://policies.google.com/technologies/partner-sites" rel="noopener">how Google uses data</a>.</p>
<h2>Advertising</h2><p>If we show ads in the future (for example Google AdSense), third-party vendors may use cookies to serve ads based on your visits to this and other sites. You can opt out at <a href="https://www.google.com/settings/ads" rel="noopener">Google Ads Settings</a>.</p>
<h2>Directions links</h2><p>"Get directions" links open Google Maps in a new tab; their use is governed by Google's privacy policy.</p>
<h2>Contact</h2><p>Questions: <a href="mailto:{esc(email)}">{esc(email)}</a>.</p>""", [cl], "0.2")
    ch, cl = crumbs([("Home", "/"), ("Contact", "/contact/")])
    site.page("/contact/", f"Contact {NAME}", f"Contact {NAME} to report a data problem or ask a question.",
              ch + f"""<h1>Contact</h1><p>Questions, corrections or business inquiries: <a href="mailto:{esc(email)}">{esc(email)}</a>.</p><p>To correct a station's listing, update it at the source via the <a href="https://afdc.energy.gov/stations/" rel="noopener">AFDC Station Locator</a>; changes appear here on the next daily rebuild.</p>""", [cl], "0.2")

    # 404
    (DIST / "404.html").write_text(layout(f"Page not found | {NAME}", "Page not found.", "/404.html",
        '<h1>Page not found</h1><p>Try the <a href="/">home page</a> or browse <a href="/fast-charging/">fast chargers</a>.</p>', None, noindex=True), encoding="utf-8")

    # ---- static assets
    (DIST / "favicon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="12" fill="#064e3b"/><path d="M36 8 16 36h14l-4 20 22-30H34z" fill="#fbbf24"/></svg>')
    search.sort(key=lambda x: -x[2])
    (DIST / "search.json").write_text(json.dumps(search, separators=(",", ":")))
    (DIST / "googlea5fec50d95725a24.html").write_text("google-site-verification: googlea5fec50d95725a24.html")
    (DIST / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {SITE}/sitemap.xml\n")
    (DIST / "ads.txt").write_text("# ads.txt placeholder: AdSense is not set up yet.\n# When approved, add: google.com, pub-XXXXXXXXXXXXXXXX, DIRECT, f08c47fec0942fa0\n")
    (DIST / f"{INDEXNOW_KEY}.txt").write_text(INDEXNOW_KEY)
    host = SITE.split("//")[1]
    if not host.endswith(".pages.dev"):
        (DIST / "_redirects").write_text(f"https://www.{host}/* {SITE}/:splat 301\nhttps://ev-charger-finder-myk.pages.dev/* {SITE}/:splat 301\n")
    (DIST / "_headers").write_text("/*\n  X-Content-Type-Options: nosniff\n  Referrer-Policy: strict-origin-when-cross-origin\n  Permissions-Policy: interest-cohort=()\n\n/\n  Cache-Control: public, max-age=300\n\n/*/\n  Cache-Control: public, max-age=3600\n")
    sm = ['<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for p, pr in site.urls:
        sm.append(f"<url><loc>{esc(SITE + p)}</loc><lastmod>{TODAY}</lastmod><changefreq>daily</changefreq><priority>{pr}</priority></url>")
    sm.append("</urlset>\n")
    (DIST / "sitemap.xml").write_text("\n".join(sm))
    (DIST / "urls.txt").write_text("\n".join(SITE + p for p, _ in site.urls) + "\n")
    stats = {"stations": total, "fast": fast_total, "free": free_total, "states": len(states), "html_pages": site.count + 1, "sitemap_urls": len(site.urls), "data_source": source, "data_latest_update": latest, "built": TODAY}
    (DIST / "build-stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats))

if __name__ == "__main__":
    st, src = load_stations()
    build(st, src)
