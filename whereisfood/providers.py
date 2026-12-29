from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import GeoPoint, Restaurant

USER_AGENT = "WhereIsFood/0.2.0 (https://github.com/whereisfood)"

# Fast built-in landmark dictionary for instant geocoding even offline
BUILTIN_LANDMARKS: Dict[str, GeoPoint] = {
    "上海静安寺": GeoPoint(31.2232, 121.4459, "上海静安寺", "上海"),
    "静安寺": GeoPoint(31.2232, 121.4459, "上海静安寺", "上海"),
    "上海": GeoPoint(31.2232, 121.4459, "上海静安区", "上海"),
    "南京西路": GeoPoint(31.2286, 121.4562, "上海南京西路", "上海"),
    "北京三里屯": GeoPoint(39.9342, 116.4541, "北京三里屯", "北京"),
    "三里屯": GeoPoint(39.9342, 116.4541, "北京三里屯", "北京"),
    "北京": GeoPoint(39.9342, 116.4541, "北京朝阳区三里屯", "北京"),
    "中关村": GeoPoint(39.9834, 116.3162, "北京中关村", "北京"),
    "北京中关村": GeoPoint(39.9834, 116.3162, "北京中关村", "北京"),
    "杭州西湖": GeoPoint(30.2428, 120.1658, "杭州西湖/河坊街", "杭州"),
    "河坊街": GeoPoint(30.2421, 120.1682, "杭州河坊街", "杭州"),
    "杭州": GeoPoint(30.2428, 120.1658, "杭州上城区", "杭州"),
    "成都太古里": GeoPoint(30.6545, 104.0822, "成都太古里", "成都"),
    "春熙路": GeoPoint(30.6562, 104.0785, "成都春熙路", "成都"),
    "成都": GeoPoint(30.6562, 104.0785, "成都春熙路/太古里", "成都"),
    "深圳海岸城": GeoPoint(22.5170, 113.9385, "深圳南山海岸城", "深圳"),
    "深圳科技园": GeoPoint(22.5405, 113.9520, "深圳南山科技园", "深圳"),
    "深圳": GeoPoint(22.5360, 113.9520, "深圳南山区", "深圳"),
    "广州珠江新城": GeoPoint(23.1200, 113.3210, "广州珠江新城", "广州"),
    "广州": GeoPoint(23.1200, 113.3210, "广州天河/海珠", "广州"),
}

CUISINE_OSM_MAP = {
    "chinese": "中餐",
    "sichuan": "川菜",
    "cantonese": "粤菜",
    "japanese": "日料",
    "sushi": "日料",
    "ramen": "日料",
    "korean": "韩料",
    "italian": "西餐",
    "pizza": "西餐",
    "burger": "西餐",
    "french": "西餐",
    "thai": "东南亚菜",
    "vietnamese": "东南亚菜",
    "indian": "印度菜",
    "noodle": "面馆",
    "hotpot": "火锅",
    "bbq": "烧烤",
    "vegetarian": "素食",
    "coffee_shop": "咖啡轻食",
    "seafood": "海鲜",
}


def load_local_env() -> None:
    """Load key=value pairs from ~/.whereisfood/.env if not already present in os.environ."""
    env_file = Path(os.environ.get("WHEREISFOOD_HOME", Path.home() / ".whereisfood")).expanduser() / ".env"
    if not env_file.is_file():
        return
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


def get_amap_key() -> str:
    load_local_env()
    return os.environ.get("AMAP_API_KEY", "").strip()


def build_amap_nav_url(lat: float, lng: float, name: str) -> str:
    return (
        "https://uri.amap.com/marker?"
        + urllib.parse.urlencode({"position": f"{lng:.6f},{lat:.6f}", "name": name})
    )


def _http_get_json(url: str, timeout: float = 5.0, headers: Optional[Dict[str, str]] = None) -> Optional[Any]:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except Exception:
        return None


