#!/usr/bin/env bash
# Levanta Universia Control con los túneles y mantiene actualizados los dos links:
#   CRM       (tu equipo)  -> nodo "crm" de Tailscale (privado por defecto)
#   LANDINGS  (público)    -> nodo "universia" de Tailscale Funnel; si no está logueado, el temporal de Cloudflare
# Se guardan en URL-ACTUAL.txt y se muestran en la pantalla de login de la consola.
set -u
cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.usb.yml)
[ -f docker-compose.links.yml ] && COMPOSE+=(-f docker-compose.links.yml)   # links propios por landing (usb/landing-link.sh)

until docker info >/dev/null 2>&1; do sleep 3; done
"${COMPOSE[@]}" up -d --build

ts_name() {  # $1 = servicio de tailscale -> nombre DNS si está conectado
  "${COMPOSE[@]}" exec -T "$1" tailscale status --json 2>/dev/null \
    | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["Self"]["DNSName"].rstrip(".") if d.get("BackendState")=="Running" else "")' 2>/dev/null
}

last=""
while true; do
  crm=$(ts_name tailscale-panel)
  land=$(ts_name tailscale)
  if [ -z "$land" ]; then
    land=$("${COMPOSE[@]}" logs --no-color cloudflared 2>/dev/null | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | tail -1)
  else
    land="https://$land"
  fi
  [ -n "$crm" ] && crm="https://$crm" || crm="http://localhost:5173"
  now="$crm|$land"
  if [ "$now" != "$last" ]; then
    last="$now"
    printf 'CRM: %s\nLANDINGS: %s\n' "$crm" "$land" > URL-ACTUAL.txt
    mkdir -p /etc/issue.d
    printf '\n  Universia Control\n    CRM       ->  %s\n    Landings  ->  %s\n    (panel local: http://localhost:5173)\n\n' "$crm" "$land" > /etc/issue.d/universia.issue
    echo "CRM: $crm"
    echo "Landings: $land"
  fi
  sleep 20
done
