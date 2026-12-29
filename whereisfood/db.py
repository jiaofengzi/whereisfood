from __future__ import annotations

from contextlib import contextmanager
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .models import Restaurant, Review
from .seed_data import SEED_RESTAURANTS


def default_db_path() -> Path:
    env_path = os.environ.get("WHEREISFOOD_DB")
    if env_path:
        return Path(env_path).expanduser().resolve()
    home = Path.home() / ".whereisfood"
    home.mkdir(parents=True, exist_ok=True)
    return home / "dianping.db"


class RestaurantDB:
    """SQLite storage powering the local Dianping-style platform and live POI cache."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS restaurants (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lng REAL NOT NULL,
                    city TEXT DEFAULT '',
                    district TEXT DEFAULT '',
                    address TEXT DEFAULT '',
                    cuisine TEXT DEFAULT '中餐',
                    sub_cuisines TEXT DEFAULT '[]',
                    rating REAL DEFAULT 4.2,
                    taste_score REAL DEFAULT 4.2,
                    environment_score REAL DEFAULT 4.1,
                    service_score REAL DEFAULT 4.1,
                    review_count INTEGER DEFAULT 0,
                    avg_price INTEGER DEFAULT 68,
                    spicy_level INTEGER DEFAULT 0,
                    tags TEXT DEFAULT '[]',
                    dietary TEXT DEFAULT '[]',
                    scenes TEXT DEFAULT '[]',
                    signature_dishes TEXT DEFAULT '[]',
                    open_hours TEXT DEFAULT '10:00-22:00',
                    phone TEXT DEFAULT '',
                    source TEXT DEFAULT 'dianping_local',
                    summary TEXT DEFAULT '',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_restaurants_geo ON restaurants(lat, lng);
                CREATE INDEX IF NOT EXISTS idx_restaurants_city ON restaurants(city);
                CREATE INDEX IF NOT EXISTS idx_restaurants_rating ON restaurants(rating);

                CREATE TABLE IF NOT EXISTS reviews (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    restaurant_id TEXT NOT NULL,
                    author TEXT NOT NULL,
                    rating REAL NOT NULL,
                    taste REAL NOT NULL,
                    environment REAL NOT NULL,
                    service REAL NOT NULL,
                    comment TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (restaurant_id) REFERENCES restaurants(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_reviews_restaurant ON reviews(restaurant_id);

                CREATE TABLE IF NOT EXISTS user_profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    default_location TEXT DEFAULT '',
                    default_city TEXT DEFAULT '',
                    default_travel_mode TEXT DEFAULT '',
                    default_max_duration INTEGER DEFAULT NULL,
                    favorite_cuisines TEXT DEFAULT '[]',
                    spicy_preference TEXT DEFAULT '',
                    dietary_restrictions TEXT DEFAULT '[]',
                    max_price INTEGER DEFAULT NULL,
                    preferred_output TEXT DEFAULT 'auto',
                    notes TEXT DEFAULT '',
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

    def ensure_seeded(self) -> int:
        """Seed curated Dianping-style restaurants if database is empty. Returns total count."""
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM restaurants").fetchone()
            if row and row["cnt"] > 0:
                return int(row["cnt"])
        return self.sync_seed_data()

    def sync_seed_data(self) -> int:
        """Upsert all curated seed restaurants and initial reviews."""
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            for item in SEED_RESTAURANTS:
                conn.execute(
                    """
                    INSERT INTO restaurants (
                        id, name, lat, lng, city, district, address, cuisine, sub_cuisines,
                        rating, taste_score, environment_score, service_score, review_count,
                        avg_price, spicy_level, tags, dietary, scenes, signature_dishes,
                        open_hours, phone, source, summary, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name=excluded.name,
                        lat=excluded.lat,
                        lng=excluded.lng,
                        city=excluded.city,
                        district=excluded.district,
                        address=excluded.address,
                        cuisine=excluded.cuisine,
                        sub_cuisines=excluded.sub_cuisines,
                        open_hours=excluded.open_hours,
                        phone=excluded.phone,
                        summary=excluded.summary,
                        updated_at=excluded.updated_at
                    """,
                    (
                        item["id"],
                        item["name"],
                        item["lat"],
                        item["lng"],
                        item.get("city", ""),
                        item.get("district", ""),
                        item.get("address", ""),
                        item.get("cuisine", "中餐"),
                        json.dumps(item.get("sub_cuisines", []), ensure_ascii=False),
                        item.get("rating", 4.2),
                        item.get("taste_score", 4.2),
                        item.get("environment_score", 4.1),
                        item.get("service_score", 4.1),
                        item.get("review_count", 50),
                        item.get("avg_price", 68),
                        item.get("spicy_level", 0),
                        json.dumps(item.get("tags", []), ensure_ascii=False),
                        json.dumps(item.get("dietary", []), ensure_ascii=False),
                        json.dumps(item.get("scenes", []), ensure_ascii=False),
                        json.dumps(item.get("signature_dishes", []), ensure_ascii=False),
                        item.get("open_hours", "10:00-22:00"),
                        item.get("phone", ""),
                        item.get("source", "dianping_local"),
                        item.get("summary", ""),
                        now,
                    ),
                )
                existing_reviews = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM reviews WHERE restaurant_id = ?",
                    (item["id"],),
                ).fetchone()["cnt"]
                if existing_reviews == 0:
                    for rev in item.get("reviews", []):
                        conn.execute(
                            """
                            INSERT INTO reviews (
                                restaurant_id, author, rating, taste, environment, service, comment, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                item["id"],
                                rev["author"],
                                rev["rating"],
                                rev["taste"],
                                rev["environment"],
                                rev["service"],
                                rev["comment"],
                                now,
                            ),
                        )
            total = conn.execute("SELECT COUNT(*) AS cnt FROM restaurants").fetchone()["cnt"]
        return int(total)

    def upsert_restaurant(self, r: Restaurant) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO restaurants (
                    id, name, lat, lng, city, district, address, cuisine, sub_cuisines,
                    rating, taste_score, environment_score, service_score, review_count,
                    avg_price, spicy_level, tags, dietary, scenes, signature_dishes,
                    open_hours, phone, source, summary, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,
                    lat=excluded.lat,
                    lng=excluded.lng,
                    address=CASE WHEN excluded.address != '' THEN excluded.address ELSE restaurants.address END,
                    rating=CASE WHEN restaurants.source = 'dianping_local' THEN restaurants.rating ELSE excluded.rating END,
                    avg_price=CASE WHEN restaurants.source = 'dianping_local' THEN restaurants.avg_price ELSE excluded.avg_price END,
                    open_hours=CASE WHEN excluded.open_hours != '' THEN excluded.open_hours ELSE restaurants.open_hours END,
                    phone=CASE WHEN excluded.phone != '' THEN excluded.phone ELSE restaurants.phone END,
                    updated_at=excluded.updated_at
                """,
                (
                    r.id,
                    r.name,
                    r.lat,
                    r.lng,
                    r.city,
                    r.district,
                    r.address,
                    r.cuisine,
                    json.dumps(r.sub_cuisines, ensure_ascii=False),
                    r.rating,
                    r.taste_score,
                    r.environment_score,
                    r.service_score,
                    r.review_count,
                    r.avg_price,
                    r.spicy_level,
                    json.dumps(r.tags, ensure_ascii=False),
                    json.dumps(r.dietary, ensure_ascii=False),
                    json.dumps(r.scenes, ensure_ascii=False),
                    json.dumps(r.signature_dishes, ensure_ascii=False),
                    r.open_hours,
                    r.phone,
                    r.source,
                    r.summary,
                    now,
                ),
            )

    def _row_to_restaurant(self, row: sqlite3.Row, reviews: Optional[List[Review]] = None) -> Restaurant:
        return Restaurant(
            id=row["id"],
            name=row["name"],
            lat=float(row["lat"]),
            lng=float(row["lng"]),
            city=row["city"] or "",
            district=row["district"] or "",
            address=row["address"] or "",
            cuisine=row["cuisine"] or "中餐",
            sub_cuisines=json.loads(row["sub_cuisines"] or "[]"),
            rating=float(row["rating"]),
            taste_score=float(row["taste_score"]),
            environment_score=float(row["environment_score"]),
            service_score=float(row["service_score"]),
            review_count=int(row["review_count"]),
            avg_price=int(row["avg_price"]),
            spicy_level=int(row["spicy_level"]),
            tags=json.loads(row["tags"] or "[]"),
            dietary=json.loads(row["dietary"] or "[]"),
            scenes=json.loads(row["scenes"] or "[]"),
            signature_dishes=json.loads(row["signature_dishes"] or "[]"),
            open_hours=row["open_hours"] or "10:00-22:00",
            phone=row["phone"] or "",
            source=row["source"] or "dianping_local",
            summary=row["summary"] or "",
            reviews=reviews or [],
        )

    def list_nearby(self, lat: float, lng: float, radius_m: int) -> List[Restaurant]:
        # Rough bounding box for fast SQLite lookup (~111km per degree lat)
        lat_delta = (radius_m / 111000.0) * 1.25
        lng_delta = (radius_m / 85000.0) * 1.25
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM restaurants
                WHERE lat BETWEEN ? AND ?
                  AND lng BETWEEN ? AND ?
                ORDER BY rating DESC
                """,
                (lat - lat_delta, lat + lat_delta, lng - lng_delta, lng + lng_delta),
            ).fetchall()
        return [self._row_to_restaurant(r) for r in rows]

    def list_all(self, city: Optional[str] = None) -> List[Restaurant]:
        with self._connect() as conn:
            if city:
                rows = conn.execute(
                    "SELECT * FROM restaurants WHERE city LIKE ? ORDER BY rating DESC",
                    (f"%{city}%",),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM restaurants ORDER BY rating DESC").fetchall()
        return [self._row_to_restaurant(r) for r in rows]

    def get_restaurant(self, restaurant_id: str) -> Optional[Restaurant]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
            if not row:
                return None
            rev_rows = conn.execute(
                "SELECT * FROM reviews WHERE restaurant_id = ? ORDER BY id DESC LIMIT 50",
                (restaurant_id,),
            ).fetchall()
        reviews = [
            Review(
                id=int(rv["id"]),
                restaurant_id=rv["restaurant_id"],
                author=rv["author"],
                rating=float(rv["rating"]),
                taste=float(rv["taste"]),
                environment=float(rv["environment"]),
                service=float(rv["service"]),
                comment=rv["comment"],
                created_at=rv["created_at"] or "",
            )
            for rv in rev_rows
        ]
        return self._row_to_restaurant(row, reviews=reviews)

    def add_review(
        self,
        restaurant_id: str,
        author: str,
        rating: float,
        comment: str,
        taste: Optional[float] = None,
        environment: Optional[float] = None,
        service: Optional[float] = None,
    ) -> Optional[Restaurant]:
        taste_v = float(taste if taste is not None else rating)
        env_v = float(environment if environment is not None else rating)
        svc_v = float(service if service is not None else rating)
        rating_v = max(1.0, min(5.0, float(rating)))
        now = datetime.now().isoformat(timespec="seconds")

        with self._connect() as conn:
            row = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
            if not row:
                return None
            conn.execute(
                """
                INSERT INTO reviews (
                    restaurant_id, author, rating, taste, environment, service, comment, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (restaurant_id, author.strip() or "匿名食客", rating_v, taste_v, env_v, svc_v, comment.strip(), now),
            )
            # Incremental rating update blending existing review_count with the new review
            old_count = max(1, int(row["review_count"]))
            new_count = old_count + 1
            new_rating = round((float(row["rating"]) * old_count + rating_v) / new_count, 2)
            new_taste = round((float(row["taste_score"]) * old_count + taste_v) / new_count, 2)
            new_env = round((float(row["environment_score"]) * old_count + env_v) / new_count, 2)
            new_svc = round((float(row["service_score"]) * old_count + svc_v) / new_count, 2)
            conn.execute(
                """
                UPDATE restaurants
                SET rating = ?, taste_score = ?, environment_score = ?, service_score = ?,
                    review_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_rating, new_taste, new_env, new_svc, new_count, now, restaurant_id),
            )
        return self.get_restaurant(restaurant_id)

    def get_profile(self) -> Dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
        if not row:
            return {
                "initialized": False,
                "default_location": "",
                "default_city": "",
                "default_travel_mode": "",
                "default_max_duration": None,
                "favorite_cuisines": [],
                "spicy_preference": "",
                "dietary_restrictions": [],
                "max_price": None,
                "preferred_output": "auto",
                "notes": "",
                "updated_at": "",
            }
        return {
            "initialized": all(bool(str(row[key] or "").strip()) for key in ("default_location", "default_city", "default_travel_mode")),
            "default_location": row["default_location"] or "",
            "default_city": row["default_city"] or "",
            "default_travel_mode": row["default_travel_mode"] or "",
            "default_max_duration": row["default_max_duration"],
            "favorite_cuisines": json.loads(row["favorite_cuisines"] or "[]"),
            "spicy_preference": row["spicy_preference"] or "",
            "dietary_restrictions": json.loads(row["dietary_restrictions"] or "[]"),
            "max_price": row["max_price"],
            "preferred_output": row["preferred_output"] or "auto",
            "notes": row["notes"] or "",
            "updated_at": row["updated_at"] or "",
        }

    def save_profile(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        current = self.get_profile()
        merged = {
            "default_location": updates.get("default_location") if updates.get("default_location") is not None else current["default_location"],
            "default_city": updates.get("default_city") if updates.get("default_city") is not None else current["default_city"],
            "default_travel_mode": updates.get("default_travel_mode") if updates.get("default_travel_mode") is not None else current["default_travel_mode"],
            "default_max_duration": updates.get("default_max_duration") if updates.get("default_max_duration") is not None else current["default_max_duration"],
            "favorite_cuisines": updates.get("favorite_cuisines") if updates.get("favorite_cuisines") is not None else current["favorite_cuisines"],
            "spicy_preference": updates.get("spicy_preference") if updates.get("spicy_preference") is not None else current["spicy_preference"],
            "dietary_restrictions": updates.get("dietary_restrictions") if updates.get("dietary_restrictions") is not None else current["dietary_restrictions"],
            "max_price": updates.get("max_price") if updates.get("max_price") is not None else current["max_price"],
            "preferred_output": updates.get("preferred_output") if updates.get("preferred_output") is not None else current["preferred_output"],
            "notes": updates.get("notes") if updates.get("notes") is not None else current["notes"],
        }
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_profile (
                    id, default_location, default_city, default_travel_mode, default_max_duration,
                    favorite_cuisines, spicy_preference, dietary_restrictions, max_price,
                    preferred_output, notes, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    default_location=excluded.default_location,
                    default_city=excluded.default_city,
                    default_travel_mode=excluded.default_travel_mode,
                    default_max_duration=excluded.default_max_duration,
                    favorite_cuisines=excluded.favorite_cuisines,
                    spicy_preference=excluded.spicy_preference,
                    dietary_restrictions=excluded.dietary_restrictions,
                    max_price=excluded.max_price,
                    preferred_output=excluded.preferred_output,
                    notes=excluded.notes,
                    updated_at=excluded.updated_at
                """,
                (
                    merged["default_location"],
                    merged["default_city"],
                    merged["default_travel_mode"],
                    merged["default_max_duration"],
                    json.dumps(merged["favorite_cuisines"], ensure_ascii=False),
                    merged["spicy_preference"],
                    json.dumps(merged["dietary_restrictions"], ensure_ascii=False),
                    merged["max_price"],
                    merged["preferred_output"],
                    merged["notes"],
                    now,
                ),
            )
        return self.get_profile()

    def stats(self) -> Dict[str, Any]:
        with self._connect() as conn:
            r_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM restaurants").fetchone()["cnt"]
            rev_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM reviews").fetchone()["cnt"]
            cities = [
                row["city"]
                for row in conn.execute(
                    "SELECT DISTINCT city FROM restaurants WHERE city != '' ORDER BY city"
                ).fetchall()
            ]
            cuisines = [
                row["cuisine"]
                for row in conn.execute(
                    "SELECT DISTINCT cuisine FROM restaurants WHERE cuisine != '' ORDER BY cuisine"
                ).fetchall()
            ]
        return {
            "db_path": str(self.db_path),
            "restaurant_count": int(r_cnt),
            "review_count": int(rev_cnt),
            "cities": cities,
            "cuisines": cuisines,
        }
