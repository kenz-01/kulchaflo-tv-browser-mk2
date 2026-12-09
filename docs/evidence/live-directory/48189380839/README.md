# Conditional Live TV directory sweep 48189380839

GitHub Actions attempt 1, job 147912890223, completed with conclusion `success` in 22 minutes 43 seconds. The sweep reports `PASS` with `complete` / `all_catalog_route_intents_and_bounded_captures_completed_once`. [Actions job](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/actions/runs/48189380839/job/147912890223)

Source `b4761e861d5fbba0b0e2438e8e1607cfd1ac2100`. Universal debug APK SHA-256 `d6c4053197cf26ff33b69880fef50ae7d69b845b6bf1b27df1a89a92b68ad98c`, build hash match `yes`, install `success`. Runtime image fingerprint `google/sdk_google_atv64_x86_64/emu64xa:16/BT2A.260319.001/15058170:user/dev-keys`. [Environment receipt](environment.json)

## Coverage

| Observation | Routes |
|---|---:|
| Planned | 71 |
| Attempted | 71 |
| Successful ADB intent command | 71 |
| Attributed full observation window | 70 |
| Observed page navigation completion | 70 |
| Observed page start with completion unresolved | 0 |
| Observed page navigation failure | 0 |
| Observed player candidate | 0 |
| Observed browser media-time progression | 0 |
| Missing or unassociated media telemetry among attempts | 71 |
| Empty or unmatched app log dump among attempts | 0 |
| Unattempted | 0 |

Navigation outcomes across attempted routes: `{"completed": 70, "unknown": 1}`. Log collection outcomes: `{"complete": 71}`.

## Representative gate

The gate returned `verified` on ZNS and Bizz TV. The other 68 routes ran in the same emulator session. All 71 log dumps contained selected application tags. The route phase took 1,093.341 seconds, with observed windows of 15.022 to 15.258 seconds. There were zero retries and zero screenshots. [Per-channel receipt](directory-sweep.json)

| Control | Capture gate outcome | Navigation | Candidates | Media progression |
|---|---|---|---|---|
| Telemicro Canal 5 | route_start_unknown | unknown | unknown | unknown |
| ZNS TV | verified | completed | not_observed_within_window | unknown_missing_or_insufficient_position_telemetry |
| Bizz TV | verified | completed | not_observed_within_window | unknown_missing_or_insufficient_position_telemetry |

Navigation is measured on the requested Kulcha Flo catalog route. A page completion does not establish a broadcaster embed or player family. The 15-second observation includes intent and collection. Media-time progression alone gives no picture, sound or physical Bravia acceptance evidence.

## Grouped results

Family labels come from the prior source inventory and draft reconnaissance. The workflow does not identify the live embed technology.

| Prior source family | Attempted | Attributed | Navigation completed | Candidate | Progression | Missing media telemetry | Unattempted |
|---|---:|---:|---:|---:|---:|---:|---:|
| Unclassified in prior evidence | 19 | 19 | 19 | 0 | 0 | 19 | 0 |
| Video.js | 12 | 12 | 12 | 0 | 0 | 12 | 0 |
| Dailymotion | 6 | 6 | 6 | 0 | 0 | 6 | 0 |
| Hls.js | 4 | 4 | 4 | 0 | 0 | 4 | 0 |
| Vimeo | 4 | 4 | 4 | 0 | 0 | 4 | 0 |
| YouTube | 4 | 4 | 4 | 0 | 0 | 4 | 0 |
| JWPlayer | 3 | 3 | 3 | 0 | 0 | 3 | 0 |
| Novus | 3 | 3 | 3 | 0 | 0 | 3 | 0 |
| Radiant | 3 | 2 | 2 | 0 | 0 | 3 | 0 |
| Flowplayer | 2 | 2 | 2 | 0 | 0 | 2 | 0 |
| Tego | 2 | 2 | 2 | 0 | 0 | 2 | 0 |
| Bradmax | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| Cloudflare Stream | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| Dacast | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| HTML5 | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| OpenCaster | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| StreamBrothers | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| StreamcoMedia | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| Wix | 1 | 1 | 1 | 0 | 0 | 1 | 0 |
| pro-fhi | 1 | 1 | 1 | 0 | 0 | 1 | 0 |

## Provider development decisions

Telemicro 5 was the first and only cold-process route. The receipt contains two page starts and a same-tab repeat marker. Attribution stayed unknown. This does not establish an embedded player reload or a Radiant fault. Digital 15 and Telecentro 13 completed their catalog pages on the warm process. Use Telemicro as the Radiant representative because its earlier Bravia trial recorded successful playback. Reconcile the shared route/frame rules from PR #16 after checking the current official destination and frame. Compare direct official-page entry and catalog entry before attributing the cold navigation ambiguity to a player. [Radiant draft](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/16)

Bizz, RHT, Madras and Fusion completed their catalog pages. Their application candidate reports contained no positive candidate, and the receipt contained no browser media positions. The closest next comparison is Bizz and RHT on their official publisher pages, one for each historically recorded hosted Video.js embed. Reuse exact parent/frame matching and a shared browser-owned layout path if the current source evidence shows the same defect. Keep same-page Video.js from #17 a separate case until those player identities are confirmed. [Hosted Video.js draft](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/5) · [Known-family draft](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/pull/17)

Direct catalog and broadcaster reads from the workspace returned a proxy CONNECT 403. Current publisher link and embed identity therefore remain open for the consolidated Bravia candidate. The directory sweep establishes a usable catalog navigation baseline, with no source or player failure demonstrated across the families. [Provider reconciliation](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/blob/b4761e861d5fbba0b0e2438e8e1607cfd1ac2100/docs/LIVE_TV_CAPTURE_AND_PROVIDER_RECONCILIATION_2026-12-08.md)

## Evidence

- Original [sanitized directory receipt](directory-sweep.json) and [per-channel CSV](channel-results.csv).
- [Run and SHA-256 provenance](provenance.json).
- Original [Actions archive](https://github.com/kenz-01/kulchaflo-tv-browser-mk2/actions/runs/48189380839/artifacts/16232451822) expires at 2026-12-10T00:05:59Z.
