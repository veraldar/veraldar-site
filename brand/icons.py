#!/usr/bin/env python3
"""icons.py — puts the brand mark named in MARK into every icon file and tagged page of this place.

To change the mark: write another name in MARK (fork · world · crown · ur · ship), then
  python3 -I <this folder>/icons.py              rewrite the icons and pages here
  python3 -I <this folder>/icons.py --check      only say what is out of date (exit 1 if anything is)
  python3 -I <this folder>/icons.py --stamp FILE put the mark into the tagged spots of one file

<name>-mono.svg is one whole mark in a single colour; <name>-16-mono.svg is the same mark drawn for 24 px
and below. The part that may take an accent colour carries data-accent. marks.json holds number, title and the two
accents (on dark, on light); null = no colour, the whole mark in one.
A tagged spot, in any page or SVG (the drawing is on a 64 × 64 grid):
  <svg viewBox="0 0 64 64" data-mark="16" data-mark-accent="on-dark">…<!--/mark--></svg>
  data-mark: 64 or 16 (which drawing) · data-mark-accent: on-dark, on-light, a CSS colour, or absent = one colour
The same folder lives in the yggdrasil repo (docs/brand), the veraldar.org repo (brand) and the pages workshop.
Needs rsvg-convert and ImageMagick for the icon files.
"""
import hashlib, json, pathlib, re, subprocess, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = next((p for p in HERE.parents if (p / ".git").exists()), HERE.parent)
NAME = (HERE / "MARK").read_text().strip()
MARKS = json.loads((HERE / "marks.json").read_text())
if NAME not in MARKS:
    sys.exit(f"MARK says {NAME!r}; it must be one of: {', '.join(MARKS)}")
BG, INK = "#000000", "#FFFFFF"      # black and white, no colour (owner 12-27)
LIGHT, INK_L = "#FFFFFF", "#000000"
ON_DARK, ON_LIGHT = MARKS[NAME]["accent"]


def shape(size="64", accent=None):
    """the inside of the mark's SVG; it takes the colour around it, its accent part takes `accent`"""
    s = (HERE / f"{NAME}{'-16' if size == '16' else ''}-mono.svg").read_text()
    s = re.sub(r"^<svg[^>]*>|</svg>\s*$", "", s)
    accent = {"on-dark": ON_DARK, "on-light": ON_LIGHT}.get(accent, accent)
    return s.replace(' data-accent=""', f' data-accent="" fill="{accent}"') if accent else s


VERSION = f"{NAME}-{hashlib.sha256((shape() + shape('16') + f"{ON_DARK}{BG}{INK}").encode()).hexdigest()[:6]}"
if (ROOT / "branch/public/manifest.json").exists():
    VERSION += "d"                  # the app's maskable icon is a disc (see outputs); the letter gives it a new URL
TAG = re.compile(r'(<(?:svg|g)\b[^>]*\bdata-mark="(64|16)"[^>]*>)(?:(?!<!--/mark-->).)*?<!--/mark-->', re.S)


def stamp(text):
    def put(m):
        a = re.search(r'data-mark-accent="([^"]*)"', m[1])
        return m[1] + shape(m[2], a and a[1]) + "<!--/mark-->"
    return TAG.subn(put, text)


def tile(size, share, bg=BG, ink=INK, accent=None, rx=0.0, small=False, dx=0.0):
    k = size * share / 64
    x, y = (size - 64 * k) / 2 + dx, (size - 64 * k) / 2
    r = f' rx="{size * rx:g}"' if rx else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" height="{size}">'
            f'<rect width="{size}" height="{size}"{r} fill="{bg}"/><g fill="{ink}" transform="translate({x:g} {y:g}) scale({k:g})">'
            f'{shape("16" if small else "64", accent or ON_DARK)}</g></svg>\n')


def badge(size):
    """the mark alone, white on nothing"""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="{size}" height="{size}">'
            f'<g fill="#FFFFFF" transform="translate(3.2 3.2) scale(0.9)">{shape("16")}</g></svg>\n')


def png(svg, out, alpha=False):
    raw = subprocess.run(["rsvg-convert"], input=svg.encode(), stdout=subprocess.PIPE, check=True).stdout
    subprocess.run(["magick", "-", "-strip", "-define", "png:exclude-chunks=date,time",
                    f"{'PNG32' if alpha else 'PNG24'}:{out}"], input=raw, check=True)


