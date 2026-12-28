#!/bin/sh
set -eu
umask 077

if ! printf '%s\n' "$MCP_SITE_ORIGIN" | grep -Eq '^https://[a-z0-9][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$' ||
   [ "$(printf '%s' "$MCP_SITE_ORIGIN" | wc -l)" -ne 0 ]; then
    printf '%s\n' 'MCP_SITE_ORIGIN должен быть каноническим HTTPS origin без пути и порта' >&2
    exit 1
fi

MCP_INGRESS_TOKEN=$(cat /run/secrets/mcp_ingress_token)
if [ "${#MCP_INGRESS_TOKEN}" -ne 64 ] ||
   ! printf '%s\n' "$MCP_INGRESS_TOKEN" | grep -Eq '^[0-9a-f]{64}$'; then
    printf '%s\n' 'Файл MCP ingress должен содержать 64 шестнадцатеричные цифры в нижнем регистре' >&2
    exit 1
fi
export MCP_INGRESS_TOKEN
envsubst '${MCP_SITE_ORIGIN} ${MCP_INGRESS_TOKEN}' </opt/mcp/nginx.conf.template >/tmp/nginx.conf
unset MCP_INGRESS_TOKEN
exec nginx -c /tmp/nginx.conf -g 'daemon off;'
