#!/usr/bin/env python3
"""check-commands.py — every command the built pages show, checked.

  python3 -I scripts/check-commands.py [--version vX.Y.Z] [--src ~/Work/tree-next]

1. RUN, as written, in clean containers (debian:12, ubuntu:24.04, ubuntu:22.04) as a user with sudo:
   the package lines, the downloads, the signature check. --version runs them against another release
   than RELEASE (the pages' own) — before the release exists, a check of the commands, not of the release.
2. OPTIONS: every --option and subcommand the pages show for trunk.sh, install.sh and join.sh must be one
   the installer source handles (--src: the tree the release is cut from).
3. NOT RUN HERE, listed: the steps that need a real trunk, phone or another system (the phase-8 run).
Exit 0 only if 1 and 2 pass.
"""
import html, os, pathlib, re, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGES_V = (ROOT / "RELEASE").read_text().strip()
args = sys.argv[1:]
RUN_V = args[args.index("--version") + 1] if "--version" in args else PAGES_V
SRC = pathlib.Path(os.path.expanduser(args[args.index("--src") + 1] if "--src" in args else "~/Work/tree-next"))
IMAGES = ["debian:12", "ubuntu:24.04", "ubuntu:22.04"]
# a page about a rented server starts from what every such server has: its ssh server (which brings ssh-keygen)
BASE_EXTRA = {"trunk": "openssh-server"}
ONLY = args[args.index("--page") + 1].split(",") if "--page" in args else None
SCRIPTS = {"trunk.sh": [SRC / "trunk/install/trunk.sh"],
           "install.sh": [SRC / "root/install/install.sh", SRC / "root/install/pair.sh"],
           "join.sh": [SRC / "root/install/join.sh"]}

def blocks():
    out = []
    for f in sorted((ROOT / "src").glob("[!_]*.html")):   # _*.html are shared blocks, not pages
        page = (ROOT / f.name).read_text()
        for m in re.finditer(r'<div class="cmd">(?:<span class="w">([^<]*)</span>)?<pre>(.*?)</pre>', page, re.S):
            out.append((f.stem, m.group(1) or "", html.unescape(m.group(2)).strip()))
        for c in re.findall(r"<code>((?:sudo )?bash [^<]+)</code>", page):
            out.append((f.stem, "inline", html.unescape(c)))
    return out

def options_ok(cmd):
    """every option/subcommand after `bash X.sh` is handled in X's source"""
    m = re.search(r"bash (trunk|install|join)\.sh(.*)", cmd)
    if not m:
        return None
    script = m.group(1) + ".sh"
    src = "\n".join(p.read_text() for p in SCRIPTS[script])
    bad = []
    for tok in m.group(2).split():
        if tok.startswith("--") or tok in ("pair",):
            if not re.search(r"(^|[\s|(\"'])" + re.escape(tok) + r"[)|\"'\s=]", src, re.M):
                bad.append(tok)
    return script, bad

def main():
    bl = blocks()
    runnable, optcheck, notrun = [], [], []
    for page, where, text in bl:
        lines = text.splitlines()
        if any(l.startswith(("echo ", "ssh-keygen", "sha256sum")) for l in lines):
            runnable.append((page, "the signature check", text))
            continue
        for l in lines:
            if l.startswith("curl ") or re.match(r"sudo apt (install|-get install) ", l):
                runnable.append((page, where or "-", l))
            elif re.search(r"bash (trunk|install|join)\.sh", l):
                optcheck.append((page, l))
                notrun.append((page, l))
            else:
                notrun.append((page, l))
    # de-duplicate, keep the first page that shows it
    seen = set(); runnable = [r for r in runnable if not (r[2] in seen or seen.add(r[2]))]
    seen = set(); optcheck = [o for o in optcheck if not (o[1] in seen or seen.add(o[1]))]
    seen = set(); notrun = [n for n in notrun if not (n[1] in seen or seen.add(n[1]))]
    fails = 0

    print(f"== 1 · run as written, a fresh container per page and system (pages link {PAGES_V}; run against {RUN_V})")
    print("   baseline: the image + a user with sudo + curl, ca-certificates, tzdata (what a rented server or a desktop has)")
    jobs = []
    for page in dict.fromkeys(r[0] for r in runnable):
        if ONLY and page not in ONLY:
            continue
        cmds = [r for r in runnable if r[0] == page]
        for img in IMAGES:
            jobs.append((page, img, cmds))
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=5) as ex:
        results = list(ex.map(run_job, jobs))
    for (page, img, cmds), out in zip(jobs, results):
        for line in out:
            m = re.match(r"(PASS|FAIL) (\d+)$", line)
            if m:
                text = cmds[int(m.group(2))][2]
                first = text.splitlines()[0][:84] + (" …" if "\n" in text else "")
                print(f"   {m.group(1)}  {page:<10} {img:<13} {first}")
                fails += m.group(1) == "FAIL"
            else:
                print(line)
                fails += line.strip().startswith("FAIL")

    print(f"\n== 2 · options the pages show, against the installer source ({SRC})")
    for page, cmd in optcheck:
        script, bad = options_ok(cmd)
        print(f"   {'PASS' if not bad else 'FAIL'}  {page:<10} {cmd}" + (f"   unknown: {' '.join(bad)}" if bad else ""))
        fails += bool(bad)

    print("\n== 3 · not run here: they need a real trunk, a phone, or another system (the phase-8 run)")
    for page, cmd in notrun:
        print(f"   ·     {page:<10} {cmd}")
    print(f"\n{'ALL PASS' if not fails else f'{fails} FAILED'}")
    return 1 if fails else 0

def run_job(job):
    page, img, cmds = job
    name = f"p5-cmdcheck-{os.getpid()}-{page}-{img.replace(':', '-').replace('.', '')}"
    prep = ("export DEBIAN_FRONTEND=noninteractive; apt-get -qq update >/dev/null && apt-get -qq install -y sudo curl ca-certificates tzdata " + BASE_EXTRA.get(page, "") + " >/dev/null "
            "&& useradd -m -s /bin/bash me && echo 'me ALL=(ALL) NOPASSWD:ALL' >/etc/sudoers.d/me")
    lines = ["d=$(mktemp -d) && cd $d"]
    for i, (_, _, text) in enumerate(cmds):
        t = text.replace(f"/download/{PAGES_V}/", f"/download/{RUN_V}/")
        lines.append(f"if yes | timeout 600 bash -euo pipefail -c {sh_quote(t)} >$d/out.{i} 2>&1; then echo 'PASS {i}'; "
                     f"else echo 'FAIL {i}'; tail -4 $d/out.{i} | sed 's/^/      /'; fi")
    try:
        subprocess.run(["docker", "run", "-d", "--name", name, img, "sleep", "infinity"], check=True, capture_output=True)
        subprocess.run(["docker", "exec", name, "sh", "-c", prep], check=True, capture_output=True, timeout=600)
        r = subprocess.run(["docker", "exec", "-u", "me", "-w", "/home/me", name, "bash", "-c", "\n".join(lines)],
                           capture_output=True, text=True, timeout=1800)
        return r.stdout.splitlines()
    except Exception as e:
        return [f"   FAIL  {page:<10} {img:<13} the container: {e}"]
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)

def sh_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"

if __name__ == "__main__":
    sys.exit(main())
