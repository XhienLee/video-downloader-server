#!/bin/sh
set -e
# Start as root only long enough to make /data writable, then run everything as the unprivileged user.
if [ "$(id -u)" = "0" ]; then
  mkdir -p "${STASHD_DATA:-/data}"
  [ "$(stat -c %u "${STASHD_DATA:-/data}")" = "10001" ] || chown -R 10001:10001 "${STASHD_DATA:-/data}"
  exec setpriv --reuid=10001 --regid=10001 --init-groups env HOME=/home/stashd "$0" "$@"
fi
# Extractors break often. Updating yt-dlp on every start keeps you current; restart the container to update.
# --user puts the newer copy in the user's own folder, which Python looks at before the installed one.
if [ "${STASHD_AUTO_UPDATE:-1}" = "1" ]; then
  pip install --no-cache-dir --user -U "yt-dlp[default]" >/dev/null 2>&1 || echo "yt-dlp update skipped (offline?)"
fi
exec "$@"
