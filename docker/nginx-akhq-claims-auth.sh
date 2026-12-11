#!/bin/sh
# /docker-entrypoint.d/40-akhq-claims-auth.sh  (mounted read-only by compose)
#
# AKHQ 0.25.0 cannot send the Authorization header on its claims call (akhq.security.rest.headers is ignored),
# so nginx adds it itself on the :8081 listener, which accepts only AKHQ's fixed address 10.250.77.3.
# The token is read from the Docker secret at container start and written to a tmpfs include
# (/etc/nginx/dynamic, RAM only), so it never sits in nginx.conf, an image layer or a bind-mounted file.
# After rotating the secret: docker compose up -d --force-recreate nginx   (it is read only here).
set -eu
SRC=/run/secrets/akhq_claims_token
DST=/etc/nginx/dynamic/akhq-claims-auth.conf
[ -r "$SRC" ] || { echo "akhq-claims-auth: $SRC is not readable (mode 600 owned by another user?)" >&2; exit 1; }
tok=$(tr -d '\r\n' < "$SRC")
case "$tok" in
  ""|*[!A-Za-z0-9._~+=-]*) echo "akhq-claims-auth: token is empty or contains characters that are unsafe in an nginx string" >&2; exit 1 ;;
esac
[ "${#tok}" -ge 16 ] || { echo "akhq-claims-auth: token shorter than 16 characters" >&2; exit 1; }
mkdir -p /etc/nginx/dynamic
umask 077
printf 'proxy_set_header Authorization "Bearer %s";\n' "$tok" > "$DST.tmp"
mv -f "$DST.tmp" "$DST"
echo "akhq-claims-auth: wrote $DST"
