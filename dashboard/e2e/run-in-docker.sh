#!/bin/sh
# Runs the browser tests the way CI does: Playwright's image, with Postgres, Redis, the API and the
# dashboard's production build. Run from the repo root (task e2e). Extra arguments go to Playwright,
# e.g. --update-snapshots.
set -eu
net=fe-e2e-$$
uvdir=$(mktemp -d)
cleanup() { docker rm -f "$net-pg" "$net-redis" >/dev/null 2>&1 || true; docker network rm "$net" >/dev/null 2>&1 || true; rm -rf "$uvdir"; }
trap cleanup EXIT
docker network create "$net" >/dev/null
docker run -d --name "$net-pg" --network "$net" -e POSTGRES_USER=fantasy -e POSTGRES_PASSWORD=changeme -e POSTGRES_DB=fantasy_edge_test postgres:16-alpine >/dev/null
docker run -d --name "$net-redis" --network "$net" redis:7-alpine >/dev/null
# uv's own image has no shell, so copy its binary out for the Playwright container
cid=$(docker create ghcr.io/astral-sh/uv:0.13.1) && docker cp -q "$cid:/uv" "$uvdir/uv" && docker rm "$cid" >/dev/null
docker run --rm --ipc=host --network "$net" -v "$PWD:/work" -v /work/.venv -v /work/dashboard/node_modules -v /work/dashboard/.next \
  -v "$uvdir/uv:/usr/local/bin/uv:ro" -w /work \
  -e POSTGRES_USER=fantasy -e POSTGRES_PASSWORD=changeme -e POSTGRES_HOST="$net-pg" -e POSTGRES_PORT=5432 \
  -e POSTGRES_DB=fantasy_edge_test -e REDIS_URL="redis://$net-redis:6379/0" \
  mcr.microsoft.com/playwright:v1.66.1-noble sh -c '
    uv venv -q --python 3.12 .venv && uv pip install -q --python .venv -e . && .venv/bin/alembic upgrade head >/dev/null &&
    cd dashboard && npm ci --silent && npx playwright test "$@"; s=$?
    chown -R '"$(id -u):$(id -g)"' e2e test-results playwright-report 2>/dev/null; exit $s' sh "$@"
