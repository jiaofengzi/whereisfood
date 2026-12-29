from __future__ import annotations

import json
import math
import os
import urllib.parse
import urllib.request
from typing import Dict, Optional

from .models import TRAVEL_MODE_LABELS, TRAVEL_MODES, TravelEstimate
from .providers import get_amap_key

USER_AGENT = "WhereIsFood/0.1.0"

# Road detour factor (actual route vs straight-line distance) and typical urban speed (m/min)
MODE_HEURISTICS = {
    "walking": {"detour": 1.28, "speed_m_per_min": 75.0, "overhead_min": 1.0},    # ~4.5 km/h
    "cycling": {"detour": 1.25, "speed_m_per_min": 230.0, "overhead_min": 2.0},   # ~13.8 km/h + unlock/park
    "driving": {"detour": 1.32, "speed_m_per_min": 420.0, "overhead_min": 5.0},   # ~25 km/h urban + parking
    "transit": {"detour": 1.35, "speed_m_per_min": 310.0, "overhead_min": 9.0},   # walk to station + wait + ride
}


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    """Great-circle distance between two WGS-84 coordinates in meters."""
    r = 6371000.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    return int(round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))))


def normalize_travel_mode(mode: Optional[str]) -> str:
    if not mode:
        return "walking"
    m = mode.strip().lower()
    aliases = {
        "walk": "walking",
        "foot": "walking",
        "步行": "walking",
        "走路": "walking",
        "bike": "cycling",
        "bicycle": "cycling",
        "ride": "cycling",
        "骑行": "cycling",
        "骑车": "cycling",
        "单车": "cycling",
        "电动车": "cycling",
        "drive": "driving",
        "car": "driving",
        "taxi": "driving",
        "驾车": "driving",
        "开车": "driving",
        "打车": "driving",
        "网约车": "driving",
        "bus": "transit",
        "subway": "transit",
        "metro": "transit",
        "public": "transit",
        "公交": "transit",
        "地铁": "transit",
        "公共交通": "transit",
        "公交地铁": "transit",
    }
    if m in TRAVEL_MODES:
        return m
    return aliases.get(m, "walking")


def estimate_heuristic(lat1: float, lng1: float, lat2: float, lng2: float, mode: str) -> TravelEstimate:
    mode = normalize_travel_mode(mode)
    straight = haversine_m(lat1, lng1, lat2, lng2)
    cfg = MODE_HEURISTICS[mode]
    road_dist = int(round(straight * cfg["detour"]))
    if straight < 50:
        duration = 1
    else:
        duration = max(1, int(math.ceil(road_dist / cfg["speed_m_per_min"] + cfg["overhead_min"])))
    return TravelEstimate(
        mode=mode,
        mode_label=TRAVEL_MODE_LABELS[mode],
        distance_m=road_dist,
        duration_min=duration,
        provider="heuristic",
        route_note="按城市路网曲折系数与平均速度估算",
    )


