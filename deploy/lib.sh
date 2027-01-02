# Shared by the scripts in this folder. They work on the checkout they are in, which also holds
# data/, models/, .env (the password hash) and .release (the running and the previous version).
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

DATABASE=data/wr_props.duckdb
WR_PROPS_USER="$(id -u):$(id -g)"
export WR_PROPS_USER WR_PROPS_VERSION=none

say() { printf '%s\n' "==> $*"; }
die() { printf '%s\n' "ERROR: $*" >&2; exit 1; }

compose() { docker compose -f deploy/compose.yaml "$@"; }

# Let only one script work at a time, and read which versions are installed.
begin() {
    exec 9>.release.lock
    flock -n 9 || die "another release, rollback or restore is running"
    current="" previous=""
    if [[ -f .release ]]; then read -r current previous <.release || true; fi
    [[ -z $(git status --porcelain --untracked-files=no) ]] || die "files in $PWD were changed; undo that first"
}

# start VERSION: run it and wait until it is healthy.
start() {
    git checkout --quiet --detach "$1" || return 1
    WR_PROPS_VERSION=$1 compose up --detach --no-build --wait --wait-timeout 180
}

# put_back FILE: make a copy of FILE the live database. The app must be stopped.
put_back() {
    cp -- "$1" "$DATABASE.new" || return 1
    rm -f -- "$DATABASE.wal"
    mv -- "$DATABASE.new" "$DATABASE"
    # Without the time of the last update, the app updates the older data as soon as it starts.
    rm -f data/last_update_started
}

# switch VERSION REASON [BACKUP]: save the database, load BACKUP if given, and run VERSION. If
# that fails, go back to how it was and return 1.
switch() {
    local version=$1 reason=$2 backup=${3:-} saved
    saved="data/backups/wr_props-$(date +%Y-%m-%dT%H%M%S)-before-$reason.duckdb"
    say "stopping the app"
    WR_PROPS_VERSION=$version compose stop
    say "saving the database as $saved"
    if ! WR_PROPS_VERSION=$version compose run --rm --no-deps -T app backup "/srv/wr-props/$saved"; then
        # A damaged database is a reason to restore, so that must still work.
        if [[ -z $backup ]] || ! cp -- "$DATABASE" "$saved"; then
            if [[ -n $current ]]; then start "$current"; fi
            return 1
        fi
        say "the database could not be read, so $saved is a plain copy of it"
    fi
    if { [[ -z $backup ]] || put_back "$backup"; } && say "starting $version" && start "$version"; then
        return 0
    fi
    say "$version did not start; its last messages:"
    WR_PROPS_VERSION=$version compose logs --tail 30 || true
    WR_PROPS_VERSION=$version compose down || true
    # The new version may have changed the database in a way the old one cannot read.
    put_back "$saved"
    if [[ -n $current ]]; then
        say "going back to $current"
        start "$current" || die "$current does not start either; the data is in $saved"
    fi
    return 1
}
