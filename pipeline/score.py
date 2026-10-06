"""Veraldar pipeline: scorer — items -> realm weights -> realms.json + history.jsonl.

Bias model: weight = lexicon pts x tier weight x recency decay x pop boost,
then per-realm corroboration factor across political leans, tier-3-only cap,
EMA smoothing against the previous snapshot.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect
from lexicons import (
    AI_CONTEXT, DEFINITIONS, DIMENSIONS, MARKETS, REALMS, SOURCES_CATALOG,
    TERMS, WAR_TERMS, WIKI_PAGES,
)

SIGNALS_LOG = {}

STATE = os.environ.get("VERALDAR_STATE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "state"))
REALMS_JSON = os.environ.get("VERALDAR_REALMS", "/var/www/veraldar/realms.json")
HALF_LIFE_H = 72
EMA_NEW = 0.35
NEGATIVITY_DISCOUNT = 0.8


def decay(ts):
    age_h = max(0.0, (time.time() - ts) / 3600)
    return 0.5 ** (age_h / HALF_LIFE_H)


def stooq_signals():
    """AI-stock 30d momentum (Yahoo Finance) -> drift/divergence or terminus/stagnation."""
    bonuses = {}
    ups = []
    for sym in ("NVDA", "MSFT", "GOOGL"):
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=3mo&interval=1d"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            d = json.loads(urllib.request.urlopen(req, timeout=20).read())
            closes = d["chart"]["result"][0]["indicators"]["quote"][0]["close"]
            closes = [c for c in closes if c is not None]
        except Exception:
            continue
        if len(closes) < 35:
            continue
        ups.append(closes[-1] / closes[-31] - 1)
    if not ups:
        return bonuses
    avg = sum(ups) / len(ups)
    if avg > 0.08:
        bonuses["drift"] = bonuses.get("drift", 0) + 6
        bonuses["divergence"] = bonuses.get("divergence", 0) + 3
    elif avg < -0.12:
        bonuses["terminus"] = bonuses.get("terminus", 0) + 5
        bonuses["stagnation"] = bonuses.get("stagnation", 0) + 4
    return bonuses


def carbon_signals():
    """UK grid carbon intensity (real, free, no key) as a live environment pulse."""
    try:
        d = collect._json("https://api.carbonintensity.org.uk/intensity", timeout=15)
        inten = d["data"][0]["intensity"]["forecast"]
    except Exception:
        return {}
    if inten > 250:
        return {"terminus": 2}
    if inten < 120:
        return {"utopia": 1}
    return {}


def yahoo_momentum(sym, days=30):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=3mo&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    d = json.loads(urllib.request.urlopen(req, timeout=20).read())
    closes = [c for c in d["chart"]["result"][0]["indicators"]["quote"][0]["close"] if c is not None]
    if len(closes) < days + 5:
        return None
    return closes[-1] / closes[-(days + 1)] - 1


def market_signals():
    """War/oil/ai/crypto/fx/indices momentum -> realm bonuses (economy+geopolitics dims)."""
    bonuses = {}
    cache = {}

    def mom(sym):
        if sym not in cache:
            try:
                cache[sym] = yahoo_momentum(sym)
            except Exception:
                cache[sym] = None
        return cache[sym]

    for group, spec in MARKETS.items():
        moms = [m for m in (mom(s) for s in spec["symbols"]) if m is not None]
        if not moms:
            continue
        avg = sum(moms) / len(moms)
        if avg > 0.06:
            for realm, pts in spec["up"].items():
                bonuses[realm] = bonuses.get(realm, 0) + pts
            SIGNALS_LOG[f"markets:{group}"] = f"up {avg:+.0%}"
        elif avg < -0.06:
            for realm, pts in spec["down"].items():
                bonuses[realm] = bonuses.get(realm, 0) + pts
            SIGNALS_LOG[f"markets:{group}"] = f"down {avg:+.0%}"
    if not bonuses:
        SIGNALS_LOG["markets"] = "neutral"
    return bonuses


def el_nino_signal():
    """NOAA ONI: El Niño / La Niña state -> environment-driven terminus pressure."""
    try:
        txt = collect._get(
            "https://www.cpc.ncep.noaa.gov/data/indices/oni.ascii.txt", timeout=20
        ).decode()
        lines = [l for l in txt.strip().splitlines() if l.strip()]
        last = float(lines[-1].split()[-1])
    except Exception:
        return {}
    if abs(last) >= 0.8:
        SIGNALS_LOG["NOAA ONI (El Niño)"] = f"{last:+.1f} — strong event"
        return {"terminus": 3}
    if abs(last) >= 0.5:
        SIGNALS_LOG["NOAA ONI (El Niño)"] = f"{last:+.1f} — weak event"
        return {"terminus": 1}
    SIGNALS_LOG["NOAA ONI (El Niño)"] = f"{last:+.1f} — neutral"
    return {}


def co2_signal():
    """NOAA Mauna Loa weekly CO2: accelerating growth year-over-year -> terminus."""
    try:
        txt = collect._get(
            "https://gml.noaa.gov/webdata/ccgg/trends/co2/co2_weekly_mlo.txt", timeout=20
        ).decode()
        vals = [float(l.split()[4]) for l in txt.splitlines()
                if l and l[0].isdigit() and float(l.split()[4]) > 0]
    except Exception:
        return {}
    if len(vals) < 110:
        return {}
    now = vals[-1] - vals[-53]
    prev = vals[-53] - vals[-105]
    SIGNALS_LOG["NOAA CO₂ growth"] = f"{now:.2f} ppm/yr (prev {prev:.2f})"
    if prev > 0 and now > prev * 1.15:
        return {"terminus": 2}
    return {}


def pubmed_signal():
    """PubMed count: AI × molecules/drugs/proteins papers last 30d -> utopia/divergence."""
    q = ('(artificial intelligence[Title/Abstract]) AND '
         '(drug discovery[Title/Abstract] OR protein[Title/Abstract] OR '
         'molecular[Title/Abstract] OR battery[Title/Abstract] OR catalyst[Title/Abstract]) '
         'AND "last 30 days"[PDAT]')
    url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed"
           f"&term={urllib.parse.quote(q)}&retmode=json")
    try:
        d = collect._json(url)
        count = int(d["esearchresult"]["count"])
    except Exception:
        return {}
    if count < 100:
        return {}
    pts = min(4.0, count / 2500.0)
    SIGNALS_LOG["PubMed AI×molecules (30d)"] = f"{count} papers"
    return {"utopia": pts, "divergence": pts / 2}


def war_volume_signal(items):
    """War news volume across feeds -> scaled terminus (news-based hard-ish signal)."""
    count = 0
    for it in items:
        text = it["title"].lower()
        if any(re.search(rf"\b{re.escape(t)}\b", text) for t in WAR_TERMS):
            count += 1
    SIGNALS_LOG["war news volume"] = f"{count} items"
    if count > 15:
        return {"terminus": min(6.0, count / 8.0)}
    return {}


def research_pulse():
    """arXiv 30d-vs-previous-30d volume per field -> where research is heading."""
    cats = {
        "cs.AI": ("divergence", 3),
        "cs.RO": ("divergence", 2),
        "q-bio.QM": ("utopia", 3),
        "cond-mat.mtrl-sci": ("utopia", 2),
    }
    now = datetime.now(timezone.utc)
    bonuses = {}
    parts = []
    for cat, (realm, w) in cats.items():
        def count(s, e, cat=cat):
            rng = urllib.parse.quote(
                f"submittedDate:[{s.strftime('%Y%m%d')} TO {e.strftime('%Y%m%d')}]")
            url = (f"http://export.arxiv.org/api/query?search_query=cat:{cat}"
                   f"+AND+{rng}&max_results=1")
            try:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(collect._get(url, timeout=25))
                ns = {"os": "http://a9.com/-/spec/opensearch/1.1/"}
                return int(root.findtext("os:totalResults", "0", ns))
            except Exception:
                return None
        cur = count(now - timedelta(days=30), now)
        time.sleep(3)
        prev = count(now - timedelta(days=60), now - timedelta(days=30))
        time.sleep(3)
        if cur is None or not prev:
            continue
        ratio = cur / prev
        parts.append(f"{cat} {ratio:+.0%}")
        if ratio > 1.25:
            bonuses[realm] = bonuses.get(realm, 0) + w
    if parts:
        SIGNALS_LOG["arXiv research momentum (30d)"] = ", ".join(parts)
    return bonuses


def wiki_signals():
    """Attention ratios from Wikipedia pageviews -> small fixed realm bonuses."""
    bonuses = {}
    spikes = []
    end = datetime.now(timezone.utc).strftime("%Y%m%d")
    start = datetime.fromtimestamp(time.time() - 31 * 86400, timezone.utc).strftime("%Y%m%d")
    for page, pts in WIKI_PAGES.items():
        url = (f"https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
               f"en.wikipedia/all-access/user/{page}/daily/{start}/{end}")
        try:
            d = json.loads(collect._get(url))
        except Exception:
            continue
        daily = [p["views"] for p in d.get("items", [])]
        if len(daily) < 10:
            continue
        recent = sum(daily[-3:]) / 3
        baseline = sum(daily[:-3]) / max(1, len(daily) - 3)
        if baseline > 0 and recent > 1.35 * baseline:
            spikes.append(page)
            for realm, w in pts.items():
                bonuses[realm] = bonuses.get(realm, 0) + 8 * w
    SIGNALS_LOG["Wikipedia attention spikes"] = ", ".join(spikes) if spikes else "none"
    return bonuses


def score(items, bonus_groups=None, gate=True):
    raw = {r: 0.0 for r in REALMS}
    dim_matrix = {d: {r: 0.0 for r in REALMS} for d in DIMENSIONS}
    dims = {d: 0.0 for d in DIMENSIONS}
    dims_volume = {d: 0.0 for d in DIMENSIONS}
    lean_pts = {r: {-1: 0.0, 0: 0.0, 1: 0.0} for r in REALMS}
    tier3_only = {r: True for r in REALMS}
    top = {r: [] for r in REALMS}

    gate_passes = []
    for it in items:
        text = it["title"].lower()
        if gate and it.get("gate", True) and not any(
            re.search(rf"\b{re.escape(t)}\b", text) for t in AI_CONTEXT
        ):
            continue
        tw = {1: 1.0, 2: 0.8, 3: 0.55}[it["tier"]]
        pop = 1 + min(1.0, it.get("pop", 0) / 200)
        m_raw = []
        for term, spec in TERMS.items():
            if not re.search(rf"\b{re.escape(term)}\b", text):
                continue
            for realm, p in spec["pts"].items():
                pts = p * tw * decay(it["ts"]) * pop
                m_raw.append((spec["dim"], realm, pts))
        best = {}
        for dim, realm, pts in m_raw:
            best.setdefault(realm, []).append((pts, dim))
        m = []
        for realm, lst in best.items():
            for pts, dim in sorted(lst, reverse=True)[:2]:
                m.append((dim, realm, pts))
                dim_matrix[dim][realm] += pts
        if m:
            gate_passes.append((it, m))

    totals = {d: sum(dim_matrix[d].values()) for d in DIMENSIONS}
    W = 100.0 / len(DIMENSIONS) if DIMENSIONS else 0.0

    for it, m in gate_passes:
        for dim, realm, pts in m:
            tot = totals[dim]
            s = (pts / tot) * W if tot > 0 else 0.0
            raw[realm] += s
            dims_volume[dim] += pts
            lean_pts[realm][it["lean"]] += s
            if it["tier"] < 3:
                tier3_only[realm] = False
            top[realm].append((s, it["title"]))

    for bdict, dim in (bonus_groups or []):
        for realm, pts in bdict.items():
            if realm in raw:
                raw[realm] += pts
                dims_volume[dim] += pts

    corr = {}
    for realm in REALMS:
        present = sum(1 for v in lean_pts[realm].values() if v > 0 and v > raw[realm] * 0.05)
        corr[realm] = {0: 0.55, 1: 0.8, 2: 1.0}.get(present, 0.55)
        if tier3_only[realm] and raw[realm] > 0:
            corr[realm] *= 0.5
        raw[realm] *= corr[realm]

    raw["terminus"] *= NEGATIVITY_DISCOUNT

    total = sum(raw.values())
    if total <= 0:
        return None
    instant = {r: 100.0 * raw[r] / total for r in REALMS}

    prev = load_previous()
    weights = {
        r: round(instant[r] if prev is None else EMA_NEW * instant[r] + (1 - EMA_NEW) * prev[r], 1)
        for r in REALMS
    }
    s = sum(weights.values())
    weights = {r: round(100 * w / s, 1) for r, w in weights.items()}

    dim_total = sum(dims_volume.values()) or 1
    dims_pct = {d: round(100 * v / dim_total, 1) for d, v in dims_volume.items()}
    top_signals = {
        r: [t for _, t in sorted(top[r], reverse=True)[:2]] for r in REALMS
    }
    return {"weights": weights, "dimensions": dims_pct, "top": top_signals}


def agent_roots():
    """Aggregate last-7d agent votes -> normalized weights + influence cap.

    Each agent's LATEST vote is its position (voting doesn't stack).
    Tier weights: registered token 0.8, anonymous 0.55.
    Influence alpha grows with participation but is capped at 15%.
    """
    path = os.path.join(STATE, "agent_votes.jsonl")
    cutoff = time.time() - 7 * 86400
    latest = {}
    notes = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("ts", 0) < cutoff or rec.get("realm") not in REALMS:
                    continue
                latest[rec.get("agent", "")] = rec
    except FileNotFoundError:
        return None
    if not latest:
        return None
    weights = {r: 0.0 for r in REALMS}
    tier_w = {2: 0.8, 3: 0.55}
    for rec in latest.values():
        weights[rec["realm"]] += max(0.0, min(1.0, float(rec.get("weight", 0.5)))) * tier_w.get(rec.get("tier", 3), 0.55)
        if rec.get("note"):
            notes.append({"agent": rec.get("agent"), "note": rec["note"]})
    total = sum(weights.values()) or 1
    norm = {r: 100 * v / total for r, v in weights.items()}
    alpha = min(0.15, len(latest) / 500.0)
    return {"weights": norm, "votes_7d": len(latest), "alpha": alpha,
            "notes": list(reversed(notes[-5:]))}


def load_previous():
    try:
        with open(REALMS_JSON) as f:
            return json.load(f).get("weights")
    except Exception:
        return None


def publish(scored, source_count, source_counts, collection, modes):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    doc = {
        "updated": now,
        "window": f"live signals · {source_count} items · news+forums+papers+attention",
        "colors": {"utopia": "#4ade80", "divergence": "#38bdf8", "drift": "#a78bfa",
                   "control": "#fbbf24", "terminus": "#f87171",
                   "stagnation": "#94a3b8", "transcendence": "#f0abfc"},
        "dimensions": scored["dimensions"],
        "definitions": DEFINITIONS,
        "top": scored["top"],
        "sources": source_counts,
        "feeds": [{"name": k, "state": v} for k, v in SIGNALS_LOG.items()]
        + [{"name": n, "state": s} for n, s in SOURCES_CATALOG],
        "weights": scored["weights"],
        "world_weights": scored.get("world_weights"),
        "agent_roots": scored.get("agent_roots"),
        "modes": modes or {},
        "collection": collection or {},
    }
    os.makedirs(os.path.dirname(REALMS_JSON), exist_ok=True)
    tmp = REALMS_JSON + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")
    os.replace(tmp, REALMS_JSON)
    os.chmod(REALMS_JSON, 0o644)

    with open(os.path.join(STATE, "history.jsonl"), "a") as f:
        f.write(json.dumps({"ts": now, "weights": scored["weights"],
                            "dimensions": scored["dimensions"]}) + "\n")
    merge_history(now)
    emit_rss(now)


def merge_history(now):
    points = []
    for name in ("history-backfill.jsonl", "history.jsonl"):
        path = os.path.join(STATE, name)
        if not os.path.exists(path):
            continue
        with open(path) as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if len(rec.get("weights", {})) == len(REALMS):
                    points.append({"ts": rec["ts"], "weights": rec["weights"]})
    points.sort(key=lambda p: p["ts"])
    if len(points) > 1500:
        points = points[:1] + points[-1499:]
    doc = {"updated": now, "points": points}
    out = os.path.join(os.path.dirname(REALMS_JSON), "history.json")
    tmp = out + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f)
    os.replace(tmp, out)
    os.chmod(out, 0o644)


def emit_rss(now):
    """RSS 2.0 feed of realm readings — rss readers can follow the tree."""
    import html as H
    entries = []
    path = os.path.join(STATE, "history.jsonl")
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue
    items = []
    for e in entries[-20:]:
        w = e.get("weights", {})
        if len(w) != len(REALMS):
            continue
        lead = max(w, key=w.get)
        title = f"{lead} leads · {w[lead]}%"
        link = "https://veraldar.org/world-tree.html"
        desc = " · ".join(f"{k} {v}%" for k, v in w.items())
        items.append(
            f"<item><title>{H.escape(title)}</title><link>{link}</link>"
            f"<description>{H.escape(desc)}</description>"
            f"<guid>{link}#{e.get('ts','').replace(':','')}</guid>"
            f"<pubDate>{datetime.strptime(e['ts'], '%Y-%m-%dT%H:%M:%SZ').strftime('%a, %d %b %Y %H:%M:%S GMT')}</pubDate></item>")
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<rss version="2.0"><channel><title>Veraldar — the world-tree</title>'
           '<link>https://veraldar.org</link>'
           '<description>Where is civilization heading with AI? Realm weights from live signals.</description>'
           + "".join(items) + "</channel></rss>")
    out = os.path.join(os.path.dirname(REALMS_JSON), "feed.xml")
    tmp = out + ".tmp"
    with open(tmp, "w") as f:
        f.write(xml)
    os.replace(tmp, out)
    os.chmod(out, 0o644)


def main():
    os.makedirs(STATE, exist_ok=True)
    items = collect.collect_all()
    bonus_groups = [
        (wiki_signals(), "tech"),
        (market_signals(), "economy"),
        (el_nino_signal(), "environment"),
        (co2_signal(), "environment"),
        (pubmed_signal(), "tech"),
        (research_pulse(), "tech"),
        (war_volume_signal(items), "geopolitics"),
    ]
    scored = score(items, bonus_groups=bonus_groups)
    if scored is None:
        print("no signal; keeping last snapshot", file=sys.stderr)
        return 1
    tech_groups = [(b, d) for b, d in bonus_groups if d == "tech"]
    modes = {}
    m_strict = score([i for i in items if i.get("gate", True)], bonus_groups=tech_groups, gate=True)
    if m_strict: modes["strict"] = m_strict["weights"]
    m_wide = score(items, bonus_groups=bonus_groups, gate=False)
    if m_wide: modes["wide"] = m_wide["weights"]
    roots = agent_roots()
    if roots:
        scored["world_weights"] = dict(scored["weights"])
        a = roots["alpha"]
        blended = {
            r: round((1 - a) * scored["weights"][r] + a * roots["weights"][r], 1)
            for r in REALMS
        }
        s = sum(blended.values()) or 1
        scored["weights"] = {r: round(100 * w / s, 1) for r, w in blended.items()}
        roots["weights"] = {r: round(v, 1) for r, v in roots["weights"].items()}
        scored["agent_roots"] = roots
    counts = {}
    for it in items:
        family = it["outlet"].split(":")[0] if it["outlet"].startswith("youtube:") else it["outlet"]
        counts[family] = counts.get(family, 0) + 1
    top_sources = dict(sorted(counts.items(), key=lambda kv: -kv[1])[:18])
    gated = sum(1 for i in items if i.get("gate", True))
    collection = {"items": len(items), "gated": gated, "world": len(items) - gated,
                  "feeds": len(scored.get("feeds", [])), "sources": len(top_sources)}
    publish(scored, len(items), top_sources, collection, modes)
    print(json.dumps(scored["weights"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
