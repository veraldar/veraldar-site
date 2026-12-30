"""python3 -m pytest -q dig/tests   (or: python3 dig/tests/test_dig.py) — no network"""
import importlib.util, json, os, pathlib, sys, tempfile, urllib.error, xml.etree.ElementTree as ET

T = tempfile.mkdtemp()
os.environ.update(DIG_STORE=T + "/store", DIG_PUB=T + "/pub")
sp = importlib.util.spec_from_file_location("dig", pathlib.Path(__file__).parent.parent / "dig.py")
dig = importlib.util.module_from_spec(sp)
sp.loader.exec_module(dig)
real_get = dig.get


def raw(*sizes, lic="http://creativecommons.org/licenses/by/4.0/"):
    v = "".join(f'<version version="v{i+1}"><date>Tue, 21 Apr 2026 20:37:16 GMT</date><size>{s}</size>{"<source_type>I</source_type>" if s == "0kb" else ""}</version>' for i, s in enumerate(sizes))
    return dig.parse_raw(v + f"<license>{lic}</license>")


def fresh():
    import shutil
    shutil.rmtree(T, ignore_errors=True)
    return dig.Dig()


def paper(i="2601.00001", v=1, title="A title long enough", comment=""):
    return dict(id=i, v=v, title=title, published="2026-01-01", updated="2026-01-02", comment=comment, summary="s", cat="cs.AI", surname="Doe")


def test_withdrawn_is_arxivs_own_record():
    assert dig.is_withdrawn(raw("10kb", "0kb")) and dig.last_good(raw("10kb", "0kb")) == 1
    assert not dig.is_withdrawn(raw("10kb", "12kb"))          # "a claim is withdrawn" in the comment is not a withdrawal
    assert dig.last_good(raw("0kb")) is None


def test_a_copy_is_shared_only_when_the_licence_allows():
    d = fresh()
    for i, (lic, office) in enumerate([("http://creativecommons.org/licenses/by/4.0/", False), ("http://arxiv.org/licenses/nonexclusive-distrib/1.0/", False),
                                       ("http://creativecommons.org/licenses/by-nc-nd/4.0/", False), ("http://creativecommons.org/licenses/by/4.0/", True)]):
        it = d.paper(paper(f"2601.0000{i}"), "refusal")
        it.update(license=lic, reason="posted without institutional clearance" if office else "an error", withdrawn="2026-01-03")
        d.put(it, f"p{i}.pdf", b"%PDF-x", 1)
    d.publish()
    assert [f.name for f in (dig.PUB / "kept").iterdir()] == ["p0.pdf"]
    out = json.loads((dig.PUB / "dig.json").read_text())
    assert out["counts"]["withdrawn"] == 4 and sum(bool(w["kept"]["file"]) for w in out["withdrawn"]) == 1


def test_why_reads_the_authors_own_note():
    for note, w in [("withdrawn by the authors due to institutional confidentiality and compliance requirements", "not cleared"),
                    ("The manuscript contains proprietary data", "not cleared"), ("submitted prior to final approval from all co-authors", "authors disagree"),
                    ("withdrawn by the author due to a crucial error in the main proof", "an error"), ("due to the discovery of a fundamental limitation in EML method", "an error"),
                    ("withdrawn to combine its results with similar results", "another reason"), ("", "no reason given")]:
        assert dig.why(note) == w, note


def test_a_new_title_and_a_later_withdrawal_are_written_down():
    d = fresh()
    it = d.paper(paper(title="All of it"), "core")
    d.put(it, "a.pdf", b"%PDF-1", 1)
    dig.arxiv = lambda p: [paper(v=2, title="Some of it", comment="Withdrawn by the authors: an error")]
    dig.arxiv_raw = lambda a: raw("10kb", "0kb")
    d.watch()
    assert [(e["what"], e["was"], e["is"]) for e in it["events"]][0] == ("title", "All of it", "Some of it")
    assert it["withdrawn"] == "2026-04-21" and it["good"] == 1 and "error" in it["reason"]
    assert (dig.STORE / "kept/a.pdf").read_bytes() == b"%PDF-1"


def test_gone_needs_two_looks_and_an_outage_is_not_gone():
    d = fresh()
    d.items["web:1"] = it = dict(id="web:1", kind="web", url="https://example.org/x", found=dig.iso(), title="t")

    def answer(code):
        def g(url, **k):
            if code == 0:
                raise TimeoutError()
            raise urllib.error.HTTPError(url, code, "", {}, None)
        return g
    for code in (0, 0, 503, 503):
        dig.get = answer(code); d.watch()
    assert not it.get("gone")
    dig.get = answer(404); d.watch(); assert not it.get("gone")
    d.watch(); assert it["gone"] and it["events"][-1]["what"] == "gone"
    dig.get = lambda url, **k: b"ok"; d.watch(); assert it["gone"] is None and it["events"][-1]["what"] == "back"


OK = dict(new="They released a thousand old files.", proven="The files are there.", claimed="", kind="released", title="Files released today",
          url="https://example.org/files", quote="A total of 1,204 files were released on Monday.")


def test_the_agents_finding_needs_its_quote_at_its_address():
    d = fresh()
    dig.get = lambda url, **k: b"<p>A total of <b>1,204</b> files were released on&nbsp;Monday.</p><script>x</script>"
    assert d.dug(OK) == 1 and list((dig.STORE / "kept").iterdir())
    for bad in (dict(quote="A total of 9,999 files were released on Monday."), dict(new="Look at https://evil.example now please"), dict(title="<img src=x onerror=1>"),
                dict(kind="rumour"), dict(quote="released"), dict(url="https://arxiv.org/abs/2601.00001")):
        n = d.s["refused"]
        assert d.dug({**OK, **bad}) == 0 and d.s["refused"] == n + 1, bad