def ico(out):
    """16 and 32 px draw the small shape, larger on its tile, so the strokes stay whole in a browser tab"""
    with tempfile.TemporaryDirectory() as d:
        files = []
        for n, share, small in ((16, 0.75, True), (32, 0.75, True), (48, 0.7, False), (64, 0.66, False)):
            f = f"{d}/{n}.png"
            png(tile(n, share, rx=0.1875, small=small, dx=MARKS[NAME].get("dx16", 0) if n == 16 else 0), f, alpha=True)
            files.append(f)
        subprocess.run(["magick", *files, str(out)], check=True)


def outputs():
    """{file: how to write it} for this place"""
    o = {}
    if (ROOT / "branch/public/manifest.json").exists():                       # the yggdrasil repo: the app
        i = ROOT / "branch/public/icons"
        o[i / "icon-192.png"] = lambda f: png(tile(192, 0.62), f)
        o[i / "icon-512.png"] = lambda f: png(tile(512, 0.62), f)
        # inside Android's round safe zone. A disc, not a square: Chrome swaps the icon of an app already on a phone by
        # itself only when the two pictures differ by less than 11 %, and phones from before 11-26 wear a disc (the old
        # favicon). From there a square is 14 % away, this disc 9 %. Android's own mask cuts those corners off anyway.
        o[i / "icon-maskable-512.png"] = lambda f: png(tile(512, 0.54, rx=0.5), f, alpha=True)
        o[i / "badge-96.png"] = lambda f: png(badge(96), f, alpha=True)         # Android's status bar: only its alpha counts
        o[ROOT / "branch/app/apple-icon.png"] = lambda f: png(tile(180, 0.62), f)
        o[ROOT / "branch/app/favicon.ico"] = ico
        # GitHub: the organisation's and the profile's picture (GitHub takes it by hand only)
        o[HERE / "avatar-1024.png"] = lambda f: png(tile(1024, 0.58, LIGHT, INK_L, ON_LIGHT), f)
    if (ROOT / "manifest.webmanifest").exists():                              # the veraldar.org repo
        o[ROOT / "icon.svg"] = lambda f: f.write_text(tile(512, 0.7, rx=0.1875))
        o[ROOT / "icon-maskable.svg"] = lambda f: f.write_text(tile(512, 0.54))
        o[ROOT / "icon-192.png"] = lambda f: png(tile(192, 0.62, rx=0.1875), f, alpha=True)
        o[ROOT / "icon-512.png"] = lambda f: png(tile(512, 0.62, rx=0.1875), f, alpha=True)
        o[ROOT / "icon-maskable-512.png"] = lambda f: png(tile(512, 0.54), f)
        o[ROOT / "apple-touch-icon.png"] = lambda f: png(tile(180, 0.62), f)
        o[ROOT / "favicon.ico"] = ico
    return o


def pages():
    """the files in pages.txt, with the mark in its tagged spots and the icons' ?v= set to this mark"""
    for line in (HERE / "pages.txt").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        f = (ROOT / pathlib.Path(line.strip()).expanduser())
        old = f.read_text()
        new, n = stamp(old)
        new, v = re.subn(r"((?:icon[\w-]*\.svg|icon-[\w-]+\.png|apple-touch-icon\.png)\?v=)[\w-]+", rf"\g<1>{VERSION}", new)
        new, c = re.subn(r"(const CACHE = 'veraldar-v\d+)[\w-]*'", rf"\g<1>-{VERSION}'", new)
        if not n + v + c:
            sys.exit(f"{f}: no tagged mark and no icon link in it")
        yield f, old, new


def main():
    if "--stamp" in sys.argv:
        f = pathlib.Path(sys.argv[sys.argv.index("--stamp") + 1])
        new, n = stamp(f.read_text())
        f.write_text(new)
        return print(f"{NAME}: {n} in {f}")
    check, stale = "--check" in sys.argv, []
    for f, old, new in pages():
        if old != new:
            stale.append(f)
            check or f.write_text(new)
    with tempfile.TemporaryDirectory() as d:
        for f, write in outputs().items():
            t = pathlib.Path(d) / f.name
            write(t)
            if not f.exists() or f.read_bytes() != t.read_bytes():
                stale.append(f)
                check or f.write_bytes(t.read_bytes())
    for f in stale:
        print(("out of date  " if check else "wrote  ") + str(f))
    print(f"mark: {NAME} ({VERSION}) · {len(stale)} {'out of date' if check else 'changed'}")
    sys.exit(1 if check and stale else 0)


main()