def _http_post_json(url: str, data: bytes, timeout: float = 5.5) -> Optional[Any]:
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
    except Exception:
        return None


def geocode_location(location: str, city: Optional[str] = None, allow_network: bool = True) -> Optional[GeoPoint]:
    """Resolve an address/landmark string into a GeoPoint."""
    q = location.strip()
    if not q:
        return None

    # 1. Direct "lat,lng" coordinate input
    if "," in q:
        parts = [p.strip() for p in q.split(",")]
        if len(parts) == 2:
            try:
                lat, lng = float(parts[0]), float(parts[1])
                if -90 <= lat <= 90 and -180 <= lng <= 180:
                    return GeoPoint(lat=lat, lng=lng, label=f"{lat:.5f}, {lng:.5f}", city=city or "")
            except ValueError:
                pass

    # 2. Amap geocoding first when network is allowed & key is configured (most accurate GCJ-02)
    amap_key = get_amap_key() if allow_network else ""
    if amap_key:
        params: Dict[str, str] = {"key": amap_key, "address": q}
        if city:
            params["city"] = city
        url = "https://restapi.amap.com/v3/geocode/geo?" + urllib.parse.urlencode(params)
        data = _http_get_json(url, timeout=4.5)
        if data and data.get("status") == "1" and data.get("geocodes"):
            geo = data["geocodes"][0]
            loc_str = geo.get("location", "")
            if "," in loc_str:
                lng_s, lat_s = loc_str.split(",", 1)
                resolved_city = geo.get("city") if isinstance(geo.get("city"), str) else ""
                if not resolved_city and isinstance(geo.get("province"), str):
                    resolved_city = geo.get("province", "")
                resolved_city = resolved_city.replace("市", "")
                return GeoPoint(
                    lat=float(lat_s),
                    lng=float(lng_s),
                    label=geo.get("formatted_address") or q,
                    city=city or resolved_city,
                )

    # 3. Fast built-in landmarks (instant & offline-friendly)
    for key, pt in BUILTIN_LANDMARKS.items():
        if q == key or (len(q) >= 2 and (q in key or key in q)):
            return GeoPoint(lat=pt.lat, lng=pt.lng, label=q, city=city or pt.city)

    if not allow_network:
        return None

    # 4. OpenStreetMap Nominatim (free, no API key)
    query = f"{city} {q}".strip() if city else q
    nom_url = "https://nominatim.openstreetmap.org/search?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "limit": 1, "accept-language": "zh-CN,en"}
    )
    res = _http_get_json(nom_url, timeout=4.5)
    if isinstance(res, list) and res:
        first = res[0]
        return GeoPoint(
            lat=float(first["lat"]),
            lng=float(first["lon"]),
            label=first.get("display_name", q).split(",")[0],
            city=city or "",
        )
    return None


def detect_ip_location(allow_network: bool = True) -> Optional[GeoPoint]:
    """Best-effort IP geolocation when the user doesn't specify coordinates."""
    if not allow_network:
        return None
    data = _http_get_json("http://ip-api.com/json/?lang=zh-CN", timeout=3.0)
    if isinstance(data, dict) and data.get("status") == "success":
        return GeoPoint(
            lat=float(data["lat"]),
            lng=float(data["lon"]),
            label=f"{data.get('city', '')} (IP定位)".strip(),
            city=str(data.get("city", "")),
        )
    return None


