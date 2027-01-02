#!/usr/bin/env bash
# Choose the password for signing in. Only its hash is stored, in .env. Changing it signs
# everyone out.
. "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"

main() {
    local version
    begin
    version=${current:-setup}
    touch .env
    chmod 600 .env
    if ! docker image inspect "wr-props:$version" >/dev/null 2>&1; then
        say "building the app first; this takes a few minutes"
        WR_PROPS_VERSION=$version compose build
    fi
    docker run --rm -it --user "$WR_PROPS_USER" --volume "$PWD/.env:/config/.env" \
        "wr-props:$version" set-password --env-file /config/.env
    if [[ -n $current ]]; then
        say "restarting the app"
        start "$current"
    fi
}
main
exit
