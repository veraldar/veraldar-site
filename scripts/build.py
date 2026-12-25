#!/usr/bin/env python3
"""build.py — veraldar.org pages from src/*.html.

  python3 -I scripts/build.py                 write the pages at the repo root (what site-deploy.sh copies)
  python3 -I scripts/build.py --preview OUT   also one self-contained file for a phone that runs no scripts:
                                              every page a #p-<name> section, the font and CSS inlined

A source page: a first line <!-- title | description -->, then the inside of <main>. Links between
pages are plain relative names (start.html, add-mac.html).
"""
import base64, html, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
VERSION = (ROOT / "RELEASE").read_text().strip()          # v0.9.1 — every install line uses it
CSS_V = "16"                                                # bump when site.css changes (the service worker caches it)

WORLDS = [("aether", "#080810", "#fbbf24", "#38bdf8"), ("terminus", "#100c14", "#ffb24a", "#a82840"),
          ("drift", "#ece8f8", "#b9862e", "#4aa8a0"), ("divergence", "#071a33", "#ecc05a", "#62c2f2"),
          ("transcendence", "#170c2a", "#f2b48e", "#c4a0f4"), ("control", "#1a1709", "#e8b04a", "#a0b0c4"),
          ("utopia", "#e9efd8", "#8a5e10", "#2c6a86"), ("stagnation", "#1d2126", "#cfa968", "#93a9c0")]

# the brand mark: brand/icons.py fills it in (brand/MARK names it); the accent part takes the theme's green
MARK = ('<svg class="bm" viewBox="0 0 64 64" width="18" height="18" aria-hidden="true" focusable="false" data-mark="16" data-mark-accent="var(--oz-success)"><path d="M24 64V40L44 20V0h12v24L36 44v20z"/><path data-accent="" fill="var(--oz-success)" d="M4 8h12v11l11 11-8.5 8.5L4 24z"/><!--/mark--></svg>')

def header():
    items = "".join(
        f'<button type="button" role="menuitemradio" aria-checked="{str(n == "aether").lower()}" data-t="{n}">'
        f'<span class="sw" aria-hidden="true"><i style="background:{a}"></i><i style="background:{b}"></i><i style="background:{c}"></i></span>{n}</button>'
        for n, a, b, c in WORLDS)
    return (
        '<header>\n  <a class="mark" href="index.html" style="text-decoration:none">' + MARK + 'veraldar<span class="cur" style="width:.5em" aria-hidden="true"></span></a>\n'
        '  <div class="hdr">\n    <a class="hb" href="start.html">start</a>\n'
        '    <details class="thm"><summary class="hb" aria-label="theme">theme<span class="sw" aria-hidden="true">'
        '<i style="background:var(--oz-bg)"></i><i style="background:var(--oz-active)"></i><i style="background:var(--oz-info)"></i></span></summary>\n'
        f'    <div class="pop" id="theme-pop"><p class="pop-h" aria-hidden="true">THEME</p><div role="menu" id="theme-menu" aria-label="theme">{items}</div></div></details>\n'
        '    <a class="hb" href="https://github.com/veraldar/yggdrasil" target="_blank" rel="noopener" aria-label="GitHub" title="GitHub"><svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true" focusable="false"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"/></svg></a>\n'
        '  </div>\n</header>\n')

FOOTER = ('<footer>\n  <span class="lic">AGPL-3.0. Free for everyone. Your computers, your keys, your words.</span>\n'
          '  <div class="row"><a href="start.html">start</a><a href="phone.html">on your phone</a><a href="server.html">what the server sees</a>'
          '<a href="keys.html">who holds the keys</a><a href="world-tree.html">world-tree</a>'
          '<a href="https://github.com/veraldar/yggdrasil">source</a></div>\n'
          '  <span>yggdrasil — a Veraldar product.</span>\n</footer>\n')

def read_pages():
    pages = {}
    model = (SRC / "_model.html").read_text()
    model = re.sub(r"<!--.*?-->\n", "", model, count=1, flags=re.S)
    variants = {"join": re.sub(r"\{\{/?JOIN_ONLY\}\}", "", model),
                "home": re.sub(r"\{\{JOIN_ONLY\}\}.*?\{\{/JOIN_ONLY\}\}\n", "", model, flags=re.S)}
    for f in sorted(SRC.glob("*.html")):
        if f.name.startswith("_"):
            continue
        text = f.read_text()
        for k, v in variants.items():
            text = text.replace("{{MODEL:%s}}" % k, v)
        m = re.match(r"<!--\s*(.*?)\s*\|\s*(.*?)\s*-->\n", text)
        if not m:
            sys.exit(f"{f.name}: the first line must be <!-- title | description -->")
        body = text[m.end():].replace("{{V}}", VERSION).replace("{{N}}", VERSION.lstrip("v"))
        pages[f.stem] = (m.group(1), m.group(2), body)
    return pages

