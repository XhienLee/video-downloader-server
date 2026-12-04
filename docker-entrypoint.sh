#!/bin/sh
# Extractors break often. Updating yt-dlp on every start keeps you current; restart the container to update.
if [ "${STASHD_AUTO_UPDATE:-1}" = "1" ]; then
  pip install --no-cache-dir -U "yt-dlp[default]" >/dev/null 2>&1 || echo "yt-dlp update skipped (offline?)"
fi
exec "$@"
