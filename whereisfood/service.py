from __future__ import annotations

from typing import Any, Dict, List, Optional

from .db import RestaurantDB
from .models import GeoPoint, RankedRestaurant, Restaurant, SearchFilters
from .providers import (
    detect_ip_location,
    enrich_with_dianping,
    enrich_with_xiaohongshu,
    fetch_amap_restaurants,
    fetch_dianping_via_opencli,
    fetch_osm_restaurants,
    geocode_location,
    get_amap_key,
)
from .ranker import compute_ai_score, rank_restaurants
from .routing import normalize_travel_mode


class WhereIsFoodService:
    """
    3-Stage Golden Pipeline:
      1. Amap POI 2.0 exact-coordinate discovery + real driving/walking/cycling/transit routing
      2. OpenCLI Dianping cross-check (real ratings, review counts, average price, rank badges)
      3. OpenCLI Xiaohongshu 点点 AI summary (signature dishes & warnings from 30-80 notes)
    Gracefully falls back to OSM + local SQLite Dianping DB when offline or unconfigured.
    """

    def __init__(self, db: Optional[RestaurantDB] = None) -> None:
        self.db = db or RestaurantDB()
        self.db.ensure_seeded()

    def resolve_origin(self, filters: SearchFilters) -> GeoPoint:
        if filters.lat is not None and filters.lng is not None:
            return GeoPoint(
                lat=float(filters.lat),
                lng=float(filters.lng),
                label=filters.location or f"{filters.lat:.5f}, {filters.lng:.5f}",
                city=filters.city or "",
            )
        if filters.location:
            pt = geocode_location(filters.location, city=filters.city, allow_network=filters.use_live)
            if pt:
                return pt
        if filters.city:
            pt = geocode_location(filters.city, allow_network=filters.use_live)
            if pt:
                return pt
        if filters.use_live:
            ip_pt = detect_ip_location(allow_network=True)
            if ip_pt:
                return ip_pt
        return GeoPoint(lat=31.2232, lng=121.4459, label="上海静安寺 (默认演示位置)", city="上海")

    def _merge_restaurants(self, primary_list: List[Restaurant], secondary_list: List[Restaurant]) -> List[Restaurant]:
        by_id: Dict[str, Restaurant] = {}
        seen_names = set()
        for r in primary_list + secondary_list:
            key = r.name.strip().lower().replace("·", "").replace(" ", "")
            if r.id in by_id or key in seen_names:
                continue
            by_id[r.id] = r
            seen_names.add(key)
            if r.source != "dianping_local":
                try:
                    self.db.upsert_restaurant(r)
                except Exception:
                    pass
        return list(by_id.values())

    def search(self, filters: SearchFilters) -> Dict[str, Any]:
        origin = self.resolve_origin(filters)
        mode = normalize_travel_mode(filters.travel_mode)
        filters.travel_mode = mode

        live_candidates: List[Restaurant] = []
        data_sources: List[str] = []

        if filters.use_live:
            has_amap = bool(get_amap_key())

            # Stage 1A: Amap POI 2.0 around exact coordinates (most accurate geo & real travel times)
            if has_amap:
                kw = filters.keyword or filters.cuisine
                amap_res = fetch_amap_restaurants(
                    origin.lat,
                    origin.lng,
                    radius_m=filters.radius_m,
                    keyword=kw,
                    limit=20,
                )
                if amap_res:
                    live_candidates.extend(amap_res)
                    data_sources.append("amap_v5")

            # Stage 1B: If Amap isn't configured or returned < 3 hits, query Dianping directly via OpenCLI
            if filters.use_opencli and len(live_candidates) < 3:
                dp_query_parts = []
                if filters.location and "," not in filters.location:
                    dp_query_parts.append(filters.location)
                if filters.cuisine:
                    dp_query_parts.append(filters.cuisine)
                if filters.keyword:
                    dp_query_parts.append(filters.keyword)
                dp_query = " ".join(dp_query_parts).strip() or "美食"
                dp_res = fetch_dianping_via_opencli(
                    keyword=dp_query,
                    city=filters.city or origin.city or None,
                    limit=max(filters.limit + 2, 6),
                    enrich_details=min(filters.limit, 3),
                    fallback_lat=origin.lat,
                    fallback_lng=origin.lng,
                )
                if dp_res:
                    live_candidates.extend(dp_res)
                    if "dianping_opencli" not in data_sources:
                        data_sources.append("dianping_opencli")

            # Stage 1C: Free OSM fallback if still very few hits
            if len(live_candidates) < 2:
                osm_res = fetch_osm_restaurants(origin.lat, origin.lng, radius_m=filters.radius_m)
                if osm_res:
                    live_candidates.extend(osm_res)
                    data_sources.append("osm")

        # Use local seeded DB when offline or when live sources returned very few hits
        local_candidates: List[Restaurant] = []
        if not filters.use_live or len(live_candidates) < 2:
            local_candidates = self.db.list_nearby(origin.lat, origin.lng, filters.radius_m)
            if local_candidates:
                data_sources.append("dianping_local")

        merged = self._merge_restaurants(live_candidates, local_candidates)
        ranked: List[RankedRestaurant] = rank_restaurants(
            candidates=merged,
            user_lat=origin.lat,
            user_lng=origin.lng,
            filters=filters,
            city=origin.city,
            use_live_routing=filters.use_live,
        )

        # Stage 2: Cross-check top Amap hits on real Dianping via OpenCLI & re-score
        if filters.use_live and filters.use_opencli and ranked:
            enriched_any = False
            detail_count = min(max(filters.limit, 3), 4)
            for idx, item in enumerate(ranked[: min(5, len(ranked))]):
                if item.restaurant.source == "amap":
                    ok = enrich_with_dianping(
                        item.restaurant,
                        city=filters.city or origin.city,
                        fetch_detail=(idx < detail_count),
                    )
                    if ok:
                        enriched_any = True
                        try:
                            self.db.upsert_restaurant(item.restaurant)
                        except Exception:
                            pass
                        # Recompute AI score with real Dianping rating & review count
                        new_score, ai_reasons = compute_ai_score(
                            item.restaurant, item.travel, filters.radius_m, len(item.match_reasons)
                        )
                        item.ai_score = new_score
                        for rsn in ai_reasons:
                            if rsn not in item.match_reasons:
                                item.match_reasons.append(rsn)
                        item.match_reasons = item.match_reasons[:4]
            if enriched_any:
                if "dianping_opencli" not in data_sources:
                    data_sources.append("dianping_opencli")
                if (filters.sort_by or "ai").lower() == "ai":
                    ranked.sort(key=lambda x: x.ai_score, reverse=True)
                elif filters.sort_by == "rating":
                    ranked.sort(key=lambda x: (x.restaurant.rating, x.restaurant.review_count), reverse=True)

        # Stage 3: Enrich top 3 results with Xiaohongshu 点点 AI summary (or verified notes fallback)
        if filters.use_live and filters.use_opencli and filters.with_xhs and ranked:
            any_diandian = False
            any_notes = False
            for item in ranked[: min(3, len(ranked))]:
                if enrich_with_xiaohongshu(item.restaurant, limit=2, prefer_diandian=True):
                    if item.restaurant.xhs_ask_summary:
                        any_diandian = True
                    elif item.restaurant.xhs_notes:
                        any_notes = True
            if any_diandian:
                data_sources.append("xiaohongshu_diandian")
            elif any_notes:
                data_sources.append("xiaohongshu_notes")

        return {
            "origin": origin.to_dict(),
            "filters": filters.to_dict(),
            "data_sources": data_sources,
            "total_candidates": len(merged),
            "count": len(ranked),
            "results": [item.to_dict() for item in ranked],
        }
