# shellcheck shell=busybox
# One consistent copy of Keycloak's database in $DIR, then only the $KEEP newest stay. A failed run
# changes nothing but its own unfinished file. PG* env: the database.
set -euo pipefail
umask 077 # password hashes and linked GitHub tokens: only this user reads them
# A new pod's traffic is refused until the policy controller has seen it.
for _ in $(seq 1 30); do pg_isready -q && break; sleep 2; done
mkdir -p "$DIR"
new="$DIR/.unfinished"
pg_dump -Fc -f "$new"
# Readable to its end, and holding the users.
pg_restore -f - "$new" | grep -c '^COPY public.user_entity ' >/dev/null
sync "$new"
copy="keycloak-$(date -u +%Y%m%dT%H%M%SZ).dump"
mv "$new" "$DIR/$copy"
printf '%s\n' "$DIR"/keycloak-*.dump | sort -r | tail -n "+$((KEEP + 1))" | xargs -r rm -f --
echo "saved $copy; $(printf '%s\n' "$DIR"/keycloak-*.dump | wc -l) copies kept"
