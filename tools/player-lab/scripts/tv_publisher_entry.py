"""Offline catalog/publisher attribution for the four-provider comparison.

No network, device commands or app interventions. Feed fresh, bounded captures
from the existing harness; source snapshots and app telemetry are independent.
"""
import hashlib
import importlib.util
import math
import re
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

_SPEC = importlib.util.spec_from_file_location(
    "entry_sweep", Path(__file__).with_name("tv-live-directory-sweep.py"))
sweep = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sweep)

# Exact pages from review 6251859115; no inferred US BizTV mapping.
PUBLISHERS = {
    "telemicro-canal-5": "https://telemicro.com.do/telemicro-en-vivo/",
    "rht-radio-haute-tension-tv": "https://rhtguadeloupe.fr/live-video/",
    "bizz-tv": "https://bizzmedia.biz/",
    "zns-tv": "https://znsbahamas.com/",
}
FRAME_URLS = {
    "telemicro-canal-5": "https://telemicro.com.do/players/5tv/index.php",
    "zns-tv": "https://player.streamcomedia.com/html5/znstv",
}
ZNS_PLAYER_STATE = re.compile(
    r"\bready(?:State)?=([0-4]) paused=(true|false) muted=(true|false) "
    r"volume=(0(?:\.\d+)?|1(?:\.0+)?)\b.*?"
    r"\bnetworkState=([0-3]) mediaError=(-1|[0-4]) sourcePresent=(true|false) "
    r"rendered=(yes|no|unknown) autoplay=(true|false) controls=(true|false)\b"
)


def scoped_player_state(text, provider, reference, *, capture_status="complete", after_epoch=None):
    """Return only existing exact-route, exact-PID, exact-tab accessible state.

    ZNS currently has source-scoped DOM snapshots. Other providers expose no
    equivalent paused/mute/volume API through the app log, so their state stays
    unknown and their screenshots are left for visual review.
    """
    unknown = {"status": "unknown", "muted": None, "volume": None, "volume_state": "unknown",
               "paused": None, "autoplay": None, "controls": None, "rendered": "unknown",
               "ready_state": None, "media_error": None, "actual_audible_output": "not_tested"}
    if provider != "zns-tv":
        return {**unknown, "status": "not_instrumented_for_provider",
                "source": "no provider-scoped accessible player-state telemetry"}
    if capture_status != "complete":
        return {**unknown, "reason": "capture_incomplete"}
    if (not isinstance(reference, dict) or not reference.get("pid") or not reference.get("tab")
            or not isinstance(reference.get("navigation_epoch"), (int, float))):
        return {**unknown, "reason": "route_pid_or_tab_reference_unavailable"}

    starts = [event for event in _events(text) if event["message"].startswith("page start ")
              and event["pid"] == reference["pid"] and event["tab"] == reference["tab"]
              and event["epoch"] is not None and event["epoch"] >= reference["navigation_epoch"]]
    if not starts or classify_entry(provider, starts[0]["url"]) != "publisher":
        return {**unknown, "reason": "publisher_navigation_not_attributed"}
    if after_epoch is not None and any(event["epoch"] > after_epoch for event in starts):
        return {**unknown, "reason": "top_level_page_start_after_boundary",
                "tab_association": "yes", "player_instance_association": "unknown_no_player_instance_id"}
    route_end = min((event["epoch"] for event in starts[1:]
                     if classify_entry(provider, event["url"]) != "publisher"), default=None)
    eligible = []
    for index, line in enumerate(text.splitlines()):
        match = sweep.TAG.match(line)
        header = sweep.LOG_HEADER.match(line)
        if not match or match.group(1) != "GvMedia" or not header:
            continue
        epoch, pid = float(header.group(1)), header.group(2)
        message = match.group(2)
        tab = sweep.valid_tab_id(message)
        if (pid != reference["pid"] or tab != reference["tab"]
                or epoch < reference["navigation_epoch"]
                or (route_end is not None and epoch >= route_end)
                or (after_epoch is not None and epoch <= after_epoch)):
            continue
        if not (message.startswith("zns helper phase=zns-embedded-observed mode=browser-first")
                or message.startswith("zns helper phase=zns-embedded-playing mode=browser-first")
                or message.startswith("zns media event=")):
            continue
        state = ZNS_PLAYER_STATE.search(message)
        if state:
            ready, paused, muted, volume, _network, error, _source, rendered, autoplay, controls = state.groups()
            value = float(volume)
            eligible.append((epoch, {"ready_state": int(ready), "paused": paused == "true",
                                     "muted": muted == "true", "volume": value,
                                     "volume_state": "zero_volume" if value == 0 else "nonzero_volume",
                                     "autoplay": autoplay == "true", "controls": controls == "true",
                                     "rendered": rendered,
                                     "media_error": int(error) if int(error) in (1, 2, 3, 4) else None,
                                     "actual_audible_output": "not_tested"}))
    if not eligible:
        return {**unknown, "reason": "no_state_sample_after_boundary" if after_epoch is not None
                else "no_attributed_state_sample", "tab_association": "yes"}
    epoch, state = eligible[-1]
    return {"status": "observed", **state, "tab_association": "yes",
            "player_instance_association": "unknown_no_player_instance_id",
            "state_sample_epoch": epoch}


