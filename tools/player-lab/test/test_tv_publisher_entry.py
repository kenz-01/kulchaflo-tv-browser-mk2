"""Synthetic boundary fixtures using the actual application logger format."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "scripts"), *sys.path]):
    import tv_publisher_entry as entry

TELE = "telemicro-canal-5"
RHT = "rht-radio-haute-tension-tv"
BIZZ = "bizz-tv"
ZNS = "zns-tv"
BASE = 1796800000
CATALOG = f"https://kulchaflo.com/channels/{TELE}/"
PUBLISHER = entry.PUBLISHERS[TELE]


def line(offset, tag, message, pid="100"):
    return f"{1796800000 + offset:.3f} {pid} 200 I KfMkIIGV:{tag}: {message}"


def navigation(offset, url=PUBLISHER, tab="tab-a"):
    return line(offset, "GvNav", f"page start tabId={tab} url={url}")


def media(offset, tab="tab-a", activation=True):
    result = [line(offset, "GvExt", f"media observer message tabId={tab} type=media-evidence phase=load pageUrl={PUBLISHER} candidateCount=1 source=listener")]
    if activation:
        result.append(line(offset + 1, "GvBrowserMedia", f"browser media session activated tabId={tab}"))
    result += [line(offset + 2, "GvBrowserMedia", f"browser media position tabId={tab} position=10.0 duration=500.0 rate=1.0"),
               line(offset + 4, "GvBrowserMedia", f"browser media position tabId={tab} position=12.0 duration=500.0 rate=1.0")]
    return result


class PublisherIdentityTests(unittest.TestCase):
    def test_correct_trinidad_bizz_only(self):
        self.assertEqual(entry.classify_entry(BIZZ, "https://bizzmedia.biz/"), "publisher")
        for wrong in ("https://biztv.com/watch-biztv/", "https://c.streamhoster.com/embed/media/fixture",
                      "https://bizzmedia.biz.attacker.example/", "https://bizzmedia.biz@evil.example/",
                      "http://bizzmedia.biz/", "https://bizzmedia.biz:444/", "https://bizzmedia.biz/?redirect=1"):
            self.assertIsNone(entry.classify_entry(BIZZ, wrong))

    def test_official_anchor_identity_and_ambiguity(self):
        catalog = "https://kulchaflo.com/channels/bizz-tv/"
        links = [{"href": "https://biztv.com/watch-biztv/"}, {"href": "https://bizzmedia.biz/?utm_source=KulchaFlo"}]
        self.assertEqual(entry.select_official_link(BIZZ, catalog, links)["link_index"], 1)
        self.assertEqual(entry.select_official_link(BIZZ, catalog, links[:1])["status"], "not_found")
        self.assertEqual(entry.select_official_link(BIZZ, catalog, links + links)["status"], "ambiguous")
        self.assertEqual(entry.select_official_link(BIZZ, PUBLISHER, links)["status"], "wrong_catalog")

    def frame(self, provider=TELE, url=None, main_url=None, frames=None, **options):
        main = {"id": "main", "url": main_url or entry.PUBLISHERS[provider]}
        frames = frames if frames is not None else [{"id": "video-1", "parentId": "main", "url": url or entry.FRAME_URLS[TELE]}]
        return entry.select_player_frame(provider, main, frames, **options)

    def test_telemicro_exact_frame_and_parent_only(self):
        self.assertEqual(self.frame()["status"], "exact_publisher_declared_frame")
        for wrong in ("https://telemicro.com.do/players/15tv/index.php",
                      "https://telemicro.com.do/players/5tv/other.php",
                      "https://evil.example/players/5tv/index.php",
                      "https://telemicro.com.do/players/5tv/index.php?autoplay=1"):
            self.assertEqual(self.frame(url=wrong)["status"], "not_found")
        self.assertEqual(self.frame(main_url=entry.PUBLISHERS[RHT])["status"], "wrong_publisher")

    def test_ambiguous_and_nested_frames_rejected(self):
        frame = {"id": "video", "parentId": "main", "url": entry.FRAME_URLS[TELE]}
        self.assertEqual(self.frame(frames=[frame, {**frame, "id": "other"}])["status"], "ambiguous")
        self.assertEqual(self.frame(frames=[{**frame, "parentId": "advertisement"}])["status"], "not_found")
        self.assertEqual(self.frame(frames=[frame, {"id": "video", "url": "about:blank"}])["status"], "ambiguous_frame_identity")

    def test_rht_video_pin_excludes_radio_and_other_video_ids(self):
        # Synthetic IDs, NOT a claim about the current public RHT video ID.
        video = "https://player.infomaniak.com/embed/fixture-rht-video"
        radio = "https://player-radio.infomaniak.com/embed/fixture-rht-radio"
        frames = [{"id": "radio", "parentId": "main", "url": radio},
                  {"id": "video", "parentId": "main", "url": video}]
        self.assertEqual(self.frame(RHT, frames=frames)["status"], "unknown_exact_video_frame")
        self.assertEqual(self.frame(RHT, frames=frames, pinned_rht_url=radio)["status"], "unknown_exact_video_frame")
        result = self.frame(RHT, frames=frames, pinned_rht_url=video)
        self.assertEqual(result["frame_id"], "video")
        self.assertNotIn(video, json.dumps(result))
        self.assertEqual(self.frame(RHT, frames=frames[:1], pinned_rht_url=video)["status"], "not_found")
        self.assertEqual(self.frame(RHT, frames=frames, pinned_rht_url=video + "-other")["status"], "not_found")
        self.assertEqual(self.frame(RHT, frames=frames + [{"id": "other-video", "parentId": "main", "url": video + "-other"}], pinned_rht_url=video)["status"], "ambiguous_video_frames")

    def test_bizz_unknown_and_no_cross_provider_activation(self):
        self.assertEqual(self.frame(BIZZ)["status"], "unknown_current_player_technology")
        self.assertEqual(self.frame(ZNS)["status"], "not_found")
        self.assertEqual(self.frame(url=entry.FRAME_URLS[ZNS])["status"], "not_found")
        self.assertEqual(self.frame()["runtime_helper_eligibility"], "reproduction_required")

    def test_rht_query_identity_is_compared_in_memory_without_disclosure(self):
        video = "https://player.infomaniak.com/embed/fixture?opaque=fixture-secret"
        frames = [{"id": "video", "parentId": "main", "url": video}]
        result = self.frame(RHT, frames=frames, pinned_rht_url=video)
        self.assertEqual(result["status"], "exact_publisher_declared_frame")
        self.assertNotIn("fixture-secret", json.dumps(result))
        self.assertEqual(self.frame(RHT, frames=frames, pinned_rht_url=video + "-other")["status"], "not_found")


class EntryAttributionTests(unittest.TestCase):
    def parse(self, lines, mode="direct", **kwargs):
        defaults = dict(expected_pid="100", process_continuity="yes")
        if mode == "official_link":
            defaults.update(pre_dispatch_epoch=1796800010.0, catalog_tab="tab-a", catalog_navigation_epoch=1796800000.0)
        defaults.update(kwargs)
        return entry.observe_entry("\n".join(lines), TELE, mode, **defaults)

    def link_log(self, tab="tab-a"):
        return [navigation(0, CATALOG), *media(1), navigation(11, tab=tab), *media(12, tab)]

    def test_catalog_and_direct_entries_are_separate(self):
        result = self.parse([navigation(0, CATALOG), *media(1)], "catalog")
        self.assertEqual(result["route_scope"], "catalog")
        result = self.parse([navigation(0, CATALOG), *media(1)])
        self.assertEqual(result["route_event_association"], "requested_route_mismatch")
        self.assertEqual(result["media_time_progression"], "unknown")

    def test_all_four_direct_provider_routes_share_the_existing_boundaries(self):
        for provider, url in entry.PUBLISHERS.items():
            with self.subTest(provider=provider):
                logs = [navigation(0, url), *media(34)]
                result = entry.observe_entry("\n".join(logs), provider, "direct",
                                             expected_pid="100", process_continuity="cold_process_launched")
                self.assertEqual(result["media_time_progression"], "observed")
                self.assertEqual(result["page_start_to_confirmed_progression_ms"], 38000.0)
                self.assertEqual(result["navigation_reference"]["tab"], "tab-a")

    def test_official_link_starts_a_fresh_measurement(self):
        result = self.parse(self.link_log(), "official_link")
        self.assertEqual(result["link_boundary_status"], "pre_dispatch_catalog_to_publisher_associated")
        self.assertEqual(result["media_time_progression"], "observed")
        self.assertEqual(result["media_position_samples"], 2)
        self.assertEqual(result["page_start_to_confirmed_progression_ms"], 5000.0)
        self.assertEqual(result["frame_media_session_association"], "unknown_no_frame_or_session_instance_id")
        self.assertEqual(result["input_causation"], "not_established")

    def test_stale_missing_marker_or_failed_dispatch_cannot_associate(self):
        for changes in ({"pre_dispatch_epoch": None}, {"pre_dispatch_epoch": 1796799999.0},
                        {"pre_dispatch_epoch": 1796800011.0}, {"catalog_navigation_epoch": 1796799999.0},
                        {"command_status": "command_failed"}, {"capture_status": "truncated"}):
            with self.subTest(changes=changes):
                result = self.parse(self.link_log(), "official_link", **changes)
                self.assertEqual(result["link_boundary_status"], "unknown")
                self.assertNotEqual(result["media_time_progression"], "observed")

    def test_catalog_reference_cannot_be_replaced_by_a_later_navigation(self):
        for url in (CATALOG, "https://kulchaflo.com/channels/bizz-tv/"):
            result = self.parse([navigation(0, CATALOG), navigation(5, url), navigation(11), *media(12)], "official_link")
            self.assertEqual(result["link_boundary_status"], "unknown")

    def test_new_tab_needs_explicit_source_edge(self):
        lines = self.link_log("tab-new")
        self.assertEqual(self.parse(lines, "official_link")["link_boundary_status"], "unknown")
        lines.insert(5, line(10.5, "GvNav", f"new session sourceTabId=tab-a uri={PUBLISHER} newTabId=tab-new"))
        self.assertEqual(self.parse(lines, "official_link")["media_time_progression"], "observed")
        self.assertEqual(self.parse([item.replace("sourceTabId=tab-a ", "sourceTabId=tab-old ") for item in lines], "official_link")["link_boundary_status"], "unknown")

    def test_retained_session_wrong_pid_wrong_tab_or_incomplete_capture_unknown(self):
        for lines, changes in (([navigation(0), *media(1, activation=False)], {}),
                               ([navigation(0), *media(1, "other-tab")], {}),
                               ([navigation(0), *media(1)], {"expected_pid": "999"}),
                               ([navigation(0), *media(1)], {"process_continuity": "unknown"}),
                               ([navigation(0), *media(1)], {"capture_status": "truncated"})):
            self.assertNotEqual(self.parse(lines, **changes)["media_time_progression"], "observed")

    def test_later_same_route_start_does_not_replace_original_navigation_reference(self):
        result = self.parse([navigation(0), navigation(10), *media(11)])
        self.assertEqual(result["repeated_same_route_page_start"], "yes")
        self.assertEqual(result["route_transition_status"], "repeated_same_route_page_start")
        self.assertEqual(result["navigation_reference"]["navigation_epoch"], 1796800000.0)
        self.assertEqual(result["media_time_progression"], "observed")
        self.assertEqual(result["media_progression_page_start_epoch"], 1796800010.0)
        self.assertEqual(result["player_instance_reload"], "unknown_no_player_instance_identity")

    def test_session_cycle_and_media_reset_are_separate_from_navigation(self):
        logs = [navigation(0), *media(1),
                line(6, "GvBrowserMedia", "browser media session deactivated tabId=tab-a"),
                *media(7)]
        result = self.parse(logs)
        self.assertEqual(result["media_session_cycle"], "observed")
        self.assertEqual(result["repeated_same_route_page_start"], "no")
        self.assertEqual(result["media_time_counter_reset"], "not_observed")
        logs = [navigation(0), *media(1),
                line(6, "GvBrowserMedia", "browser media position tabId=tab-a position=1.0 duration=500.0 rate=1.0")]
        result = self.parse(logs)
        self.assertEqual(result["media_time_counter_reset"], "observed")
        self.assertEqual(result["media_session_cycle"], "not_observed")
        self.assertEqual(result["player_instance_reload"], "unknown_no_player_instance_identity")

    def test_missing_epoch_cannot_hide_a_route_change(self):
        lines = self.link_log()
        lines.insert(1, "100 200 I KfMkIIGV:GvNav: page start tabId=tab-a url=" + PUBLISHER)
        self.assertEqual(self.parse(lines, "official_link")["link_boundary_status"], "unknown")

    def test_empty_successful_dump_is_not_measurement_and_no_raw_urls_returned(self):
        self.assertNotEqual(self.parse([])["measurement_status"], "measured")
        result = self.parse([navigation(0), *media(1)])
        self.assertNotIn("https://", json.dumps(result))
        self.assertEqual(result["physical_bravia_acceptance"], "not_tested")

    def test_player_state_is_provider_pid_tab_and_marker_scoped(self):
        zns_page = entry.PUBLISHERS[ZNS]
        reference = {"pid": "100", "tab": "tab-a", "navigation_epoch": 1796800000.0}
        state = line(1, "GvMedia", "zns helper phase=zns-embedded-observed mode=browser-first tabId=tab-a ready=4 paused=false muted=true volume=0.0 networkState=2 mediaError=0 sourcePresent=true rendered=yes autoplay=false controls=true")
        text = "\n".join([navigation(0, zns_page), state])
        baseline = entry.scoped_player_state(text, ZNS, reference)
        self.assertEqual((baseline["status"], baseline["paused"], baseline["muted"], baseline["volume_state"]),
                         ("observed", False, True, "zero_volume"))
        self.assertEqual(baseline["actual_audible_output"], "not_tested")
        self.assertEqual(entry.scoped_player_state(text, TELE, reference)["status"],
                         "not_instrumented_for_provider")
        self.assertEqual(entry.scoped_player_state(text, ZNS, {**reference, "tab": "wrong"})["status"], "unknown")
        self.assertEqual(entry.scoped_player_state(text, ZNS, reference, capture_status="truncated")["status"], "unknown")
        self.assertEqual(entry.scoped_player_state(text, ZNS, reference, after_epoch=1796800002.0)["reason"],
                         "no_state_sample_after_boundary")

    def test_generic_browser_media_state_is_route_bound_and_not_dom_or_audio_proof(self):
        reference = {"pid": "100", "tab": "tab-a", "navigation_epoch": 1796800000.0}
        rows = [navigation(0),
                line(1, "GvBrowserMedia", "browser media session activated tabId=tab-a"),
                line(2, "GvBrowserMedia", "browser media play tabId=tab-a"),
                line(3, "GvBrowserMedia", "browser media pause tabId=tab-a"),
                line(4, "GvBrowserMedia", "browser media play tabId=other-tab"),
                line(5, "GvBrowserMedia", "browser media stop tabId=tab-a", pid="999")]
        state = entry.browser_media_session_state("\n".join(rows), TELE, reference)
        self.assertEqual((state["status"], state["playback_state"], state["session_state"]),
                         ("observed", "paused", "active"))
        self.assertEqual(state["frame_or_player_state"], "unknown_not_a_dom_paused_property")
        self.assertEqual(state["actual_audible_output"], "not_tested")
        self.assertEqual(entry.browser_media_session_state("\n".join(rows), TELE, reference,
                                                            after_epoch=BASE + 2.5)["playback_state"], "paused")
        self.assertEqual(entry.browser_media_session_state("\n".join(rows), TELE, reference,
                                                            after_epoch=BASE + 3.5)["reason"],
                         "no_post_boundary_session_state")
        self.assertEqual(entry.browser_media_session_state("\n".join(rows), TELE, reference,
                                                            capture_status="truncated")["reason"],
                         "capture_incomplete")

    def test_generic_browser_media_state_rejects_changed_navigation_and_supports_catalog_scope(self):
        reference = {"pid": "100", "tab": "tab-a", "navigation_epoch": 1796800000.0}
        logs = [navigation(0, CATALOG),
                line(1, "GvBrowserMedia", "browser media session activated tabId=tab-a"),
                line(2, "GvBrowserMedia", "browser media play tabId=tab-a")]
        catalog_state = entry.browser_media_session_state("\n".join(logs), TELE, reference, entry="catalog")
        self.assertEqual(catalog_state["playback_state"], "playing")
        self.assertEqual(entry.browser_media_session_state("\n".join(logs), TELE, reference)["reason"],
                         "publisher_navigation_not_attributed")
        logs += [navigation(6, PUBLISHER)]
        changed = entry.browser_media_session_state("\n".join(logs), TELE, reference,
                                                    entry="catalog", after_epoch=BASE + 5)
        self.assertEqual(changed["reason"], "top_level_page_start_after_boundary")

    def test_generic_browser_media_state_never_rebinds_after_same_route_page_start(self):
        reference = {"pid": "100", "tab": "tab-a", "navigation_epoch": 1796800000.0}
        logs = [navigation(0, PUBLISHER), navigation(1, PUBLISHER),
                line(2, "GvBrowserMedia", "browser media play tabId=tab-a")]
        state = entry.browser_media_session_state("\n".join(logs), TELE, reference)
        self.assertEqual(state["reason"], "multiple_top_level_page_starts_same_tab")
        self.assertTrue(state["navigation_reference_preserved"])
        post_boundary = entry.browser_media_session_state("\n".join(logs), TELE, reference,
                                                           after_epoch=BASE + 0.5)
        self.assertEqual(post_boundary["reason"], "top_level_page_start_after_boundary")

    def test_post_input_progression_uses_only_fresh_samples_and_separates_reset(self):
        zns_page = entry.PUBLISHERS[ZNS]
        reference = {"pid": "100", "tab": "tab-a", "navigation_epoch": 1796800000.0}
        rows = [navigation(0, zns_page),
                line(1, "GvBrowserMedia", "browser media session activated tabId=tab-a"),
                line(2, "GvBrowserMedia", "browser media position tabId=tab-a position=100 duration=500 rate=1"),
                line(10, "GvBrowserMedia", "browser media position tabId=tab-a position=10 duration=500 rate=1"),
                line(12, "GvBrowserMedia", "browser media position tabId=tab-a position=12 duration=500 rate=1")]
        result = entry.media_progression_after_boundary("\n".join(rows), ZNS, reference, BASE + 5)
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["sample_count"], 2)
        self.assertEqual(result["counter_reset"], "not_observed")
        reset = entry.media_progression_after_boundary("\n".join(rows), ZNS, reference, BASE + 1)
        self.assertEqual(reset["reason"], "post_boundary_counter_reset_observed")
        self.assertEqual(reset["counter_reset"], "observed")

    def test_post_input_page_start_and_session_events_remain_distinct(self):
        zns_page = entry.PUBLISHERS[ZNS]
        reference = {"pid": "100", "tab": "tab-a", "navigation_epoch": 1796800000.0}
        rows = [navigation(0, zns_page),
                line(6, "GvNav", f"page start tabId=tab-a url={zns_page}"),
                line(7, "GvBrowserMedia", "browser media session deactivated tabId=tab-a"),
                line(8, "GvBrowserMedia", "browser media session activated tabId=tab-a"),
                line(9, "GvBrowserMedia", "browser media position tabId=tab-a position=1 duration=500 rate=1"),
                line(11, "GvBrowserMedia", "browser media position tabId=tab-a position=3 duration=500 rate=1")]
        progress = entry.media_progression_after_boundary("\n".join(rows), ZNS, reference, BASE + 5)
        sessions = entry.media_session_events_after_boundary("\n".join(rows), reference, BASE + 5)
        self.assertEqual(progress["status"], "unknown")
        self.assertEqual(progress["reason"], "top_level_page_start_after_boundary")
        self.assertEqual(progress["top_level_page_start_after_boundary"], "observed_same_route")
        self.assertEqual(sessions["status"], "deactivation_then_reactivation")
        self.assertEqual(sessions["events"], ["deactivated", "activated"])


if __name__ == "__main__":
    unittest.main()
