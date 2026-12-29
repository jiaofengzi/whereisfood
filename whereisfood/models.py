from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


TRAVEL_MODES = ("walking", "cycling", "driving", "transit")

TRAVEL_MODE_LABELS = {
    "walking": "步行",
    "cycling": "骑行",
    "driving": "驾车",
    "transit": "公交/地铁",
}


@dataclass
class GeoPoint:
    lat: float
    lng: float
    label: str = ""
    city: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Review:
    id: Optional[int]
    restaurant_id: str
    author: str
    rating: float
    taste: float
    environment: float
    service: float
    comment: str
    created_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Restaurant:
    id: str
    name: str
    lat: float
    lng: float
    city: str
    district: str
    address: str
    cuisine: str
    sub_cuisines: List[str] = field(default_factory=list)
    rating: float = 4.2
    taste_score: float = 4.2
    environment_score: float = 4.1
    service_score: float = 4.1
    review_count: int = 50
    avg_price: int = 68  # RMB per person
    spicy_level: int = 0  # 0=不辣, 1=微辣, 2=中辣, 3=重辣
    tags: List[str] = field(default_factory=list)
    dietary: List[str] = field(default_factory=list)  # e.g. vegetarian, halal, no_seafood, gluten_free
    scenes: List[str] = field(default_factory=list)  # e.g. solo, date, group, family, late_night, business
    signature_dishes: List[str] = field(default_factory=list)
    open_hours: str = "10:00-22:00"
    phone: str = ""
    source: str = "dianping_local"  # dianping_local | dianping_opencli | amap | amap+dianping | osm
    summary: str = ""
    url: str = ""
    nav_url: str = ""
    rank_badge: str = ""
    photos: List[str] = field(default_factory=list)
    xhs_ask_summary: str = ""
    xhs_ask_source_text: str = ""
    xhs_notes: List[Dict[str, Any]] = field(default_factory=list)
    reviews: List[Review] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        return data


@dataclass
class TravelEstimate:
    mode: str
    mode_label: str
    distance_m: int
    duration_min: int
    provider: str  # amap | osrm | heuristic
    route_note: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SearchFilters:
    lat: Optional[float] = None
    lng: Optional[float] = None
    location: Optional[str] = None  # Address or landmark name
    city: Optional[str] = None
    radius_m: int = 3000
    cuisine: Optional[str] = None
    keyword: Optional[str] = None
    min_rating: float = 0.0
    max_price: Optional[int] = None
    min_price: Optional[int] = None
    spicy: Optional[str] = None  # none | mild | medium | hot | any
    dietary: List[str] = field(default_factory=list)
    scene: Optional[str] = None
    tags: List[str] = field(default_factory=list)
    travel_mode: str = "walking"
    max_duration_min: Optional[int] = None
    open_now: bool = False
    limit: int = 8
    sort_by: str = "ai"  # ai | rating | distance | duration | price_asc | price_desc
    use_live: bool = True
    use_opencli: bool = True
    with_xhs: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RankedRestaurant:
    restaurant: Restaurant
    straight_distance_m: int
    travel: TravelEstimate
    all_travel_modes: Dict[str, TravelEstimate]
    ai_score: float
    match_reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "restaurant": self.restaurant.to_dict(),
            "straight_distance_m": self.straight_distance_m,
            "travel": self.travel.to_dict(),
            "all_travel_modes": {k: v.to_dict() for k, v in self.all_travel_modes.items()},
            "ai_score": round(self.ai_score, 2),
            "match_reasons": self.match_reasons,
        }
