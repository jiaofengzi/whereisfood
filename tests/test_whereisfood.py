from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from whereisfood.cli import format_markdown
from whereisfood.db import RestaurantDB
from whereisfood.models import SearchFilters
from whereisfood.routing import estimate_all_modes, haversine_m, normalize_travel_mode
from whereisfood.server import make_handler
from whereisfood.service import WhereIsFoodService


class WhereIsFoodTestSuite(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_dianping.db"
        self.db = RestaurantDB(db_path=self.db_path)
        self.db.ensure_seeded()
        self.service = WhereIsFoodService(db=self.db)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_seed_and_stats(self) -> None:
        stats = self.db.stats()
        self.assertGreaterEqual(stats["restaurant_count"], 18)
        self.assertIn("上海", stats["cities"])
        self.assertIn("北京", stats["cities"])
        self.assertIn("成都", stats["cities"])

    def test_travel_modes_and_routing_heuristics(self) -> None:
        self.assertEqual(normalize_travel_mode("步行"), "walking")
        self.assertEqual(normalize_travel_mode("骑车"), "cycling")
        self.assertEqual(normalize_travel_mode("打车"), "driving")
        self.assertEqual(normalize_travel_mode("地铁"), "transit")

        dist = haversine_m(31.2232, 121.4459, 31.2312, 121.4685)
        self.assertGreater(dist, 2000)
        est = estimate_all_modes(31.2232, 121.4459, 31.2312, 121.4685, primary_mode="walking", use_live_routing=False)
        self.assertEqual(set(est.keys()), {"walking", "cycling", "driving", "transit"})
        self.assertGreater(est["walking"].duration_min, est["cycling"].duration_min)
        self.assertGreater(est["cycling"].duration_min, est["driving"].duration_min)

    def test_search_filters_and_ranking(self) -> None:
        # Shanghai Jing'an Temple, non-spicy, min_rating 4.7, walking
        res = self.service.search(
            SearchFilters(
                location="上海静安寺",
                min_rating=4.7,
                spicy="none",
                travel_mode="walking",
                use_live=False,
            )
        )
        self.assertGreaterEqual(res["count"], 2)
        for item in res["results"]:
            self.assertGreaterEqual(item["restaurant"]["rating"], 4.7)
            self.assertEqual(item["restaurant"]["spicy_level"], 0)
            self.assertEqual(item["travel"]["mode"], "walking")

        # Markdown output sanity check (including 点点 summary rendering)
        res["results"][0]["restaurant"]["xhs_ask_summary"] = "必点：提灯、京葱鸡腿肉；避雷：柚子炸鸡"
        res["results"][0]["restaurant"]["xhs_ask_source_text"] = "ai总结31篇笔记生成"
        md = format_markdown(res)
        self.assertIn("附近高分美食推荐", md)
        self.assertIn("预计到店", md)
        self.assertIn("小红书点点口碑总结（ai总结31篇笔记生成）", md)
        # A2UI JSONL + HTML renderer sanity check
        from whereisfood.a2ui import build_a2ui_messages, parse_diandian_summary, render_a2ui_html

        parsed = parse_diandian_summary(
            "#### 必点招牌\n- **提灯**：爆汁\n#### 避雷\n- **柚子炸鸡**：裹粉厚\n- **座位选择**：提前订"
        )
        self.assertEqual(parsed["must_try"][0]["name"], "提灯")
        self.assertEqual(parsed["avoid"][0]["name"], "柚子炸鸡")
        self.assertEqual(parsed["tips"][0]["name"], "座位选择")

        msgs = build_a2ui_messages(res)
        self.assertEqual(len(msgs), 3)
        self.assertIn("createSurface", msgs[0])
        self.assertIn("updateDataModel", msgs[1])
        self.assertIn("updateComponents", msgs[2])
        html = render_a2ui_html(msgs, mode="interactive")
        self.assertIn("application/a2ui+jsonl", html)
        self.assertIn("a2ui-root", html)

    def test_dietary_and_budget_filters(self) -> None:
        res_veg = self.service.search(
            SearchFilters(
                location="上海静安寺",
                radius_m=5000,
                dietary=["vegetarian"],
                max_price=100,
                use_live=False,
            )
        )
        self.assertEqual(res_veg["count"], 1)
        self.assertIn("功德林", res_veg["results"][0]["restaurant"]["name"])

        res_halal = self.service.search(
            SearchFilters(
                location="北京三里屯",
                dietary=["halal"],
                use_live=False,
            )
        )
        self.assertGreaterEqual(res_halal["count"], 1)
        self.assertIn("鸦儿李记", res_halal["results"][0]["restaurant"]["name"])

    def test_add_review_updates_rating(self) -> None:
        before = self.db.get_restaurant("dp_sh_001")
        self.assertIsNotNone(before)
        old_count = before.review_count
        updated = self.db.add_review("dp_sh_001", "测试食客", 5.0, "红烧肉太香了！")
        self.assertIsNotNone(updated)
        self.assertEqual(updated.review_count, old_count + 1)
        self.assertEqual(updated.reviews[0].comment, "红烧肉太香了！")

    def test_profile_initialization_requires_core_defaults(self) -> None:
        self.assertFalse(self.db.save_profile({"default_city": "杭州"})["initialized"])
        self.assertFalse(self.db.save_profile({"default_location": "西湖文化广场"})["initialized"])
        self.assertTrue(self.db.save_profile({"default_travel_mode": "walking"})["initialized"])
        self.assertFalse(self.db.save_profile({"default_location": " "})["initialized"])

    def test_user_profile_persistence(self) -> None:
        empty = self.db.get_profile()
        self.assertFalse(empty["initialized"])
        saved = self.db.save_profile(
            {
                "default_city": "杭州",
                "default_location": "西湖文化广场",
                "default_travel_mode": "driving",
                "default_max_duration": 15,
                "favorite_cuisines": ["烧鸟", "日料"],
                "max_price": 150,
                "preferred_output": "png",
            }
        )
        self.assertTrue(saved["initialized"])
        self.assertEqual(saved["default_location"], "西湖文化广场")
        self.assertEqual(saved["default_travel_mode"], "driving")
        self.assertEqual(saved["favorite_cuisines"], ["烧鸟", "日料"])
        # Partial update preserves untouched fields
        updated = self.db.save_profile({"spicy_preference": "mild"})
        self.assertEqual(updated["default_location"], "西湖文化广场")
        self.assertEqual(updated["spicy_preference"], "mild")

    def test_web_api_endpoints(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.service))
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # Health
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health") as resp:
                health = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(health["status"], "ok")

            # Search API
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/search?location=%E4%B8%8A%E6%B5%B7%E9%9D%99%E5%AE%89%E5%AF%BA&travel_mode=cycling&min_rating=4.7"
            ) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                self.assertGreaterEqual(data["count"], 2)
                self.assertEqual(data["results"][0]["travel"]["mode"], "cycling")

            # POST review API
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/restaurants/dp_sh_001/reviews",
                data=json.dumps({"author": "API测试员", "rating": 5.0, "comment": "服务很棒"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 201)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(body["reviews"][0]["author"], "API测试员")
        finally:
            server.shutdown()
            server.server_close()

    def test_cli_positional_query_and_render_overrides(self) -> None:
        from whereisfood.a2ui import (
            build_a2ui_messages,
            parse_diandian_summary,
            render_from_a2ui_jsonl,
            serialize_a2ui_jsonl,
        )
        from whereisfood.cli import build_parser

        # Positional keyword support: `find 美式烤肉`
        parsed_args = build_parser().parse_args(["find", "美式烤肉"])
        self.assertEqual(parsed_args.query, "美式烤肉")
        self.assertIsNone(parsed_args.keyword)

        # No mid-phrase hard truncation in diandian parser
        digest = parse_diandian_summary(
            "#### 必点招牌\n"
            "- **苹果木烟熏梅花肉Tako**：苹果木慢熏带来的淡淡果木香气，肥瘦相间很解腻。\n"
            "#### 避雷\n"
            "- **部分菜品偏甜或偏腻**：美式烤肉自带的BBQ酱和蜂蜜味偏甜，点太多容易腻，建议多人分享。\n"
        )
        self.assertEqual(digest["must_try"][0]["desc"], "苹果木慢熏带来的淡淡果木香气，肥瘦相间很解腻")
        self.assertEqual(digest["avoid"][0]["desc"], "美式烤肉自带的BBQ酱和蜂蜜味偏甜，点太多容易腻")

        # render_from_a2ui_jsonl applies curated copy overrides
        res = self.service.search(
            SearchFilters(location="上海静安寺", min_rating=4.7, spicy="none", travel_mode="walking", use_live=False)
        )
        jsonl_path = Path(self.tmpdir.name) / "sample.a2ui.jsonl"
        jsonl_path.write_text(serialize_a2ui_jsonl(build_a2ui_messages(res)), encoding="utf-8")
        out = render_from_a2ui_jsonl(
            jsonl_path=jsonl_path,
            copy_overrides={
                "title": "精修标题测试",
                "shops": [
                    {
                        "rank": 1,
                        "must_try": [{"name": "招牌烤肉", "desc": "果木慢熏软嫩多汁"}],
                        "avoid": [{"name": "酱汁偏甜", "desc": "建议搭配解腻小菜"}],
                        "tips": [{"name": "提前预约", "desc": "热门菜晚间易售罄"}],
                    }
                ],
            },
            render_png=False,
        )
        html_text = Path(out["html"]).read_text(encoding="utf-8")
        self.assertIn("精修标题测试", html_text)
        self.assertIn("果木慢熏软嫩多汁", html_text)
        self.assertIn("热门菜晚间易售罄", html_text)

    def test_dianping_real_photo_priority_and_name_match(self) -> None:
        from whereisfood.providers import _shop_names_match, is_likely_real_photo_url, merge_real_photos

        # Reject non-real photos (ads, icons, avatars, group-buy banners, meituan .png UI assets)
        self.assertFalse(is_likely_real_photo_url("https://p0.meituan.net/adunion/abc.jpg"))
        self.assertFalse(is_likely_real_photo_url("https://p1.meituan.net/travelcube/icon.png"))
        self.assertFalse(is_likely_real_photo_url("https://img.meituan.net/dpmobile/avatar.png.webp"))
        self.assertTrue(is_likely_real_photo_url("https://qcloud.dpfile.com/pc/food1.webp"))
        self.assertTrue(is_likely_real_photo_url("https://p0.meituan.net/ugcpic/food2.jpg%40400w.webp"))

        # Dianping real photos prioritized; Amap supplements only if < 3
        dp_3 = [
            "https://qcloud.dpfile.com/pc/a.webp",
            "https://qcloud.dpfile.com/pc/b.webp",
            "https://qcloud.dpfile.com/pc/c.webp",
        ]
        amap_2 = [
            "https://store.is.autonavi.com/showpic/x?type=pic",
            "https://store.is.autonavi.com/showpic/y?type=pic",
        ]
        self.assertEqual(merge_real_photos(dp_3, amap_2), dp_3)

        dp_1 = ["https://qcloud.dpfile.com/pc/a.webp", "https://p0.meituan.net/adunion/bad.jpg"]
        self.assertEqual(
            merge_real_photos(dp_1, amap_2),
            [
                "https://qcloud.dpfile.com/pc/a.webp",
                "https://store.is.autonavi.com/showpic/x?type=pic",
                "https://store.is.autonavi.com/showpic/y?type=pic",
            ],
        )

        # Shop name matching prevents wrong cross-matching
        self.assertTrue(_shop_names_match("PUB美式烤肉俱乐部", "PUB美式果木烟熏烤肉花园餐厅(五七公社店)"))
        self.assertFalse(_shop_names_match("犟拘JunGle·美式烤肉", "湖畔居(花港店)"))


if __name__ == "__main__":
    unittest.main()
