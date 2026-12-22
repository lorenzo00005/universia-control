#!/bin/sh
# Servicio "landing-links" (docker-compose.usb.yml): un link propio y público por landing, automático.
#
# Cada 10 segundos le pide al CRM la lista de landings y, por cada una, mantiene un nodo de Tailscale
# Funnel llamado como su ruta:  https://<ruta>.<tu-red>.ts.net  -> nginx de landings (frontend:8080),
# donde solo existe esa landing. Si la landing se borra (o se le cambia la ruta) el nodo se quita.
# Al CRM le devuelve el estado de cada nodo; si falta aprobarlo, el link de Tailscale aparece en el panel.
#
# Sin TS_AUTHKEY_LINKS cada nodo nuevo se aprueba una vez desde el panel. Con una clave reutilizable
# (Tailscale -> Settings -> Keys -> "Reusable" + "Pre-approved") se conectan solos.
set -u

API="${BACKEND_URL:-http://backend:8000}/internal/landing-links"
STATE=/var/lib/landing-links          # volumen: la sesión de cada nodo sobrevive a reinicios
RUN=/tmp/landing-links
SLUG_RE='^[a-z0-9]([a-z0-9-]{0,58}[a-z0-9])?$'
mkdir -p "$STATE" "$RUN"

if [ -z "${LANDING_LINKS_SECRET:-}" ]; then
  echo "landing-links: falta LANDING_LINKS_SECRET en .env; el servicio queda en espera."
  exec sleep infinity
fi

sock() { echo "$RUN/$1.sock"; }

running() {
  [ -f "$RUN/$1.pid" ] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null
}

mode() { cat "$RUN/$1.mode" 2>/dev/null; }

# Nodo sin aprobar: solo tailscaled + "tailscale up" esperando SIN límite de tiempo, así el link de
# aprobación que muestra el panel no cambia (containerboot corta a los 60 s y genera otro link).
start_login() {
  n="$1"; s="$(sock "$n")"
  mkdir -p "$STATE/$n"
  echo "landing-links: nodo $n esperando aprobación"
  (
    tailscaled --socket="$s" --statedir="$STATE/$n" --tun=userspace-networking --port=0 >> "$RUN/$n.log" 2>&1 &
    d=$!
    trap 'kill $d 2>/dev/null; exit 0' TERM INT
    i=0; while [ ! -S "$s" ] && [ $i -lt 30 ]; do sleep 1; i=$((i+1)); done
    tailscale --socket="$s" up --hostname="$n" --accept-dns=false \
      ${TS_AUTHKEY_LINKS:+--authkey="$TS_AUTHKEY_LINKS"} >> "$RUN/$n.log" 2>&1 &
    wait $d
  ) &
  echo $! > "$RUN/$n.pid"
  echo login > "$RUN/$n.mode"
}

# Nodo aprobado: containerboot (el mismo arranque que el nodo "universia") abre el Funnel.
start_boot() {
  n="$1"
  echo "landing-links: levantando nodo $n"
  env TS_HOSTNAME="$n" TS_STATE_DIR="$STATE/$n" TS_SOCKET="$(sock "$n")" TS_USERSPACE=true \
      TS_SERVE_CONFIG=/config/serve.json TS_AUTH_ONCE=true TS_AUTHKEY="${TS_AUTHKEY_LINKS:-}" \
      TS_TAILSCALED_EXTRA_ARGS="--port=0" \
      /usr/local/bin/containerboot >> "$RUN/$n.log" 2>&1 &
  echo $! > "$RUN/$n.pid"
  echo boot > "$RUN/$n.mode"
}

start_node() {
  if [ -f "$STATE/$1/.approved" ]; then start_boot "$1"; else start_login "$1"; fi
}

kill_node() {
  n="$1"
  if [ -f "$RUN/$n.pid" ]; then
    p=$(cat "$RUN/$n.pid"); kill "$p" 2>/dev/null || true
    i=0; while kill -0 "$p" 2>/dev/null && [ $i -lt 10 ]; do sleep 1; i=$((i+1)); done
  fi
  rm -f "$RUN/$n.pid" "$RUN/$n.mode" "$(sock "$n")"
}

