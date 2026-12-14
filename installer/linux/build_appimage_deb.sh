#!/usr/bin/env bash
set -euo pipefail

ARCH="${1:-x64}"
VERSION="${2:-1.0.0}"
DIST_SRC="dist/linux-${ARCH}/BacterialGenomeExplorer"
OUT_DIR="dist/installers"
ICON_SRC="app/resources/icons/app_icon_256.png"
mkdir -p "${OUT_DIR}"

if [[ ! -d "${DIST_SRC}" ]]; then
  echo "Error: ${DIST_SRC} not found."
  exit 1
fi

DEB_ARCH="amd64"
[[ "${ARCH}" == "arm64" ]] && DEB_ARCH="arm64"

DEB_STAGE="build/deb_stage_${ARCH}"
rm -rf "${DEB_STAGE}"
mkdir -p "${DEB_STAGE}/DEBIAN" \
         "${DEB_STAGE}/opt/bacterial-genome-explorer" \
         "${DEB_STAGE}/usr/local/bin" \
         "${DEB_STAGE}/usr/share/applications" \
         "${DEB_STAGE}/usr/share/icons/hicolor/256x256/apps"

cp -a "${DIST_SRC}/." "${DEB_STAGE}/opt/bacterial-genome-explorer/"
cp THIRD_PARTY_NOTICES.md "${DEB_STAGE}/opt/bacterial-genome-explorer/"
ln -sf /opt/bacterial-genome-explorer/BacterialGenomeExplorer "${DEB_STAGE}/usr/local/bin/bacterial-genome-explorer"
cp installer/linux/bacterial-genome-explorer.desktop "${DEB_STAGE}/usr/share/applications/"
[[ -f "${ICON_SRC}" ]] && cp "${ICON_SRC}" "${DEB_STAGE}/usr/share/icons/hicolor/256x256/apps/bacterial-genome-explorer.png"

cat > "${DEB_STAGE}/DEBIAN/control" <<EOF
Package: bacterial-genome-explorer
Version: ${VERSION}
Section: science
Priority: optional
Architecture: ${DEB_ARCH}
Maintainer: Bacterial Genome Explorer Project
Description: Cross-platform Bioinformatics Desktop Application
 Standalone GUI application for bacterial genome retrieval, WP_ accession
 indexing, multi-level protein family search, and Excel/CSV reporting.
EOF

if command -v dpkg-deb >/dev/null 2>&1; then
  dpkg-deb --build "${DEB_STAGE}" "${OUT_DIR}/BacterialGenomeExplorer-${VERSION}-Linux-${DEB_ARCH}.deb"
  echo "Built DEB package."
fi

APPDIR="build/AppDir_${ARCH}"
rm -rf "${APPDIR}"
mkdir -p "${APPDIR}/usr/bin"
cp -a "${DIST_SRC}/." "${APPDIR}/usr/bin/"
cp THIRD_PARTY_NOTICES.md "${APPDIR}/"
cp installer/linux/bacterial-genome-explorer.desktop "${APPDIR}/"
[[ -f "${ICON_SRC}" ]] && cp "${ICON_SRC}" "${APPDIR}/bacterial-genome-explorer.png"
cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "${0}")")"
exec "${HERE}/usr/bin/BacterialGenomeExplorer" "$@"
EOF
chmod +x "${APPDIR}/AppRun"

if command -v appimagetool >/dev/null 2>&1; then
  APPIMAGE_ARCH="x86_64"
  [[ "${ARCH}" == "arm64" ]] && APPIMAGE_ARCH="aarch64"
  ARCH="${APPIMAGE_ARCH}" appimagetool --no-appstream "${APPDIR}" "${OUT_DIR}/BacterialGenomeExplorer-${VERSION}-Linux-${ARCH}.AppImage"
  echo "Built AppImage."
else
  echo "appimagetool not found; AppDir prepared at ${APPDIR}."
fi
