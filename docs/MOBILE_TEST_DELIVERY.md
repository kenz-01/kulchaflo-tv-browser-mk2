# Mobile test APK and S20 FE checklist

## Candidate identity

The existing offline mobile candidate is `app-gv-mobile-release.apk`.

- Size: `194,905,606` bytes.
- SHA-256: `7929354caad2d5b904e8909631c544896d4c066d778d3110e28a7b20836fb743`.
- Provenance: `mobileRelease`, source commit `59aa1556a2545cf56a026717ddfd593480763df7`, source tree `598c0f7c6acd1b4023fd0cd5a20720272d834407`.
- Signing: Android debug certificate, SHA-256 `719c89f734d5a86e49518e873b0166f7f94d0ebafcb43921d7856440d1dc9b0c`; APK Signature Scheme v2 verified.
- Package: `com.kulchaflo.tv.mk2.gv`; min SDK 26; target SDK 35; arm64-v8a only.
- Status: **owner-reported physical acceptance passed on the Samsung Galaxy S20 FE Exynos ARM64, LineageOS 24 / Android 17**, bound to this exact source commit and APK SHA-256. All 14 acceptance items below passed. This is mobile acceptance only; it does not establish Android TV remote-control behavior or Bravia acceptance.

The APK itself is unchanged and is not committed to Git. The APK, checksum list, provenance and installation notes were packaged and transferred privately to the owner through the connected Dropbox account. The ZIP is 194,910,585 bytes with SHA-256 `f58958b5140695908fb4523ae187e5f684f349e778cfbc6b37a574d0351e4190`. Retrieval requires the owner's signed-in Dropbox account; no public sharing link was created. The owner's physical mobile acceptance is recorded below.

## Installation from the phone

1. Keep at least 500 MB free for the 194.9 MB APK and package installation space.
2. Download the APK on the phone and verify its SHA-256 with a trusted on-device hash tool before installing. The expected value is above.
3. Open the APK from Downloads/Files. If Android asks, allow that specific app (for example, the browser or Files) to install unknown apps, then return and install. Revoke that permission after the install if desired.
4. If Android reports that an installed package has a different signature or the update is incompatible, stop. Do not uninstall the existing app or clear its data without separate owner approval.

## Installation from the owner's Mac with ADB

Place the APK and `SHA256SUMS.txt` in the same directory, then:

```sh
cd ~/Downloads/kulchaflo-tv-mobile-candidate
shasum -a 256 -c SHA256SUMS.txt
adb devices
adb shell pm path com.kulchaflo.tv.mk2.gv
adb install -r app-gv-mobile-release.apk
```

`adb install -r` preserves app data when Android accepts the installed signing key. If it returns `INSTALL_FAILED_UPDATE_INCOMPATIBLE`, stop; do not uninstall. If no device is listed, enable Developer options and USB debugging on the phone, connect it, and accept the phone's debugging prompt. ADB installation does not require enabling “install unknown apps” on the phone.

For an on-phone checksum check over ADB, after copying the APK to `Download`:

```sh
adb shell toybox sha256sum /sdcard/Download/app-gv-mobile-release.apk
```

## S20 FE mobile acceptance record

The owner reports **PASS for all 14 items** on the device and exact candidate above. This is an owner-reported physical result; no separate screen recording or device log was supplied as an independent receipt.

1. App launches and remains responsive.
2. Catalogue pages and thumbnails load.
3. Touch scrolling, taps, and ordinary back/forward controls work.
4. Selecting a channel reaches its official broadcaster page.
5. Live video starts and genuinely progresses.
6. Audio output is heard on the phone or connected output; an unmuted icon alone is not proof.
7. Fullscreen entry and exit work.
8. Transport controls appear on touch, show the right play/pause state, then dismiss.
9. Mute and volume controls visibly respond and retain the user's choice.
10. Android Back returns to the catalogue and channel switching opens the next channel correctly.
11. Loading and error states remain understandable and recover normally.
12. Official-link fallback remains usable when an embedded player does not start.
13. Landscape layout is usable on the S20 FE; check text, focus, cropping and controls.
14. Screen recording can capture a short trailer segment without showing private notifications or account details.

Mobile touch acceptance does not qualify D-pad/Back behavior on Android TV. The app is landscape-locked; portrait phone usability is not promised by this candidate.
