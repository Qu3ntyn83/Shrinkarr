#!/usr/bin/env bash
# Shrinkarr auf D-Dock-03 einrichten oder aktualisieren. Aufruf im entpackten Projektordner: sudo bash deploy/setup-d-dock-03.sh
set -euo pipefail

APP_DIR=/opt/shrinkarr
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT_DEFAULT=8586

[[ $EUID -eq 0 ]] || { echo "Bitte mit sudo starten."; exit 1; }
command -v docker >/dev/null || { echo "Docker fehlt."; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "Docker-Compose-Plugin fehlt."; exit 1; }
[[ -f "$SRC_DIR/Dockerfile" && -d "$SRC_DIR/app" ]] || { echo "Projektdateien nicht gefunden in $SRC_DIR."; exit 1; }

mkdir -p "$APP_DIR/data"
if [[ "$SRC_DIR" != "$APP_DIR" ]]; then
  # Code ersetzen, data/ und .env bleiben unberührt
  rm -rf "$APP_DIR/app"
  cp -r "$SRC_DIR/app" "$SRC_DIR/Dockerfile" "$SRC_DIR/docker-compose.yml" "$SRC_DIR/requirements.txt" \
        "$SRC_DIR/.env.example" "$SRC_DIR/.dockerignore" "$APP_DIR/"
fi
cd "$APP_DIR"
[[ -f .env ]] || { cp .env.example .env; chmod 600 .env; echo ".env angelegt."; }

PORT="$(grep -E '^PORT=' .env | cut -d= -f2)"; PORT="${PORT:-$PORT_DEFAULT}"
PUID="$(grep -E '^PUID=' .env | cut -d= -f2)"; PGID="$(grep -E '^PGID=' .env | cut -d= -f2)"
chown -R "${PUID:-1000}:${PGID:-1000}" "$APP_DIR/data"

if ! docker ps --format '{{.Names}}' | grep -qx shrinkarr; then
  if ss -ltn "( sport = :$PORT )" | grep -q LISTEN; then
    echo "Port $PORT ist belegt. In $APP_DIR/.env einen freien PORT eintragen und erneut starten."; exit 1
  fi
fi

docker compose build
docker compose up -d

echo -n "Warte auf Shrinkarr"
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    echo; echo "Läuft: http://$(hostname -I | awk '{print $1}'):$PORT"; exit 0
  fi
  echo -n "."; sleep 2
done
echo; echo "Keine Antwort auf Port $PORT. Prüfen mit: docker logs --tail 50 shrinkarr"; exit 1
