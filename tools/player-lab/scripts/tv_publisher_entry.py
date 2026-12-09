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
    # The legacy reducer's label denotes repeated same-route PageStart events.
    # That alone cannot prove a document/player reload.
    result["repeated_same_route_page_start"] = result.pop("same_tab_route_reload_observed")
    if result["route_transition_status"] == "same_tab_reload":
        result["route_transition_status"] = "repeated_same_route_page_start"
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
