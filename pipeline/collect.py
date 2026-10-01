"""Veraldar pipeline: collectors — one function per source, returns item dicts.

Item shape: {id, source, outlet, lean, tier, ts (epoch sec), title}
"""
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from lexicons import DEFAULT_OUTLET, OUTLETS

UA = {"User-Agent": "veraldar-pipeline/0.1 (local-first signal scorer)"}


def _get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _json(url):
    return json.loads(_get(url))


def _clean(ts_str):
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S %z"):
        try:
            return datetime.strptime(ts_str.strip(), fmt).timestamp()
        except ValueError:
            continue
    return time.time()


def hn(hours=24, limit=120):
    since = int(time.time()) - hours * 3600
    items = []
    for q in ("artificial%20intelligence", "AI%20safety", "open%20source%20LLM"):
        try:
            flt = urllib.parse.quote(f"created_at_i>{since}")
            d = _json(
                "https://hn.algolia.com/api/v1/search_by_date?tags=story"
                f"&query={q}&hitsPerPage=60&filters={flt}"
            )
        except Exception:
            continue
        for h in d.get("hits", []):
            title = h.get("title") or ""
            if not title:
                continue
            items.append({
                "id": "hn:" + str(h["objectID"]),
                "source": "hn", "outlet": "hn", "lean": 0, "tier": 2,
                "ts": h.get("created_at_i", int(time.time())),
                "title": title,
                "pop": max(0, (h.get("points") or 0) + (h.get("num_comments") or 0)),
            })
            if len(items) >= limit:
                return items
    return items


