# shellcheck shell=busybox
# Puts Keycloak's database back as in copy $COPY of $DIR (empty: the newest), in one transaction: all or
# nothing. What it replaces is kept as before-restore-<UTC time>.dump (the 3 newest); if that can't be saved it
# stops, unless $FORCE is set. PG* env: the database.
set -euo pipefail
umask 077
# A new pod's traffic is refused until the policy controller has seen it.
for _ in $(seq 1 30); do pg_isready -q && break; sleep 2; done
[ -n "$COPY" ] || COPY="$(cd "$DIR" && printf '%s\n' keycloak-*.dump | sort | tail -n 1)"
case "$COPY" in */*) echo "COPY is a file name in $DIR"; exit 1 ;; esac
[ -s "$DIR/$COPY" ] || { echo "no copy '$COPY'; there are:"; ls -1 "$DIR"; exit 1; }
others="$(psql -XAtc "select count(*) from pg_stat_activity where datname = current_database() and pid <> pg_backend_pid() and backend_type = 'client backend'")"
[ "$others" = 0 ] || { echo "Keycloak is still connected ($others): scale it to 0 first"; exit 1; }
sql="$DIR/.restore.sql"
trap 'rm -f "$sql" "$DIR/.before"' EXIT
{
  # A newer Keycloak's tables go too. The schema is made as initdb makes it, so the next copy looks the same.
  echo 'DROP SCHEMA public CASCADE; CREATE SCHEMA public AUTHORIZATION pg_database_owner; GRANT USAGE ON SCHEMA public TO PUBLIC;'
  pg_restore --no-owner -f - "$DIR/$COPY"
} >"$sql"
if ! pg_dump -Fc -f "$DIR/.before"; then
  rm -f "$DIR/.before"
  [ -n "${FORCE:-}" ] || { echo "the database as it is can't be saved: stopped (FORCE=1 goes on without)"; exit 1; }
fi
# terse, here and in the server's log: an error's details would show the row, tokens included.
PGOPTIONS='-c client_min_messages=warning -c log_error_verbosity=terse -c log_min_error_statement=panic' \
  psql -Xq -v ON_ERROR_STOP=1 -v VERBOSITY=terse --single-transaction -f "$sql" >/dev/null
if [ -f "$DIR/.before" ]; then
  mv "$DIR/.before" "$DIR/before-restore-$(date -u +%Y%m%dT%H%M%SZ).dump"
  printf '%s\n' "$DIR"/before-restore-*.dump | sort -r | tail -n +4 | xargs -r rm -f --
fi
echo "restored $COPY"
