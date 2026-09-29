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
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import collect
from lexicons import AI_CONTEXT, DEFINITIONS, DIMENSIONS, REALMS, TERMS, WIKI_PAGES

STATE = os.environ.get("VERALDAR_STATE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "state"))
REALMS_JSON = os.environ.get("VERALDAR_REALMS", "/var/www/veraldar/realms.json")
HALF_LIFE_H = 72
EMA_NEW = 0.35


def decay(ts):
    age_h = max(0.0, (time.time() - ts) / 3600)
    return 0.5 ** (age_h / HALF_LIFE_H)


def wiki_signals():
    """Attention ratios from Wikipedia pageviews -> small fixed realm bonuses."""
    bonuses = {}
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
            for realm, w in pts.items():
                bonuses[realm] = bonuses.get(realm, 0) + 8 * w
    return bonuses


def score(items, bonuses=None):
    raw = {r: 0.0 for r in REALMS}
    dims = {d: 0.0 for d in DIMENSIONS}
    lean_pts = {r: {-1: 0.0, 0: 0.0, 1: 0.0} for r in REALMS}
    tier3_only = {r: True for r in REALMS}
    top = {r: [] for r in REALMS}

    for it in items:
        text = it["title"].lower()
        if not any(re.search(rf"\b{re.escape(t)}\b", text) for t in AI_CONTEXT):
            continue
        for term, spec in TERMS.items():
            if not re.search(rf"\b{re.escape(term)}\b", text):
                continue
            tw = {1: 1.0, 2: 0.8, 3: 0.55}[it["tier"]]
            pop = 1 + min(1.0, it.get("pop", 0) / 200)
            for realm, p in spec["pts"].items():
                pts = p * tw * decay(it["ts"]) * pop
                raw[realm] += pts
                dims[spec["dim"]] += pts
                lean_pts[realm][it["lean"]] += pts
                if it["tier"] < 3:
                    tier3_only[realm] = False
                top[realm].append((pts, it["title"]))

    if bonuses:
        for realm, pts in bonuses.items():
            if realm in raw:
                raw[realm] += pts
                dims["tech"] += pts

    corr = {}
    for realm in REALMS:
        present = sum(1 for v in lean_pts[realm].values() if v > 0 and v > raw[realm] * 0.05)
        corr[realm] = {0: 0.55, 1: 0.8, 2: 1.0}.get(present, 0.55)
        if tier3_only[realm] and raw[realm] > 0:
            corr[realm] *= 0.5
        raw[realm] *= corr[realm]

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

    dim_total = sum(dims.values()) or 1
    dims_pct = {d: round(100 * v / dim_total, 1) for d, v in dims.items()}
    top_signals = {
        r: [t for _, t in sorted(top[r], reverse=True)[:2]] for r in REALMS
    }
    return {"weights": weights, "dimensions": dims_pct, "top": top_signals}


def load_previous():
    try:
        with open(REALMS_JSON) as f:
            return json.load(f).get("weights")
    except Exception:
        return None


def publish(scored, source_count, source_counts):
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
        "weights": scored["weights"],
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


def main():
    os.makedirs(STATE, exist_ok=True)
    items = collect.collect_all()
    scored = score(items, bonuses=wiki_signals())
    if scored is None:
        print("no signal; keeping last snapshot", file=sys.stderr)
        return 1
    counts = {}
    for it in items:
        counts[it["outlet"]] = counts.get(it["outlet"], 0) + 1
    top_sources = dict(sorted(counts.items(), key=lambda kv: -kv[1])[:14])
    publish(scored, len(items), top_sources)
    print(json.dumps(scored["weights"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
