#!/usr/bin/env bash
# Starts containers and waits until they are ready. On CI runners SQL Server sometimes crashes in its
# first seconds, so this tries three times.
cd "$(dirname "$0")/.."
for attempt in 1 2 3; do
  docker compose up -d --build --wait "$@" && exit 0
  echo "Attempt $attempt failed." >&2
done
docker compose logs --tail 60
exit 1