def _parse_amap_v5_poi(poi: Dict[str, Any]) -> Optional[Restaurant]:
    loc = str(poi.get("location", ""))
    if "," not in loc:
        return None
    p_lng_s, p_lat_s = loc.split(",", 1)
    lat, lng = float(p_lat_s), float(p_lng_s)
    biz = poi.get("business") or {}

    try:
        rating = float(biz.get("rating")) if biz.get("rating") else 4.2
    except (TypeError, ValueError):
        rating = 4.2
    try:
        avg_price = int(round(float(biz.get("cost")))) if biz.get("cost") else 75
    except (TypeError, ValueError):
        avg_price = 75

    raw_type = str(poi.get("type", "中餐"))
    type_parts = [t for t in raw_type.split(";") if t and t != "餐饮服务"]
    cuisine = str(biz.get("keytag") or (type_parts[-1] if type_parts else "中餐"))

    raw_tags = str(biz.get("tag") or "")
    sig_dishes = [t.strip() for t in raw_tags.split(",") if t.strip()][:6]
    tags = []
    if biz.get("business_area"):
        tags.append(str(biz["business_area"]))
    if biz.get("rectag") and str(biz["rectag"]) not in tags:
        tags.append(str(biz["rectag"]))

    name = str(poi.get("name", ""))
    dietary = []
    if "清真" in raw_type or "清真" in name:
        dietary.append("halal")
    if "素食" in raw_type or "素" in cuisine:
        dietary.append("vegetarian")

    spicy_level = 0
    if any(k in raw_type or k in name for k in ("川菜", "湘菜", "麻辣", "重庆", "自贡", "贵州")):
        spicy_level = 2

    open_hours = str(biz.get("opentime_today") or biz.get("opentime_week") or "10:00-22:00")
    phone = str(biz.get("tel") or "")
    raw_photos = poi.get("photos") or []
    photos = [str(p.get("url")).strip() for p in raw_photos if isinstance(p, dict) and p.get("url")][:4]

    return Restaurant(
        id=f"amap_{poi.get('id')}",
        name=name,
        lat=lat,
        lng=lng,
        city=str(poi.get("cityname", "")).replace("市", ""),
        district=str(poi.get("adname", "")),
        address=str(poi.get("address") or ""),
        cuisine=cuisine,
        sub_cuisines=type_parts[:3],
        rating=round(rating, 2),
        taste_score=round(rating, 2),
        environment_score=round(max(3.8, rating - 0.1), 2),
        service_score=round(max(3.8, rating - 0.1), 2),
        review_count=120,
        avg_price=avg_price,
        spicy_level=spicy_level,
        tags=tags,
        dietary=dietary,
        scenes=["solo", "group"],
        signature_dishes=sig_dishes,
        open_hours=open_hours,
        phone=phone,
        source="amap",
        summary=f"高德实时周边餐厅 · {cuisine}",
        nav_url=build_amap_nav_url(lat, lng, name),
        photos=photos,
    )


def amap_text_lookup(query: str, city: Optional[str] = None) -> Optional[Restaurant]:
    """Use Amap POI 2.0 text search to resolve a shop name/address to exact GCJ-02 coordinates + business info."""
    amap_key = get_amap_key()
    if not amap_key or not query.strip():
        return None
    params: Dict[str, Any] = {
        "key": amap_key,
        "keywords": query.strip(),
        "types": "050000",
        "page_size": 1,
        "show_fields": "business,photos",
    }
    if city:
        params["region"] = city
        params["city_limit"] = "true"
    url = "https://restapi.amap.com/v5/place/text?" + urllib.parse.urlencode(params)
    data = _http_get_json(url, timeout=4.5)
    if not data or data.get("status") != "1":
        return None
    pois = data.get("pois") or []
    if not pois:
        return None
    return _parse_amap_v5_poi(pois[0])


def fetch_amap_restaurants(
    lat: float,
    lng: float,
    radius_m: int = 3000,
    keyword: Optional[str] = None,
    limit: int = 20,
) -> List[Restaurant]:
    """Query Amap POI 2.0 (v5/place/around) nearby restaurants with business fields (rating, cost, tags, hours)."""
    amap_key = get_amap_key()
    if not amap_key:
        return []

    params: Dict[str, Any] = {
        "key": amap_key,
        "location": f"{lng:.6f},{lat:.6f}",
        "types": "050000",  # 餐饮服务
        "radius": min(max(radius_m, 200), 50000),
        "sortrule": "weight",
        "page_size": min(max(limit, 5), 25),
        "page_num": 1,
        "show_fields": "business,photos",
    }
    if keyword:
        params["keywords"] = keyword

    url = "https://restapi.amap.com/v5/place/around?" + urllib.parse.urlencode(params)
    data = _http_get_json(url, timeout=5.5)
    if not data or data.get("status") != "1":
        return []

    results: List[Restaurant] = []
    for poi in data.get("pois") or []:
        r = _parse_amap_v5_poi(poi)
        if r:
            results.append(r)
    return results


