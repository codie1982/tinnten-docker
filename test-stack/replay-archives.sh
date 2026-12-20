#!/usr/bin/env bash
# Host-side entry point. Use only Git archives from trusted repositories.
set -euo pipefail
umask 077
case "${1:-}" in
  application|flows|all) group=$1 ;;
  *) echo "Choose application, flows or all" >&2; exit 2 ;;
esac
[[ -d /run/tinnten-isolated-test && -f /run/tinnten-isolated-test/private.json ]]
work=$(mktemp -d /tmp/tinnten-replay.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
for repo in server cron docker; do
  git get-tar-commit-id < "$repo.tar" >> "$work/actual"
done
cmp versions "$work/actual"
for repo in server cron docker; do
  tar --no-same-owner -xf "$repo.tar" -C "$work"
done
cd "$work"
python3 -B -m unittest discover -s test-stack
python3 -uB test-stack/replay.py "$group"
