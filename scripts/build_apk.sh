#!/usr/bin/env bash
# Build PC-Auto.apk with the Android SDK build-tools only (no Gradle, no network).
#
# Requires: JDK 17, Android SDK with platforms;android-34 and build-tools;34.0.0.
#   export ANDROID_SDK_ROOT=$HOME/toolchain/sdk
#   export JAVA_HOME=$HOME/toolchain/jdk17
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/toolchain/sdk}}"
BT_VERSION="${BUILD_TOOLS:-34.0.0}"
PLATFORM_VERSION="${PLATFORM:-android-34}"
BT="$SDK/build-tools/$BT_VERSION"
ANDROID_JAR="$SDK/platforms/$PLATFORM_VERSION/android.jar"

: "${JAVA_HOME:=}"
if [[ -n "$JAVA_HOME" ]]; then PATH="$JAVA_HOME/bin:$PATH"; fi
for tool in javac keytool; do
  command -v "$tool" >/dev/null || { echo "missing $tool (set JAVA_HOME)"; exit 1; }
done
for tool in aapt2 d8 zipalign apksigner; do
  [[ -x "$BT/$tool" ]] || { echo "missing $BT/$tool (install build-tools;$BT_VERSION)"; exit 1; }
done
[[ -f "$ANDROID_JAR" ]] || { echo "missing $ANDROID_JAR (install platforms;$PLATFORM_VERSION)"; exit 1; }

APP="$ROOT/android/app/src/main"
BUILD="$ROOT/build/apk"
DIST="$ROOT/dist/android"
mkdir -p "$DIST"
rm -rf "$BUILD"
mkdir -p "$BUILD/gen" "$BUILD/classes" "$BUILD/dex" "$BUILD/res"

echo "==> aapt2 compile resources"
"$BT/aapt2" compile --dir "$APP/res" -o "$BUILD/res/resources.zip"

echo "==> aapt2 link"
"$BT/aapt2" link \
  -o "$BUILD/app-unsigned.apk" \
  -I "$ANDROID_JAR" \
  --manifest "$APP/AndroidManifest.xml" \
  --java "$BUILD/gen" \
  --min-sdk-version 24 \
  --target-sdk-version 34 \
  --auto-add-overlay \
  "$BUILD/res/resources.zip"

echo "==> javac"
find "$APP/java" -name '*.java' > "$BUILD/sources.txt"
find "$BUILD/gen" -name '*.java' >> "$BUILD/sources.txt"
javac -source 8 -target 8 -nowarn \
  -bootclasspath "$ANDROID_JAR" \
  -classpath "$BUILD/gen" \
  -d "$BUILD/classes" \
  @"$BUILD/sources.txt" 2>&1 | grep -v 'bootstrap class path' || true
[[ -f "$BUILD/classes/dev/pcauto/MainActivity.class" ]] || { echo "javac failed"; exit 1; }

echo "==> d8 (dex)"
"$BT/d8" --lib "$ANDROID_JAR" --min-api 24 --release \
  --output "$BUILD/dex" \
  $(find "$BUILD/classes" -name '*.class')

echo "==> package"
( cd "$BUILD/dex" && zip -q -X "$BUILD/app-unsigned.apk" classes.dex )

echo "==> zipalign"
"$BT/zipalign" -f -p 4 "$BUILD/app-unsigned.apk" "$BUILD/app-aligned.apk"

# One signing identity for every build, or an update cannot install over the
# previous version (INSTALL_FAILED_UPDATE_INCOMPATIBLE). The key is a
# self-signed debug cert with the public password "android"; it exists to keep
# the signature stable, not to protect anything.
KEYSTORE="${PCAUTO_KEYSTORE:-$ROOT/android/keystore/pcauto-debug.keystore}"
EXPECTED_CERT="${PCAUTO_CERT_SHA256:-939464fae83e20393e2d731e1550f41d1ad8d31a721afd563943655140ba5618}"
if [[ ! -f "$KEYSTORE" ]]; then
  echo "==> creating debug keystore at $KEYSTORE"
  mkdir -p "$(dirname "$KEYSTORE")"
  keytool -genkeypair -keystore "$KEYSTORE" -storepass android -keypass android \
    -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=PC Auto Debug,O=PC Auto,C=US" >/dev/null 2>&1
fi

echo "==> signing"
"$BT/apksigner" sign \
  --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
  --ks-key-alias androiddebugkey \
  --out "$DIST/PC-Auto.apk" \
  "$BUILD/app-aligned.apk"
CERT="$("$BT/apksigner" verify --print-certs "$DIST/PC-Auto.apk" | sed -n 's/.*certificate SHA-256 digest: //p' | head -1)"
echo "signer sha256: $CERT"
if [[ "$CERT" != "$EXPECTED_CERT" ]]; then
  echo "signing key changed: updates will not install over older builds"
  echo "  expected $EXPECTED_CERT"
  echo "  got      $CERT"
  exit 1
fi

ls -lh "$DIST/PC-Auto.apk"
echo "built $DIST/PC-Auto.apk"