def media_progression_after_boundary(text, provider, reference, boundary_epoch, *, capture_status="complete"):
    """Find fresh same-tab media-time movement after a pre-input timestamp only."""
    result = {"status": "unknown", "reason": "boundary_or_route_reference_unavailable",
              "sample_count": 0, "counter_reset": "unknown", "top_level_page_start_after_boundary": "unknown",
              "actual_picture": "not_tested"}
    if capture_status != "complete":
        return {**result, "reason": "capture_incomplete"}
    if (not isinstance(reference, dict) or not reference.get("pid") or not reference.get("tab")
            or not isinstance(reference.get("navigation_epoch"), (int, float))
            or not isinstance(boundary_epoch, (int, float)) or not math.isfinite(boundary_epoch)):
        return result
    positions = []
    for line in text.splitlines():
        match = sweep.TAG.match(line)
        header = sweep.LOG_HEADER.match(line)
        if not match or match.group(1) != "GvBrowserMedia" or not header:
            continue
        epoch, pid = float(header.group(1)), header.group(2)
        message = match.group(2)
        position = sweep.POSITION.search(message)
        if (position and pid == reference["pid"] and sweep.valid_tab_id(message) == reference["tab"]
                and epoch > boundary_epoch):
            positions.append((epoch, float(position.group(1))))
    starts = [event for event in _events(text) if event["message"].startswith("page start ")
              and event["pid"] == reference["pid"] and event["tab"] == reference["tab"]
              and event["epoch"] is not None and event["epoch"] > boundary_epoch]
    route_start = "observed_same_route" if any(classify_entry(provider, event["url"]) == "publisher"
                                                for event in starts) else "observed_other_route" if starts else "not_observed"
    if starts:
        return {"status": "unknown", "reason": "top_level_page_start_after_boundary",
                "sample_count": len(positions), "counter_reset": "unknown",
                "top_level_page_start_after_boundary": route_start, "actual_picture": "not_tested"}
    if len(positions) < 2:
        return {**result, "reason": "insufficient_post_boundary_samples", "sample_count": len(positions),
                "top_level_page_start_after_boundary": "not_observed"}
    reset = any(right[1] + 0.25 < left[1] for left, right in zip(positions, positions[1:]))
    advanced = any(right[1] > left[1] + 0.25 for left, right in zip(positions, positions[1:]))
    if reset:
        return {"status": "unknown", "reason": "post_boundary_counter_reset_observed",
                "sample_count": len(positions), "counter_reset": "observed",
                "top_level_page_start_after_boundary": "not_observed", "actual_picture": "not_tested"}
    return {"status": "observed" if advanced else "not_observed_in_short_sample",
            "reason": "post_boundary_positions_advanced" if advanced else "no_increase_in_short_sample",
            "sample_count": len(positions), "counter_reset": "not_observed",
            "top_level_page_start_after_boundary": "not_observed", "actual_picture": "not_tested"}


def media_session_events_after_boundary(text, reference, boundary_epoch, *, capture_status="complete"):
    if capture_status != "complete" or not isinstance(reference, dict) or boundary_epoch is None:
        return {"status": "unknown", "events": []}
    events = []
    for line in text.splitlines():
        match = sweep.TAG.match(line)
        header = sweep.LOG_HEADER.match(line)
        if not match or match.group(1) != "GvBrowserMedia" or not header:
            continue
        epoch, pid = float(header.group(1)), header.group(2)
        message = match.group(2)
        if (pid == reference.get("pid") and sweep.valid_tab_id(message) == reference.get("tab")
                and epoch > boundary_epoch):
            if message.startswith("browser media session activated"):
                events.append("activated")
            elif message.startswith("browser media session deactivated"):
                events.append("deactivated")
    if not events:
        return {"status": "not_observed", "events": []}
    cycle = any(left == "deactivated" and right == "activated"
                for left, right in zip(events, events[1:]))
    return {"status": "deactivation_then_reactivation" if cycle else "events_observed", "events": events}