def gdelt(hours=24):
    since = datetime.now(timezone.utc).timestamp() - hours * 3600
    start = datetime.fromtimestamp(since, timezone.utc).strftime("%Y%m%d%H%M%S")
    end = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    q = urllib.parse.quote('(artificial intelligence OR "AI") sourcelang:english')
    url = ("https://api.gdeltproject.org/api/v2/doc/doc?query=" + q +
           f"&mode=artlist&maxrecords=150&format=json&startdatetime={start}&enddatetime={end}")
    items = []
    try:
        d = _json(url)
    except Exception:
        return items
    for a in d.get("articles", []):
        dom = (a.get("domain") or "").lower()
        outlet = OUTLETS.get(dom, DEFAULT_OUTLET)
        title = a.get("title") or ""
        if not title:
            continue
        seen = a.get("seendate", "")
        try:
            ts = datetime.strptime(seen, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            ts = time.time()
        items.append({
            "id": "gd:" + re.sub(r"\W", "", title)[:60],
            "source": "gdelt", "outlet": outlet["name"], "lean": outlet["lean"],
            "tier": outlet["tier"], "ts": int(ts), "title": title, "pop": 0,
        })
    return items


def gnews(outlet_domain, hours=48):
    site = outlet_domain.split(".")[0] if "." in outlet_domain else outlet_domain
    q = urllib.parse.quote(f'"artificial intelligence" OR "AI" when:{hours}h site:{outlet_domain}')
    url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    items = []
    try:
        root = ET.fromstring(_get(url))
    except Exception:
        return items
    outlet = OUTLETS.get(outlet_domain, DEFAULT_OUTLET)
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        items.append({
            "id": "gn:" + re.sub(r"\W", "", title)[:60],
            "source": f"gnews:{outlet['name']}", "outlet": outlet["name"],
            "lean": outlet["lean"], "tier": outlet["tier"],
            "ts": int(_clean(it.findtext("pubDate") or "")),
            "title": title, "pop": 0,
        })
    return items


def reddit(sub, gate=True):
    url = f"https://www.reddit.com/r/{sub}/new/.rss?limit=50"
    items = []
    try:
        root = ET.fromstring(_get(url))
    except Exception:
        return items
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for e in root.findall("a:entry", ns):
        title = (e.findtext("a:title", "", ns) or "").strip()
        updated = e.findtext("a:updated", "", ns)
        if not title:
            continue
        try:
            ts = int(datetime.fromisoformat(updated).timestamp())
        except ValueError:
            ts = int(time.time())
        items.append({
            "id": "rd:" + re.sub(r"\W", "", title)[:60],
            "source": f"reddit:{sub}", "outlet": "reddit", "lean": 0, "tier": 3,
            "ts": ts, "title": title, "pop": 0, "gate": gate,
        })
    return items


def gnews_query(query, hours=48, outlet=None, gate=True):
    """Outlet-agnostic Google News query; maps each hit's domain to the outlet table."""
    site = f" site:{outlet}" if outlet else ""
    q = urllib.parse.quote(f'"{query}" when:{hours}h{site}')
    url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    items = []
    try:
        root = ET.fromstring(_get(url))
    except Exception:
        return items
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        src = it.find("source")
        dom = ""
        if src is not None and src.get("url"):
            dom = urllib.parse.urlparse(src.get("url")).netloc.lower()
        outlet_info = OUTLETS.get(dom, OUTLETS.get(outlet, DEFAULT_OUTLET))
        items.append({
            "id": "gn:" + re.sub(r"\W", "", title)[:60],
            "source": f"gnews:{outlet_info['name']}", "outlet": outlet_info["name"],
            "lean": outlet_info["lean"], "tier": outlet_info["tier"],
            "ts": int(_clean(it.findtext("pubDate") or "")),
            "title": title, "pop": 0, "gate": gate,
        })
    return items


def gnews_regional(region):
    """AI coverage from a specific country's Google News edition (Global South + Asia)."""
    gl, ceid = region["gl"], region["ceid"]
    q = urllib.parse.quote('"artificial intelligence" OR AI when:7d')
    url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl={gl}&ceid={ceid}"
    items = []
    try:
        root = ET.fromstring(_get(url))
    except Exception:
        return items
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        items.append({
            "id": "gr:" + gl + re.sub(r"\W", "", title)[:55],
            "source": f"regional:{gl}", "outlet": f"press:{gl}",
            "lean": 0, "tier": 2,
            "ts": int(_clean(it.findtext("pubDate") or "")),
            "title": title, "pop": 0, "gate": True,
        })
    return items


def arxiv(cat="cs.AI", hours=48, limit=80):
    q = urllib.parse.quote(f"cat:{cat}")
    url = (f"http://export.arxiv.org/api/query?search_query={q}"
           "&sortBy=submittedDate&sortOrder=descending&max_results=" + str(limit))
    items = []
    try:
        root = ET.fromstring(_get(url))
    except Exception:
        return items
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for e in root.findall("a:entry", ns):
        title = re.sub(r"\s+", " ", (e.findtext("a:title", "", ns) or "")).strip()
        pub = e.findtext("a:published", "", ns)
        if not title:
            continue
        try:
            ts = int(datetime.fromisoformat(pub).timestamp())
        except ValueError:
            ts = int(time.time())
        items.append({
            "id": "ax:" + re.sub(r"\W", "", title)[:60],
            "source": "arxiv", "outlet": "arxiv", "lean": 0, "tier": 2,
            "ts": ts, "title": title, "pop": 0,
        })
    return items


def google_trends(geo):
    """Daily trending searches — what a country is paying attention to today."""
    url = f"https://trends.google.com/trending/rss?geo={geo}"
    items = []
    try:
        root = ET.fromstring(_get(url))
    except Exception:
        return items
    n = 0
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        if not title:
            continue
        n += 1
        if n > 20:
            break
        items.append({
            "id": f"gt:{geo}:" + re.sub(r"\W", "", title)[:50],
            "source": f"trends:{geo}", "outlet": "google-trends",
            "lean": 0, "tier": 3, "ts": int(time.time()),
            "title": title, "pop": 0, "gate": False,
        })
    return items


def youtube_channel(channel_id, name):
    """Latest videos from an AI/science creator — research-optimism attention."""
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    items = []
    try:
        root = ET.fromstring(_get(url))
    except Exception:
        return items
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for e in root.findall("a:entry", ns)[:10]:
        title = (e.findtext("a:title", "", ns) or "").strip()
        updated = e.findtext("a:published", "", ns)
        if not title:
            continue
        try:
            ts = int(datetime.fromisoformat(updated).timestamp())
        except ValueError:
            ts = int(time.time())
        items.append({
            "id": "yt:" + re.sub(r"\W", "", title)[:55],
            "source": f"youtube:{name}", "outlet": f"youtube:{name}",
            "lean": 0, "tier": 2, "ts": ts, "title": title, "pop": 0,
        })
    return items


def collect_all():
    from lexicons import (
        DIMENSION_QUERIES, REDDIT_SUBS, REGIONS, TRENDING_GEOS,
        WORLD_QUERIES, YOUTUBE_CHANNELS,
    )
    items = []
    items += hn()
    items += gdelt()
    for dom in OUTLETS:
        items += gnews(dom)
    for q in DIMENSION_QUERIES:
        items += gnews_query(q)
    for q in WORLD_QUERIES:
        items += gnews_query(q, gate=False, hours=24)
    for region in REGIONS:
        items += gnews_regional(region)
    for sub, gate in REDDIT_SUBS:
        items += reddit(sub, gate=gate)
    for cid, name in YOUTUBE_CHANNELS:
        items += youtube_channel(cid, name)
    for geo in TRENDING_GEOS:
        items += google_trends(geo)
    items += arxiv("cs.AI")
    items += arxiv("cs.RO")
    seen, unique = set(), []
    for it in items:
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        unique.append(it)
    return unique


if __name__ == "__main__":
    items = collect_all()
    print(json.dumps({"count": len(items), "items": items}))
