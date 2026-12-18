#!/usr/bin/env bash
# Idempotent Rucio bootstrap for the demo (run inside the rucio-client container as root):
# account tier0 (userpass, demo only), scope data26_demo, deterministic POSIX RSE T0_DISK
# on /srv/t0disk, account limit. Safe to run any number of times.
set -euo pipefail

ACCOUNT=${T0_ACCOUNT:-tier0}
PASSWORD=${T0_PASSWORD:-tier0-dev}
SCOPE=${T0_SCOPE:-data26_demo}
RSE=${T0_RSE:-T0_DISK}
PREFIX=${T0_PREFIX:-/srv/t0disk}
LIMIT_BYTES=${T0_LIMIT_BYTES:-1000000000000}

# Runs a rucio-admin command; "already exists" style failures are fine.
ensure() {
  local out
  if ! out=$("$@" 2>&1); then
    if grep -qiE "already exist|duplicate|exists" <<<"$out"; then
      echo "ok (exists): $*"
      return 0
    fi
    echo "$out" >&2
    return 1
  fi
  echo "ok: $*"
}

until rucio ping >/dev/null 2>&1; do echo "waiting for rucio-server..."; sleep 2; done

ensure rucio-admin account add --type USER --email tier0@example.org "$ACCOUNT"
ensure rucio-admin identity add --account "$ACCOUNT" --type USERPASS --id "$ACCOUNT" \
  --password "$PASSWORD" --email tier0@example.org
# The demo account registers replicas in place, which the default policy allows for admins.
ensure rucio-admin account add-attribute --key admin --value True "$ACCOUNT"
ensure rucio-admin scope add --account "$ACCOUNT" --scope "$SCOPE"

ensure rucio-admin rse add "$RSE"
ensure rucio-admin rse add-protocol --hostname localhost --scheme file --prefix "$PREFIX" \
  --impl rucio.rse.protocols.posix.Default \
  --domain-json '{"lan": {"read": 1, "write": 1, "delete": 1}, "wan": {"read": 1, "write": 1, "delete": 1, "third_party_copy_read": 0, "third_party_copy_write": 0}}' \
  "$RSE"
ensure rucio-admin rse set-attribute --rse "$RSE" --key lfn2pfn_algorithm --value hash
ensure rucio-admin rse set-attribute --rse "$RSE" --key greedyDeletion --value True
ensure rucio-admin account set-limits "$ACCOUNT" "$RSE" "$LIMIT_BYTES"

echo "Rucio bootstrap complete: account=$ACCOUNT scope=$SCOPE rse=$RSE prefix=$PREFIX"
