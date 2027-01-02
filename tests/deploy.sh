#!/usr/bin/env bash
# Tests the scripts in deploy/ with real containers: tests/deploy.sh DATA_FOLDER
# DATA_FOLDER holds a made-up wr_props.duckdb. Not for a machine that runs the app, because the
# test needs the same container name.
set -euo pipefail

source=$(cd -- "$(dirname -- "$0")/.." && pwd)
data=$(realpath -- "$1")
if docker container inspect wr-props >/dev/null 2>&1; then
    echo "there is already a container named wr-props" >&2
    exit 1
fi
work=$(mktemp -d)
cleanup() {
    docker rm --force wr-props >/dev/null 2>&1 || true
    docker network rm wr-props_default >/dev/null 2>&1 || true
    rm -rf -- "$work"
}
trap cleanup EXIT
export WR_PROPS_PORT=8099 WR_PROPS_SERVE_FLAGS=--no-schedule
url=http://127.0.0.1:$WR_PROPS_PORT

fail() { echo "FAILED: $*" >&2; exit 1; }
step() { echo; echo "### $*"; }
fails() { if "$@"; then fail "this should have failed: $*"; fi; }
running() {
    [[ $(docker inspect --format '{{.Config.Image}} {{.State.Health.Status}}' wr-props) == "wr-props:$1 healthy" ]] \
        || fail "$1 is not running"
    [[ $(cut -d' ' -f1 .release) == "$1" ]] || fail ".release does not name $1"
}
# sql QUERY: run it on the live database, with the app stopped for a moment.
sql() {
    docker stop wr-props >/dev/null
    docker run --rm --user "$(id -u):$(id -g)" --volume "$PWD/data:/data" --entrypoint python wr-props:v0.0.1 -c \
        'import duckdb, sys; print(duckdb.connect("/data/wr_props.duckdb").execute(sys.argv[1]).fetchall()[0][0])' "$1"
    docker start wr-props >/dev/null
}
add_line() {
    sql "INSERT INTO reception_lines VALUES (2024, 1, 'g$1', 'p', 4.5, 'test', now()::TIMESTAMP)" >/dev/null
}
has_lines() {
    local found
    found=$(sql "SELECT count(*) FROM reception_lines")
    [[ $found == "$1" ]] || fail "expected $1 lines, found $found"
}

git clone --quiet "$source" "$work/app"
cd "$work/app"
git config user.name test
git config user.email test@example.com
git tag v0.0.1
echo >>README.md
git commit --quiet --all --message "a new version"
git tag v0.0.2
sed -i 's/command: serve/command: serve --no-such-option/' deploy/compose.yaml
git commit --quiet --all --message "a broken version"
git tag v0.0.3
mkdir data models
cp -- "$data/wr_props.duckdb" data/

step "a release needs a password and a real tag"
fails deploy/release.sh v0.0.1
# The hash of "correct horse", weak so that it is fast.
echo "WR_PROPS_PASSWORD_HASH='$(docker run --rm --entrypoint python "${TEST_IMAGE:?an image of the app}" -c \
    'from argon2 import PasswordHasher as P; print(P(time_cost=1, memory_cost=8, parallelism=1).hash("correct horse"))')'" >.env
fails deploy/release.sh v9.9.9
[[ ! -e .release ]] || fail "something was released"

step "the first release"
deploy/release.sh v0.0.1
running v0.0.1
curl -fsS "$url/" | grep -q 'id="root"' || fail "the pages are missing"
[[ $(curl -s -o /dev/null -w '%{http_code}' "$url/api/status") == 401 ]] || fail "the API is open"
curl -fsS -c "$work/cookies" -H "Origin: $url" --json '{"password": "correct horse"}' "$url/api/login" >/dev/null
curl -fsS -b "$work/cookies" "$url/api/weeks" | grep -q 2024 || fail "no weeks after signing in"

step "a second release keeps the data and saves a copy first"
add_line 1
deploy/release.sh v0.0.2
running v0.0.2
has_lines 1
copy=$(echo data/backups/*-before-v0.0.2.duckdb)
[[ -O $copy ]] || fail "there is no copy, or someone else owns it"

step "a broken release goes back by itself"
add_line 2
fails deploy/release.sh v0.0.3
running v0.0.2
has_lines 2

step "rolling back keeps newer lines, and can be undone"
deploy/rollback.sh
running v0.0.1
has_lines 2
deploy/rollback.sh
running v0.0.2

step "restoring a copy"
deploy/restore.sh "$copy"
running v0.0.2
has_lines 1

step "a damaged backup changes nothing"
echo damaged >"$work/damaged.duckdb"
fails deploy/restore.sh "$work/damaged.duckdb"
running v0.0.2
has_lines 1

step "restoring over a damaged database"
docker stop wr-props >/dev/null
echo damaged >data/wr_props.duckdb
deploy/restore.sh "$copy"
running v0.0.2
has_lines 1

echo
echo "all deploy tests passed"
