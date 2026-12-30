#!/usr/bin/env python3
"""dig.py — the digger behind veraldar.org/world-tree.html#hidden. Runs alone in its container on the VPS, stdlib only.

  dig.py run [STEP…]   (a step named here runs even when it is not due)
                   one round: public sources → keep copies → look again at what is kept → the agent's inbox → dig.json
  dig.py brief     print what the nightly agent should read (JSON)

What it does, in this order (each step has its own pace, a failed one never stops the others):
  topics      arXiv papers on the topics in topics.json
  withdrawn   arXiv papers whose newest version is a withdrawal (arXiv's own record says so: size 0, source type I)
  videos      new videos of the listed channels, by their public feed
  now         CISA's list of flaws in use; the models people download now
  inbox       what the agent found: shown only when the sentence it quotes stands at the address it names;
              and its headlines, from which the day's and the week's short lists are made (digest)
  keep        the file itself goes to STORE/kept with its sha256, before anyone can take it away
  watch       everything kept is asked for again: a new title, a withdrawal or a missing page is written down
  coverage    how many news articles a search finds (the search words are shown on the page)

STORE (never served): state.json, kept/, inbox/. PUB (served): dig.json, and kept/ with the copies whose licence allows
passing them on (CC BY, CC BY-SA, CC0). Everything read from outside is data: it is cut, checked and shown as text.
"""
import datetime as dt, gzip, hashlib, html, ipaddress, json, os, pathlib, re, shutil, socket, sys, time
import urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

HERE = pathlib.Path(__file__).resolve().parent
STORE = pathlib.Path(os.environ.get("DIG_STORE", "/store"))
PUB = pathlib.Path(os.environ.get("DIG_PUB", "/pub"))
CFG = json.loads((HERE / "topics.json").read_text())
UA = "veraldar-dig/1.0 (+https://veraldar.org/world-tree.html#hidden)"
MAX_STORE = int(os.environ.get("DIG_MAX_MB", "3000")) * 1024 * 1024   # the VPS disk is small and runs other things
MIN_FREE = int(os.environ.get("DIG_MIN_FREE_MB", "3000")) * 1024 * 1024
KEEP_A_DAY = 24
OPEN = re.compile(r"creativecommons\.org/(licenses/by(-sa)?/|publicdomain/zero/)")
A, AX = "{http://www.w3.org/2005/Atom}", "{http://arxiv.org/schemas/atom}"
MARKUP = re.compile(r"[<>]|https?:|www\.")
KINDS = ("unreported", "removed", "released", "withdrawn", "video")


def now():
    return dt.datetime.now(dt.timezone.utc)


def iso(t=None):
    return (t or now()).strftime("%Y-%m-%dT%H:%M:%SZ")


def day(s):
    return str(s)[:10]


def clean(s, n):
    """text from outside: one line, no control signs, cut at a word"""
    s = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]", " ", str(s or ""))).strip()
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


# ── the network ─────────────────────────────────────────────────────────────
class Refused(Exception):
    pass