def _find_opencli_bin() -> Optional[str]:
    found = shutil.which("opencli")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "opencli"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def _run_opencli_json(args: List[str], timeout: float = 20.0) -> Optional[Any]:
    bin_path = _find_opencli_bin()
    if not bin_path:
        return None
    try:
        proc = subprocess.run(
            [bin_path, *args, "-f", "json"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
        raw = proc.stdout.strip()
        if not raw:
            return None
        # opencli may print footer text after JSON; grab the first JSON object line/block
        start = raw.find("{")
        if start == -1:
            return None
        # Decode first JSON object cleanly
        decoder = json.JSONDecoder()
        obj, _ = decoder.raw_decode(raw[start:])
        if isinstance(obj, dict) and obj.get("ok"):
            return obj.get("data")
        return None
    except Exception:
        return None


_NON_REAL_PHOTO_RE = re.compile(
    r"(adunion|/deal/|travelcube|scarlett|ingee|codeman|dpmobile|userheadpicbackend|avatar|default|placeholder|logo|icon)",
    re.IGNORECASE,
)


def is_likely_real_photo_url(url: str) -> bool:
    """Filter out obvious icons, avatars, ad banners, and placeholder images."""
    s = str(url or "").strip()
    if not s or not (s.startswith("http://") or s.startswith("https://")):
        return False
    if _NON_REAL_PHOTO_RE.search(s):
        return False
    # Dianping/Meituan UI icons & badges are commonly .png; real food/env photos are jpg/jpeg/webp or Amap showpic
    low = s.lower().split("?", 1)[0]
    if ("meituan.net" in low or "dpfile.com" in low) and low.endswith(".png"):
        return False
    return True


def _parse_detail_photos(raw_photos: Any) -> List[str]:
    if not raw_photos:
        return []
    items: List[Any] = []
    if isinstance(raw_photos, list):
        items = raw_photos
    elif isinstance(raw_photos, str):
        s = raw_photos.strip()
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, list):
                    items = parsed
            except Exception:
                items = []
        elif s.startswith("http"):
            items = [s]
    return [str(u).strip() for u in items if is_likely_real_photo_url(str(u))]


def merge_real_photos(
    dianping_photos: Optional[List[str]] = None,
    amap_photos: Optional[List[str]] = None,
    limit: int = 4,
) -> List[str]:
    """
    Prioritize verified real photos from Dianping; only supplement with Amap photos
    when Dianping provides fewer than 3 real photos.
    """
    merged: List[str] = []
    seen = set()

    def _add(urls: Optional[List[str]]) -> None:
        for u in urls or []:
            s = str(u or "").strip()
            if not is_likely_real_photo_url(s):
                continue
            key = s.split("%40", 1)[0].split("@", 1)[0].split("?", 1)[0]
            if key in seen:
                continue
            seen.add(key)
            merged.append(s)
            if len(merged) >= limit:
                return

    _add(dianping_photos)
    if len(merged) < 3:
        _add(amap_photos)
    return merged[:limit]


def _normalize_shop_name_for_match(name: str) -> str:
    s = name.split("(", 1)[0].split("（", 1)[0]
    s = re.sub(r"[\s·•\-_.·、，,]+", "", s).lower()
    return s


def _shop_names_match(target_name: str, candidate_name: str) -> bool:
    a = _normalize_shop_name_for_match(target_name)
    b = _normalize_shop_name_for_match(candidate_name)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    # Check meaningful prefix overlap (at least 2 CJK chars or 3 ASCII/mixed chars)
    prefix_len = 2 if any("\u4e00" <= ch <= "\u9fff" for ch in a[:2]) else 3
    if len(a) >= prefix_len and a[:prefix_len] in b:
        return True
    if len(b) >= prefix_len and b[:prefix_len] in a:
        return True
    return False


def _opencli_dianping_shop_detail(shop_id: str) -> Dict[str, Any]:
    data = _run_opencli_json(["dianping", "shop", shop_id], timeout=18.0)
    if not isinstance(data, list):
        return {}
    return {str(row.get("field")): row.get("value") for row in data if isinstance(row, dict) and "field" in row}


def fetch_dianping_via_opencli(
    keyword: str,
    city: Optional[str] = None,
    limit: int = 6,
    enrich_details: int = 3,
    fallback_lat: float = 31.2232,
    fallback_lng: float = 121.4459,
) -> List[Restaurant]:
    """Fetch real Dianping shops via OpenCLI and geocode them with Amap POI 2.0."""
    cmd = ["dianping", "search", keyword.strip() or "美食", "--limit", str(min(max(limit, 1), 15))]
    if city:
        cmd.extend(["--city", city])
    rows = _run_opencli_json(cmd, timeout=22.0)
    if not isinstance(rows, list) or not rows:
        return []

    results: List[Restaurant] = []
    for idx, row in enumerate(rows[:limit]):
        shop_id = str(row.get("shop_id") or "")
        name = str(row.get("name") or "").strip()
        if not name:
            continue

        rating = float(row.get("rating") or 4.2)
        reviews = int(row.get("reviews") or 0)
        price = int(row.get("price") or 80)
        cuisine = str(row.get("cuisine") or "中餐")
        district = str(row.get("district") or "")
        url = str(row.get("url") or (f"https://www.dianping.com/shop/{shop_id}" if shop_id else ""))

        taste_score = rating
        env_score = rating
        svc_score = rating
        address = ""
        open_hours = "10:00-22:00"
        rank_badge = ""
        tags: List[str] = []
        sig_dishes: List[str] = []
        phone = ""
        dp_photos: List[str] = []

        # Enrich top N shops with full Dianping shop detail page
        if shop_id and idx < enrich_details:
            detail = _opencli_dianping_shop_detail(shop_id)
            if detail:
                if detail.get("rating"):
                    rating = float(detail["rating"])
                if detail.get("taste"):
                    taste_score = float(detail["taste"])
                if detail.get("environment"):
                    env_score = float(detail["environment"])
                if detail.get("service"):
                    svc_score = float(detail["service"])
                if detail.get("reviews"):
                    reviews = int(detail["reviews"])
                if detail.get("price"):
                    price = int(detail["price"])
                if detail.get("address"):
                    address = str(detail["address"])
                if detail.get("hours"):
                    open_hours = str(detail["hours"])
                if detail.get("rank"):
                    rank_badge = str(detail["rank"])
                    tags.append(rank_badge)
                if detail.get("features"):
                    tags.extend([f.strip() for f in str(detail["features"]).split(",") if f.strip()][:4])
                if detail.get("photos"):
                    dp_photos = _parse_detail_photos(detail["photos"])

        # Resolve exact GCJ-02 coordinates + Amap signature dishes/hours via Amap POI 2.0 text search
        lat, lng = fallback_lat, fallback_lng
        amap_match = amap_text_lookup(name, city=city)
        if not amap_match and address:
            amap_match = amap_text_lookup(address, city=city)
        if amap_match:
            lat, lng = amap_match.lat, amap_match.lng
            if not address and amap_match.address:
                address = amap_match.address
            if amap_match.signature_dishes:
                sig_dishes = amap_match.signature_dishes
            if open_hours == "10:00-22:00" and amap_match.open_hours:
                open_hours = amap_match.open_hours
            if amap_match.phone:
                phone = amap_match.phone
            amap_photos = amap_match.photos
        else:
            amap_photos = []

        photos = merge_real_photos(dp_photos, amap_photos, limit=4)

        spicy_level = 2 if any(k in cuisine or k in name for k in ("川菜", "湘菜", "麻辣", "重庆", "自贡")) else 0
        dietary = []
        if "素" in cuisine or "素食" in name:
            dietary.append("vegetarian")
        if "清真" in cuisine or "清真" in name:
            dietary.append("halal")

        results.append(
            Restaurant(
                id=f"dp_live_{shop_id or hashlib.md5(name.encode()).hexdigest()[:10]}",
                name=name,
                lat=lat,
                lng=lng,
                city=city or "",
                district=district,
                address=address,
                cuisine=cuisine,
                sub_cuisines=[cuisine],
                rating=round(rating, 2),
                taste_score=round(taste_score, 2),
                environment_score=round(env_score, 2),
                service_score=round(svc_score, 2),
                review_count=reviews,
                avg_price=price,
                spicy_level=spicy_level,
                tags=tags[:5],
                dietary=dietary,
                scenes=["solo", "date", "group", "family"],
                signature_dishes=sig_dishes,
                open_hours=open_hours,
                phone=phone,
                source="dianping_opencli",
                summary=rank_badge or f"大众点评实时商户 · {cuisine}",
                url=url,
                nav_url=build_amap_nav_url(lat, lng, name),
                rank_badge=rank_badge,
                photos=photos,
            )
        )
    return results


def enrich_with_dianping(restaurant: Restaurant, city: Optional[str] = None, fetch_detail: bool = False) -> bool:
    """Cross-check an Amap/local restaurant on real Dianping via OpenCLI and merge rating/reviews/price/url."""
    target_city = city or restaurant.city or None
    base_name = restaurant.name.split("(")[0].split("（")[0].strip()
    branch = ""
    if "(" in restaurant.name and ")" in restaurant.name:
        branch = restaurant.name.split("(", 1)[1].split(")", 1)[0].replace("店", "").strip()
    elif "（" in restaurant.name and "）" in restaurant.name:
        branch = restaurant.name.split("（", 1)[1].split("）", 1)[0].replace("店", "").strip()

    query = f"{base_name} {branch}".strip() if branch else f"{base_name} {restaurant.district}".strip()

    def _search_match(q: str) -> Optional[Dict[str, Any]]:
        cmd = ["dianping", "search", q, "--limit", "5"]
        if target_city:
            cmd.extend(["--city", target_city])
        rows = _run_opencli_json(cmd, timeout=18.0)
        if not isinstance(rows, list) or not rows:
            return None
        for row in rows:
            cand_name = str(row.get("name") or "")
            if _shop_names_match(base_name, cand_name):
                return row
        return None

    chosen = _search_match(query)
    if not chosen and query != base_name:
        chosen = _search_match(base_name)
    if not chosen:
        # Never attach an unrelated fallback shop (e.g. generic homepage recommendations)
        return False

    shop_id = str(chosen.get("shop_id") or "")
    if chosen.get("rating"):
        restaurant.rating = round(float(chosen["rating"]), 2)
        restaurant.taste_score = restaurant.rating
        restaurant.environment_score = restaurant.rating
        restaurant.service_score = restaurant.rating
    if chosen.get("reviews") is not None:
        restaurant.review_count = int(chosen["reviews"])
    if chosen.get("price"):
        restaurant.avg_price = int(chosen["price"])
    if chosen.get("url"):
        restaurant.url = str(chosen["url"])
    elif shop_id:
        restaurant.url = f"https://www.dianping.com/shop/{shop_id}"
    if chosen.get("district") and not restaurant.district:
        restaurant.district = str(chosen["district"])

    if fetch_detail and shop_id:
        detail = _opencli_dianping_shop_detail(shop_id)
        if detail:
            if detail.get("rating"):
                restaurant.rating = round(float(detail["rating"]), 2)
            if detail.get("taste"):
                restaurant.taste_score = round(float(detail["taste"]), 2)
            if detail.get("environment"):
                restaurant.environment_score = round(float(detail["environment"]), 2)
            if detail.get("service"):
                restaurant.service_score = round(float(detail["service"]), 2)
            if detail.get("reviews"):
                restaurant.review_count = int(detail["reviews"])
            if detail.get("price"):
                restaurant.avg_price = int(detail["price"])
            if detail.get("rank"):
                restaurant.rank_badge = str(detail["rank"])
                if restaurant.rank_badge not in restaurant.tags:
                    restaurant.tags.append(restaurant.rank_badge)
            if detail.get("photos"):
                dp_photos = _parse_detail_photos(detail["photos"])
                if dp_photos:
                    restaurant.photos = merge_real_photos(dp_photos, restaurant.photos, limit=4)

    if restaurant.source == "amap":
        restaurant.source = "amap+dianping"
    return True


def ask_xiaohongshu_diandian(restaurant: Restaurant, timeout: int = 65) -> bool:
    """Query Xiaohongshu 点点 AI via OpenCLI for aggregated signature dishes & warnings."""
    loc_prefix = "".join(p for p in (restaurant.city, restaurant.district) if p)
    addr_hint = restaurant.address.split("(")[0].split("（")[0][:18] if restaurant.address else ""
    shop_desc = f"{loc_prefix}{addr_hint}的「{restaurant.name}」" if loc_prefix else f"「{restaurant.name}」"
    query = f"{shop_desc}，有哪些必点招牌菜和避雷点？"

    data = _run_opencli_json(
        ["xiaohongshu", "ask", query, "--timeout", str(timeout)],
        timeout=float(timeout + 15),
    )
    if not isinstance(data, dict):
        return False
    answer = str(data.get("answer") or "").strip()
    if not answer:
        return False

    restaurant.xhs_ask_summary = answer
    restaurant.xhs_ask_source_text = str(data.get("source_total_text") or f"点点AI引用{data.get('source_count', 0)}篇笔记")
    # Also store top citation titles if returned
    sources = data.get("sources") or []
    if isinstance(sources, list) and sources and not restaurant.xhs_notes:
        restaurant.xhs_notes = [
            {
                "title": str(s.get("title") or ""),
                "author": str(s.get("author") or ""),
                "likes": str(s.get("like_count") if s.get("like_count") is not None else ""),
                "comments": "",
                "published_at": str(s.get("published_at") or ""),
                "url": str(s.get("url") or ""),
            }
            for s in sources[:3]
            if isinstance(s, dict) and s.get("title")
        ]
    return True


def enrich_with_xiaohongshu(restaurant: Restaurant, limit: int = 2, prefer_diandian: bool = True) -> bool:
    """Enrich a restaurant with Xiaohongshu 点点 AI summary (preferred) or verified note bodies."""
    if prefer_diandian:
        if ask_xiaohongshu_diandian(restaurant):
            return True

    short_name = restaurant.name.split("(")[0].split("（")[0].strip()
    must_key = short_name.split("·")[0].split(".")[0].strip()[:4]
    query = f"{short_name} {restaurant.city}".strip()
    rows = _run_opencli_json(
        ["xiaohongshu", "search", query, "--sort", "comprehensive", "--limit", "5"],
        timeout=20.0,
    )
    if not isinstance(rows, list):
        return False

    verified_notes = []
    for r in rows[:4]:
        if not isinstance(r, dict):
            continue
        url = str(r.get("url") or "")
        if not url:
            continue
        note_rows = _run_opencli_json(["xiaohongshu", "note", url], timeout=18.0) or []
        d = {x["field"]: x["value"] for x in note_rows if isinstance(x, dict) and "field" in x}
        title = str(d.get("title") or r.get("title") or "").strip()
        content = str(d.get("content") or "").strip()
        if must_key and must_key not in (title + "\n" + content):
            continue
        verified_notes.append(
            {
                "title": title,
                "author": str(d.get("author") or r.get("author") or ""),
                "likes": str(r.get("likes") or "0"),
                "collects": str(r.get("collects") or "0"),
                "comments": str(r.get("comments") or "0"),
                "published_at": str(r.get("published_at") or ""),
                "url": url,
                "excerpt": content[:260].replace("\n", " "),
            }
        )
        if len(verified_notes) >= limit:
            break

    restaurant.xhs_notes = verified_notes
    return bool(verified_notes)


def fetch_osm_restaurants(
    lat: float,
    lng: float,
    radius_m: int = 2000,
    limit: int = 20,
) -> List[Restaurant]:
    """Query OpenStreetMap Overpass API for real nearby restaurants (free, no API key)."""
    r = min(max(radius_m, 300), 5000)
    query = (
        f"[out:json][timeout:6];"
        f'(node["amenity"~"restaurant|fast_food|cafe"](around:{r},{lat:.6f},{lng:.6f});'
        f'way["amenity"~"restaurant|fast_food|cafe"](around:{r},{lat:.6f},{lng:.6f}););'
        f"out center {limit};"
    )
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    data = _http_post_json("https://overpass-api.de/api/interpreter", payload, timeout=6.0)
    if not isinstance(data, dict):
        return []

    results: List[Restaurant] = []
    for el in data.get("elements", []):
        tags = el.get("tags") or {}
        name = tags.get("name:zh") or tags.get("name")
        if not name:
            continue
        el_lat = el.get("lat") or (el.get("center") or {}).get("lat")
        el_lng = el.get("lon") or (el.get("center") or {}).get("lon")
        if el_lat is None or el_lng is None:
            continue

        raw_cuisine = str(tags.get("cuisine", "")).lower()
        cuisine_tokens = [c.strip() for c in raw_cuisine.replace(",", ";").split(";") if c.strip()]
        cuisine = "中餐"
        for tok in cuisine_tokens:
            if tok in CUISINE_OSM_MAP:
                cuisine = CUISINE_OSM_MAP[tok]
                break

        dietary = []
        if tags.get("diet:vegetarian") in ("yes", "only") or "vegetarian" in cuisine_tokens:
            dietary.append("vegetarian")
        if tags.get("diet:halal") in ("yes", "only"):
            dietary.append("halal")

        h = int(hashlib.md5(f"{el.get('id')}_{name}".encode("utf-8")).hexdigest()[:4], 16)
        est_rating = round(4.0 + (h % 65) / 100.0, 2)

        addr_parts = [tags.get("addr:street", ""), tags.get("addr:housenumber", "")]
        address = "".join(p for p in addr_parts if p) or tags.get("addr:full", "")
        open_hours = tags.get("opening_hours", "10:00-22:00")

        results.append(
            Restaurant(
                id=f"osm_{el.get('type', 'n')}_{el.get('id')}",
                name=name,
                lat=float(el_lat),
                lng=float(el_lng),
                city=tags.get("addr:city", ""),
                district=tags.get("addr:district", ""),
                address=address,
                cuisine=cuisine,
                sub_cuisines=cuisine_tokens[:3],
                rating=est_rating,
                taste_score=est_rating,
                environment_score=round(max(3.8, est_rating - 0.1), 2),
                service_score=round(max(3.8, est_rating - 0.1), 2),
                review_count=25,
                avg_price=65,
                spicy_level=2 if cuisine in ("川菜", "湘菜", "火锅") else 0,
                tags=["OSM实时POI"] + ([tags.get("amenity")] if tags.get("amenity") else []),
                dietary=dietary,
                scenes=["solo", "group"],
                signature_dishes=[],
                open_hours=open_hours,
                phone=tags.get("phone", ""),
                source="osm",
                summary=f"OpenStreetMap 实时餐厅 · {cuisine}",
                nav_url=build_amap_nav_url(float(el_lat), float(el_lng), name),
            )
        )
    return results
