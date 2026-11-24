#!/usr/bin/env bash
# One-time fix for RoboStack's lanelet2 on macOS, run after creating the env:
#   conda activate msight_onboard && ./scripts/fix_lanelet2_macos.sh
#
# The package ships its Python modules as *.dylib (Python only loads *.so),
# and they link against libpython3.12.dylib while conda's python has Python
# built in, so importing them loads a second Python and crashes. This links
# each module to the running python instead, re-signs it, and adds .so names.
# Originals are kept in lanelet2/.orig_backup/. Safe to run more than once.
set -euo pipefail
[ "$(uname)" = Darwin ] || { echo "Only needed on macOS"; exit 0; }
PREFIX="${CONDA_PREFIX:?activate the msight_onboard env first}"
PY_VER="$(python -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
PKG="$PREFIX/lib/python$PY_VER/site-packages/lanelet2"
[ -d "$PKG" ] || { echo "lanelet2 not found in $PKG"; exit 1; }

mkdir -p "$PKG/.orig_backup"
for lib in "$PKG"/*.dylib "$PREFIX/lib/libboost_python${PY_VER/./}.dylib"; do
  [ -f "$lib" ] || continue
  [ -f "$PKG/.orig_backup/$(basename "$lib")" ] || cp "$lib" "$PKG/.orig_backup/"
  if otool -L "$lib" | grep -q "@rpath/libpython$PY_VER.dylib"; then
    install_name_tool -change "@rpath/libpython$PY_VER.dylib" "@executable_path/python$PY_VER" "$lib" 2>/dev/null
    codesign --force --sign - "$lib" 2>/dev/null
    echo "relinked $(basename "$lib")"
  fi
done
for lib in "$PKG"/*.dylib; do
  ln -sf "$(basename "$lib")" "${lib%.dylib}.so"
done
python -c "from lanelet2.core import GPSPoint; from lanelet2.io import load; from lanelet2.projection import UtmProjector; import lanelet2.routing, lanelet2.traffic_rules, lanelet2.geometry" \
  && echo "lanelet2 OK"
