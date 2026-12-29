from __future__ import annotations

import json
import mimetypes
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from .db import RestaurantDB
from .models import SearchFilters
from .service import WhereIsFoodService


def _web_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "web"


def _parse_float(val: Optional[str]) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except ValueError:
        return None


def _parse_int(val: Optional[str]) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except ValueError:
        return None


def _parse_bool(val: Optional[str], default: bool = False) -> bool:
    if val is None or val == "":
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def make_handler(service: WhereIsFoodService, web_root: Optional[Path] = None):
    static_root = web_root or _web_dir()

    class WhereIsFoodHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep server stdout concise
            pass

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()
            self.wfile.write(body)

        def _send_file(self, path: Path) -> None:
            if not path.is_file():
                self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
                return
            mime, _ = mimetypes.guess_type(str(path))
            data = path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            def q1(key: str) -> Optional[str]:
                vals = qs.get(key)
                return vals[0] if vals else None

            if path == "/api/health":
                self._send_json({"status": "ok", "stats": service.db.stats()})
                return

            if path == "/api/search":
                dietary_raw = q1("dietary") or ""
                tags_raw = q1("tags") or ""
                filters = SearchFilters(
                    lat=_parse_float(q1("lat")),
                    lng=_parse_float(q1("lng")),
                    location=q1("location"),
                    city=q1("city"),
                    radius_m=_parse_int(q1("radius_m")) or 3000,
                    cuisine=q1("cuisine") or None,
                    keyword=q1("keyword") or None,
                    min_rating=_parse_float(q1("min_rating")) or 0.0,
                    max_price=_parse_int(q1("max_price")),
                    min_price=_parse_int(q1("min_price")),
                    spicy=q1("spicy") or None,
                    dietary=[x.strip() for x in dietary_raw.split(",") if x.strip()],
                    scene=q1("scene") or None,
                    tags=[x.strip() for x in tags_raw.split(",") if x.strip()],
                    travel_mode=q1("travel_mode") or "walking",
                    max_duration_min=_parse_int(q1("max_duration_min")),
                    open_now=_parse_bool(q1("open_now"), default=False),
                    limit=_parse_int(q1("limit")) or 12,
                    sort_by=q1("sort_by") or "ai",
                    use_live=_parse_bool(q1("use_live"), default=False),
                )
                self._send_json(service.search(filters))
                return

            if path.startswith("/api/restaurants/"):
                rest_id = urllib.parse.unquote(path[len("/api/restaurants/"):]).strip("/")
                restaurant = service.db.get_restaurant(rest_id)
                if not restaurant:
                    self._send_json({"error": "Restaurant not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                self._send_json(restaurant.to_dict())
                return

            if path == "/api/meta":
                self._send_json(service.db.stats())
                return

            # Static web frontend
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (static_root / rel).resolve()
            if static_root.resolve() not in target.parents and target != static_root.resolve():
                self._send_json({"error": "Forbidden"}, status=HTTPStatus.FORBIDDEN)
                return
            self._send_file(target)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body: Dict[str, Any] = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json({"error": "Invalid JSON body"}, status=HTTPStatus.BAD_REQUEST)
                return

            if path.startswith("/api/restaurants/") and path.endswith("/reviews"):
                rest_id = urllib.parse.unquote(
                    path[len("/api/restaurants/") : -len("/reviews")]
                ).strip("/")
                comment = str(body.get("comment", "")).strip()
                if not comment:
                    self._send_json({"error": "评论内容不能为空"}, status=HTTPStatus.BAD_REQUEST)
                    return
                updated = service.db.add_review(
                    restaurant_id=rest_id,
                    author=str(body.get("author", "匿名食客")),
                    rating=float(body.get("rating", 4.5)),
                    taste=float(body.get("taste", body.get("rating", 4.5))),
                    environment=float(body.get("environment", body.get("rating", 4.5))),
                    service=float(body.get("service", body.get("rating", 4.5))),
                    comment=comment,
                )
                if not updated:
                    self._send_json({"error": "Restaurant not found"}, status=HTTPStatus.NOT_FOUND)
                    return
                self._send_json(updated.to_dict(), status=HTTPStatus.CREATED)
                return

            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)

    return WhereIsFoodHandler


def run_server(host: str = "127.0.0.1", port: int = 8765, db: Optional[RestaurantDB] = None) -> None:
    service = WhereIsFoodService(db=db)
    server = ThreadingHTTPServer((host, port), make_handler(service))
    print(f"WhereIsFood (类大众点评美食站) running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