def browser_media_session_state(text, provider, reference, *, entry="publisher", capture_status="complete",
                                after_epoch=None):
    """Read the app's existing play/pause session events for one route and tab.

    This is GeckoView browser-media session state, not proof of a particular
    embedded player's DOM `paused` property or of picture/audio output.
    """
    unknown = {"status": "unknown", "playback_state": "unknown", "session_state": "unknown",
               "reason": "route_pid_or_tab_reference_unavailable", "actual_audible_output": "not_tested",
               "player_instance_association": "unknown_no_player_instance_id"}
    if capture_status != "complete":
        return {**unknown, "reason": "capture_incomplete"}
    expected_route = "catalog" if entry == "catalog" else "publisher"
    if (provider not in PUBLISHERS or entry not in {"catalog", "publisher"}
            or not isinstance(reference, dict) or not reference.get("pid")
            or not reference.get("tab") or not isinstance(reference.get("navigation_epoch"), (int, float))):
        return unknown

    starts = [event for event in _events(text) if event["message"].startswith("page start ")
              and event["pid"] == reference["pid"] and event["tab"] == reference["tab"]
              and event["epoch"] is not None and event["epoch"] >= reference["navigation_epoch"]]
    if not starts or classify_entry(provider, starts[0]["url"]) != expected_route:
        return {**unknown, "reason": f"{expected_route}_navigation_not_attributed"}
    if after_epoch is not None and any(event["epoch"] > after_epoch for event in starts):
        return {**unknown, "reason": "top_level_page_start_after_boundary"}
    # Keep samples tied to the original navigation reference. Even another
    # same-route PageStart can indicate a new document whose player instance
    # cannot be distinguished from this tab-scoped media event.
    if len(starts) != 1:
        return {**unknown, "reason": "multiple_top_level_page_starts_same_tab",
                "top_level_page_start_count": len(starts), "tab_association": "yes",
                "navigation_reference_preserved": True}

    accepted = []
    for line in text.splitlines():
        tag = sweep.TAG.match(line)
        header = sweep.LOG_HEADER.match(line)
        if not tag or tag.group(1) != "GvBrowserMedia" or not header:
            continue
        epoch, pid = float(header.group(1)), header.group(2)
        message = tag.group(2)
        if (pid != reference["pid"] or sweep.valid_tab_id(message) != reference["tab"]
                or epoch < reference["navigation_epoch"]
                or (after_epoch is not None and epoch <= after_epoch)):
            continue
        event = next((name for name in ("session activated", "session deactivated", "play", "pause", "stop")
                      if message == f"browser media {name} tabId={reference['tab']}"), None)
        if event:
            accepted.append((epoch, event))

    if not accepted:
        return {**unknown, "reason": "no_post_boundary_session_state" if after_epoch is not None
                else "no_attributed_session_state", "tab_association": "yes"}
    session_state = "unknown"
    playback_state = "unknown"
    for _epoch, event in accepted:
        if event == "session activated":
            session_state = "active"
        elif event == "session deactivated":
            session_state = "inactive"
        elif event == "play":
            playback_state = "playing"
        elif event == "pause":
            playback_state = "paused"
        elif event == "stop":
            playback_state = "stopped"
    latest_epoch, latest_event = accepted[-1]
    return {"status": "observed", "playback_state": playback_state, "session_state": session_state,
            "latest_event": latest_event.replace("session ", "session_"), "latest_event_epoch": latest_epoch,
            "sample_count": len(accepted), "tab_association": "yes",
            "frame_or_player_state": "unknown_not_a_dom_paused_property",
            "player_instance_association": "unknown_no_player_instance_id",
            "actual_audible_output": "not_tested"}


