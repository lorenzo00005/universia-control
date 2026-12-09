#!/usr/bin/env bash
# Levanta Universia Control con el túnel y mantiene actualizado el link público.
# El link se guarda en URL-ACTUAL.txt y se muestra en la pantalla de login de la consola.
set -u
cd "$(dirname "$0")/.."
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.usb.yml)

until docker info >/dev/null 2>&1; do sleep 3; done
"${COMPOSE[@]}" up -d --build

last=""
fallos=0            # chequeos seguidos en que el link de Tailscale no respondió
ultimo_reinicio=0   # epoch del último reinicio automático de tailscale
while true; do
  # Primero el link fijo de Tailscale Funnel; si no está logueado, el temporal de Cloudflare.
  ts=$("${COMPOSE[@]}" exec -T tailscale tailscale status --json 2>/dev/null \
       | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d["Self"]["DNSName"].rstrip(".") if d.get("BackendState")=="Running" else "")' 2>/dev/null)
  if [ -n "$ts" ]; then
    url="https://$ts"
  else
    url=$("${COMPOSE[@]}" logs --no-color cloudflared 2>/dev/null | grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' | tail -1)
  fi
  if [ -n "$url" ] && [ "$url" != "$last" ]; then
    last="$url"
    echo "$url" > URL-ACTUAL.txt
    mkdir -p /etc/issue.d
    printf '\n  Universia Control  ->  %s\n  (panel local: http://localhost:5173)\n\n' "$url" > /etc/issue.d/universia.issue
    echo "Universia Control disponible en: $url"
  fi

  # Tras un reinicio de la máquina, a veces el Funnel queda "prendido" pero no le llega
  # tráfico (el TLS se cuelga). Si el link fijo no responde 3 veces seguidas (~1 min) y
  # hay internet, se reinicia solo el contenedor de tailscale (como mucho cada 5 min).
  if [ -n "$ts" ]; then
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
