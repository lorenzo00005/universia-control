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
fallos=0            # chequeos seguidos en que el link de Tailscale no respondió
ultimo_reinicio=0   # epoch del último reinicio automático de tailscale
while true; do
  crm=$(ts_name tailscale-panel)
  land=$(ts_name tailscale)
  url=""              # link fijo de Tailscale (el que vigila el watchdog de abajo)
  if [ -z "$land" ]; then
    land=$("${COMPOSE[@]}" logs --no-color cloudflared 2>/dev/null | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | tail -1)
  else
    land="https://$land"
    url="$land"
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

  # Tras un reinicio de la máquina, a veces el Funnel queda "prendido" pero no le llega
  # tráfico (el TLS se cuelga). Si el link fijo no responde 3 veces seguidas (~1 min) y
  # hay internet, se reinicia solo el contenedor de tailscale (como mucho cada 5 min).
  if [ -n "$url" ]; then
    if curl -s -m 15 -o /dev/null "$url"; then
      fallos=0
    elif curl -s -m 10 -o /dev/null https://controlplane.tailscale.com; then
      fallos=$((fallos + 1))
      ahora=$(date +%s)
      if [ "$fallos" -ge 3 ] && [ $((ahora - ultimo_reinicio)) -ge 300 ]; then
        echo "El link $url no responde; reiniciando tailscale"
        "${COMPOSE[@]}" restart tailscale
        ultimo_reinicio=$ahora
        fallos=0
      fi
    fi
  fi
  sleep 20
done
