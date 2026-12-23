#!/usr/bin/env bash
# Run the end-to-end flow on the connected emulator. CI calls this from the repository root.
set -euo pipefail
export MAESTRO_DRIVER_STARTUP_TIMEOUT=180000
ROOT="$PWD"; OUT="$ROOT/e2e-results"; mkdir -p "$OUT"
FLOWS="$(cd "$(dirname "$0")" && pwd)"

# The app and the browser both reach the local server as localhost, as sign-in needs.
adb reverse tcp:8000 tcp:8000

# A slow emulator's "isn't responding" dialogs would cover the app.
adb shell settings put global hide_error_dialogs 1

# Skip Chrome's first-run screens, so sign-in opens straight on Hisaab's page.
adb shell am set-debug-app --persistent com.android.chrome
adb shell "echo 'chrome --disable-fre --no-default-browser-check --no-first-run' > /data/local/tmp/chrome-command-line"

adb install -r hisaab-e2e.apk
# Maestro keeps its screenshots in hidden folders, which artifact uploads skip.
trap 'find "$OUT" "$HOME/.maestro/tests" -name "*.png" -path "*.maestro*" -exec cp {} "$OUT" \; || true; adb exec-out screencap -p > "$OUT/last-screen.png" || true; adb logcat -d -t 2000 > "$OUT/logcat.txt" || true' EXIT
cd "$OUT" # takeScreenshot writes to the current folder
maestro test --format junit --output "$OUT/report.xml" --debug-output "$OUT/debug" "$FLOWS/invoice.yaml"

adb shell cmd uimode night yes
maestro test --debug-output "$OUT/debug-dark" "$FLOWS/dark.yaml"
adb shell cmd uimode night no

# The published build must at least open and reach its sign-in screen.
adb uninstall com.hxrshraj.hisaab
adb install "$ROOT/hisaab-release.apk"
maestro test --debug-output "$OUT/debug-release" "$FLOWS/release-smoke.yaml"
