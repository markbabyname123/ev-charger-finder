# EV Charger Finder
Static directory of ~85k public U.S. EV charging stations from the U.S. DOE Alternative Fuels Data Center. https://evchargerfinderusa.com
- `python build_site.py` writes `dist/` (state, city, fast-charging, free-charging, network pages, sitemap.xml, robots.txt, IndexNow key file).
- `.github/workflows/daily-rebuild.yml` rebuilds daily (6:00 UTC) and deploys to Cloudflare Pages project `ev-charger-finder`. Needs repo secrets `CLOUDFLARE_API_TOKEN` (Account > Cloudflare Pages > Edit) and `CLOUDFLARE_ACCOUNT_ID`. Optional `NREL_API_KEY` (free at developer.nlr.gov).
- `data/stations.json.gz` is a fallback snapshot used if the live API is down.