def public_host(url):
    """https to a public address only: an address from outside must not reach this machine or its neighbours"""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname or (u.port or 443) != 443 or u.username:
        raise Refused(f"not a plain https address: {url[:80]}")
    for a in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(a[4][0]).is_global:
            raise Refused(f"not a public address: {u.hostname}")


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        public_host(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(Redirects)
_last = {}
PACE = {"export.arxiv.org": 3.1, "arxiv.org": 3.1, "oaipmh.arxiv.org": 2.0, "news.google.com": 7.0}


def get(url, limit=8_000_000, timeout=30):
    """the bytes at an address; polite: each host has its own pace"""
    public_host(url)
    h = urllib.parse.urlsplit(url).hostname
    wait = _last.get(h, 0) + PACE.get(h, 0.5) - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    try:
        with _opener.open(urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"}), timeout=timeout) as r:
            b = r.read(limit + 1)
    finally:
        _last[h] = time.monotonic()
    if len(b) > limit:
        raise Refused(f"larger than {limit // 1_000_000} MB")
    return b


# ── arXiv ───────────────────────────────────────────────────────────────────
def arxiv(params):
    x = ET.fromstring(get("https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)))
    out = []
    for e in x.findall(A + "entry"):
        m = re.search(r"/abs/(.+?)v(\d+)$", e.findtext(A + "id") or "")
        if not m:
            continue
        out.append({"id": m[1], "v": int(m[2]), "title": clean(e.findtext(A + "title"), 240), "published": day(e.findtext(A + "published")),
                    "updated": day(e.findtext(A + "updated")), "comment": clean(e.findtext(AX + "comment"), 420),
                    "summary": clean(e.findtext(A + "summary"), 900), "cat": (e.find(AX + "primary_category").get("term") if e.find(AX + "primary_category") is not None else ""),
                    "surname": (e.findtext(f"{A}author/{A}name") or "").split(" ")[-1]})
    return out


def arxiv_raw(aid):
    """arXiv's own record of a paper: its versions with their size, and its licence"""
    t = get(f"https://oaipmh.arxiv.org/oai?verb=GetRecord&identifier=oai:arXiv.org:{urllib.parse.quote(aid)}&metadataPrefix=arXivRaw").decode("utf-8", "replace")
    return parse_raw(t)


def parse_raw(t):
    vs = []
    for m in re.finditer(r'<version version="v(\d+)">(.*?)</version>', t, re.S):
        size, typ = re.search(r"<size>(.*?)</size>", m[2]), re.search(r"<source_type>(.*?)</source_type>", m[2])
        d = re.search(r"<date>(.*?)</date>", m[2])
        try:
            d = dt.datetime.strptime(d[1].strip(), "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d") if d else ""
        except ValueError:
            d = ""
        vs.append({"v": int(m[1]), "date": d, "gone": bool((size and size[1].strip() == "0kb") or (typ and "I" in typ[1]))})
    lic = re.search(r"<license>(.*?)</license>", t)
    return {"versions": vs, "license": lic[1].strip() if lic else ""}


def is_withdrawn(raw):
    return bool(raw["versions"]) and raw["versions"][-1]["gone"]


def last_good(raw):
    g = [x["v"] for x in raw["versions"] if not x["gone"]]
    return g[-1] if g else None


def why(note):
    return next((k for k, r in WHY if r.search(note or "")), "another reason" if note else "no reason given")


SAYS = re.compile(r"withdraw", re.I)
# why, in the words of the note itself; the first that fits
WHY = [("not cleared", re.compile(r"confidential|proprietary|complian|clearance|institutional review|not (been )?authori[sz]ed|classified|export control|embargo|patent|disclos|legal|copyright|privacy|consent|public dissemination", re.I)),
       ("authors disagree", re.compile(r"co-?authors?|author list|authorship|collaborators|approval|endorsed", re.I)),
       ("an error", re.compile(r"error|bug\b|flaw|gap\b|incorrect|incorrectly|mistake|discrepan|not (adequately )?support|unsupported|insufficient|limitation|not true|false|invalid|fails?\b|wrong|overstated|not reliable|not established|did not substantiate|issues?\b|inaccura|correction|artefact|artifact", re.I))]


# ── the state ───────────────────────────────────────────────────────────────
class Dig:
    def __init__(self):
        for d in ("kept", "inbox", "inbox/done"):
            (STORE / d).mkdir(parents=True, exist_ok=True)
        (PUB / "kept").mkdir(parents=True, exist_ok=True)
        f = STORE / "state.json"
        self.s = json.loads(f.read_text()) if f.exists() else {}
        for k, v in (("items", {}), ("steps", {}), ("now", {}), ("kept_on", {}), ("refused", 0), ("runs", 0), ("first", iso())):
            self.s.setdefault(k, v)

    @property
    def items(self):
        return self.s["items"]

    def save(self):
        t = STORE / "state.json.new"
        t.write_text(json.dumps(self.s, ensure_ascii=False))
        t.replace(STORE / "state.json")

    def step(self, name, hours, fn, force=False):
        """run a step when it is due, and write down how it went"""
        st = self.s["steps"].setdefault(name, {})
        if not force and name not in sys.argv[2:] and st.get("ok_at") and (now() - dt.datetime.fromisoformat(st["ok_at"].replace("Z", "+00:00"))).total_seconds() < hours * 3600 - 900:
            return
        try:
            st["n"], st["ok_at"], st["err"] = fn(), iso(), ""
        except Exception as e:
            st["err"], st["err_at"] = clean(f"{type(e).__name__}: {e}", 160), iso()
        print(f"{iso()} {name}: {st.get('n')} {st.get('err')}", flush=True)
        self.save()

    def event(self, it, what, was="", is_=""):
        it.setdefault("events", []).append({"at": iso(), "what": what, "was": clean(was, 240), "is": clean(is_, 240)})

    def paper(self, p, topic=None):
        """add a paper, or note what changed about one we know"""
        k = "arxiv:" + p["id"]
        it = self.items.get(k)
        if it is None:
            it = self.items[k] = {"id": k, "kind": "paper", "url": f"https://arxiv.org/abs/{p['id']}", "found": iso(), "published": p["published"]}
        else:
            if it.get("title") and it["title"] != p["title"]:
                self.event(it, "title", it["title"], p["title"])
            if it.get("v") and p["v"] > it["v"]:
                self.event(it, "version", f"v{it['v']}", f"v{p['v']}")
        if topic and not it.get("topic"):
            it["topic"] = topic
        for f in ("v", "title", "updated", "comment", "summary", "cat", "surname"):
            it[f] = p[f]
        return it

    # ── steps ──
    def topics(self):
        n = 0
        for t in CFG["topics"]:
            for p in arxiv({"search_query": t["q"], "sortBy": "submittedDate", "sortOrder": "descending", "max_results": t["max"]}):
                if p["published"] < t.get("since", "2025-01-01"):
                    continue
                it = self.paper(p, t["id"])
                it["want"] = it.get("want") or bool(t.get("keep"))
                n += 1
        for p in arxiv({"id_list": ",".join(CFG["seed_papers"]), "max_results": 50}):
            self.paper(p, CFG["seed_topic"].get(p["id"]))["want"] = True
        for it in list(self.items.values()):          # one of ours that was taken back before we knew it
            if it["kind"] == "paper" and it.get("topic") and SAYS.search(it.get("comment", "")) and it.get("raw_v") != it["v"]:
                self.withdraw_check(it)
        # the first title of a paper that changed its name before we knew it
        for it in list(self.items.values()):
            if it["kind"] == "paper" and it.get("topic") == "core" and it["v"] > 1 and not it.get("v1"):
                it["v1"] = True
                first = arxiv({"id_list": f"{it['id'][6:]}v1"})
                if first and first[0]["title"] != it["title"]:
                    it.setdefault("events", []).insert(0, {"at": it["updated"], "what": "title", "was": first[0]["title"], "is": it["title"]})
        return n

    def withdraw_check(self, it):
        """ask arXiv's record: is it withdrawn, since when, under which licence"""
        raw = arxiv_raw(it["id"][6:])
        it["license"], it["good"] = raw["license"], last_good(raw)
        if is_withdrawn(raw) and not it.get("withdrawn"):
            it["withdrawn"] = raw["versions"][-1]["date"] or it.get("updated")
            it["reason"], it["want"] = it.get("comment", ""), True
        elif raw["versions"] and not is_withdrawn(raw) and it.get("withdrawn"):
            self.event(it, "back", it["withdrawn"], "")
            it["withdrawn"] = None
        it["raw_v"] = it.get("v")

    def withdrawn(self):
        n = 0
        for g in CFG["withdrawn"]:
            for p in arxiv({"search_query": g["q"], "sortBy": "lastUpdatedDate", "sortOrder": "descending", "max_results": g["max"]}):
                if not SAYS.search(p["comment"]):
                    continue
                known = self.items.get("arxiv:" + p["id"], {})
                if known.get("raw_v") == p["v"]:
                    n += bool(known.get("withdrawn"))
                    continue
                it = self.paper(p)
                it["field"] = g["name"]
                self.withdraw_check(it)
                if it.get("withdrawn"):
                    n += 1
                elif not it.get("topic"):
                    del self.items[it["id"]]          # only part of it was withdrawn: the paper stands
        return n

    def videos(self):
        n, bad = 0, []
        words = re.compile(CFG["video_words"], re.I)
        old = iso(now() - dt.timedelta(days=45))[:10]
        for name, cid in CFG["channels"]:
            try:
                x = ET.fromstring(get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
            except Exception as e:
                bad.append(f"{name}: {type(e).__name__}")
                continue
            for e in x.findall(A + "entry"):
                vid, title, d = e.findtext("{http://www.youtube.com/xml/schemas/2015}videoId"), clean(e.findtext(A + "title"), 160), day(e.findtext(A + "published"))
                if not vid or d < old or not words.search(title):
                    continue
                s = e.find(".//{http://search.yahoo.com/mrss/}statistics")
                it = self.items.setdefault("yt:" + vid, {"id": "yt:" + vid, "kind": "video", "url": f"https://www.youtube.com/watch?v={vid}", "found": iso(), "published": d, "by": name})
                if it.get("title") and it["title"] != title:
                    self.event(it, "title", it["title"], title)
                it.update(title=title, views=int(s.get("views", 0)) if s is not None else 0,
                          summary=clean(e.findtext(".//{http://search.yahoo.com/mrss/}description"), 1500))
                n += 1
        if len(bad) == len(CFG["channels"]):
            raise RuntimeError("no channel answered")
        return n

    def news(self):
        k = json.loads(get("https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"))
        v = sorted(k["vulnerabilities"], key=lambda r: r["dateAdded"], reverse=True)[:6]
        self.s["now"]["flaws"] = [{"id": clean(r["cveID"], 24), "title": clean(r["vulnerabilityName"], 140), "date": day(r["dateAdded"]), "due": day(r["dueDate"])} for r in v]
        self.s["now"]["flaws_total"] = len(k["vulnerabilities"])
        m = json.loads(get("https://huggingface.co/api/models?sort=trendingScore&limit=40&expand[]=createdAt&expand[]=downloads&expand[]=likes&expand[]=pipeline_tag"))
        new = [r for r in m if day(r.get("createdAt")) >= iso(now() - dt.timedelta(days=45))[:10] and re.fullmatch(r"[\w.-]+/[\w.-]+", r["id"])]
        self.s["now"]["models"] = [{"id": r["id"], "date": day(r["createdAt"]), "likes": int(r.get("likes") or 0), "does": clean(r.get("pipeline_tag"), 40)} for r in new[:6]]
        return len(v) + len(new[:6])

    # ── the agent's inbox ──
    def inbox(self):
        n = 0
        for f in sorted((STORE / "inbox").glob("*.json")):
            try:
                j = json.loads(f.read_text())
            except ValueError:
                j = {}
            for p in (j.get("picks") or [])[:20]:
                n += self.pick(p)
            for d in (j.get("dug") or [])[:12]:
                n += self.dug(d)
            for h in (j.get("heads") or [])[:60]:
                it = self.items.get(str(h.get("id", "")))
                if it is not None:
                    n += self.head(it, h)
                    g = clean(h.get("gist"), 300)
                    if it.get("withdrawn") and len(g) >= 20 and not MARKUP.search(g):
                        it["gist"] = g
            if j.get("picks") or j.get("dug"):
                self.s["agent"] = {"at": iso(), "model": clean(j.get("model"), 40), "picks": len(j.get("picks") or []), "dug": len(j.get("dug") or [])}
            f.replace(STORE / "inbox/done" / f.name)
        return n

    @staticmethod
    def head(it, p):
        """the agent's headline for a line, and how much it matters (1 to 3); a bad one leaves the line without"""
        h = clean(p.get("head"), 200).rstrip(".")
        if not 12 <= len(h) <= 100 or MARKUP.search(h):
            return 0
        try:
            big = min(3, max(1, int(p.get("big"))))
        except (TypeError, ValueError):
            big = 1
        it.update(head=h, big=big)
        it.setdefault("told", iso())                      # the day it was first told stays
        return 1

    def digest(self):
        """the short lists: the newest day's headlines, then the best of the seven days before it is over"""
        c = [i for i in self.items.values() if i.get("head") and (i.get("plain") or i.get("withdrawn"))
             and (i.get("topic") != "core" or (i.get("withdrawn") or i["published"]) >= iso(now() - dt.timedelta(days=14))[:10])]   # the formula has its own long story
        if not c:
            return {"day": "", "today": [], "week": []}
        c.sort(key=lambda i: (i["big"], not (i.get("news") or {}).get("n"), i.get("withdrawn") or i["published"]), reverse=True)     # what nobody reported goes first
        last = max(day(i["told"]) for i in c)
        since = (dt.date.fromisoformat(last) - dt.timedelta(days=6)).isoformat()

        def best(rows, n):
            out, per = [], {}
            for i in rows:
                k = "withdrawn" if i.get("withdrawn") else i.get("topic") or i["id"]
                per[k] = per.get(k, 0) + 1
                if per[k] <= 2 and len(out) < n:          # two of a kind, so one topic does not fill the list
                    out.append(i["id"])
            return out
        today = best([i for i in c if day(i["told"]) == last], 5)
        return {"day": last, "today": today, "week": best([i for i in c if day(i["told"]) >= since and i["id"] not in today], 5)}

    @staticmethod
    def words(p):
        """the agent's three plain sentences; None when one is missing or is not plain text"""
        o = {}
        for k in ("new", "proven", "claimed"):
            s = clean(p.get(k), 300)
            if MARKUP.search(s) or (k == "new" and len(s) < 20):
                return None
            o[k] = s
        return o

    def pick(self, p):
        aid, w = str(p.get("id", "")).removeprefix("arxiv:"), self.words(p)
        if not w or not re.fullmatch(r"\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7}", aid):
            self.s["refused"] += 1
            return 0
        it = self.items.get("arxiv:" + aid)
        if it is None:
            r = arxiv({"id_list": aid})
            if not r:
                self.s["refused"] += 1
                return 0
            it = self.paper(r[0])
        t = str(p.get("topic", ""))
        if not it.get("topic") and t in {x["id"] for x in CFG["topics"]}:
            it["topic"] = t
        it.update(plain=w, picked=iso(), want=True)
        self.head(it, p)
        q = clean(p.get("news_query"), 80)
        if q and not re.search(r"[<>]", q):
            it["q"] = q
        return 1

    def dug(self, d):
        """a finding of the agent's: kept only when its quote stands at its address"""
        w, url, quote = self.words(d), str(d.get("url", ""))[:500], clean(d.get("quote"), 400)
        title, kind = clean(d.get("title"), 160), d.get("kind")
        try:
            if not w or kind not in KINDS or len(quote) < 25 or len(title) < 8 or re.search(r"[<>]", title + quote):
                raise Refused("incomplete")
            if re.match(r"https://(www\.)?arxiv\.org/(abs|pdf)/", url):
                raise Refused("a paper belongs in picks")
            body = get(url, limit=5_000_000)
            if not stands(quote, body):
                raise Refused("the quote is not on the page")
        except Exception as e:
            self.s["refused"] += 1
            print(f"  refused {url[:90]}: {e}", flush=True)
            return 0
        k = "web:" + hashlib.sha256(url.encode()).hexdigest()[:12]
        it = self.items.setdefault(k, {"id": k, "kind": "web", "url": url, "found": iso()})
        it.update(title=title, plain=w, quote=quote, sort=kind, topic=d.get("topic") if d.get("topic") in {x["id"] for x in CFG["topics"]} else None,
                  published=day(d["date"]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(d.get("date"))) else "", picked=iso(), q=clean(d.get("news_query"), 80))
        self.head(it, d)
        if not it.get("kept") and self.room():
            self.put(it, k.replace(":", "-") + ".html.gz", gzip.compress(body, mtime=0), None)
        return 1

    # ── keeping ──
    def size(self):
        return sum(f.stat().st_size for f in (STORE / "kept").iterdir())

    def room(self):
        self.s["full"] = self.size() > MAX_STORE or shutil.disk_usage(STORE).free < MIN_FREE
        return not self.s["full"]

    def put(self, it, name, body, v):
        (STORE / "kept" / name).write_bytes(body)
        it["kept"] = {"file": name, "sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body), "at": iso(), "v": v}
        it.setdefault("copies", []).append(it["kept"])

    def keep(self):
        """the files, best first: what is withdrawn, what the agent picked, what a topic says to keep"""
        today = iso()[:10]
        done = self.s["kept_on"] = {today: self.s["kept_on"].get(today, 0)}
        budget = (int(os.environ.get("DIG_FIRST", "200")) if self.s["runs"] == 0 else KEEP_A_DAY) - done[today]
        todo = [i for i in self.items.values() if i["kind"] == "paper" and i.get("want") and (i.get("kept") or {}).get("v") != (i.get("good") or i["v"]) and i.get("tries", 0) < 4]
        todo.sort(key=lambda i: (not i.get("topic"), not i.get("withdrawn"), i.get("picked", "") == "", i["published"]))
        n = 0
        for it in todo:
            if n >= budget or not self.room():
                break
            try:
                if it.get("raw_v") != it["v"]:
                    self.withdraw_check(it)
                if not it.get("good"):
                    it["tries"] = 9
                    continue
                aid = it["id"][6:]
                b = get(f"https://arxiv.org/pdf/{aid}v{it['good']}", limit=25_000_000, timeout=60)
                if b[:5] != b"%PDF-":
                    raise Refused("not a PDF")
                self.put(it, f"{aid.replace('/', '_')}v{it['good']}.pdf", b, it["good"])
                n += 1
                done[today] += 1
            except Exception as e:
                it["tries"] = it.get("tries", 0) + 1
                print(f"  not kept {it['id']}: {e}", flush=True)
        return n

    def watch(self):
        """ask again for everything kept: that is how a withdrawal, a new title or a missing page is noticed"""
        n, ps = 0, [i for i in self.items.values() if i["kind"] == "paper" and i.get("kept")]
        for a in range(0, len(ps), 60):
            part = ps[a:a + 60]
            got = {p["id"]: p for p in arxiv({"id_list": ",".join(i["id"][6:] for i in part), "max_results": 60})}
            if len(got) < len(part) / 2:
                raise RuntimeError(f"arXiv answered for {len(got)} of {len(part)}: not trusted")
            for it in part:
                p = got.get(it["id"][6:])
                n += 1
                self.seen(it, p is not None)
                if p:
                    newer = p["v"] > it["v"]
                    self.paper(p)
                    if newer:
                        self.withdraw_check(it)
        for it in [i for i in self.items.values() if i["kind"] in ("web", "video")]:
            url = it["url"] if it["kind"] == "web" else "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(it["url"], safe="")
            try:
                get(url)
                self.seen(it, True)
            except urllib.error.HTTPError as e:
                if e.code in (404, 410) or (it["kind"] == "video" and e.code in (400, 401, 403)):
                    self.seen(it, False)
            except Exception:
                pass                                  # no answer is not "removed"
            n += 1
        # a video nobody picked and that still stands is dropped after 45 days: there is no copy to guard
        old = iso(now() - dt.timedelta(days=45))
        for k in [k for k, i in self.items.items() if i["kind"] == "video" and i["found"] < old and not i.get("gone")]:
            del self.items[k]
        return n

    def seen(self, it, there):
        if there:
            it["miss"] = 0
            if it.get("gone"):
                self.event(it, "back", it["gone"], "")
                it["gone"] = None
        else:
            it["miss"] = it.get("miss", 0) + 1
            if it["miss"] >= 2 and not it.get("gone"):   # twice, on two days: not a bad minute at the source
                it["gone"] = iso()[:10]
                self.event(it, "gone", it["url"], "")

    # ── who reported it ──
    def coverage(self):
        week = iso(now() - dt.timedelta(days=6))
        todo = [i for i in self.items.values() if i["kind"] in ("paper", "web") and (i.get("plain") or i.get("topic") == "core") and ((i.get("news") or {}).get("at", "") < week or "loose" not in i["news"])]
        todo.sort(key=lambda i: ((i.get("news") or {}).get("at", ""), i.get("topic") != "core"))
        n = 0
        for it in todo[:12]:
            own = CFG["news_query"].get(it["id"][6:])           # words chosen and checked by hand: every hit counts
            q = own or it.get("q") or guess(it)
            try:
                x = ET.fromstring(get("https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"})))
            except urllib.error.HTTPError as e:
                if e.code == 429 and n:                         # enough for this round, the rest comes in three hours
                    break
                raise
            it["news"] = {"at": iso(), "q": q, **count_news(x, it["published"], None if own else f"{q} {it['title']}")}
            n += 1
        return n

    # ── what the page reads ──
    def publish(self):
        live = [i for i in self.items.values()]
        shared = {}
        for i in live:
            k = i.get("kept")
            if k and i["kind"] == "paper" and OPEN.search(i.get("license", "")) and not (i.get("withdrawn") and why(i.get("reason")) == "not cleared"):
                dst = PUB / "kept" / k["file"]
                if not dst.exists():
                    shutil.copyfile(STORE / "kept" / k["file"], dst)
                shared[k["file"]] = i["id"]
        for f in (PUB / "kept").iterdir():
            if f.name not in shared:
                f.unlink()

        def row(i):
            o = {k: i[k] for k in ("id", "kind", "url", "title", "topic", "published", "updated", "comment", "withdrawn", "reason", "field", "plain", "quote", "sort", "gone", "by", "views", "v", "picked", "head", "big", "told", "gist") if i.get(k)}
            if i["kind"] == "paper":
                o["summary"] = clean(i.get("summary"), 420)
            if i.get("withdrawn"):
                o["why"] = why(i.get("reason"))
            if i.get("kept"):
                k = i["kept"]
                o["kept"] = {"sha256": k["sha256"], "bytes": k["bytes"], "at": day(k["at"]), "v": k["v"], "copies": len(i["copies"]), "file": "hidden/kept/" + k["file"] if k["file"] in shared else None}
            if i.get("news"):
                o["news"] = {k: i["news"].get(k, 0) for k in ("n", "loose", "last", "q", "list")} | {"at": day(i["news"]["at"])}
            ev = [e for e in i.get("events", []) if e["what"] != "version"]
            if ev:
                o["events"] = ev[-4:]
            return o

        core = sorted([i for i in live if i.get("topic") == "core"], key=lambda i: i["published"])
        wd = sorted([i for i in live if i.get("withdrawn")], key=lambda i: i["withdrawn"], reverse=True)
        found = [i for i in live if i.get("plain") and i.get("topic") != "core" and not i.get("withdrawn")]
        found.sort(key=lambda i: (i["picked"], i["published"]), reverse=True)
        rest = [i for i in live if i["kind"] == "paper" and i.get("topic") not in (None, "core") and not i.get("plain") and not i.get("withdrawn")]
        rest.sort(key=lambda i: i["published"], reverse=True)
        vids, per = sorted([i for i in live if i["kind"] == "video"], key=lambda i: i["published"], reverse=True), {}
        few = [v for v in vids if v.get("gone") or per.setdefault(v["by"], []).append(1) or len(per[v["by"]]) <= 2]      # two of a channel, so one does not fill the list
        changed = [i for i in live if any(e["what"] in ("title", "gone") for e in i.get("events", [])) or i.get("gone")]
        kept = [i for i in live if i.get("kept")]
        out = {"schema": "veraldar.dig/1", "updated": iso(), "since": day(self.s["first"]), "runs": self.s["runs"],
               "counts": {"kept": sum(len(i["copies"]) for i in kept), "bytes": self.size(), "limit": MAX_STORE, "full": bool(self.s.get("full")), "withdrawn": len(wd), "changed": len(changed),
                          "gone": sum(bool(i.get("gone")) for i in live), "watched": len(kept) + len(vids), "refused": self.s["refused"],
                          "unreported": sum(1 for i in found + core if i.get("news") and not i["news"]["n"] and not i["news"].get("loose"))},
               "topics": [{"id": t["id"], "name": t["name"]} for t in CFG["topics"]], "agent": self.s.get("agent"),
               "core": [row(i) for i in core], "withdrawn": [row(i) for i in wd if i.get("topic") != "core"][:90], "found": [row(i) for i in found[:120]], "digest": self.digest(),
               "rest": [{k: i[k] for k in ("id", "url", "title", "topic", "published")} for i in rest[:60]],
               "changed": [row(i) for i in changed if i.get("topic") != "core"][:20], "videos": [{k: i.get(k) for k in ("id", "url", "title", "by", "published", "views", "gone")} for i in few[:12]],
               "now": self.s["now"], "channels": [c[0] for c in CFG["channels"]],
               "steps": {k: {"ok_at": v.get("ok_at"), "n": v.get("n"), "err": v.get("err", "")} for k, v in self.s["steps"].items()}}
        t = PUB / "dig.json.new"
        t.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
        os.chmod(t, 0o644)
        t.replace(PUB / "dig.json")
        return len(kept)


def plain_text(body):
    try:
        t = body.decode("utf-8")
    except UnicodeDecodeError:
        t = body.decode("latin-1")
    t = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", t)
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def flat(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower().replace("’", "'")).strip()


def stands(quote, body):
    q = flat(quote)
    return len(q) >= 20 and q in flat(plain_text(body))


def guess(it):
    """search words when nobody chose them: the first author and the two longest words of the title"""
    w = sorted(set(re.findall(r"[A-Za-z][A-Za-z-]{5,}", it.get("title", ""))), key=len, reverse=True)[:2]
    return " ".join([it.get("surname", "")] + w).strip()


def stems(s):
    return {w[:6] for w in re.findall(r"[a-z]{4,}", s.lower())} - {"with", "from", "that", "this", "models", "model", "langua", "using", "into", "their"}


def count_news(x, since, about):
    """articles since the paper came out, without the sites that only list papers. about: the article's title must share
    two words with it; hits that do not are counted apart (loose), so "none found" is only said when nothing came back"""
    out, loose = [], 0
    for i in x.iter("item"):
        src = clean(i.findtext("source"), 60)
        try:
            d = dt.datetime.strptime(i.findtext("pubDate") or "", "%a, %d %b %Y %H:%M:%S %Z").strftime("%Y-%m-%d")
        except ValueError:
            continue
        if d < (since or "") or not src or any(b in src.lower() for b in CFG["not_news"]):
            continue
        if about and len(stems(i.findtext("title") or "") & stems(about)) < 2:
            loose += 1
            continue
        url = i.findtext("link") or ""
        out.append({"src": src, "date": d, "title": clean(re.sub(r"\s+-\s+[^-]+$", "", i.findtext("title") or ""), 140), "url": url if url.startswith("https://news.google.com/") else ""})
    out.sort(key=lambda r: r["date"])
    return {"n": len(out), "loose": loose, "last": out[-1]["date"] if out else "", "list": out[:8]}


def brief(d):
    ps = [i for i in d.items.values() if i["kind"] == "paper" and i.get("topic") and not i.get("plain") and not i.get("withdrawn")]
    ps.sort(key=lambda i: i["published"], reverse=True)
    core = [i for i in ps if i["topic"] == "core"]
    new = iso(now() - dt.timedelta(days=7))[:10]
    bare = [i for i in d.items.values() if not i.get("head") and (i.get("plain") or (i.get("withdrawn") or "") >= new)]
    rest = [i for i in ps if i["topic"] != "core"][:45]
    return {"topics": [{k: t[k] for k in ("id", "name")} for t in CFG["topics"]],
            "papers": [{"id": i["id"][6:], "topic": i["topic"], "published": i["published"], "title": i["title"], "summary": i["summary"]} for i in core + rest],
            "nohead": [{"id": i["id"], "title": i["title"], "published": i["published"], **(i.get("plain") or {})} if i.get("plain") else
                       {"id": i["id"], "title": i["title"], "withdrawn": i["withdrawn"], "reason": i.get("reason", ""), "summary": i.get("summary", "")} for i in bare][:60],
            "known": [i["url"] for i in d.items.values() if i["kind"] == "web"][-60:],
            "videos": [{"title": i["title"], "by": i["by"], "url": i["url"]} for i in sorted((i for i in d.items.values() if i["kind"] == "video"), key=lambda i: i["published"], reverse=True)[:20]]}


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "run"
    d = Dig()
    if what == "brief":
        return print(json.dumps(brief(d), ensure_ascii=False))
    if what != "run":
        sys.exit(__doc__)
    d.step("topics", 12, d.topics)
    d.step("withdrawn", 12, d.withdrawn)
    d.step("videos", 3, d.videos)
    d.step("now", 3, d.news)
    d.step("inbox", 0, d.inbox, force=True)
    d.publish()
    d.step("coverage", 3, d.coverage)
    d.step("watch", 20, d.watch)
    d.publish()                                       # copying takes minutes: show the rest first
    d.step("keep", 0, d.keep, force=True)
    d.s["runs"] += 1
    d.save()
    d.publish()
    (STORE / "brief.json").write_text(json.dumps(brief(d), ensure_ascii=False))     # what the nightly agent reads


if __name__ == "__main__":
    main()