stop_node() {
  n="$1"
  echo "landing-links: quitando nodo $n"
  tailscale --socket="$(sock "$n")" logout > /dev/null 2>&1 || true   # libera el nombre en Tailscale
  kill_node "$n"
  rm -rf "${STATE:?}/$n" "$RUN/$n.log"
}

# Pasa de "esperando aprobación" a "publicado", o vuelve atrás si el nodo se borró en Tailscale.
switch_mode() {
  n="$1"
  json=$(tailscale --socket="$(sock "$n")" status --json --peers=false 2>/dev/null) || return 0
  backend=$(echo "$json" | field BackendState)
  # NeedsLogin con link de aprobación = la sesión se perdió de verdad (no un instante del arranque)
  [ "$backend" = NeedsLogin ] && [ -z "$(echo "$json" | field AuthURL)" ] && backend=Starting
  case "$(mode "$n"):$backend" in
    login:Running)
      echo "landing-links: nodo $n aprobado"
      touch "$STATE/$n/.approved"; kill_node "$n"; start_boot "$n" ;;
    boot:Running)
      if tailscale --socket="$(sock "$n")" serve status 2>&1 | grep -q "No serve config"; then
        now=$(date +%s); last=$(cat "$RUN/$n.retry" 2>/dev/null || echo 0)
        if [ $((now - last)) -ge 120 ]; then
          echo "landing-links: nodo $n sin HTTPS/Funnel en Tailscale; se reintenta publicar"
          echo "$now" > "$RUN/$n.retry"; kill_node "$n"; start_boot "$n"
        fi
      fi ;;
    boot:NeedsLogin)
      echo "landing-links: nodo $n perdió la sesión; vuelve a esperar aprobación"
      rm -f "$STATE/$n/.approved"; kill_node "$n"; start_login "$n" ;;
  esac
}

field() {  # primer valor de "Campo": "valor" en el JSON de tailscale status
  sed -n "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/p" | head -1
}

report_line() {
  n="$1"
  json=$(tailscale --socket="$(sock "$n")" status --json --peers=false 2>/dev/null) || { echo "$n starting - -"; return; }
  backend=$(echo "$json" | field BackendState)
  auth=$(echo "$json" | field AuthURL)
  dns=$(echo "$json" | field DNSName)
  case "$backend" in
    Running)
      # Conectado pero sin publicar: la red de Tailscale no tiene HTTPS/Funnel (o se aprobó con otra cuenta)
      if tailscale --socket="$(sock "$n")" serve status 2>&1 | grep -q "No serve config"; then
        echo "$n needs_https ${dns:--} -"
      else
        echo "$n online ${dns:--} -"
      fi ;;
    NeedsLogin) if [ -n "$auth" ]; then echo "$n needs_login - $auth"; else echo "$n starting - -"; fi ;;
    NeedsMachineAuth) echo "$n needs_approval - -" ;;
    *) echo "$n starting - -" ;;
  esac
}

while true; do
  if list=$(wget -q -T 10 -O - --header "X-Agent-Secret: $LANDING_LINKS_SECRET" "$API") \
     && [ "$(echo "$list" | head -1)" = "ok" ]; then
    wanted=$(echo "$list" | tail -n +2 | grep -E "$SLUG_RE" || true)

    for n in $wanted; do
      if running "$n"; then switch_mode "$n"; else start_node "$n"; fi
    done

    # Nodos que ya no corresponden a ninguna landing (borrada o con otra ruta)
    for dir in "$STATE"/*/; do
      [ -d "$dir" ] || continue
      n=$(basename "$dir")
      echo "$wanted" | grep -qx "$n" || stop_node "$n"
    done

    report=""
    for n in $wanted; do report="$report$(report_line "$n")
"; done
    wget -q -T 10 -O /dev/null --header "X-Agent-Secret: $LANDING_LINKS_SECRET" \
         --header "Content-Type: text/plain" --post-data "$report" "$API/status" \
      || echo "landing-links: no se pudo informar el estado al CRM"
  else
    echo "landing-links: el CRM no respondió; se reintenta (no se toca ningún nodo)"
  fi

  for f in "$RUN"/*.log; do   # los registros de tailscaled crecen rápido: se recortan
    [ -f "$f" ] && [ "$(wc -c < "$f")" -gt 2000000 ] && : > "$f"   # se abre en modo "agregar": vaciarlo alcanza
  done
  sleep 10
done
