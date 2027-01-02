#!/usr/bin/env bash
# Replace the database with a backup: deploy/restore.sh data/backups/FILE
# The database from before is saved first. If the backup does not work, it comes back.
backup=${1:+$(realpath -- "$1")}
. "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"

main() {
    [[ -n $backup ]] || die "usage: deploy/restore.sh data/backups/FILE"
    [[ -f $backup ]] || die "there is no file $backup"
    begin
    [[ -n $current ]] || die "no version is installed; copy the file to $PWD/$DATABASE, then run deploy/release.sh"
    switch "$current" restore "$backup" || die "$backup was not restored"
    say "restored $backup"
}
main
exit
