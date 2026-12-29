from __future__ import annotations

import math
from datetime import datetime
from typing import List, Optional, Tuple

from .models import RankedRestaurant, Restaurant, SearchFilters, TravelEstimate
from .routing import estimate_all_modes, haversine_m, normalize_travel_mode

SPICY_MAP = {
    "none": 0,
    "不辣": 0,
    "0": 0,
    "mild": 1,
    "微辣": 1,
    "1": 1,
    "medium": 2,
    "中辣": 2,
    "2": 2,
    "hot": 3,
    "重辣": 3,
    "特辣": 3,
    "3": 3,
}

SCENE_ALIASES = {
    "一人食": "solo",
    "单人": "solo",
    "一个人": "solo",
    "约会": "date",
    "情侣": "date",
    "聚餐": "group",
    "朋友聚餐": "group",
    "团建": "group",
    "家庭": "family",
    "亲子": "family",
    "带父母": "family",
    "夜宵": "late_night",
    "深夜": "late_night",
    "宵夜": "late_night",
    "商务": "business",
    "宴请": "business",
}

DIETARY_ALIASES = {
    "素食": "vegetarian",
    "纯素": "vegetarian",
    "吃素": "vegetarian",
    "清真": "halal",
    "无海鲜": "no_seafood",
    "不吃海鲜": "no_seafood",
    "海鲜过敏": "no_seafood",
    "无麸质": "gluten_free",
}


def is_open_at(open_hours: str, now: Optional[datetime] = None) -> bool:
    """Check whether a restaurant is currently open based on strings like '11:00-14:00, 17:00-01:30'."""
    if not open_hours or "24" in open_hours:
        return True
    dt = now or datetime.now()
    cur_min = dt.hour * 60 + dt.minute
    segments = [s.strip() for s in open_hours.replace("；", ",").replace(";", ",").split(",") if "-" in s]
    if not segments:
        return True
    for seg in segments:
        try:
            start_s, end_s = [p.strip() for p in seg.split("-", 1)]
            sh, sm = [int(x) for x in start_s.split(":")]
            eh, em = [int(x) for x in end_s.split(":")]
            start_m = sh * 60 + sm
            end_m = eh * 60 + em
            if end_m >= start_m:
                if start_m <= cur_min <= end_m:
                    return True
            else:
                # Overnight hours, e.g. 17:30-01:30
                if cur_min >= start_m or cur_min <= end_m:
                    return True
        except Exception:
            continue
    return False


def matches_filters(
    r: Restaurant,
    filters: SearchFilters,
    straight_dist_m: int,
    travel: TravelEstimate,
) -> Tuple[bool, List[str]]:
    """Apply food, budget, rating, dietary, scene, spicy, and travel-time filters."""
    reasons: List[str] = []

    if straight_dist_m > filters.radius_m:
        return False, []

    if filters.min_rating and r.rating < filters.min_rating:
        return False, []

    if filters.max_price is not None and r.avg_price > filters.max_price:
        return False, []

    if filters.min_price is not None and r.avg_price < filters.min_price:
        return False, []

    if filters.max_duration_min is not None and travel.duration_min > filters.max_duration_min:
        return False, []

    if filters.open_now and not is_open_at(r.open_hours):
        return False, []

    if filters.cuisine:
        target = filters.cuisine.strip().lower()
        haystack = " ".join([r.cuisine] + r.sub_cuisines + r.tags).lower()
        if target not in haystack:
            return False, []
        reasons.append(f"符合菜系「{filters.cuisine}」")

    if filters.keyword:
        kw = filters.keyword.strip().lower()
        blob = " ".join(
            [r.name, r.cuisine, r.address, r.summary]
            + r.sub_cuisines
            + r.tags
            + r.signature_dishes
        ).lower()
        if kw not in blob:
            return False, []
        reasons.append(f"命中关键词「{filters.keyword}」")

    if filters.spicy and filters.spicy.lower() != "any":
        want_spicy = SPICY_MAP.get(filters.spicy.strip().lower())
        if want_spicy is not None:
            if want_spicy == 0 and r.spicy_level > 0:
                return False, []
            if want_spicy > 0 and r.spicy_level < want_spicy:
                return False, []
            spicy_names = {0: "不辣清淡", 1: "微辣", 2: "中辣过瘾", 3: "重辣地道"}
            reasons.append(f"辣度匹配（{spicy_names[want_spicy]}）")

    if filters.dietary:
        for d in filters.dietary:
            norm_d = DIETARY_ALIASES.get(d.strip(), d.strip().lower())
            if norm_d not in [x.lower() for x in r.dietary]:
                return False, []
            reasons.append(f"满足饮食要求「{d}」")

    if filters.scene:
        norm_s = SCENE_ALIASES.get(filters.scene.strip(), filters.scene.strip().lower())
        if norm_s not in [x.lower() for x in r.scenes]:
            return False, []
        reasons.append(f"适合「{filters.scene}」场景")

    if filters.tags:
        joined_tags = " ".join(r.tags + r.signature_dishes).lower()
        for t in filters.tags:
            if t.strip().lower() not in joined_tags:
                return False, []
            reasons.append(f"具备标签「{t}」")

    return True, reasons


