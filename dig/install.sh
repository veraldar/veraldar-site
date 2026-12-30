#!/usr/bin/env bash
# install.sh — put the digger on the VPS (its container and timer), or the nightly agent on this machine.
#   dig/install.sh vps [HOST]     build the image there, make its two folders, start the timer (safe to repeat)
#   dig/install.sh home           the nightly agent, as a user timer
#   dig/install.sh off [HOST]     stop both timers; everything kept stays where it is
set -euo pipefail
cd "$(dirname "$0")"
H=${2:-veraldar}
case ${1:-} in
vps)
  python3 -B tests/test_dig.py >/dev/null
  tar -cf - Dockerfile dig.py topics.json veraldar-dig.service veraldar-dig.timer | ssh "$H" 'set -e
    d=$(mktemp -d); tar -xf - -C "$d"; cd "$d"
    sudo docker build -q -t veraldar-dig:latest . >/dev/null
    sudo docker network inspect veraldar-dig >/dev/null 2>&1 || sudo docker network create --opt com.docker.network.bridge.enable_icc=false veraldar-dig >/dev/null
    sudo install -d -o 4310 -g 4310 -m 755 /srv/veraldar-dig /srv/veraldar-dig/store /var/www/veraldar/hidden
    sudo install -d -o 4310 -g "$(id -g)" -m 775 /srv/veraldar-dig/store/inbox      # the agent drops its answer here
    sudo install -m 644 veraldar-dig.service veraldar-dig.timer /etc/systemd/system/
    sudo systemctl daemon-reload; sudo systemctl enable --now veraldar-dig.timer >/dev/null 2>&1
    rm -rf "$d"; sudo docker image prune -f --filter label=app=veraldar-dig >/dev/null; systemctl list-timers veraldar-dig.timer --no-pager | head -2' ;;
home)
  install -d ~/.local/share/veraldar-dig ~/.config/systemd/user
  install -m 755 agent.py ~/.local/share/veraldar-dig/agent.py
  install -m 644 dig-agent.service dig-agent.timer ~/.config/systemd/user/
  systemctl --user daemon-reload; systemctl --user enable --now dig-agent.timer
  systemctl --user list-timers dig-agent.timer --no-pager | head -2 ;;
off) systemctl --user disable --now dig-agent.timer || true; ssh "$H" sudo systemctl disable --now veraldar-dig.timer ;;
*) sed -n 2,5p "$0"; exit 64 ;;
esac
