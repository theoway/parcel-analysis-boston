#!/usr/bin/env bash
# Download libpostal address model data into DATADIR (non-interactive).
# CLI: libpostal_data download [base|parser|language_classifier|all] data_dir
set -euo pipefail

DATADIR="${1:-/postal-data}"
mkdir -p "$DATADIR"

if [[ -d "$DATADIR/address_expansions" ]] \
  || [[ -d "$DATADIR/libpostal/address_expansions" ]] \
  || [[ -d "$DATADIR/address_parser" ]]; then
  echo "libpostal data already present in $DATADIR"
  exit 0
fi

echo "Downloading libpostal data (all) into $DATADIR ..."

BIN=""
if command -v libpostal_data >/dev/null 2>&1; then
  BIN=$(command -v libpostal_data)
elif [[ -x /tmp/libpostal/libpostal_data ]]; then
  BIN=/tmp/libpostal/libpostal_data
elif [[ -x /usr/local/bin/libpostal_data ]]; then
  BIN=/usr/local/bin/libpostal_data
else
  echo "ERROR: libpostal_data not found" >&2
  exit 1
fi

"$BIN" download all "$DATADIR"

echo "libpostal data download complete: $DATADIR"
find "$DATADIR" -maxdepth 3 -type d | head -40
