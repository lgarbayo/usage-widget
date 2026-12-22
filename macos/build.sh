#!/bin/sh
# Compila T3UsageTray.app con el swiftc de las Command Line Tools (xcode-select --install)
set -e
cd "$(dirname "$0")"
app=T3UsageTray.app
rm -rf "$app"
mkdir -p "$app/Contents/MacOS"
cp Info.plist "$app/Contents/"
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macosx12.0" \
  -o "$app/Contents/MacOS/T3UsageTray" App.swift T3Client.swift
# Firma local (ad hoc): sin ella macOS no permite notificaciones.
codesign --force --sign - "$app"
echo "Creada $PWD/$app"
