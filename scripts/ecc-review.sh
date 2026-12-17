#!/usr/bin/env bash
# Fetch the pinned ECC source for manual review outside this repository.
set -euo pipefail
pin=d2ef2680594f9a17526a6e1a2e18b3d242c5d17b
dir="$(mktemp -d /tmp/pomich-ecc.XXXXXXXX)"
git init --quiet --bare "$dir/source.git"
git -C "$dir/source.git" fetch --no-tags --depth=1 https://github.com/affaan-m/ECC.git "$pin"
test "$(git -C "$dir/source.git" rev-parse 'FETCH_HEAD^{commit}')" = "$pin"
git -C "$dir/source.git" archive --format=tar --output="$dir/ecc.tar" "$pin"
printf 'ECC 2.2.3 (%s) saved for manual review at %s/ecc.tar\n' "$pin" "$dir"
