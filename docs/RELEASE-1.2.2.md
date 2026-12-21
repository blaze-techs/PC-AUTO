# PC Auto 1.2.2 — the pairing path is now tested, and the wording matches it

A small release on top of 1.2.1. Nothing about pairing changed for you; what
changed is that the part which decides *when* to pair is now covered by tests,
and the leftover text from the old two-step flow is gone.

## What changed

### The pairing decision is a tested function

The APK decided on its own whether to pair, but that logic lived inside
`MainActivity` where nothing could reach it without a phone. It is now
`AutoLink.java`, two pure functions with no Android imports:

```java
AutoLink.shouldPair(address, code, token, socketOpen, busy)
AutoLink.shouldRePair(openedOnce, alreadyRePaired, savedCode)
```

`tests/android/dev/pcauto/AutoLinkTest.java` checks 13 cases on a plain JVM:
six digits with an address pairs, five digits waits, a blank address or code
waits, an open socket or a held token never pairs twice, a pending attempt does
not stack, nulls and padded input are tolerated, and a socket that closed before
it opened re-pairs once with the saved code — but never twice.

### The client test is part of the repo and of CI

The harness that drives the app's real `Api`/`WsClient` against a live server
used to be a scratch file. It now lives in `tests/android/` with a fake
OpenAI-compatible provider, and `scripts/test_android.sh` runs both suites:

```bash
JAVA_HOME=/path/to/jdk17 ./scripts/test_android.sh
```

That is 13 pairing checks plus 33 protocol checks — pairing grants admin, the
AI needs no link, chat works with the pairing token, every feature endpoint
answers it, and closing the socket does not crash the reader. The new
`android-client` CI job runs it on every push, so a protocol change can no
longer break the app silently.

### Wording that still described the old two-step flow

* The dialog behind **Share** said "Link this phone to the PC's AI" and asked
  for a link code, which read as if the phone needed one. It now says
  "Add another phone or browser", explains that this phone is already admin
  through the pairing code, and its button is **Redeem**.
* `README.md` pointed at **AI tab → Link** for sharing; it now says
  **AI tab → Share → Redeem**, and states that a phone paired with the PC's own
  code never needs it.
* The browser console logs `paired: admin access to 13 features` after pairing,
  instead of silently connecting.

### The APK keeps one signing key

The 1.2.2 APK is signed with the same certificate as 1.2.0 and 1.2.1, so it
installs over them. That now holds for CI builds too: the key lives in
`android/keystore/pcauto-debug.keystore` and `scripts/build_apk.sh` refuses to
finish if the certificate digest changes. Without that, an APK built on a
machine other than the one that signed 1.2.1 would fail to install with
`INSTALL_FAILED_UPDATE_INCOMPATIBLE`, and the in-app updater would download a
file it could not install.

### CI builds the APK again

`android-actions/setup-android` was installing the retired `tools` SDK package,
so `android-apk` failed on every run since 1.1.0 and the `release` job never
executed. The job now uses the SDK that ships with the runner and installs
`android-34` / `build-tools 34.0.0` only when they are missing.

## Upgrade

Install `PC-Auto-1.2.2-android.apk` (versionCode 5) over 1.2.1, or replace
`PCAuto.exe`. The pairing code, the tokens and the saved address all carry over;
nothing needs re-entering.

## Verification

* `151 passed` (`pytest`).
* `./scripts/test_android.sh` → 13/13 pairing checks, 33/33 protocol checks.
* `PCAuto.exe` built under Wine, `/api/health` reports `1.2.2`, `/api/pair`
  returns `scope: "admin"` with 13 capabilities.
