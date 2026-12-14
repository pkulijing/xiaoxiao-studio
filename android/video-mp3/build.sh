#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
: "${ANDROID_SDK_ROOT:=${HOME}/Android/Sdk}"
: "${ANDROID_BUILD_TOOLS:=36.0.0}"
: "${ANDROID_PLATFORM:=android-36}"
bt="${ANDROID_SDK_ROOT}/build-tools/${ANDROID_BUILD_TOOLS}"
platform="${ANDROID_SDK_ROOT}/platforms/${ANDROID_PLATFORM}/android.jar"
for tool in javac java jar unzip zip sha256sum; do command -v "$tool" >/dev/null; done
for path in "$bt/aapt2" "$bt/d8" "$bt/zipalign" "$bt/apksigner" "$platform"; do
    test -r "$path" || { echo "Missing Android SDK tool: $path" >&2; exit 1; }
done
printf '%s  %s\n' bbd353fcb01d6192b7faf00939cbb4f65e31c6911de4972007af0dd9775614e9 vendor/jump3r-sources.jar | sha256sum -c -
rm -rf build/vendor build/classes build/dex build/test
mkdir -p build/vendor build/classes build/dex build/test build/qa
unzip -qo vendor/jump3r-sources.jar -d build/vendor
find build/vendor/de/sciss/jump3r/mp3 build/vendor/de/sciss/jump3r/mpg -name '*.java' | LC_ALL=C sort > build/vendor-sources.txt
find src -name '*.java' | LC_ALL=C sort > build/app-sources.txt
javac -encoding UTF-8 -source 8 -target 8 -bootclasspath "$platform:$bt/core-lambda-stubs.jar" -d build/classes @build/vendor-sources.txt @build/app-sources.txt
javac -encoding UTF-8 -cp build/classes -d build/test tests/EncoderTest.java tests/ResultDeliveryTest.java tests/AudioPipelineTest.java
java -cp build/classes:build/test cn.minimax.videomp3.EncoderTest build/qa
java -cp build/classes:build/test cn.minimax.videomp3.ResultDeliveryTest build/qa
java -cp build/classes:build/test cn.minimax.videomp3.AudioPipelineTest build/qa
jar cf build/classes.jar -C build/classes .
"$bt/d8" --release --min-api 26 --lib "$platform" --output build/dex build/classes.jar
"$bt/aapt2" compile --dir res -o build/resources.zip
"$bt/aapt2" link -I "$platform" --manifest AndroidManifest.xml -A assets -o build/unsigned.apk build/resources.zip
(cd build/dex && zip -q -X ../unsigned.apk classes.dex)
"$bt/zipalign" -f -p 4 build/unsigned.apk build/aligned.apk
: "${MP3_SIGNING_KEYSTORE:?Set MP3_SIGNING_KEYSTORE to your private keystore}"
: "${MP3_SIGNING_PASSWORD:?Set MP3_SIGNING_PASSWORD to your keystore password}"
export MP3_SIGNING_PASSWORD
"$bt/apksigner" sign --ks "$MP3_SIGNING_KEYSTORE" --ks-pass env:MP3_SIGNING_PASSWORD --key-pass env:MP3_SIGNING_PASSWORD --out build/video-mp3.apk build/aligned.apk
"$bt/apksigner" verify --verbose build/video-mp3.apk
# Distribute complete app source and original library source for rebuild/relink.
rm -f build/video-mp3-source.zip
zip -q -r build/video-mp3-source.zip src res assets vendor tests AndroidManifest.xml build.sh README.md .gitignore
printf '\nBuilt: %s/build/video-mp3.apk\n' "$PWD"
wc -c build/video-mp3.apk