def compute_ai_score(
    r: Restaurant,
    travel: TravelEstimate,
    radius_m: int,
    extra_reason_count: int,
) -> Tuple[float, List[str]]:
    """
    Compute a 0-100 AI recommendation score blending:
    - Bayesian-smoothed Dianping rating (prevents 1-review 5.0 bias)
    - Sub-scores (taste weighted highest)
    - Proximity / travel duration decay
    - Popularity & filter match bonus
    """
    reasons: List[str] = []

    # 1. Bayesian rating (prior m=4.2, C=80 reviews)
    prior_mean = 4.2
    prior_weight = 80.0
    bayes_rating = (r.rating * r.review_count + prior_mean * prior_weight) / (r.review_count + prior_weight)
    rating_component = (bayes_rating / 5.0) * 58.0  # up to 58 pts

    # 2. Taste bonus
    taste_component = ((r.taste_score - 3.5) / 1.5) * 10.0
    taste_component = max(0.0, min(10.0, taste_component))

    # 3. Travel time & proximity score (up to 24 pts)
    # 5 min -> ~22 pts, 15 min -> ~16 pts, 30 min -> ~9 pts, 60 min -> ~3 pts
    time_decay = math.exp(-travel.duration_min / 28.0)
    dist_ratio = max(0.0, 1.0 - (travel.distance_m / max(radius_m * 1.4, 500)))
    proximity_component = (0.65 * time_decay + 0.35 * dist_ratio) * 24.0

    # 4. Popularity & curated Dianping bonus (up to 8 pts)
    pop_component = min(6.0, math.log10(max(r.review_count, 1) + 1) * 1.6)
    curated_bonus = 2.0 if r.source == "dianping_local" else 0.5

    total = min(99.5, rating_component + taste_component + proximity_component + pop_component + curated_bonus + extra_reason_count * 0.8)

    if r.rating >= 4.8:
        reasons.append(f"高分口碑 {r.rating:.1f}★（{r.review_count}条评价）")
    elif r.rating >= 4.6:
        reasons.append(f"口碑优良 {r.rating:.1f}★")
    if travel.duration_min <= 10:
        reasons.append(f"{travel.mode_label}仅需约 {travel.duration_min} 分钟")
    elif travel.duration_min <= 20:
        reasons.append(f"{travel.mode_label}约 {travel.duration_min} 分钟直达")
    if "必吃榜" in r.tags or "米其林一星" in r.tags or "黑珍珠一钻" in r.tags:
        badge = next(t for t in r.tags if t in ("米其林一星", "黑珍珠一钻", "必吃榜"))
        reasons.append(f"{badge}认证")

    return round(total, 2), reasons


def rank_restaurants(
    candidates: List[Restaurant],
    user_lat: float,
    user_lng: float,
    filters: SearchFilters,
    city: str = "",
    use_live_routing: bool = False,
) -> List[RankedRestaurant]:
    """Filter, estimate travel times, score, and sort candidate restaurants."""
    mode = normalize_travel_mode(filters.travel_mode)

    # First pass: compute heuristic estimates & filter all candidates
    # When live routing is enabled, relax max_duration_min in pass 1 (1.8x tolerance)
    # so fast urban/expressway driving routes aren't prematurely pruned before real Amap routing.
    pass1_filters = filters
    if use_live_routing and filters.max_duration_min is not None:
        from dataclasses import replace

        pass1_filters = replace(filters, max_duration_min=int(math.ceil(filters.max_duration_min * 1.8)) + 3)

    prelim: List[Tuple[Restaurant, int, List[str], TravelEstimate]] = []
    for r in candidates:
        straight = haversine_m(user_lat, user_lng, r.lat, r.lng)
        if straight > filters.radius_m:
            continue
        all_est = estimate_all_modes(user_lat, user_lng, r.lat, r.lng, primary_mode=mode, city=city, use_live_routing=False)
        primary_est = all_est[mode]
        ok, filter_reasons = matches_filters(r, pass1_filters, straight, primary_est)
        if not ok:
            continue
        prelim.append((r, straight, filter_reasons, primary_est))

    # Pre-sort by rough AI score so we only call live routing APIs on top candidates
    scored_prelim = []
    for r, straight, f_reasons, est in prelim:
        sc, ai_reasons = compute_ai_score(r, est, filters.radius_m, len(f_reasons))
        scored_prelim.append((sc, r, straight, f_reasons, ai_reasons))
    scored_prelim.sort(key=lambda x: x[0], reverse=True)

    # Second pass: compute full estimates (optionally live routing for top results)
    ranked: List[RankedRestaurant] = []
    top_for_live = min(len(scored_prelim), max(filters.limit, 6))
    for idx, (_, r, straight, f_reasons, _) in enumerate(scored_prelim):
        live_now = use_live_routing and idx < top_for_live
        all_est = estimate_all_modes(
            user_lat,
            user_lng,
            r.lat,
            r.lng,
            primary_mode=mode,
            city=city or r.city,
            use_live_routing=live_now,
        )
        primary_est = all_est[mode]
        if filters.max_duration_min is not None and primary_est.duration_min > filters.max_duration_min:
            continue
        ai_score, ai_reasons = compute_ai_score(r, primary_est, filters.radius_m, len(f_reasons))
        combined_reasons = f_reasons + [x for x in ai_reasons if x not in f_reasons]
        ranked.append(
            RankedRestaurant(
                restaurant=r,
                straight_distance_m=straight,
                travel=primary_est,
                all_travel_modes=all_est,
                ai_score=ai_score,
                match_reasons=combined_reasons[:4],
            )
        )

    sort_by = (filters.sort_by or "ai").lower()
    if sort_by == "rating":
        ranked.sort(key=lambda x: (x.restaurant.rating, x.restaurant.review_count), reverse=True)
    elif sort_by == "distance":
        ranked.sort(key=lambda x: x.travel.distance_m)
    elif sort_by == "duration":
        ranked.sort(key=lambda x: x.travel.duration_min)
    elif sort_by == "price_asc":
        ranked.sort(key=lambda x: x.restaurant.avg_price)
    elif sort_by == "price_desc":
        ranked.sort(key=lambda x: x.restaurant.avg_price, reverse=True)
    else:
        ranked.sort(key=lambda x: x.ai_score, reverse=True)

    return ranked[: max(1, filters.limit)]
