#!/usr/bin/env bash
# Run on the VPS from /opt/jp-reader/releases/<id>/backend/deploy/.
set -euo pipefail
umask 022
base=/opt/jp-reader
service=jp-reader.service
unit=/etc/systemd/system/$service
envfile=/etc/jp-reader.env
origin=https://jp-ebook-reader.pages.dev
release=$(cd "$(dirname "$0")/../.." && pwd -P)
fail() { printf '%s\n' "$*" >&2; exit 1; }

[[ $EUID = 0 && $(uname -s) = Linux ]] || fail "Run as root on the Linux VPS"
[[ $(dirname "$release") = "$base/releases" && -O $release ]] || fail "Unexpected release directory or owner"
[[ -f $envfile && ! -L $envfile && $(stat -c '%u:%a' "$envfile") = 0:600 ]] || fail "Expected root-owned $envfile with mode 0600"
grep -Eq '^OPENROUTER_API_KEY=[^[:space:]]+$' "$envfile" || fail "Missing OpenRouter key"
grep -Fxq "ALLOWED_ORIGINS=$origin" "$envfile" || fail "Set ALLOWED_ORIGINS to $origin"
if grep -Eq '^[[:space:]]*(HOST|PORT|NODE_ENV|EXPLAIN_PROVIDER)[[:space:]]*=' "$envfile"; then
    fail "Leave HOST, PORT, NODE_ENV and EXPLAIN_PROVIDER in the service unit"
fi
[[ -x $base/node/bin/node && -f $release/backend/deploy/$service ]] || fail "Missing Node runtime or unit"
"$base/node/bin/node" --check "$release/backend/src/server.js"

exec 9>"$base/.deploy.lock"
flock -n 9 || fail "Another reader rollout is running"
previous=
if [[ -L $base/current ]]; then
    previous=$(readlink -e "$base/current") || fail "Broken current release symlink"
    [[ $(dirname "$previous") = "$base/releases" && -O $previous ]] || fail "Unexpected previous release"
else
    [[ ! -e $base/current && ! -e $unit && ! -L $unit ]] || fail "Existing reader installation needs review"
    listeners=$(ss -H -lnt 'sport = :18129')
    [[ -z $listeners ]] || fail "TCP port 18129 is already in use"
fi

check_reader() {
    local url=http://127.0.0.1:18129 headers
    curl --noproxy '*' -fsS --max-time 2 "$url/health" >/dev/null 2>&1 || return 1
    [[ $(ss -H -lnt 'sport = :18129' | awk '{print $4}') = 127.0.0.1:18129 ]] || return 1
    headers=$(curl --noproxy '*' -fsS --max-time 2 -D - -o /dev/null -X OPTIONS \
        -H "Origin: $origin" -H 'Access-Control-Request-Method: POST' \
    -H 'Access-Control-Request-Headers: content-type, authorization' "$url/api/explain") || return 1
    tr -d '\r' <<<"$headers" | grep -Fxiq "Access-Control-Allow-Origin: $origin" || return 1
    if [[ -f "$base/current/backend/src/devices.js" ]]; then
        grep -Eiq '^Access-Control-Allow-Headers: .*Authorization' <<<"$headers" || return 1
        [[ $(curl --noproxy '*' -sS --max-time 2 -o /dev/null -w '%{http_code}' -X POST \
            -H "Origin: $origin" "$url/api/explain") = 401 ]] || return 1
    fi
    return 0
}

activate() {
    local target=$1
    ln -sfn "$target" "$base/next" || return 1
    mv -Tf "$base/next" "$base/current" || return 1
    install -m 0644 "$target/backend/deploy/$service" "$unit" || return 1
    systemctl daemon-reload || return 1
    systemctl reset-failed "$service" 2>/dev/null || true
    systemctl restart "$service" || return 1
    for _ in {1..15}; do
        if systemctl is-active --quiet "$service" && check_reader; then
            return 0
        fi
        sleep 1
    done
    return 1
}

if activate "$release" && systemctl enable "$service"; then
    printf 'Active release %s\nPrevious release %s\n' "$release" "${previous:-none}"
    exit 0
fi
systemctl stop "$service" || true
if [[ -n $previous && $previous != "$release" ]]; then
    activate "$previous" || fail "Rollback failed. Inspect journalctl -u $service"
    printf 'Restored %s\n' "$previous" >&2
elif [[ -z $previous ]]; then
    # Leave a failed first install ready for a corrected release.
    systemctl disable "$service" 2>/dev/null || true
    rm -f "$base/current" "$unit"
    systemctl daemon-reload
fi
fail "Reader release failed. Inspect journalctl -u $service"
