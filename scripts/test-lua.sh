#!/bin/sh
# Runs the plugin's specs with KOReader's test runner. KOReader's specs only
# run inside a KOReader checkout with a built emulator (see KOReader's
# doc/Building.md), so the plugin and its specs are linked into one.
#
#   scripts/test-lua.sh /path/to/koreader
set -eu
koreader=${1:?usage: scripts/test-lua.sh /path/to/koreader}
here=$(cd "$(dirname "$0")/.." && pwd)
ln -sfn "$here/vocabanki.koplugin" "$koreader/plugins/vocabanki.koplugin"
for spec in "$here"/spec/*_spec.lua; do
    ln -sf "$spec" "$koreader/spec/unit/$(basename "$spec")"
done
cd "$koreader"
./kodev test front vocabanki_context vocabanki_db vocabanki_main vocabanki_reference