def page_identity(raw):
    """Only exact HTTPS page identity; permit the existing attribution query."""
    try:
        parsed = urlsplit(raw)
        if (parsed.scheme != "https" or parsed.username is not None
                or parsed.password is not None or parsed.port not in (None, 443)
                or parsed.fragment or re.search(r"[\s\\]", raw)
                or parsed.query and parse_qsl(parsed.query, keep_blank_values=True) != [("utm_source", "KulchaFlo")]):
            return None
        return parsed.hostname, parsed.path or "/"
    except (ValueError, TypeError):
        return None


def classify_entry(provider, raw):
    publisher = PUBLISHERS[provider]
    if page_identity(raw) == page_identity(publisher):
        return "publisher"
    catalog = f"https://kulchaflo.com/channels/{provider}/"
    if page_identity(raw) == page_identity(catalog):
        return "catalog"
    return None


def select_official_link(provider, page_url, links):
    """Select a unique DOM anchor; never infer a target from link text."""
    if classify_entry(provider, page_url) != "catalog":
        return {"status": "wrong_catalog"}
    matches = [item for item in links if classify_entry(provider, item.get("href", "")) == "publisher"]
    if len(matches) != 1:
        return {"status": "ambiguous" if matches else "not_found"}
    return {"status": "unique_publisher_anchor", "link_index": links.index(matches[0]),
            "activation_status": "not_dispatched"}


def select_player_frame(provider, main_frame, frames, pinned_rht_url=None):
    """Match direct children of the verified official main frame.

    RHT's full URL must first be pinned from a fresh official-page DOM snapshot.
    A hostname alone cannot establish its exact frame or Video.js internals.
    Bizz's player is deliberately unresolved. No raw frame URL is returned.
    """
    if classify_entry(provider, main_frame.get("url", "")) != "publisher" or not main_frame.get("id"):
        return {"status": "wrong_publisher"}
    if provider == "bizz-tv":
        return {"status": "unknown_current_player_technology"}
    expected = FRAME_URLS.get(provider)
    if provider == "rht-radio-haute-tension-tv":
        try:
            pin = urlsplit(pinned_rht_url)
            valid_pin = (pin.scheme == "https" and pin.hostname == "player.infomaniak.com"
                         and pin.port in (None, 443) and pin.username is None
                         and pin.password is None and bool(pin.path.strip("/"))
                         and not pin.fragment and not re.search(r"[\s\\]", pinned_rht_url))
        except (ValueError, TypeError):
            valid_pin = False
        if not valid_pin:
            return {"status": "unknown_exact_video_frame"}
        expected = pinned_rht_url
        video_children = []
        for frame in frames:
            try:
                host = urlsplit(frame.get("url", "")).hostname
            except (ValueError, TypeError):
                host = None
            if frame.get("parentId") == main_frame["id"] and host == "player.infomaniak.com":
                video_children.append(frame)
        if len(video_children) > 1:
            return {"status": "ambiguous_video_frames"}
    matches = [frame for frame in frames
               if frame.get("parentId") == main_frame["id"]
               and frame.get("url") == expected]
    if len(matches) != 1:
        return {"status": "ambiguous" if matches else "not_found"}
    selected = matches[0]
    if not selected.get("id") or sum(frame.get("id") == selected["id"] for frame in frames) != 1:
        return {"status": "ambiguous_frame_identity"}
    return {"status": "exact_publisher_declared_frame", "frame_id": selected["id"],
            "parent_frame_id": main_frame["id"],
            "frame_identity_sha256": hashlib.sha256(expected.encode()).hexdigest(),
            "player_internals": "not_established", "runtime_helper_eligibility": "reproduction_required"}


def _events(text):
    for index, line in enumerate(text.splitlines()):
        tag = sweep.TAG.match(line)
        if not tag or tag.group(1) != "GvNav":
            continue
        header = sweep.LOG_HEADER.match(line)
        message = tag.group(2)
        url = re.search(r"\b(?:url|uri)=(https?://\S+)", message)
        yield {"index": index, "epoch": float(header.group(1)) if header else None,
               "pid": header.group(2) if header else None,
               "tab": sweep.valid_tab_id(message), "message": message,
               "url": url.group(1) if url else ""}


