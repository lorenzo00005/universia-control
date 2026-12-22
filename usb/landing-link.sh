#!/usr/bin/env bash
# NOTA: con el servicio landing-links (docker-compose.usb.yml) el CRM crea estos links solo; este script
# queda para uso manual. No crear a mano un nombre que ya maneje el servicio.
# Un link propio y público por landing SIN comprar dominio (Tailscale Funnel): cada nombre es un nodo
# de Tailscale con su dirección  https://<nombre>.<tu-red>.ts.net  que solo muestra esa landing.
#
#   usb/landing-link.sh add peluche     -> crea el nodo y te muestra el link de inicio de sesión
#   usb/landing-link.sh list            -> nombres creados
#   usb/landing-link.sh remove peluche  -> apaga y quita el nodo
#
# Después, en el CRM: Landings -> la landing -> General -> "Link propio" = peluche.<tu-red>.ts.net
# (Con un dominio propio y DNS comodín esto no hace falta: ver LANDING_BASE_DOMAIN en el README.)
set -euo pipefail
cd "$(dirname "$0")/.."
LIST=deploy/landing-links.txt          # nombres, uno por línea (local, no se sube al repo)
OUT=docker-compose.links.yml           # generado (local, no se sube al repo)
BASE=(docker compose -f docker-compose.yml -f docker-compose.usb.yml)
touch "$LIST"

generate() {
  local n   # el while read de abajo no debe pisar el nombre que se está agregando o quitando
  {
    echo "# GENERADO por usb/landing-link.sh — no editar a mano."
    echo "services:"
    while read -r n; do
      [ -z "$n" ] && continue
      cat <<YAML
  ts-$n:
    image: tailscale/tailscale:v1.90.6
    hostname: $n
    restart: unless-stopped
    environment:
      TS_HOSTNAME: $n
      TS_STATE_DIR: /var/lib/tailscale
      TS_SERVE_CONFIG: /config/serve.json
      TS_USERSPACE: "true"
      TS_AUTH_ONCE: "true"
    volumes:
      - ts_${n//-/_}_state:/var/lib/tailscale
      # Solo el nginx de landings (8080): en este link no existen el login ni el panel
      - ./deploy/tailscale-serve-landing.json:/config/serve.json:ro
    depends_on:
      - frontend
YAML
    done < "$LIST"
    echo "volumes:"
    while read -r n; do [ -z "$n" ] || echo "  ts_${n//-/_}_state:"; done < "$LIST"
  } > "$OUT"
}

valid() { [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?$ ]] || { echo "Nombre inválido: usá minúsculas, números y guiones (ej: peluche)"; exit 1; }; }

case "${1:-}" in
  add)
    n="${2:-}"; valid "$n"
    grep -qx "$n" "$LIST" || echo "$n" >> "$LIST"
    generate
    "${BASE[@]}" -f "$OUT" up -d "ts-$n"
    echo
    echo "Si es la primera vez, abrí el link de inicio de sesión de Tailscale que aparece acá y aprobalo:"
    sleep 6
    "${BASE[@]}" -f "$OUT" logs --no-color "ts-$n" 2>&1 | grep -o 'https://login.tailscale.com/[^ ]*' | tail -1 || true
    echo "Cuando esté conectado, el link va a ser: https://$n.<tu-red>.ts.net   (ver: ${BASE[*]} -f $OUT exec ts-$n tailscale status)"
    ;;
  list) cat "$LIST" ;;
  remove)
    n="${2:-}"; valid "$n"
    "${BASE[@]}" -f "$OUT" rm -sf "ts-$n" 2>/dev/null || true
    grep -vx "$n" "$LIST" > "$LIST.tmp" || true; mv "$LIST.tmp" "$LIST"
    generate
    echo "Nodo $n quitado. Borralo también desde la consola de Tailscale (Machines) para liberar el nombre."
    ;;
  *) echo "Uso: usb/landing-link.sh add|list|remove <nombre>"; exit 1 ;;
esac