def _fetch_json(url: str, timeout: float = 3.5) -> Optional[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None


def _estimate_amap(
    lat1: float, lng1: float, lat2: float, lng2: float, mode: str, city: str = ""
) -> Optional[TravelEstimate]:
    amap_key = get_amap_key()
    if not amap_key:
        return None
    origin = f"{lng1:.6f},{lat1:.6f}"
    dest = f"{lng2:.6f},{lat2:.6f}"

    if mode == "walking":
        url = "https://restapi.amap.com/v3/direction/walking?" + urllib.parse.urlencode(
            {"key": amap_key, "origin": origin, "destination": dest}
        )
        data = _fetch_json(url)
        paths = ((data or {}).get("route") or {}).get("paths") or []
        if paths:
            return TravelEstimate(
                mode=mode,
                mode_label=TRAVEL_MODE_LABELS[mode],
                distance_m=int(float(paths[0]["distance"])),
                duration_min=max(1, int(math.ceil(float(paths[0]["duration"]) / 60.0))),
                provider="amap",
                route_note="高德实时步行导航估算",
            )
    elif mode == "cycling":
        url = "https://restapi.amap.com/v4/direction/bicycling?" + urllib.parse.urlencode(
            {"key": amap_key, "origin": origin, "destination": dest}
        )
        data = _fetch_json(url)
        paths = ((data or {}).get("data") or {}).get("paths") or []
        if paths:
            return TravelEstimate(
                mode=mode,
                mode_label=TRAVEL_MODE_LABELS[mode],
                distance_m=int(float(paths[0]["distance"])),
                duration_min=max(1, int(math.ceil(float(paths[0]["duration"]) / 60.0))),
                provider="amap",
                route_note="高德实时骑行导航估算",
            )
    elif mode == "driving":
        url = "https://restapi.amap.com/v3/direction/driving?" + urllib.parse.urlencode(
            {"key": amap_key, "origin": origin, "destination": dest, "strategy": 0}
        )
        data = _fetch_json(url)
        paths = ((data or {}).get("route") or {}).get("paths") or []
        if paths:
            return TravelEstimate(
                mode=mode,
                mode_label=TRAVEL_MODE_LABELS[mode],
                distance_m=int(float(paths[0]["distance"])),
                duration_min=max(1, int(math.ceil(float(paths[0]["duration"]) / 60.0))),
                provider="amap",
                route_note="高德实时驾车路况估算",
            )
    elif mode == "transit" and city:
        url = "https://restapi.amap.com/v3/direction/transit/integrated?" + urllib.parse.urlencode(
            {"key": amap_key, "origin": origin, "destination": dest, "city": city}
        )
        data = _fetch_json(url)
        transits = ((data or {}).get("route") or {}).get("transits") or []
        if transits:
            return TravelEstimate(
                mode=mode,
                mode_label=TRAVEL_MODE_LABELS[mode],
                distance_m=int(float(transits[0]["distance"])),
                duration_min=max(1, int(math.ceil(float(transits[0]["duration"]) / 60.0))),
                provider="amap",
                route_note="高德实时公交/地铁路线估算",
            )
    return None


def _estimate_osrm(lat1: float, lng1: float, lat2: float, lng2: float, mode: str) -> Optional[TravelEstimate]:
    profile_map = {"walking": "foot", "cycling": "bike", "driving": "driving"}
    profile = profile_map.get(mode)
    if not profile:
        return None
    url = (
        f"https://router.project-osrm.org/route/v1/{profile}/"
        f"{lng1:.6f},{lat1:.6f};{lng2:.6f},{lat2:.6f}?overview=false"
    )
    data = _fetch_json(url, timeout=3.0)
    routes = (data or {}).get("routes") or []
    if not routes:
        return None
    dist = int(round(float(routes[0]["distance"])))
    dur_min = max(1, int(math.ceil(float(routes[0]["duration"]) / 60.0)))
    return TravelEstimate(
        mode=mode,
        mode_label=TRAVEL_MODE_LABELS[mode],
        distance_m=dist,
        duration_min=dur_min,
        provider="osrm",
        route_note="OSRM 真实路网估算",
    )


def estimate_travel(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    mode: str = "walking",
    city: str = "",
    use_live_routing: bool = False,
) -> TravelEstimate:
    """Estimate travel distance & duration for the chosen mode."""
    mode = normalize_travel_mode(mode)
    if use_live_routing:
        amap = _estimate_amap(lat1, lng1, lat2, lng2, mode, city=city)
        if amap:
            return amap
        osrm = _estimate_osrm(lat1, lng1, lat2, lng2, mode)
        if osrm:
            return osrm
    return estimate_heuristic(lat1, lng1, lat2, lng2, mode)


def estimate_all_modes(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    primary_mode: str = "walking",
    city: str = "",
    use_live_routing: bool = False,
) -> Dict[str, TravelEstimate]:
    """Compute estimates for all 4 travel modes (using live routing for the primary mode if enabled)."""
    primary = normalize_travel_mode(primary_mode)
    result: Dict[str, TravelEstimate] = {}
    for m in TRAVEL_MODES:
        result[m] = estimate_travel(
            lat1,
            lng1,
            lat2,
            lng2,
            mode=m,
            city=city,
            use_live_routing=(use_live_routing and m == primary),
        )
    return result
