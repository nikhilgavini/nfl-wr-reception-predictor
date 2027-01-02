#!/usr/bin/env bash
# Build a tagged version and run it: deploy/release.sh v2.0.0
# If it does not become healthy, the version and data from before come back.
. "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"

# In a function, because Bash would otherwise read on in the file that the checkout replaces.
main() {
    local version=${1:-} before
    [[ $version =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$ ]] || die "usage: deploy/release.sh v2.0.0"
    begin
    grep -qs '^WR_PROPS_PASSWORD_HASH=' .env || die "no password yet; run deploy/set_password.sh"
    [[ -f $DATABASE ]] || die "no database at $PWD/$DATABASE; copy one there first"
    [[ -d models ]] || die "no models at $PWD/models; copy them there first"
    mkdir -p data/backups

    git fetch --quiet --tags origin || say "GitHub did not answer, so only tags already here can be used"
    git rev-parse --quiet --verify "refs/tags/$version^{commit}" >/dev/null || die "there is no tag $version"
    before=$(git symbolic-ref --quiet --short HEAD || git rev-parse HEAD)
    git checkout --quiet --detach "$version"
    say "building $version; the app keeps running"
    if ! WR_PROPS_VERSION=$version compose build; then
        git checkout --quiet "$before"
        die "the build failed; nothing was changed"
    fi
    if ! switch "$version" "$version"; then
        if [[ -z $current ]]; then git checkout --quiet "$before"; fi
        die "$version was not released; ${current:-nothing} is running"
    fi
    if [[ $version != "$current" ]]; then echo "$version $current" >.release; fi
    say "$version is running"
}
main "$@"
exit
