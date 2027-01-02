#!/usr/bin/env bash
# Installs the always-on service, or updates it after a change to the code, the config files or .env. Safe to run again.
# The program goes to /opt/workout-planner, which it cannot change itself, its data to /var/lib/workout-planner,
# and it runs under an account of its own that can reach neither home folders nor Docker.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."
app=/opt/workout-planner data=/var/lib/workout-planner who=workout-planner
if [ ! -x .venv/bin/pip ]; then
    python3 -m venv --without-pip .venv
    python3 -m pip --python .venv/bin/python install -q pip
    .venv/bin/python -m pip install -q -e '.[web]'
fi
.venv/bin/python -m workout_planner.service --init

id "$who" >/dev/null 2>&1 || sudo useradd --system --no-create-home --home-dir "$data" --shell /usr/sbin/nologin "$who"
sudo install -d -o root -g root -m 755 "$app"
sudo rm -rf "$app/workout_planner"
sudo cp -r --no-preserve=ownership workout_planner "$app/"
sudo find "$app/workout_planner" -name __pycache__ -prune -exec rm -rf {} +
sudo install -o root -g root -m 644 config.toml pyproject.toml "$app/"
sudo install -o root -g "$who" -m 640 .env "$app/.env"
if [ -e config.local.toml ]; then sudo install -o root -g "$who" -m 640 config.local.toml "$app/"; else sudo rm -f "$app/config.local.toml"; fi
sudo chmod -R u=rwX,go=rX "$app/workout_planner"

# The same package versions as here, where they were tested.
[ -x "$app/.venv/bin/python" ] || sudo python3 -m venv --without-pip "$app/.venv"
.venv/bin/python -m pip freeze --exclude-editable | sudo tee "$app/requirements.txt" >/dev/null
sudo -H python3 -m pip --python "$app/.venv/bin/python" install -q --disable-pip-version-check -r "$app/requirements.txt"

# First time: take over what an older version kept in ./data. The originals stay where they are.
if ! sudo test -e "$data/athletes.parquet" && [ -e data/athletes.parquet ]; then
    sudo systemctl stop workout-planner 2>/dev/null || true
    sudo install -d -o "$who" -g "$who" -m 700 "$data"
    sudo cp -a data/. "$data/"
    old=$PWD/data
    sudo find "$data/tls/renewal" -name '*.conf' -exec sed -i "s|$old|$data|g; s|$PWD/.venv|$app/.venv|g" {} + 2>/dev/null || true
    sudo chown -R "$who:$who" "$data"
    sudo chmod -R go= "$data"
    echo "The planner's data moved to $data on $(date +%F). This copy is no longer used." > data/MOVED.txt
fi

sudo install -o root -g root -m 644 deploy/workout-planner.service deploy/workout-planner-firewall.service /etc/systemd/system/
# What faces the internet runs under accounts of its own, which may not connect to the home network.
if ! grep -q '^workout-planner-tunnel:' /etc/passwd; then
    sudo systemctl stop workout-planner-tunnel 2>/dev/null || true
    sudo useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin workout-planner-tunnel
fi
sudo install -o root -g root -m 644 deploy/workout-planner.nft /etc/workout-planner.nft
if [ -e /etc/cloudflared/workout-planner.yml ]; then
    sudo install -o root -g root -m 644 deploy/workout-planner-tunnel.service deploy/workout-planner-tunnel-update.{path,service} /etc/systemd/system/
    sudo install -o root -g root -m 644 deploy/apt-cloudflared /etc/apt/apt.conf.d/53workout-planner-cloudflared
fi
sudo systemctl daemon-reload
sudo systemctl enable -q workout-planner-firewall
sudo systemctl restart workout-planner-firewall
sudo systemctl enable -q workout-planner
sudo systemctl restart workout-planner
read -r port secure < <(.venv/bin/python -c "from workout_planner.config import load_config; w = load_config().web; print(w.port, w.https_port)")
# Let only the home network in. The rule is stored even while ufw is switched off.
lan=$(ip -4 route show dev "$(ip -4 route show default | awk '{print $5; exit}')" scope link | awk '$1 ~ /\// && $1 !~ /^169/ {print $1; exit}')
if command -v ufw >/dev/null && [ -n "$lan" ]; then
    for p in "$port" "$secure"; do sudo ufw allow from "$lan" to any port "$p" proto tcp comment 'workout planner' >/dev/null; done
fi
for _ in $(seq 30); do curl -fsS "localhost:$port/healthz" >/dev/null 2>&1 && break; sleep 1; done
curl -fsS "localhost:$port/healthz" >/dev/null
if [ -e /etc/cloudflared/workout-planner.yml ] && systemctl is-enabled -q workout-planner-tunnel; then
    sudo systemctl enable -q --now workout-planner-tunnel-update.path
    sudo systemctl restart workout-planner-tunnel
fi
echo "Running at http://$(hostname -I | awk '{print $1}'):$port"
