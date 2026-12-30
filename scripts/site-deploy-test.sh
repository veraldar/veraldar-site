#!/usr/bin/env bash
# site-deploy-test.sh — site-deploy.sh against a throwaway container standing in for the VPS (sshd + a web
# server on a copy of the live site as of `main`). Never touches the real server.
#   scripts/site-deploy-test.sh        → prints PASS/FAIL per case, exit 0 when all pass
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd); cd "$ROOT"
T=$(mktemp -d /tmp/site-deploy-test.XXXX); C=p5-sitetest-$$
cleanup() { docker rm -f "$C" >/dev/null 2>&1 || true; }
trap cleanup EXIT
ok=0 fail=0
check() { if eval "$2"; then echo "PASS  $1"; ok=$((ok+1)); else echo "FAIL  $1"; fail=$((fail+1)); fi; }

ssh-keygen -q -t ed25519 -N '' -f "$T/key"
docker run -d --name "$C" -p 127.0.0.1::22 -p 127.0.0.1::8080 debian:12 sleep infinity >/dev/null
docker exec "$C" sh -c 'apt-get -qq update >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get -qq install -y openssh-server rsync python3 >/dev/null
  useradd -m -s /bin/bash debian && mkdir -p /home/debian/.ssh /var/www/veraldar /run/sshd && chown -R debian /var/www/veraldar'
docker exec -i "$C" sh -c 'cat > /home/debian/.ssh/authorized_keys; chown -R debian /home/debian/.ssh; chmod 600 /home/debian/.ssh/authorized_keys; /usr/sbin/sshd' < "$T/key.pub"
# the stand-in's web root = the live site as committed on main, plus a pipeline file deploy must leave alone
git archive "${SITE_TEST_BASE:-main}" | docker exec -i -u debian "$C" tar -x -C /var/www/veraldar
docker exec -u debian "$C" sh -c 'mkdir -p /var/www/veraldar/data && echo pipeline > /var/www/veraldar/data/keep.csv
  cd /var/www/veraldar && nohup python3 -m http.server 8080 >/tmp/http.log 2>&1 &'
SP=$(docker port "$C" 22 | head -1 | sed 's/.*://'); HP=$(docker port "$C" 8080 | head -1 | sed 's/.*://')
cat > "$T/ssh_config" <<EOF
Host sitetest
  HostName 127.0.0.1
  Port $SP
  User debian
  IdentityFile $T/key
  StrictHostKeyChecking no
  UserKnownHostsFile /dev/null
  LogLevel ERROR
EOF
export SITE_SSH_CONFIG=$T/ssh_config
D=(scripts/site-deploy.sh --host sitetest --url "http://127.0.0.1:$HP")
snap() { docker exec "$C" sh -c 'cd /var/www/veraldar && find . -type f ! -name "*.log" -exec sha256sum {} + | sort -k2'; }
sleep 1; snap > "$T/before"

check "refuses --no-release-check against the real server" "! scripts/site-deploy.sh --no-release-check --dry-run >$T/o1 2>&1 && grep -q 'test hosts only' $T/o1"
check "refuses SITE_RELEASES against the real server" "! SITE_RELEASES=http://127.0.0.1:9/x scripts/site-deploy.sh --dry-run >$T/o1b 2>&1 && grep -q 'test hosts only' $T/o1b"
# a release that is not out: the check is pointed at an address that has none of its files
check "refuses while the release is not out (nothing touched)" "! SITE_RELEASES=http://127.0.0.1:$HP/no-release ${D[*]} >$T/o2 2>&1 && grep -q 'did not name the newest' $T/o2 && snap | diff -q - $T/before >/dev/null"
# a stand-in for GitHub: /latest redirects to a tag, every file answers 200. One names another release, one names ours
V=$(cat RELEASE)
cat > "$T/gh.py" <<'PY'
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/latest":
            self.send_response(302); self.send_header("Location", "/releases/tag/" + sys.argv[2])
        else: self.send_response(200)
        self.send_header("Content-Length", "0"); self.end_headers()
    do_HEAD = do_GET
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
PY
read -r P1 P2 < <(python3 -c 'import socket;a,b=socket.socket(),socket.socket();a.bind(("127.0.0.1",0));b.bind(("127.0.0.1",0));print(a.getsockname()[1],b.getsockname()[1])')
python3 -I "$T/gh.py" $P1 v99.0.0 & G1=$!; python3 -I "$T/gh.py" $P2 "$V" & G2=$!
sleep 1
check "refuses when a newer release is out (nothing touched)" "! SITE_RELEASES=http://127.0.0.1:$P1 ${D[*]} --dry-run >$T/o8 2>&1 && grep -q 'the newest release is v99.0.0' $T/o8 && snap | diff -q - $T/before >/dev/null"
check "goes on when the pages show the newest release" "SITE_RELEASES=http://127.0.0.1:$P2 ${D[*]} --dry-run >$T/o9 2>&1 && grep -q '$V is the newest' $T/o9"
kill $G1 $G2
check "dry run lists the change and touches nothing" "${D[*]} --no-release-check --dry-run >$T/o3 2>&1 && grep -q 'dry run' $T/o3 && snap | diff -q - $T/before >/dev/null"
check "deploy: copied, every file matches live, start.html links the release" "${D[*]} --no-release-check >$T/o4 2>&1 && grep -q '^live ' $T/o4"
check "deploy left the pipeline's data/ alone" "docker exec $C cat /var/www/veraldar/data/keep.csv | grep -qx pipeline"
check "the backup is outside the web root" "docker exec $C sh -c 'ls /home/debian/site-backups/*/old.tar' >/dev/null && ! docker exec $C sh -c 'ls -d /var/www/veraldar/site-backups /var/www/veraldar/*.bak*' >/dev/null 2>&1"
check "a second deploy changes nothing" "${D[*]} --no-release-check >$T/o5 2>&1 && grep -q 'already has these files' $T/o5"
check "undo: the web root is byte-identical to before" "${D[*]} --undo >$T/o6 2>&1 && snap | diff -q - $T/before >/dev/null"
# a live check that fails (the address serves something else) must put everything back by itself
check "a failed live check undoes by itself" "! scripts/site-deploy.sh --host sitetest --url http://127.0.0.1:$HP/nothing-here --no-release-check >$T/o7 2>&1 && grep -q 'putting the old files back' $T/o7 && snap | diff -q - $T/before >/dev/null"

for i in 2 4 6 7; do echo "--- output $i"; sed 's/^/    /' "$T/o$i" | tail -4; done
echo "$ok passed, $fail failed"
rm -rf "$T"
[ $fail = 0 ]
