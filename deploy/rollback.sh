#!/usr/bin/env bash
# Run the version from before the last release again: deploy/rollback.sh
# Lines saved since then are kept. If the older version cannot read the newer database, give it
# the backup from before the release, which loses them: deploy/rollback.sh data/backups/FILE
backup=${1:+$(realpath -- "$1")}
. "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"

main() {
    [[ -z $backup || -f $backup ]] || die "there is no file $backup"
    begin
    [[ -n $previous ]] || die "there is no earlier version to go back to"
    docker image inspect "wr-props:$previous" >/dev/null 2>&1 \
        || die "the image of $previous is gone; run deploy/release.sh $previous"
    switch "$previous" rollback "$backup" || die "still on $current; see the top of deploy/rollback.sh"
    echo "$previous $current" >.release
    say "$previous is running; deploy/rollback.sh again returns to $current"
}
main
exit
