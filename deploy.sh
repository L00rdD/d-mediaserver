#!/usr/bin/env bash
# Builds a project's image on the Mac and ships it to the Pi, so the Pi never compiles.
# Both are ARM64, so Colima's image runs as is on the Pi: a Rust build takes a minute or
# two here against twenty on the Pi, which stays free for its services meanwhile.
#
#   ./deploy.sh dressrosa|mandrake|draupnir|bifrost|ohara|kirby
#
# The image goes over ssh (docker save | docker load), then the Pi restarts the
# container from it without building (compose up --no-build). Only the image travels:
# the Pi keeps its own compose file, .env, state and data.
set -euo pipefail

PI=${PI:-dpi.local}
HERE=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)

case "${1:-}" in
  dressrosa | mandrake | draupnir)
    src=~/personal/$1 files=(docker-compose.yml) service=$1 dir=$1 ;;
  bifrost)
    src=~/personal/bifrost files=(docker-compose.yml) service=hub dir=bifrost ;;
  ohara)
    src=$HERE files=(docker-compose.ohara.yml) service=ohara dir=mediaserver ;;
  kirby)
    export KIRBY_BUILD=~/personal/kirby
    src=$HERE files=(docker-compose.games.yml) service=kirby dir=mediaserver ;;
  *)
    echo "usage: $0 dressrosa|mandrake|draupnir|bifrost|ohara|kirby" >&2
    exit 2 ;;
esac

colima status >/dev/null 2>&1 || colima start

compose=(docker compose --project-directory "$src")
for f in "${files[@]}"; do compose+=(-f "$src/$f"); done

# The service's own image (config --images would add those of its dependencies),
# named as compose names it when the file does not: <project>-<service>.
image=$("${compose[@]}" config --format json | python3 -I -c '
import json, sys
c, s = json.load(sys.stdin), sys.argv[1]
print(c["services"][s].get("image") or c["name"] + "-" + s)' "$service")
echo "== build $image on the Mac"
"${compose[@]}" build "$service"

echo "== send it to $PI"
docker save "$image" | gzip -1 | ssh "$PI" 'gunzip | docker load'

echo "== restart $service on $PI"
ssh "$PI" "cd ~/$dir && docker compose up -d --no-build $service && docker image prune -f >/dev/null"
