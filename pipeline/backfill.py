"""Veraldar pipeline: backfill — reconstruct monthly realm trend from dated APIs.

Sources: HN Algolia (2006-), GDELT DOC (2015-), Wikipedia pageviews monthly (2015-),
arXiv cs.AI volume (2007-). Writes state/history-backfill.jsonl, one line per month:
{ts, weights, dimensions, sources, backfill: true}. Does not touch realms.json.
Caches raw fetches in state/cache/ so reruns resume cheaply.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect
from lexicons import AI_CONTEXT, DIMENSIONS, OUTLETS, REALMS, TERMS, TIER_W, WIKI_PAGES, DEFAULT_OUTLET

STATE = Path(os.environ.get("VERALDAR_STATE", Path(__file__).parent / "state"))
CACHE = STATE / "cache"
EMA = 0.4
START = (2015, 1)
PAUSE = 0.6


def months():
    y, m = START
    now = datetime.now(timezone.utc)
    while (y, m) <= (now.year, now.month):
        yield y, m
        m += 1
        if m > 12:
            y, m = y + 1, 1


def month_bounds(y, m):
    start = datetime(y, m, 1, tzinfo=timezone.utc)
    ey, em = (y + 1, 1) if m == 12 else (y, m + 1)
    end = datetime(ey, em, 1, tzinfo=timezone.utc)
    return start, end


def cached(key, fetch, tries=3, pause=PAUSE):
    CACHE.mkdir(parents=True, exist_ok=True)
    p = CACHE / (re.sub(r"\W", "", key)[:120] + ".json")
    if p.exists():
        return json.loads(p.read_text())
    for attempt in range(tries):
        try:
            data = fetch()
            p.write_text(json.dumps(data))
            time.sleep(pause)
            return data
        except Exception as e:
            if attempt == tries - 1:
                print(f"  miss {key}: {e}", file=sys.stderr)
                time.sleep(pause)
            else:
                time.sleep(2 * (attempt + 1))
    return None


def match_titles(titles, tier=2, lean=0):
    raw = {r: 0.0 for r in REALMS}
    dims = {d: 0.0 for d in DIMENSIONS}
    for title in titles:
        text = title.lower()
        if not any(re.search(rf"\b{re.escape(t)}\b", text) for t in AI_CONTEXT):
            continue
        best = {}
        for term, spec in TERMS.items():
            if re.search(rf"\b{re.escape(term)}\b", text):
                for realm, p in spec["pts"].items():
                    best.setdefault(realm, []).append((p, spec["dim"]))
        for realm, lst in best.items():
            for p, dim in sorted(lst, reverse=True)[:2]:
                raw[realm] += p * tier
                dims[dim] += p
    return raw, dims


def hn_month(y, m):
    s, e = month_bounds(y, m)
    titles = []

    def fetch_page(qi, page):
        qs = ["artificial%20intelligence", "machine%20learning"][qi]
        flt = urllib.parse.quote(f"created_at_i>{int(s.timestamp())} AND created_at_i<{int(e.timestamp())}")
        url = ("https://hn.algolia.com/api/v1/search_by_date?tags=story"
               f"&query={qs}&hitsPerPage=100&page={page}&filters={flt}")
        d = collect._json(url)
        return [h.get("title") or "" for h in d.get("hits", []) if h.get("title")]

    for qi in range(2):
        for page in range(2):
            part = cached(f"hn-{y}-{m}-{qi}-{page}", lambda qi=qi, page=page: fetch_page(qi, page))
            if part:
                titles += part
    return titles


def gdelt_month(y, m):
    s, e = month_bounds(y, m)
    q = urllib.parse.quote('(artificial intelligence OR "AI") sourcelang:english')
    url = ("https://api.gdeltproject.org/api/v2/doc/doc?query=" + q +
           "&mode=artlist&maxrecords=150&format=json"
           f"&startdatetime={s.strftime('%Y%m%d%H%M%S')}&enddatetime={e.strftime('%Y%m%d%H%M%S')}")

    def fetch():
        return collect._json(url)

    d = cached(f"gd-{y}-{m}", fetch, tries=1, pause=6)
    if not d:
        return []
    arts = d.get("articles", [])
    tiered = []
    for a in arts:
        out = OUTLETS.get((a.get("domain") or "").lower(), DEFAULT_OUTLET)
        tiered.append((a.get("title") or "", out["tier"]))
    return tiered


def arxiv_month(y, m):
    s, e = month_bounds(y, m)
    q = urllib.parse.quote(f"cat:cs.AI AND submittedDate:[{s.strftime('%Y%m%d')} TO {e.strftime('%Y%m%d')}]")
    url = f"http://export.arxiv.org/api/query?search_query={q}&max_results=5"

    def fetch():
        raw = collect._get(url, timeout=30)
        root = ET.fromstring(raw)
        ns = {"os": "http://a9.com/-/spec/opensearch/1.1/", "a": "http://www.w3.org/2005/Atom"}
        total = int(root.findtext("os:totalResults", "0", ns))
        titles = [re.sub(r"\s+", " ", (e2.findtext("a:title", "", ns) or "")).strip()
                  for e2 in root.findall("a:entry", ns)]
        return {"total": total, "titles": titles}

    return cached(f"ax-{y}-{m}", fetch)


def wiki_monthly():
    pages = {}
    url_t = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
             "en.wikipedia/all-access/user/{page}/monthly/2015010100/{now}")

    def fetch(page):
        u = url_t.format(page=page, now=datetime.now(timezone.utc).strftime("%Y%m%d%H"))
        return json.loads(collect._get(u, timeout=30)).get("items", [])

    for page in WIKI_PAGES:
        d = cached(f"wiki-{page}", lambda page=page: fetch(page))
        if d:
            pages[page] = {it["timestamp"][:6]: it["views"] for it in d}
    return pages


def normalize(raw):
    raw = dict(raw)
    raw["terminus"] *= 0.8
    total = sum(raw.values())
    if total <= 0:
        return None
    return {r: round(100 * raw[r] / total, 1) for r in REALMS}


def main():
    STATE.mkdir(parents=True, exist_ok=True)
    wiki = wiki_monthly()
    out = open(STATE / "history-backfill.jsonl", "w")
    ema = None
    for y, m in months():
        hn_t = hn_month(y, m)
        raw, dims = match_titles(hn_t)
        n_tech = len(hn_t)

        gd = gdelt_month(y, m)
        for title, tier in gd:
            r2, d2 = match_titles([title], tier=TIER_W[tier])
            for r in REALMS:
                raw[r] += r2[r]
            for d in DIMENSIONS:
                dims[d] += d2[d]

        ax = arxiv_month(y, m)
        if ax:
            for t in ax.get("titles", []):
                r2, d2 = match_titles([t])
                for r in REALMS:
                    raw[r] += r2[r]
                for d in DIMENSIONS:
                    dims[d] += d2[d]
            vol = ax["total"]
            if vol:
                raw["divergence"] += min(6.0, vol / 80.0)
                dims["tech"] += min(6.0, vol / 80.0)

        key = f"{y:04d}-{m:02d}"
        for page, bymonth in wiki.items():
            views = bymonth.get(key.replace("-", ""))
            if not views:
                continue
            hist = [v for k, v in sorted(bymonth.items()) if k < key.replace("-", "")][-12:]
            base = sum(hist) / len(hist) if hist else views
            if base and views > 1.35 * base:
                for realm, w in WIKI_PAGES[page].items():
                    if realm not in raw:
                        continue
                    raw[realm] += 6 * w
                    dims["tech"] += 6 * w

        inst = normalize(raw)
        if inst is None:
            print(f"{key}: empty, skipped")
            continue
        weights = {r: round(inst[r] if ema is None else EMA * inst[r] + (1 - EMA) * ema[r], 1)
                   for r in REALMS}
        s = sum(weights.values())
        weights = {r: round(100 * w / s, 1) for r, w in weights.items()}
        ema = weights
        dt = sum(dims.values()) or 1
        dims_pct = {d: round(100 * v / dt, 1) for d, v in dims.items()}
        line = {"ts": f"{key}-01T00:00:00Z", "weights": weights,
                "dimensions": dims_pct, "sources": {"hn": n_tech, "gdelt": len(gd),
                "arxiv": (ax or {}).get("total", 0)},
                "backfill": True}
        out.write(json.dumps(line) + "\n")
        out.flush()
        print(f"{key}: {weights}")
    out.close()
    print("backfill complete ->", STATE / "history-backfill.jsonl")


if __name__ == "__main__":
    main()
