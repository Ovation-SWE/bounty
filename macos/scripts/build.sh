#!/bin/sh
# Builds Bounty.app (universal: Apple silicon and Intel) into macos/build/.
#   scripts/build.sh            build
#   scripts/build.sh --install  build, then copy to /Applications and open it
#   scripts/build.sh --zip      build, then zip it for a GitHub release
# Signed ad hoc unless BOUNTY_SIGN_IDENTITY names a signing identity in your keychain (a Developer ID, or a
# self-signed code-signing certificate): then with the hardened runtime, and updates must come from the same signer.
# The build number is the commit count, so builds of main only go up; the app updates itself from the GitHub
# releases of BOUNTY_UPDATE_REPO (default: the repository of the `origin` remote; set it empty for no updates).
set -eu
cd "$(dirname "$0")/.."

BUILD="${BOUNTY_BUILD:-$(git rev-list --count HEAD 2>/dev/null || echo 1)}"
VERSION="${BOUNTY_VERSION:-1.$BUILD}"
ORIGIN_REPO="$(git remote get-url origin 2>/dev/null | sed -nE 's#^(https://|git@)github\.com[:/]([^/]+/[^/]+)$#\2#p' | sed 's/\.git$//')"
REPO="${BOUNTY_UPDATE_REPO-$ORIGIN_REPO}"
APP=build/Bounty.app

swift build -c release --arch arm64 --arch x86_64
BIN="$(swift build -c release --arch arm64 --arch x86_64 --show-bin-path)/Bounty"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/Bounty"
sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD/" -e "s#__REPO__#$REPO#" Resources/Info.plist > "$APP/Contents/Info.plist"
printf 'APPL????' > "$APP/Contents/PkgInfo"

ICONSET=build/AppIcon.iconset
rm -rf "$ICONSET"
swift scripts/make-icon.swift "$ICONSET"
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"

IDENTITY="${BOUNTY_SIGN_IDENTITY:--}"
if [ "$IDENTITY" = "-" ]; then
  codesign --force --entitlements Resources/Bounty.entitlements --sign - "$APP"
else
  # --timestamp only for notarizing (BOUNTY_SIGN_TIMESTAMP=1); a self-signed certificate can't use Apple's server.
  codesign --force --options runtime --entitlements Resources/Bounty.entitlements \
    ${BOUNTY_SIGN_TIMESTAMP:+--timestamp} ${BOUNTY_SIGN_KEYCHAIN:+--keychain "$BOUNTY_SIGN_KEYCHAIN"} \
    --sign "$IDENTITY" "$APP"
fi
codesign --verify --strict "$APP"
echo "Built $APP ($VERSION, build $BUILD, updates from ${REPO:-nowhere})"

for arg in "$@"; do
  case "$arg" in
    --install)
      osascript -e 'quit app "Bounty"' 2>/dev/null || true
      rm -rf /Applications/Bounty.app
      cp -R "$APP" /Applications/
      open /Applications/Bounty.app
      echo "Installed /Applications/Bounty.app" ;;
    --zip)
      (cd build && rm -f Bounty-mac.zip && ditto -c -k --keepParent Bounty.app Bounty-mac.zip)
      echo "Zipped build/Bounty-mac.zip" ;;
  esac
done
