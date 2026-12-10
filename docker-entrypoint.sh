#!/bin/sh
set -e
DATA="${STASHD_DATA:-/data}"
# The container runs as user 10001, never root, so the data folder must be writable by that user.
# Docker Desktop (Windows, Mac) and named volumes handle this by themselves. A host folder on Linux needs one command.
if [ ! -w "$DATA" ]; then
  echo "ERROR: $DATA is not writable by user $(id -u). On the host run:  sudo chown -R 10001:10001 ./data" >&2
  exit 1
fi
# Extractors break often. Updating yt-dlp on every start keeps you current; restart the container to update.
# --user puts the newer copy in the user's own folder, which Python looks at before the installed one.
if [ "${STASHD_AUTO_UPDATE:-1}" = "1" ]; then
  pip install --no-cache-dir --user -U "yt-dlp[default]" >/dev/null 2>&1 || echo "yt-dlp update skipped (offline?)"
fi
exec "$@"