def observe_entry(text, provider, entry, *, expected_pid, process_continuity,
                  capture_status="complete", observation_window_status="complete",
                  command_status="success", pre_dispatch_epoch=None, catalog_tab=None,
                  catalog_navigation_epoch=None):
    """Reuse directory PID/tab/session boundaries for one ORIGINAL route start.

    Official-link activation needs an independently captured pre-dispatch epoch,
    successful key dispatch and the catalog's original tab. A new-tab transition
    also needs GvNav's explicit sourceTabId/newTabId edge. The timestamp is not
    proof of input delivery or causation. Subsequent navigation never rebinds it.
    """
    if provider not in PUBLISHERS or entry not in {"catalog", "official_link", "direct"}:
        raise ValueError("unknown focused provider or entry mode")
    target = "catalog" if entry == "catalog" else "publisher"
    boundary_status = "not_applicable"
    lines = text.splitlines()
    selected = None
    if entry == "official_link":
        boundary_status = "unknown"
        valid_boundary = (isinstance(pre_dispatch_epoch, (int, float))
                          and math.isfinite(pre_dispatch_epoch) and bool(catalog_tab)
                          and isinstance(catalog_navigation_epoch, (int, float))
                          and math.isfinite(catalog_navigation_epoch)
                          and catalog_navigation_epoch < pre_dispatch_epoch
                          and command_status == "success" and capture_status == "complete")
        if valid_boundary:
            events = list(_events(text))
            before = [event for event in events if event["message"].startswith("page start ")
                      and event["epoch"] is not None and event["epoch"] < pre_dispatch_epoch
                      and event["pid"] == expected_pid and event["tab"] == catalog_tab]
            # Most recent pre-input route in the original catalog tab must still
            # be this catalog. A stale marker cannot cross another navigation.
            invalid_start = any(event["message"].startswith("page start ")
                                and (event["epoch"] is None or not event["tab"]
                                     or event["pid"] != expected_pid) for event in events)
            catalog_bound = bool(not invalid_start and before
                                 and before[-1]["epoch"] == catalog_navigation_epoch
                                 and classify_entry(provider, before[-1]["url"]) == "catalog")
            starts = [event for event in events if event["message"].startswith("page start ")
                      and event["epoch"] is not None and event["epoch"] > pre_dispatch_epoch]
            first = starts[0] if starts else None
            if catalog_bound and first and first["pid"] == expected_pid and first["tab"]:
                linked = first["tab"] == catalog_tab
                if not linked:
                    edges = [event for event in events if event["message"].startswith("new session ")
                             and event["epoch"] is not None
                             and pre_dispatch_epoch < event["epoch"] <= first["epoch"]
                             and event["pid"] == expected_pid
                             and f"sourceTabId={catalog_tab} " in event["message"]
                             and re.search(r"\bnewTabId=" + re.escape(first["tab"]) + r"(?:\s|$)", event["message"])
                             and classify_entry(provider, event["url"]) == "publisher"]
                    linked = len(edges) == 1
                if linked and classify_entry(provider, first["url"]) == "publisher":
                    selected = first
                    boundary_status = "pre_dispatch_catalog_to_publisher_associated"
        text = "\n".join(lines[selected["index"]:]) if selected else ""
    result = sweep.parse_observation(
        text, {"id": target}, capture_status,
        observation_window_status=observation_window_status,
        expected_pid=expected_pid, process_continuity=process_continuity,
        route_command_status=command_status if entry != "official_link" or selected else "not_associated",
        route_classifier=lambda raw: classify_entry(provider, raw),
    )
    # IDs are process-local references, never publisher URL or title content.
    first_start = next((event for event in _events(text)
                        if event["message"].startswith("page start ")), None)
    reference = ({"pid": first_start["pid"], "tab": first_start["tab"],
                  "navigation_epoch": first_start["epoch"]}
                 if first_start and result["route_event_association"] == "associated" else None)
    # PageStart repetition is reportable; it is not proof of document/player reload.
    result.pop("same_tab_route_reload_observed", None)
    result["repeated_same_route_page_start"] = (
        "yes" if result["route_transition_status"] == "repeated_same_route_page_start"
        else "unknown" if result["route_transition_status"] == "unknown" else "no")
    result.update({"provider": provider, "entry": entry, "route_scope": target,
                   "navigation_reference": reference,
                   "catalog_reference": {"tab": catalog_tab, "navigation_epoch": catalog_navigation_epoch}
                   if selected else None,
                   "link_boundary_status": boundary_status,
                   "key_dispatch_status": command_status if entry == "official_link" else "not_requested",
                   "input_delivery_time": "unknown", "input_causation": "not_established",
                   "frame_media_session_association": "unknown_no_frame_or_session_instance_id",
                   "player_instance_reload": "unknown_no_player_instance_identity"})
    return result