def page(name, title, desc, body):
    full = "Veraldar — your phone, all your computers, by voice" if name == "index" else f"{title} — veraldar"
    return f"""<!doctype html>
<html lang="en" data-theme="aether">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#080810">
<title>{html.escape(full)}</title>
<meta name="description" content="{html.escape(desc)}">
<link rel="icon" type="image/svg+xml" href="icon.svg?v=fork-5dad27">
<link rel="manifest" href="manifest.webmanifest">
<link rel="apple-touch-icon" href="apple-touch-icon.png?v=fork-5dad27">
<link rel="preload" href="fonts/commit-mono-400-regular.woff" as="font" type="font/woff" crossorigin>
<link rel="stylesheet" href="tokens.css">
<link rel="stylesheet" href="site.css?v={CSS_V}">
<script>try{{var t=localStorage.getItem('veraldar-theme');if(t&&/^[a-z]+$/.test(t))document.documentElement.dataset.theme=t}}catch(e){{}}</script>
</head>
<body>
{header()}{'<p class="wtline"><a href="world-tree.html" id="wt">the world-tree <b id="wt-realm">terminus</b> leads · <span id="wt-pct">30.7%</span><span class="arr">→</span></a></p>' + chr(10) if name == 'index' else ''}<main{'' if name == 'index' else ' class="in"'}>
{body}</main>
{FOOTER}<script src="site.js?v={CSS_V}" defer></script>
</body>
</html>
"""

def preview(pages, out):
    """One file, no scripts: a #p-<name> section per page, shown by :target."""
    css = (ROOT / "tokens.css").read_text() + (ROOT / "site.css").read_text()
    font = base64.b64encode((ROOT / "fonts/commit-mono-400-regular.woff").read_bytes()).decode()
    css = css.replace("url(/fonts/commit-mono-400-regular.woff)", f"url(data:font/woff;base64,{font})")
    css += ("\n.pg{display:none}.pg:target{display:block}body:not(:has(.pg:target)) #p-index{display:block}"
            "\n.pvw{font-size:11px;color:var(--oz-active);border:1px dashed var(--oz-active);padding:6px 10px;margin:10px 0 0}")
    names = set(pages)
    def links(s):
        def fix(m):
            target = m.group(2)
            base = target.split("#")[0]
            stem = base[:-5] if base.endswith(".html") else None
            if stem in names:
                return f'{m.group(1)}"#p-{stem}"'
            if target.startswith(("http", "#", "mailto:")):
                return m.group(0)
            return f'{m.group(1)}"https://veraldar.org/{target}"'   # live-only pages (world-tree…) open the live site
        return re.sub(r'(href=)"([^"]+)"', fix, s)
    def embed(m):
        f = ROOT / m.group(2)
        if not f.exists():
            return m.group(0)
        mime = {".mp4": "video/mp4", ".webm": "video/webm", ".jpg": "image/jpeg"}[f.suffix]
        return f'{m.group(1)}="data:{mime};base64,{base64.b64encode(f.read_bytes()).decode()}"'
    def films(s):
        s = re.sub(r'<source src="films/[a-z]+\.webm" type="video/webm">', "", s)   # one copy of each film is enough here
        return re.sub(r'(src|poster)="(films/[a-z]+\.(?:mp4|jpg))"', embed, s)
    secs = []
    for name, (title, desc, body) in pages.items():
        body = films(body)
        note = '<p class="pvw">PREVIEW — not live. veraldar.org changes only when the release it links to is out.</p>\n'
        wt = '<p class="wtline"><a href="world-tree.html">the world-tree <b>terminus</b> leads<span class="arr">→</span></a></p>\n' if name == "index" else ""
        secs.append(f'<div class="pg" id="p-{name}">\n{links(header())}{note}{links(wt)}<main{'' if name == 'index' else ' class="in"'}>\n{links(body)}</main>\n{links(FOOTER)}</div>\n')
    doc = (f'<!doctype html>\n<html lang="en" data-theme="aether">\n<head>\n<meta charset="utf-8">\n'
           f'<meta name="viewport" content="width=device-width,initial-scale=1">\n<title>veraldar.org — preview {VERSION}</title>\n'
           f'<style>{css}</style>\n</head>\n<body>\n{"".join(secs)}</body>\n</html>\n')
    pathlib.Path(out).write_text(doc)
    print(f"preview: {out} ({len(doc)//1024} kB, {len(pages)} pages)")

if __name__ == "__main__":
    pages = read_pages()
    for name, (title, desc, body) in pages.items():
        (ROOT / f"{name}.html").write_text(page(name, title, desc, body))
    sw = ROOT / "sw.js"   # the service worker caches site.css/site.js by their ?v= — keep it in step
    sw.write_text(re.sub(r"site\.(css|js)\?v=\d+", lambda m: f"site.{m.group(1)}?v={CSS_V}", sw.read_text()))
    print(f"built {len(pages)} pages for {VERSION}: {' '.join(pages)}")
    if "--preview" in sys.argv:
        preview(pages, sys.argv[sys.argv.index("--preview") + 1])
