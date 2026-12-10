Daniel sent the EV Charger Finder build script (Open Charge Map, CC BY 4.0) in chat t2576u on Dec 8 2026 6:16 AM ET.
Full script text is in transcript message t2576u; save it as build.py when starting. Needs free OCM_API_KEY (GitHub Secret). Placeholders: SITE, ADSENSE (keep ads off until AdSense approved).

---
Dec 10 2026: Built per GB-279. Data source = U.S. DOE AFDC (NREL/NLR API, no Open Charge Map key needed). Build: `python build_site.py` (USE_SNAPSHOT=1 to skip the live fetch). Site: https://evchargerfinderusa.com, Pages project `ev-charger-finder` (pages.dev subdomain is ev-charger-finder-myk.pages.dev). GA4 G-ZNQ18673ZN (property 569069469). Ads off until a real adsense_client is set in site.config.json.
