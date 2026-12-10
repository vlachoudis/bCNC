#!/bin/sh
# Build a self-contained bCNC AppImage:
# relocatable manylinux Python (with Tk) from python-appimage + pip installed bCNC.
# Usage: appimage/build.sh   (result: dist/bCNC-<version>-<arch>.AppImage)
set -eu

ARCH="${ARCH:-$(uname -m)}"
PY_VER="${PY_VER:-3.12}"
PY_FULL="${PY_FULL:-3.12.15}"
PY_TAG="cp$(echo "$PY_VER" | tr -d .)"

REPO="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$REPO/build/appimage"
APPDIR="$WORK/bCNC.AppDir"
PY="$APPDIR/opt/python$PY_VER/bin/python$PY_VER"

rm -rf "$APPDIR" "$WORK/squashfs-root"
mkdir -p "$WORK" "$REPO/dist"
cd "$WORK"

# Python interpreter (its Tk uses the host libX11, which the OpenGL canvas needs)
PY_IMG="python$PY_FULL-$PY_TAG-$PY_TAG-manylinux2014_$ARCH.AppImage"
[ -f "$PY_IMG" ] || curl -fL -o "$PY_IMG" \
	"https://github.com/niess/python-appimage/releases/download/python$PY_VER/$PY_IMG"
chmod +x "$PY_IMG"
"./$PY_IMG" --appimage-extract >/dev/null
mv squashfs-root "$APPDIR"
rm -rf "$APPDIR"/*.desktop "$APPDIR"/*.png "$APPDIR"/.DirIcon \
	"$APPDIR/usr/share/applications" "$APPDIR/usr/share/metainfo"

# bCNC and its dependencies
"$PY" -m pip install --no-warn-script-location "$REPO"

# AppImage metadata
cp "$REPO/bCNC/bCNC.desktop" "$REPO/bCNC/bCNC.png" "$APPDIR/"
rm -f "$APPDIR/AppRun"
cat > "$APPDIR/AppRun" <<EOF
#!/bin/sh
HERE="\$(dirname "\$(readlink -f "\$0")")"
export TCL_LIBRARY="\$HERE/usr/share/tcltk/tcl8.6"
export TK_LIBRARY="\$HERE/usr/share/tcltk/tk8.6"
export SSL_CERT_FILE="\$HERE/opt/_internal/certs.pem"
exec "\$HERE/opt/python$PY_VER/bin/python$PY_VER" -m bCNC "\$@"
EOF
chmod +x "$APPDIR/AppRun"
chmod -R a+rX "$APPDIR"

# Pack
TOOL="appimagetool-$ARCH.AppImage"
[ -f "$TOOL" ] || curl -fL -o "$TOOL" \
	"https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"
chmod +x "$TOOL"
VERSION="$("$PY" -c 'import bCNC._version as v; print(v.__version__)')"
APPIMAGE_EXTRACT_AND_RUN=1 ARCH="$ARCH" "./$TOOL" "$APPDIR" "$REPO/dist/bCNC-$VERSION-$ARCH.AppImage"