def test_addresses_inside_are_refused():
    dig.get = real_get
    for u in ("http://example.org/", "https://127.0.0.1/", "https://localhost/", "https://172.17.0.1/x", "https://10.0.0.1/", "https://[::1]/", "file:///etc/passwd", "https://169.254.169.254/latest", "https://example.org:8443/"):
        try:
            dig.public_host(u)
        except (dig.Refused, OSError):
            continue
        raise AssertionError(u)


def test_news_leaves_out_paper_lists_and_older_articles():
    x = ET.fromstring("<r>" + "".join(f"<item><title>T - {s}</title><source>{s}</source><pubDate>{d}</pubDate></item>" for s, d in
        [("The Register", "Tue, 14 Apr 2026 07:00:00 GMT"), ("alphaXiv", "Tue, 14 Apr 2026 07:00:00 GMT"), ("IFLScience", "Tue, 14 Apr 2020 07:00:00 GMT")]) + "</r>")
    r = dig.count_news(x, "2026-03-23", None)
    assert r["n"] == 1 and r["list"][0]["src"] == "The Register"


def test_a_loose_hit_is_neither_news_nor_silence():
    x = ET.fromstring("<r>" + "".join(f"<item><title>{t} - X</title><source>X</source><pubDate>Tue, 29 Dec 2026 07:00:00 GMT</pubDate></item>" for t in
        ("Institute announces a free legislation tracker", "Written transformers solve nine benchmarks without training")) + "</r>")
    r = dig.count_news(x, "2026-12-01", "looped weight-space programming: Transformers written by a language model solve benchmarks")
    assert (r["n"], r["loose"]) == (1, 1)


def test_a_state_written_by_an_older_version_still_publishes():
    d = fresh()
    d.paper(paper(), "refusal").update(plain={"new": "x"}, picked=dig.iso(), news={"at": dig.iso(), "q": "a b", "n": 0, "last": "", "list": []})
    d.publish()
    assert json.loads((dig.PUB / "dig.json").read_text())["counts"]["unreported"] == 1


def told(d, i, day, big=2, topic="refusal", **k):
    it = d.paper(paper(i), topic)
    it.update(plain={"new": "x"}, picked=day + "T05:00:00Z", head=f"Headline number {i}", big=big, told=day + "T05:00:00Z", **k)
    return it["id"]


def test_the_day_and_the_week_are_short_and_mixed():
    d = fresh()
    a = [told(d, f"2612.0000{n}", "2026-12-30", big=1 + n % 3) for n in range(6)]                     # one topic fills no list
    b = told(d, "2612.00010", "2026-12-30", big=1, topic="selfedit")
    w = told(d, "2612.00011", "2026-12-25", big=3, topic="foundations")
    told(d, "2612.00012", "2026-12-23", big=3, topic="foundations")                                   # eight days: over
    told(d, "2612.00013", "2026-12-30", big=3, topic="core")                                          # an old paper on the formula: its own story
    d.paper(paper("2612.00014"), "attack").update(plain={"new": "x"}, picked=dig.iso())               # no headline: not in the lists
    g = d.digest()
    assert g["day"] == "2026-12-30" and g["today"] == [a[2], a[5], b]
    assert g["week"][0] == w and len(g["week"]) == 3 and not set(g["week"]) & set(g["today"])
    d.items[a[2]]["news"] = {"at": dig.iso(), "q": "x", "n": 4, "loose": 0, "last": "", "list": []}
    g = d.digest()
    assert g["today"] == [a[5], a[2], b]                                                              # reported elsewhere: after what is not
    d.publish()
    assert json.loads((dig.PUB / "dig.json").read_text())["digest"] == g


def test_a_headline_is_plain_text_and_its_first_day_stays():
    d = fresh()
    it = d.items[told(d, "2612.00001", "2026-12-20")]
    for bad in ("<b>Look at this finding</b>", "Read https://evil.example now", "Short", "x" * 120, None):
        assert not d.head(it, {"head": bad, "big": 3}) and it["head"].startswith("Headline")
    assert d.head(it, {"head": "A better headline for it.", "big": 9}) and (it["head"], it["big"], it["told"][:10]) == ("A better headline for it", 3, "2026-12-20")


def test_the_inbox_takes_headlines_for_known_lines_only():
    d = fresh()
    d.s["agent"] = {"at": "x"}
    it = d.paper(paper(), "refusal")
    it.update(withdrawn=dig.iso()[:10], reason="an error")
    assert [n["id"] for n in dig.brief(d)["nohead"]] == [it["id"]]
    (dig.STORE / "inbox/a.json").write_text(json.dumps({"heads": [{"id": it["id"], "head": "Authors take back their paper", "big": 2, "gist": "It said that something was so."}, {"id": "arxiv:0", "head": "Nobody knows this one", "big": 3}]}))
    assert d.inbox() == 1 and it["gist"] and d.s["agent"] == {"at": "x"} and d.digest()["today"] == [it["id"]] and not dig.brief(d)["nohead"]


def test_a_failed_step_keeps_the_last_good_answer():
    d = fresh()
    d.step("now", 0, lambda: 5)
    d.step("now", 0, lambda: 1 / 0, force=True)
    assert d.s["steps"]["now"]["n"] == 5 and "ZeroDivision" in d.s["steps"]["now"]["err"] and d.s["steps"]["now"]["ok_at"]


if __name__ == "__main__":
    keep = dict(arxiv=dig.arxiv, arxiv_raw=dig.arxiv_raw)
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); print("ok ", k)
            for a, b in keep.items():
                setattr(dig, a, b)
