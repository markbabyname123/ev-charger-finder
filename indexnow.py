#!/usr/bin/env python3
"""Submit the site's key URLs to IndexNow (Bing, Yandex, etc.). Usage: python indexnow.py [--all]
Submits home, national/state/network pages by default (changed daily); --all submits every sitemap URL."""
import json, sys, urllib.request
from pathlib import Path
cfg = json.loads((Path(__file__).parent / "site.config.json").read_text())
site = cfg["site_url"].rstrip("/"); key = cfg["indexnow_key"]; host = site.split("//")[1]
urls = [u for u in (Path(__file__).parent / "dist" / "urls.txt").read_text().split() if u]
if "--all" not in sys.argv:
    urls = [u for u in urls if u[len(site):].count("/") <= 2 or "/network/" in u][:500]
for i in range(0, len(urls), 10000):
    body = json.dumps({"host": host, "key": key, "keyLocation": f"{site}/{key}.txt", "urlList": urls[i:i+10000]}).encode()
    for ep in ("https://api.indexnow.org/indexnow", "https://yandex.com/indexnow"):
        try:
            r = urllib.request.urlopen(urllib.request.Request(ep, body, {"Content-Type": "application/json; charset=utf-8"}), timeout=30)
            print(ep, r.status, len(urls)); break
        except Exception as e:
            print("indexnow failed", ep, e)
