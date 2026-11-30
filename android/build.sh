#!/usr/bin/env bash
# بناء APK بدون Gradle: aapt + javac + dx + zipalign + apksigner
set -euo pipefail
cd "$(dirname "$0")"
SDK=/usr/lib/android-sdk
JAR=$SDK/platforms/android-23/android.jar
BT=$(ls -d $SDK/build-tools/* | tail -1)
rm -rf build && mkdir -p build/gen build/classes build/dex

aapt package -f -M AndroidManifest.xml -S res -I "$JAR" -J build/gen -F build/app.unsigned.apk
javac -source 8 -target 8 -nowarn -encoding UTF-8 -bootclasspath "$JAR" \
      -d build/classes $(find src build/gen -name '*.java')
"$BT/dx" --dex --min-sdk-version=21 --output=build/dex/classes.dex build/classes
(cd build/dex && aapt add ../app.unsigned.apk classes.dex >/dev/null)
zipalign -f 4 build/app.unsigned.apk build/app.aligned.apk

KS=${KEYSTORE:-voiceswap.keystore}
[ -f "$KS" ] || keytool -genkeypair -keystore "$KS" -storepass voiceswap -keypass voiceswap \
    -alias voiceswap -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Voice Swap" 2>/dev/null
apksigner sign --ks "$KS" --ks-pass pass:voiceswap --key-pass pass:voiceswap \
    --out VoiceSwap.apk build/app.aligned.apk
apksigner verify VoiceSwap.apk && echo "✅ VoiceSwap.apk"
