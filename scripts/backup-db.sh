#!/usr/bin/env bash
# Respaldo de Postgres (formato custom) -> backups/rcm-AAAAMMDD-HHMM.dump
# Conserva solo los últimos 14. Pensado para correr desde cron cada 6 horas.
set -euo pipefail
umask 077

cd "$(dirname "$0")/.."
DIR="$PWD/backups"
KEEP=14
mkdir -p "$DIR"

ts=$(date +%Y%m%d-%H%M)
out="$DIR/rcm-$ts.dump"
tmp="$out.partial"

# Usa las variables del propio contenedor: no lee ni expone claves.
if docker compose -f docker-compose.yml -f docker-compose.usb.yml exec -T postgres \
     sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$tmp" && [ -s "$tmp" ]; then
  mv "$tmp" "$out"
  echo "$(date '+%F %T') OK $out ($(stat -c %s "$out") bytes)"
else
  rm -f "$tmp"
  echo "$(date '+%F %T') ERROR: pg_dump falló" >&2
  exit 1
fi

# Rotación: deja solo los $KEEP más nuevos
ls -1t "$DIR"/rcm-*.dump 2>/dev/null | tail -n +$((KEEP + 1)) | while read -r f; do
  rm -f -- "$f"
  echo "$(date '+%F %T') rotado: $f"
done
