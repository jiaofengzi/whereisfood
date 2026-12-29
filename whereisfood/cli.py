from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

from .db import RestaurantDB
from .models import TRAVEL_MODE_LABELS, SearchFilters
from .server import run_server
from .service import WhereIsFoodService


def _format_distance(meters: int) -> str:
    if meters < 1000:
        return f"{meters}m"
    return f"{meters / 1000.0:.2f}km"


def format_markdown(payload: Dict[str, Any]) -> str:
    origin = payload["origin"]
    flt = payload["filters"]
    results = payload["results"]
    mode = flt["travel_mode"]
    mode_label = TRAVEL_MODE_LABELS.get(mode, mode)

    lines: List[str] = []
    lines.append(f"## 附近高分美食推荐（基准位置：{origin['label']}）")
    lines.append(
        f"- 出行方式：**{mode_label}** · 搜索半径：{flt['radius_m']}m · 数据源：`{', '.join(payload['data_sources'])}`"
    )
    active_filters = []
    if flt.get("cuisine"):
        active_filters.append(f"菜系={flt['cuisine']}")
    if flt.get("max_price"):
        active_filters.append(f"人均≤¥{flt['max_price']}")
    if flt.get("min_rating"):
        active_filters.append(f"评分≥{flt['min_rating']}")
    if flt.get("spicy"):
        active_filters.append(f"辣度={flt['spicy']}")
    if flt.get("dietary"):
        active_filters.append(f"饮食={','.join(flt['dietary'])}")
    if flt.get("scene"):
        active_filters.append(f"场景={flt['scene']}")
    if flt.get("max_duration_min"):
        active_filters.append(f"耗时≤{flt['max_duration_min']}分钟")
    if active_filters:
        lines.append(f"- 筛选条件：{' | '.join(active_filters)}")
    lines.append("")

    if not results:
        lines.append("暂未找到完全符合条件的餐厅，建议适当放宽搜索半径、预算或筛选项。")
        return "\n".join(lines)

    for idx, item in enumerate(results, start=1):
        r = item["restaurant"]
        tr = item["travel"]
        all_tr = item["all_travel_modes"]
        dishes = "、".join(r.get("signature_dishes") or []) or "店内招牌菜"
        reasons = "；".join(item.get("match_reasons") or [])
        compare = " / ".join(
            f"{TRAVEL_MODE_LABELS[m]} {all_tr[m]['duration_min']}分"
            for m in ("walking", "cycling", "driving", "transit")
            if m in all_tr
        )
        lines.append(
            f"### {idx}. {r['name']}  `{r['rating']:.1f}★` · 人均 ¥{r['avg_price']} · AI推荐分 {item['ai_score']}"
        )
        lines.append(
            f"- **预计到店**：{tr['mode_label']}约 **{tr['duration_min']} 分钟**（路程 {_format_distance(tr['distance_m'])}，{tr['route_note']}）"
        )
        lines.append(f"- **多方式对比**：{compare}")
        lines.append(
            f"- **点评维度**：菜系 {r['cuisine']} | 口味 {r['taste_score']} · 环境 {r['environment_score']} · 服务 {r['service_score']}（{r['review_count']}条评价）"
        )
        lines.append(f"- **招牌推荐**：{dishes}")
        lines.append(f"- **地址与营业**：{r['address'] or '见地图坐标'} | {r['open_hours']}")
        if r.get("rank_badge"):
            lines.append(f"- **点评榜单**：{r['rank_badge']}")
        if reasons:
            lines.append(f"- **推荐理由**：{reasons}")
        if r.get("xhs_ask_summary"):
            src_txt = r.get("xhs_ask_source_text") or "小红书点点AI总结"
            lines.append(f"- **小红书点点口碑总结（{src_txt}）**：")
            for para in str(r["xhs_ask_summary"]).strip().splitlines():
                if para.strip():
                    lines.append(f"  {para.strip()}")
        elif r.get("xhs_notes"):
            lines.append("- **小红书实探笔记**：")
            for note in r["xhs_notes"]:
                excerpt = f" — {note['excerpt']}" if note.get("excerpt") else ""
                lines.append(
                    f"  - 「{note['title']}」（赞 {note['likes']} / 评 {note['comments']}，{note['published_at']}） {note['url']}{excerpt}"
                )
        links = []
        if r.get("url"):
            links.append(f"[大众点评主页]({r['url']})")
        if r.get("nav_url"):
            links.append(f"[高德一键导航]({r['nav_url']})")
        if links:
            lines.append(f"- **直达链接**：{' · '.join(links)}")
        lines.append("")

    return "\n".join(lines).strip()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whereisfood",
        description="AI + 地理位置类大众点评饭店推荐与到店时间估算工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # find
    p_find = sub.add_parser("find", help="根据坐标/地标、食物筛选项和出行方式推荐周边高分餐厅（默认 3 家 + 点点总结 + 手账风 bundle）")
    p_find.add_argument("query", nargs="?", default=None, help="可选位置美食关键词（与 --keyword 等效，如：find '美式烤肉'）")
    p_find.add_argument("--lat", type=float, default=None, help="纬度 (GCJ-02 / WGS-84)")
    p_find.add_argument("--lng", type=float, default=None, help="经度 (GCJ-02 / WGS-84)")
    p_find.add_argument("--location", "-l", type=str, default=None, help="位置名称或坐标（省略时自动读取本地用户画像常驻位置）")
    p_find.add_argument("--city", type=str, default=None, help="城市名称（省略时自动读取本地用户画像常驻城市）")
    p_find.add_argument("--radius", type=int, default=None, help="搜索半径（米，省略时按出行方式自动推算）")
    p_find.add_argument("--cuisine", type=str, default=None, help="菜系大类")
    p_find.add_argument("--keyword", "-k", type=str, default=None, help="美食关键词（如 烧鸟/火锅/本帮菜/拉面）")
    p_find.add_argument("--min-rating", type=float, default=0.0, help="最低评分，如 4.5")
    p_find.add_argument("--max-price", type=int, default=None, help="最高人均价格（省略时读取画像默认预算）")
    p_find.add_argument("--min-price", type=int, default=None, help="最低人均价格（元）")
    p_find.add_argument("--spicy", type=str, default=None, help="辣度：none/mild/medium/hot")
    p_find.add_argument("--dietary", type=str, default=None, help="饮食限制，逗号分隔（省略时读取画像忌口）")
    p_find.add_argument("--scene", type=str, default=None, help="用餐场景：solo/date/group/family/late_night/business")
    p_find.add_argument("--tags", type=str, default="", help="标签过滤，逗号分隔")
    p_find.add_argument("--mode", "-m", type=str, default=None, help="出行方式：walking/cycling/driving/transit（省略时读取画像默认出行方式）")
    p_find.add_argument("--max-duration", type=int, default=None, help="最大可接受通勤时间（分钟，省略时读取画像默认）")
    p_find.add_argument("--open-now", action="store_true", help="仅显示当前营业中的餐厅")
    p_find.add_argument("--sort-by", type=str, default="ai", choices=["ai", "rating", "distance", "duration", "price_asc", "price_desc"])
    p_find.add_argument("--limit", "-n", type=int, default=3, help="返回家数，默认 3")
    p_find.add_argument("--offline", action="store_true", help="离线调试模式（仅用本地库）")
    p_find.add_argument("--no-opencli", action="store_true", help="跳过 OpenCLI（仅调试用）")
    p_find.add_argument("--no-xhs", action="store_true", help="关闭小红书点点总结（默认开启）")
    p_find.add_argument("--with-xhs", action="store_true", help="显式开启小红书点点总结（默认已开启，保留兼容）")
    p_find.add_argument("--format", "-f", type=str, default="bundle", choices=["bundle", "png", "html", "a2ui", "markdown", "json"], help="输出格式（默认 bundle：同时产出 a2ui.jsonl + 可交互 html + 高清 png）")
    p_find.add_argument("--theme", type=str, default="journal", choices=["journal", "editorial"], help="视觉主题：journal(紧凑小红书手账风，默认) / editorial(日系杂志风)")
    p_find.add_argument("--out-dir", type=str, default=None, help="html/png/bundle 导出目录（默认 ~/.whereisfood/exports）")
    p_find.add_argument("--title", type=str, default=None, help="自定义页面/卡片主标题")

    # profile
    p_prof = sub.add_parser("profile", help="查看或设置本地用户画像（常驻位置、交通方式、口味忌口、预算、输出偏好）")
    prof_sub = p_prof.add_subparsers(dest="profile_action", required=True)
    prof_sub.add_parser("show", help="查看当前用户画像")
    p_pset = prof_sub.add_parser("set", help="更新本地用户画像")
    p_pset.add_argument("--location", type=str, default=None, help="常驻位置/小区/商圈")
    p_pset.add_argument("--city", type=str, default=None, help="常驻城市")
    p_pset.add_argument("--mode", type=str, default=None, help="默认出行方式：walking/cycling/driving/transit")
    p_pset.add_argument("--max-duration", type=int, default=None, help="默认可接受通勤时长（分钟）")
    p_pset.add_argument("--likes", type=str, default=None, help="喜欢的菜系/口味，逗号分隔")
    p_pset.add_argument("--spicy", type=str, default=None, help="辣度偏好：none/mild/medium/hot/any")
    p_pset.add_argument("--dietary", type=str, default=None, help="饮食忌口，逗号分隔：vegetarian,halal,no_seafood")
    p_pset.add_argument("--max-price", type=int, default=None, help="默认人均预算上限（元）")
    p_pset.add_argument("--output", type=str, default=None, choices=["auto", "png", "html", "both"], help="偏好输出形态")
    p_pset.add_argument("--notes", type=str, default=None, help="其他个人饮食/出行习惯备注")

    # serve
    p_serve = sub.add_parser("serve", help="启动类大众点评本地美食网站与 REST API")
    p_serve.add_argument("--host", type=str, default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)

    # sync
    sub.add_parser("sync", help="初始化/同步本地类大众点评数据库种子数据")

    # doctor
    sub.add_parser("doctor", help="检查环境、数据库状态与外部地图数据源配置")

    # patch-opencli
    sub.add_parser("patch-opencli", help="为本地 OpenCLI 小红书点点与大众点评实物图适配器应用兼容补丁")

    # render
    p_render = sub.add_parser("render", help="从已有 a2ui.jsonl 重新渲染 HTML / 2x 高清 PNG（支持传入 AI 精修文案 JSON 覆盖）")
    p_render.add_argument("a2ui_jsonl", type=str, help="已有 .a2ui.jsonl 文件路径")
    p_render.add_argument("--copy-json", type=str, default=None, help="AI 精修文案 JSON 文件路径（覆盖各店 must_try / avoid / tips / title）")
    p_render.add_argument("--format", "-f", type=str, default="bundle", choices=["bundle", "png", "html"], help="输出格式（默认 bundle：html + png）")
    p_render.add_argument("--theme", type=str, default="journal", choices=["journal", "editorial"], help="视觉主题：journal / editorial")
    p_render.add_argument("--out-dir", type=str, default=None, help="输出目录（默认覆盖原目录）")
    p_render.add_argument("--title", type=str, default=None, help="可选自定义主标题")

    # add-review
    p_rev = sub.add_parser("add-review", help="为本地点评库中的餐厅新增一条点评")
    p_rev.add_argument("--id", required=True, help="餐厅 ID，如 dp_sh_001")
    p_rev.add_argument("--author", default="AI食客", help="点评者昵称")
    p_rev.add_argument("--rating", type=float, required=True, help="评分 1.0-5.0")
    p_rev.add_argument("--comment", required=True, help="点评正文")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "sync":
        db = RestaurantDB()
        total = db.sync_seed_data()
        print(json.dumps({"status": "synced", "total_restaurants": total, "db_path": str(db.db_path)}, ensure_ascii=False))
        return 0

    if args.command == "patch-opencli":
        from .opencli_patch import ensure_all_opencli_patches

        print(json.dumps(ensure_all_opencli_patches(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "render":
        from pathlib import Path
        from .a2ui import render_from_a2ui_jsonl

        jsonl_path = Path(args.a2ui_jsonl).expanduser().resolve()
        if not jsonl_path.is_file():
            print(f"未找到 A2UI 文件: {jsonl_path}", file=sys.stderr)
            return 1
        copy_overrides = None
        if args.copy_json:
            copy_path = Path(args.copy_json).expanduser().resolve()
            copy_overrides = json.loads(copy_path.read_text(encoding="utf-8"))
        out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else None
        files = render_from_a2ui_jsonl(
            jsonl_path=jsonl_path,
            copy_overrides=copy_overrides,
            out_dir=out_dir,
            title=args.title,
            render_png=(args.format in ("png", "bundle")),
            theme=args.theme,
        )
        print(json.dumps({"status": "ok", "files": files}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "profile":
        from .routing import normalize_travel_mode

        db = RestaurantDB()
        if args.profile_action == "show":
            print(json.dumps(db.get_profile(), ensure_ascii=False, indent=2))
            return 0
        updates: Dict[str, Any] = {}
        if args.location is not None:
            updates["default_location"] = args.location.strip()
        if args.city is not None:
            updates["default_city"] = args.city.strip()
        if args.mode is not None:
            updates["default_travel_mode"] = normalize_travel_mode(args.mode)
        if args.max_duration is not None:
            updates["default_max_duration"] = args.max_duration
        if args.likes is not None:
            updates["favorite_cuisines"] = [x.strip() for x in args.likes.split(",") if x.strip()]
        if args.spicy is not None:
            updates["spicy_preference"] = args.spicy.strip()
        if args.dietary is not None:
            updates["dietary_restrictions"] = [x.strip() for x in args.dietary.split(",") if x.strip()]
        if args.max_price is not None:
            updates["max_price"] = args.max_price
        if args.output is not None:
            updates["preferred_output"] = args.output
        if args.notes is not None:
            updates["notes"] = args.notes.strip()
        saved = db.save_profile(updates)
        print(json.dumps(saved, ensure_ascii=False, indent=2))
        return 0

    if args.command == "doctor":
        import subprocess
        from .opencli_patch import is_dianping_shop_patched, is_xhs_ask_patched
        from .providers import _find_opencli_bin, get_amap_key

        db = RestaurantDB()
        db.ensure_seeded()
        amap_ok = bool(get_amap_key())
        opencli_bin = _find_opencli_bin()
        bridge_ok = False
        if opencli_bin:
            try:
                p = subprocess.run([opencli_bin, "doctor"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=12)
                raw = p.stdout.strip()
                start = raw.find("{")
                if start != -1:
                    doc, _ = json.JSONDecoder().raw_decode(raw[start:])
                    bridge_ok = bool((doc.get("data") or {}).get("extensionConnected"))
            except Exception:
                bridge_ok = False

        profile = db.get_profile()
        missing = []
        if not amap_ok:
            missing.append("AMAP_API_KEY (高德 Web 服务 Key 未配置到 ~/.whereisfood/.env)")
        if not opencli_bin:
            missing.append("opencli (未安装 @jackwener/opencli)")
        elif not bridge_ok:
            missing.append("opencli_browser_bridge (自动化浏览器未打开或未连接 OpenCLI 扩展)")
        if not profile["initialized"]:
            missing.append("user_profile (本地用户画像未初始化)")

        info = {
            "status": "ready" if not missing else "needs_setup",
            "missing": missing,
            "python": sys.version.split()[0],
            "amap_configured": amap_ok,
            "opencli_bin": opencli_bin,
            "opencli_bridge_connected": bridge_ok,
            "opencli_xhs_ask_patched": is_xhs_ask_patched(),
            "opencli_dianping_photo_patched": is_dianping_shop_patched(),
            "profile": profile,
            "db": db.stats(),
        }
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    if args.command == "serve":
        run_server(host=args.host, port=args.port)
        return 0

    if args.command == "add-review":
        db = RestaurantDB()
        db.ensure_seeded()
        updated = db.add_review(args.id, args.author, args.rating, args.comment)
        if not updated:
            print(f"未找到餐厅 ID: {args.id}", file=sys.stderr)
            return 1
        print(json.dumps(updated.to_dict(), ensure_ascii=False, indent=2))
        return 0

    if args.command == "find":
        from .routing import normalize_travel_mode

        service = WhereIsFoodService()
        prof = service.db.get_profile()

        location = args.location or (prof["default_location"] if (args.lat is None and args.lng is None and prof["default_location"]) else None)
        city = args.city or (prof["default_city"] or None)
        mode = normalize_travel_mode(args.mode or prof["default_travel_mode"] or "walking")
        max_duration = args.max_duration if args.max_duration is not None else prof["default_max_duration"]
        max_price = args.max_price if args.max_price is not None else prof["max_price"]
        spicy = args.spicy if args.spicy is not None else (prof["spicy_preference"] or None)
        if args.dietary is not None:
            dietary = [x.strip() for x in args.dietary.split(",") if x.strip()]
        else:
            dietary = list(prof["dietary_restrictions"] or [])

        # Auto-pick sensible search radius by travel mode when --radius is omitted
        if args.radius is not None:
            radius_m = args.radius
        else:
            default_radii = {"walking": 2000, "cycling": 4500, "driving": 8500, "transit": 10000}
            radius_m = default_radii.get(mode, 3000)

        keyword = args.keyword or args.query
        filters = SearchFilters(
            lat=args.lat,
            lng=args.lng,
            location=location,
            city=city,
            radius_m=radius_m,
            cuisine=args.cuisine,
            keyword=keyword,
            min_rating=args.min_rating,
            max_price=max_price,
            min_price=args.min_price,
            spicy=spicy,
            dietary=dietary,
            scene=args.scene,
            tags=[x.strip() for x in args.tags.split(",") if x.strip()],
            travel_mode=mode,
            max_duration_min=max_duration,
            open_now=args.open_now,
            limit=args.limit,
            sort_by=args.sort_by,
            use_live=not args.offline,
            use_opencli=not args.no_opencli,
            with_xhs=(not args.no_xhs),
        )
        payload = service.search(filters)
        if args.format == "json":
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        elif args.format == "a2ui":
            from .a2ui import build_a2ui_messages, serialize_a2ui_jsonl

            print(serialize_a2ui_jsonl(build_a2ui_messages(payload, title=args.title)), end="")
        elif args.format in ("html", "png", "bundle"):
            from datetime import datetime
            from pathlib import Path
            from .a2ui import export_bundle

            out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else (Path.home() / ".whereisfood" / "exports")
            stem = f"whereisfood_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            files = export_bundle(
                payload,
                out_dir=out_dir,
                stem=stem,
                title=args.title,
                render_png=(args.format in ("png", "bundle")),
                theme=args.theme,
            )
            print(json.dumps({"status": "ok", "files": files, "count": payload["count"]}, ensure_ascii=False, indent=2))
        else:
            print(format_markdown(payload))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
