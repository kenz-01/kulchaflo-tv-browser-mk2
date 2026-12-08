# Live TV directory sweep 47994287127

8 December 2026. Run 47994287127, attempt 1, job 147233748331, tested source `47a7e3495ec9d227212e777f93c9d8bd440c2c6a`. The standard GitHub runner built and installed one universal debug APK, SHA-256 `9a30759404c436e57592dec315fe741f63318547d94f17b49c82142ae803ba38`. Both the environment receipt and the sweep receipt match the workflow build hash. The single Android TV API 36 x86_64 emulator completed boot with Leanback. Its fingerprint was `google/sdk_google_atv64_x86_64/emu64xa:16/BT2A.260319.001/15058170:user/dev-keys`. The selected default launcher remained unresolved. [Actions job](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/actions/runs/47994287127/job/147233748331)

The workflow completed in 22 minutes 38 seconds and the directory phase took 1,094.587 seconds. All command windows were complete at 15.023–15.140 seconds from the intent and capture clock. The receipt records a confirmed absent process before the first route, one cold process launch and 70 same-process warm navigations by intent. Browser data was retained. There were zero retries and zero screenshots.

| Observation | Count |
|---|---:|
| Planned routes | 71 |
| Attempted routes with successful ADB start commands | 71 |
| Fully attributed measurements | 0 |
| Observed successful page navigations | 0 |
| Observed media candidate signals | 0 |
| Observed browser media-time progression | 0 |
| Routes with missing or unassociated media telemetry | 71 |
| Unattempted routes | 0 |

The harness PASS describes command execution and completion of the observation windows. No route start was captured for any channel. The sweep command used `KfMkIIGV:V *:S` while the app writes distinct tags such as `KfMkIIGV:GvNav` and `KfMkIIGV:GvBrowserMedia`. Android logcat matches exact tag names. This filter excludes the telemetry the parser expects, and an empty filtered dump can still exit successfully. I missed this mismatch in the previous correction. Picture, sound, fullscreen, remote controls, source availability and physical Bravia acceptance remain unmeasured. No channel is classified as defective, slow, or unavailable from this run. [Sweep source](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/blob/47a7e3495ec9d227212e777f93c9d8bd440c2c6a/tools/player-lab/scripts/tv-live-directory-sweep.py#L588) · [Logger source](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/blob/47a7e3495ec9d227212e777f93c9d8bd440c2c6a/app-gv/src/main/java/com/kulchaflo/tv/mk2/gv/util/GvLogger.kt) · [Android logcat filtering implementation](https://github.com/LineageOS/android_system_logging/blob/7df7fd48cdad6a6e98f62714b789d96db83bc685/liblog/logprint.cpp#L178)

## Grouped findings

Each family had zero attributed progression and missing telemetry on every attempted route. Families come from established source profiles and historical draft reconnaissance. They are not live player identifications from this sweep. See [channel results](channel-results.csv) for membership and evidence status.

| Prior family | Planned | Attempted | Fully attributed | Navigation completed | Candidate signal | Progression | Missing media telemetry | Unattempted |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Unclassified in prior evidence | 19 | 19 | 0 | 0 | 0 | 0 | 19 | 0 |
| Video.js | 12 | 12 | 0 | 0 | 0 | 0 | 12 | 0 |
| Dailymotion | 6 | 6 | 0 | 0 | 0 | 0 | 6 | 0 |
| Hls.js | 4 | 4 | 0 | 0 | 0 | 0 | 4 | 0 |
| Vimeo | 4 | 4 | 0 | 0 | 0 | 0 | 4 | 0 |
| YouTube | 4 | 4 | 0 | 0 | 0 | 0 | 4 | 0 |
| JWPlayer | 3 | 3 | 0 | 0 | 0 | 0 | 3 | 0 |
| Novus | 3 | 3 | 0 | 0 | 0 | 0 | 3 | 0 |
| Radiant | 3 | 3 | 0 | 0 | 0 | 0 | 3 | 0 |
| Flowplayer | 2 | 2 | 0 | 0 | 0 | 0 | 2 | 0 |
| Tego | 2 | 2 | 0 | 0 | 0 | 0 | 2 | 0 |
| Bradmax | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| Cloudflare Stream | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| Dacast | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| HTML5 | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| OpenCaster | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| StreamBrothers | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| StreamcoMedia | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| Wix | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |
| pro-fhi | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |

## Repair order for the consolidated Bravia candidate

1. **Restore the shared telemetry feed.** Reuse the provider comparison's bounded PID-scoped logcat collection and existing sanitizer. Confirm the real tag reaches the parser with a capture-level regression. Report an empty feed explicitly. Check the launch, route and session markers on the same channel before relying on family comparisons. This is a capture correction, and further hosted execution requires its own authorization.
2. **Start with Radiant and hosted Video.js.** Use the Radiant route and frame rules from #16 for Telemicro 5, Digital 15 and Telecentro 13, with Telemicro as the first check because it has an earlier owner-reported success. For Video.js, compare Bizz TV and RHT first using #16/#5's separate Streamhoster and Infomaniak matches. Reconcile #17's same-page Video.js candidates as a distinct case within that family. Reuse official route and player matchers and layout techniques only where current source evidence supports them. Keep the existing CBC and DBS exact-source contracts and recheck the official Balchi and Bonce sources against their historical source issues. [PR #16](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/16) · [PR #5](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/5) · [PR #17](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/17)
3. **Extend by confirmed player family.** Select one representative per next family: Hls.js using #17 and the ZIZ lineage in #16/#4, then official embed handling for YouTube, JWPlayer, Vimeo and Dailymotion. Check RTVD's channel selection separately. Preserve established household routes, including Telesistema, and keep ZNS/Telesistema comparative work separate. For unclassified sources and newer embed leads, use #18's passive reconnaissance before choosing a helper. [PR #4](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/4) · [PR #17](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/17) · [PR #18](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/18)
4. **Build one Bravia candidate after the first confirmed fixes.** Preserve existing accepted behaviors and check picture, sound, fullscreen, remote transport, Back and channel switching on the nominated family representatives plus accepted controls. Use the same installation for the directory feedback sheet.

## Evidence files

- [Original sanitized per-channel receipt](directory-sweep.json)
- [Original sanitized emulator environment receipt](environment.json)
- [Run, archive and receipt digests](provenance.json)
- [Per-channel CSV](channel-results.csv)

The original 8,793-byte Actions archive is artifact 16139119670. Its SHA-256 is `2718e46e89f9cc289bd1b87b98989d2daf149ee99fc800fb4a5d366713b50797`. It expires on 9 December 2026 at 05:49:08 UTC. This evidence branch preserves both verified JSON files as text. [Original artifact](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/actions/runs/47994287127/artifacts/16139119670) · [Architect authorization](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/32#pullrequestreview-6234788214)
