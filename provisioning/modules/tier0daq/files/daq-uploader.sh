#!/usr/bin/env bash
# Ships finished lumi-block files to the Tier-0 ingest API.
#
# Every *.raw in $OUTBOX (the emulator writes *.raw.tmp and renames when complete) is
# POSTed to $INGEST_URL/blocks; on HTTP 2xx it moves to $SENT, otherwise it stays and is
# retried with exponential backoff (capped at $MAX_BACKOFF seconds).
#
#   INGEST_URL=http://host:8000 OUTBOX=/var/daq/outbox SENT=/var/daq/sent daq-uploader [--once]
#
# --once: ship what is there now and exit (status 1 if anything failed); used by tests.
set -uo pipefail

: "${INGEST_URL:?INGEST_URL is required}"
OUTBOX=${OUTBOX:-/var/daq/outbox}
SENT=${SENT:-/var/daq/sent}
POLL=${POLL:-1}
MAX_BACKOFF=${MAX_BACKOFF:-60}
ONCE=0
[[ ${1:-} == "--once" ]] && ONCE=1

log() { echo "$(date -u +%FT%TZ) daq-uploader: $*"; }

# POSTs one file; succeeds on HTTP 2xx.
upload() {
  local file=$1 code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 300 \
    -F "file=@${file};type=application/octet-stream" "${INGEST_URL%/}/blocks") || code=000
  if [[ $code == 2* ]]; then
    log "sent $(basename "$file") (HTTP $code)"
    return 0
  fi
  log "failed $(basename "$file") (HTTP $code)"
  return 1
}

mkdir -p "$SENT"
shopt -s nullglob
backoff=1
while true; do
  failed=0
  files=("$OUTBOX"/*.raw)  # glob order is sorted: run<R>_lb<L> zero-padded names ship in order
  for file in "${files[@]}"; do
    if upload "$file"; then
      mv "$file" "$SENT/"
      backoff=1
    else
      failed=1
      break  # keep the order: retry the same file after the backoff
    fi
  done
  if (( ONCE )); then
    exit $failed
  fi
  if (( failed )); then
    sleep "$backoff"
    backoff=$(( backoff * 2 > MAX_BACKOFF ? MAX_BACKOFF : backoff * 2 ))
  else
    sleep "$POLL"
  fi
done
