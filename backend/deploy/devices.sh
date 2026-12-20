#!/usr/bin/env bash
# Run as root over SSH. Run the admin tool inside systemd's mount namespace
# and as its DynamicUser, including when the state directory is ID-mapped.
set -euo pipefail
umask 077
cd /opt/jp-reader/current/backend
pid=$(systemctl show --property=MainPID --value jp-reader.service)
[[ $EUID = 0 && $pid -gt 1 ]] || { echo 'Run as root while the reader is running' >&2; exit 1; }
uid=$(awk '/^Uid:/ { print $2 }' "/proc/$pid/status")
gid=$(awk '/^Gid:/ { print $2 }' "/proc/$pid/status")
[[ $uid -gt 0 && $gid -gt 0 ]]
exec nsenter --target "$pid" --mount -- \
  setpriv --reuid="$uid" --regid="$gid" --clear-groups --no-new-privs \
  env -i READER_DEVICE_DB=/var/lib/jp-reader/devices.sqlite \
  /opt/jp-reader/node/bin/node /opt/jp-reader/current/backend/admin/devices.js "$@"
