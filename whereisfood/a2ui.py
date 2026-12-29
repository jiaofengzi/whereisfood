from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import TRAVEL_MODE_LABELS

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def _time_slot_label(dt: datetime) -> str:
    h = dt.hour
    if 5 <= h < 10:
        return "早餐觅食"
    if 10 <= h < 14:
        return "午间寻味"
    if 14 <= h < 17:
        return "下午茶时光"
    if 17 <= h < 21:
        return "晚间觅食"
    return "深夜食堂"


def _fmt_distance(meters: int) -> str:
    if meters < 1000:
        return f"{meters}m"
    return f"{meters / 1000.0:.1f}km"


def _clean_bullet(line: str) -> str:
    s = re.sub(r"^[\-\*•✅⚠️💡🔴📍\s]+", "", line.strip())
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def _parse_dish_item(line: str, max_desc: int = 24) -> Dict[str, str]:
    """Split a bullet like '**提灯**：咬破爆汁...' into a crisp, complete {name, desc} with no mid-phrase cutoff."""
    s = _clean_bullet(line)
    m = re.match(r"^\*\*(.+?)\*\*\s*[：:\-—]?\s*(.*)$", s)
    if m:
        name = m.group(1).strip()
        desc = m.group(2).strip()
    elif "：" in s or ":" in s:
        sep = "：" if "：" in s else ":"
        name, desc = [p.strip() for p in s.split(sep, 1)]
        name = name.replace("**", "")
    else:
        name = s.replace("**", "")[:18]
        desc = ""
    desc = desc.replace("**", "")
    # Strip verbose filler prefixes so the key takeaway lands in the first clause
    desc = re.sub(
        r"^(有食客反馈|有评价提到|部分食客觉得|部分评价认为|店里的|这家店的|虽然|整体|建议|如果|个人认为|非常推荐[，,]?)",
        "",
        desc,
    ).strip("，。；： ")
    # Keep complete clauses only — never slice mid-word or mid-clause
    clauses = [c.strip() for c in re.split(r"[。！？；;]", desc) if c.strip()]
    short = clauses[0] if clauses else desc
    if len(short) > max_desc:
        sub_clauses = [c.strip() for c in re.split(r"[，,]", short) if c.strip()]
        picked = ""
        for sc in sub_clauses:
            if not picked:
                picked = sc
            elif len(picked) + 1 + len(sc) <= max_desc:
                picked = f"{picked}，{sc}"
            else:
                break
        # Only use picked if it's a meaningful complete clause; otherwise keep the first sub-clause intact
        short = picked if picked else sub_clauses[0]
    return {"name": name, "desc": short.rstrip("，；、：: ")}


def parse_diandian_summary(
    raw_summary: str,
    fallback_dishes: Optional[List[str]] = None,
) -> Dict[str, List[Dict[str, str]]]:
    """
    Distill raw Xiaohongshu 点点 AI text into structured concise sections:
      - must_try: top 4 signature dishes
      - avoid: top 3 warnings / dishes to skip
      - tips: top 2 practical tips (booking, queue, coupons, seating)
    """
    must_try: List[Dict[str, str]] = []
    avoid: List[Dict[str, str]] = []
    tips: List[Dict[str, str]] = []

    if raw_summary:
        section = "must_try"
        for raw_line in raw_summary.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#") or re.match(r"^(必点|招牌|推荐|避雷|注意|实用|小贴士)", line.replace("#", "").strip()):
                heading = line.replace("#", "").strip()
                if any(k in heading for k in ("避雷", "踩雷", "慎点", "槽点")):
                    section = "avoid"
                elif any(k in heading for k in ("贴士", "实用", "建议", "预约", "营业", "信息")):
                    section = "tips"
                elif any(k in heading for k in ("必点", "招牌", "推荐")):
                    section = "must_try"
                continue

            if line.startswith(("-", "*", "•", "✅", "⚠️", "💡")):
                item = _parse_dish_item(line)
                if not item["name"]:
                    continue
                # Route seating/queue/coupon/booking bullets inside avoid into tips
                if section == "avoid" and any(
                    k in item["name"] for k in ("速度", "座位", "环境", "等位", "排队", "预约", "单点", "晚间", "高峰")
                ):
                    tips.append(item)
                elif section == "must_try":
                    must_try.append(item)
                elif section == "avoid":
                    avoid.append(item)
                elif section == "tips":
                    if not any(k in item["name"] for k in ("地址", "交通", "人均", "营业时间")):
                        tips.append(item)

    if not must_try and fallback_dishes:
        must_try = [{"name": d, "desc": "门店热门招牌"} for d in fallback_dishes[:4]]

    return {
        "must_try": must_try[:4],
        "avoid": avoid[:2],
        "tips": tips[:2],
    }


def build_a2ui_messages(payload: Dict[str, Any], title: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Build Google A2UI v1.0 declarative JSONL messages:
      1. createSurface
      2. updateDataModel
      3. updateComponents (flat adjacency list with @path: bindings & @call actions)
    """
    now = datetime.now()
    date_str = f"{now.strftime('%Y.%m.%d')} {WEEKDAY_CN[now.weekday()]} · {_time_slot_label(now)}"
    origin = payload.get("origin") or {}
    flt = payload.get("filters") or {}
    results = (payload.get("results") or [])[:4]

    mode = flt.get("travel_mode", "walking")
    mode_label = TRAVEL_MODE_LABELS.get(mode, mode)
    mode_icon = {"walking": "🚶", "cycling": "🚲", "driving": "🚗", "transit": "🚇"}.get(mode, "📍")

    loc_short = origin.get("label") or flt.get("location") or "当前位置"
    # Shorten long province/city prefixes for crisp headline
    loc_display = re.sub(r"^(浙江省|江苏省|广东省|北京市|上海市|四川省)", "", loc_short)
    kw = flt.get("keyword") or flt.get("cuisine") or "高分美食"
    dur_part = f"{mode_label}{flt['max_duration_min']}分钟内" if flt.get("max_duration_min") else f"{mode_label}直达"
    final_title = title or f"{loc_display} · {dur_part}{kw}推荐"

    chips: List[str] = [f"📍 {loc_display}"]
    if flt.get("max_duration_min"):
        chips.append(f"{mode_icon} {mode_label} ≤ {flt['max_duration_min']}分钟")
    else:
        chips.append(f"{mode_icon} {mode_label}")
    if flt.get("cuisine"):
        chips.append(f"🍽️ {flt['cuisine']}")
    if flt.get("keyword") and flt.get("keyword") != flt.get("cuisine"):
        chips.append(f"🔎 {flt['keyword']}")
    if flt.get("max_price"):
        chips.append(f"💰 人均 ≤ ¥{flt['max_price']}")
    if flt.get("min_rating"):
        chips.append(f"⭐ ≥ {flt['min_rating']}分")
    chips.append(f"精选 {len(results)} 家")

    sources_map = {
        "amap_v5": "高德实时路况",
        "dianping_opencli": "大众点评",
        "xiaohongshu_diandian": "小红书点点",
        "xiaohongshu_notes": "小红书实探",
        "dianping_local": "点评精选库",
    }
    source_labels = []
    for s in payload.get("data_sources") or []:
        lbl = sources_map.get(s)
        if lbl and lbl not in source_labels:
            source_labels.append(lbl)
    source_badge = " × ".join(source_labels) if source_labels else "高德 × 大众点评 × 点点"

    shops_model: List[Dict[str, Any]] = []
    for idx, item in enumerate(results, start=1):
        r = item["restaurant"]
        tr = item["travel"]
        all_tr = item.get("all_travel_modes") or {}
        digest = parse_diandian_summary(
            r.get("xhs_ask_summary", ""),
            fallback_dishes=r.get("signature_dishes") or [],
        )
        # Deduplicate open_hours if Amap duplicated segments
        open_hours = str(r.get("open_hours") or "营业时间见店铺页").strip()
        parts = open_hours.split()
        if len(parts) == 4 and parts[:2] == parts[2:]:
            open_hours = " ".join(parts[:2])

        other_tags: List[str] = []
        if r.get("rank_badge"):
            other_tags.append(r["rank_badge"])
        for t in r.get("tags") or []:
            if t and t not in other_tags and len(other_tags) < 3:
                other_tags.append(t)

        shops_model.append(
            {
                "rank": idx,
                "id": r.get("id", f"shop_{idx}"),
                "name": r.get("name", ""),
                "rating": f"{float(r.get('rating', 0)):.1f}",
                "review_count": int(r.get("review_count", 0)),
                "avg_price": int(r.get("avg_price", 0)),
                "cuisine": r.get("cuisine", "美食"),
                "district": r.get("district", ""),
                "other_tags": other_tags,
                "open_hours": open_hours,
                "address": r.get("address", ""),
                "travel_icon": mode_icon,
                "travel_label": f"{tr.get('mode_label', mode_label)}约 {tr.get('duration_min', '?')} 分钟",
                "travel_distance": _fmt_distance(int(tr.get("distance_m", 0))),
                "all_travel": {
                    m: f"{TRAVEL_MODE_LABELS[m]} {all_tr[m]['duration_min']}分"
                    for m in ("walking", "cycling", "driving", "transit")
                    if m in all_tr
                },
                "photos": (r.get("photos") or [])[:3],
                "diandian_source_text": r.get("xhs_ask_source_text") or "口碑提炼",
                "diandian_raw": r.get("xhs_ask_summary") or "",
                "must_try": digest["must_try"],
                "avoid": digest["avoid"],
                "tips": digest["tips"],
                "dianping_url": r.get("url") or "",
                "nav_url": r.get("nav_url") or "",
            }
        )

    data_model = {
        "meta": {
            "date": date_str,
            "title": final_title,
            "chips": chips,
            "source_badge": source_badge,
            "generated_at": now.strftime("%Y-%m-%d %H:%M"),
        },
        "shops": shops_model,
    }

    # Build A2UI v1.0 flat component graph
    card_ids: List[str] = []
    components: List[Dict[str, Any]] = [
        {
            "id": "root",
            "component": "Column",
            "style": {"theme": "warm-editorial", "viewport": "mobile"},
            "children": ["header", "filter_bar", "shop_list", "footer"],
        },
        {
            "id": "header",
            "component": "EditorialHeader",
            "date": "@path:/meta/date",
            "title": "@path:/meta/title",
            "badge": "@path:/meta/source_badge",
        },
        {
            "id": "filter_bar",
            "component": "ChipGroup",
            "items": "@path:/meta/chips",
        },
    ]

    for i in range(len(shops_model)):
        cid = f"shop_card_{i}"
        card_ids.append(cid)
        components.extend(
            [
                {
                    "id": cid,
                    "component": "RestaurantCard",
                    "shop": f"@path:/shops/{i}",
                    "children": [
                        f"{cid}_photos",
                        f"{cid}_digest",
                        f"{cid}_actions",
                    ],
                },
                {
                    "id": f"{cid}_photos",
                    "component": "PhotoCollage",
                    "layout": "1+2",
                    "photos": f"@path:/shops/{i}/photos",
                    "alt": f"@path:/shops/{i}/name",
                },
                {
                    "id": f"{cid}_digest",
                    "component": "DiandianDigest",
                    "sourceText": f"@path:/shops/{i}/diandian_source_text",
                    "mustTry": f"@path:/shops/{i}/must_try",
                    "avoid": f"@path:/shops/{i}/avoid",
                    "tips": f"@path:/shops/{i}/tips",
                    "rawText": f"@path:/shops/{i}/diandian_raw",
                },
                {
                    "id": f"{cid}_actions",
                    "component": "ActionBar",
                    "interactiveOnly": True,
                    "dianpingUrl": f"@path:/shops/{i}/dianping_url",
                    "navUrl": f"@path:/shops/{i}/nav_url",
                    "hasRawText": f"@path:/shops/{i}/diandian_raw",
                    "cardId": cid,
                },
            ]
        )

    components.append({"id": "shop_list", "component": "Column", "children": card_ids})
    components.append(
        {
            "id": "footer",
            "component": "FooterNote",
            "text": "WhereIsFood · A2UI v1.0 美食指南 · 数据综合自高德实时路况、大众点评与小红书点点",
            "generatedAt": "@path:/meta/generated_at",
        }
    )

    return [
        {
            "version": "1.0",
            "createSurface": {
                "surfaceId": "whereisfood_board",
                "catalog": "whereisfood.a2ui.v1",
            },
        },
        {
            "version": "1.0",
            "updateDataModel": {
                "surfaceId": "whereisfood_board",
                "path": "/",
                "value": data_model,
            },
        },
        {
            "version": "1.0",
            "updateComponents": {
                "surfaceId": "whereisfood_board",
                "components": components,
            },
        },
    ]


def serialize_a2ui_jsonl(messages: List[Dict[str, Any]]) -> str:
    return "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"


def render_a2ui_html(messages: List[Dict[str, Any]], mode: str = "interactive", theme: str = "journal") -> str:
    """
    Render a self-contained HTML page embedding the standard A2UI v1.0 JSONL stream
    and a zero-dependency native A2UI Web Renderer.
    mode: 'interactive' | 'image'
    theme: 'journal' (小红书手账风) | 'editorial' (日系杂志风)
    """
    if theme == "journal":
        return _render_a2ui_journal_html(messages, mode=mode)
    return _render_a2ui_editorial_html(messages, mode=mode)


def _render_a2ui_journal_html(messages: List[Dict[str, Any]], mode: str = "interactive") -> str:
    is_image = mode == "image"
    title = "WhereIsFood · 美食手账"
    for m in messages:
        if "updateDataModel" in m:
            title = m["updateDataModel"].get("value", {}).get("meta", {}).get("title") or title
            break
    jsonl_safe = serialize_a2ui_jsonl(messages).replace("</script>", "<\\/script>")

    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-mode="{ 'image' if is_image else 'interactive' }">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{title}</title>
<style>
  :root {{
    --paper: #FBF5E8;
    --grid: rgba(188, 162, 128, 0.24);
    --ink: #3B2B22;
    --ink-2: #6E5849;
    --ink-3: #9C8575;
    --coral: #E45D41;
    --coral-soft: #FFE8E1;
    --butter: #FFF7D6;
    --butter-line: #F0D98A;
    --peach: #FFF0EE;
    --peach-line: #F6C3BA;
    --sage: #EEF6EA;
    --sage-line: #C5DFB8;
    --marker: #FFE678;
    --tape-pink: rgba(244, 173, 159, 0.62);
    --tape-sage: rgba(167, 206, 162, 0.62);
    --tape-ochre: rgba(242, 203, 125, 0.62);
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    background-color: var(--paper);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
    -webkit-font-smoothing: antialiased;
    line-height: 1.55;
  }}
  .hand {{
    font-family: "Bradley Hand", "Snell Roundhand", Georgia, cursive, sans-serif;
  }}

  /* 方格手账本纸张底纹 */
  .page-shell {{
    width: 100%;
    max-width: 780px;
    margin: 0 auto;
    padding: 34px 28px 42px;
    background-color: var(--paper);
    background-image:
      linear-gradient(to right, var(--grid) 1px, transparent 1px),
      linear-gradient(to bottom, var(--grid) 1px, transparent 1px);
    background-size: 24px 24px;
    position: relative;
  }}

  /* 顶部手账封面便签头（紧凑无废话） */
  .journal-header {{
    position: relative;
    background: #FFFDF8;
    border: 1.5px solid #E5D4BE;
    border-radius: 18px;
    padding: 18px 22px 16px;
    margin-bottom: 14px;
    box-shadow: 0 6px 18px rgba(130, 99, 68, 0.07);
  }}
  .header-tape-left {{
    position: absolute;
    top: -10px;
    left: 26px;
    width: 82px;
    height: 20px;
    background: repeating-linear-gradient(
      -45deg,
      rgba(244, 169, 148, 0.68),
      rgba(244, 169, 148, 0.68) 7px,
      rgba(255, 240, 232, 0.76) 7px,
      rgba(255, 240, 232, 0.76) 14px
    );
    transform: rotate(-3deg);
  }}
  .header-tape-right {{
    position: absolute;
    top: -9px;
    right: 30px;
    width: 70px;
    height: 18px;
    background: var(--tape-sage);
    transform: rotate(3.5deg);
  }}
  .header-top {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 6px;
  }}
  .date-stamp {{
    font-size: 12.5px;
    font-weight: 700;
    color: var(--coral);
    letter-spacing: 0.02em;
  }}
  .source-mini {{
    font-size: 11.5px;
    color: var(--ink-3);
  }}
  .journal-title {{
    margin: 0;
    font-size: 26px;
    font-weight: 800;
    line-height: 1.3;
    letter-spacing: -0.01em;
    color: var(--ink);
  }}
  .highlight-mark {{
    background: linear-gradient(180deg, transparent 58%, var(--marker) 58%, var(--marker) 94%, transparent 94%);
    padding: 0 3px;
  }}

  /* 精简筛选胶囊 */
  .chip-group {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 0 0 20px;
  }}
  .chip {{
    font-size: 12px;
    font-weight: 600;
    color: var(--ink-2);
    background: #FFFDF8;
    border: 1px solid #DFCBB2;
    padding: 4px 11px;
    border-radius: 999px;
  }}
  .chip:first-child {{
    background: var(--ink);
    color: #FFFDF8;
    border-color: var(--ink);
  }}

  /* 店铺手账卡（紧凑高效） */
  .shop-list {{
    display: flex;
    flex-direction: column;
    gap: 22px;
  }}
  .shop-card {{
    position: relative;
    background: #FFFDF9;
    border: 1.5px solid #E6D7C3;
    border-radius: 20px;
    padding: 20px 20px 18px;
    box-shadow: 0 8px 22px rgba(120, 92, 62, 0.075);
  }}
  .card-tape {{
    position: absolute;
    top: -9px;
    left: 50%;
    transform: translateX(-50%) rotate(-1.2deg);
    width: 88px;
    height: 18px;
    background: var(--tape-ochre);
  }}
  .shop-card:nth-child(2) .card-tape {{
    background: var(--tape-sage);
    transform: translateX(-50%) rotate(1.4deg);
  }}
  .shop-card:nth-child(3) .card-tape {{
    background: var(--tape-pink);
    transform: translateX(-50%) rotate(-0.9deg);
  }}

  /* 卡片头部：紧凑两行 */
  .card-head {{
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 14px;
    padding-bottom: 10px;
    border-bottom: 1px dashed #E6D7C3;
  }}
  .head-left {{ min-width: 0; }}
  .title-line {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .no-sticker {{
    background: var(--coral);
    color: #fff;
    font-size: 11px;
    font-weight: 800;
    padding: 2px 8px;
    border-radius: 999px;
    flex-shrink: 0;
  }}
  .shop-name {{
    margin: 0;
    font-size: 20px;
    font-weight: 800;
    color: var(--ink);
    line-height: 1.28;
  }}
  .meta-line {{
    margin-top: 6px;
    font-size: 12.5px;
    color: var(--ink-2);
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 5px 9px;
  }}
  .travel-chip {{
    color: #26612C;
    background: var(--sage);
    font-weight: 700;
    font-size: 11.5px;
    padding: 2px 8px;
    border-radius: 999px;
  }}
  .rank-tag {{
    color: #A16207;
    background: var(--butter);
    font-weight: 700;
    font-size: 11px;
    padding: 2px 7px;
    border-radius: 6px;
  }}

  .rating-stamp {{
    flex-shrink: 0;
    text-align: right;
    background: #FFF6EC;
    border: 1.5px dashed #E9967A;
    border-radius: 10px;
    padding: 5px 11px;
  }}
  .rating-big {{
    font-size: 21px;
    font-weight: 900;
    color: var(--coral);
    line-height: 1.1;
  }}
  .rating-sub {{
    font-size: 10.5px;
    color: var(--ink-2);
    margin-top: 2px;
    white-space: nowrap;
  }}

  .hours-strip {{
    padding: 7px 0 11px;
    font-size: 12px;
    color: var(--ink-2);
    display: flex;
    flex-wrap: wrap;
    gap: 3px 16px;
  }}
  .hours-strip strong {{ color: var(--ink); font-weight: 700; }}

  /* 1+2 拍立得相框（去掉无意义底部文字，主图更大更饱满） */
  .photo-collage {{
    display: grid;
    grid-template-columns: 1.9fr 1fr;
    grid-template-rows: 276px;
    gap: 11px;
    height: 276px;
    margin-bottom: 14px;
    align-items: stretch;
  }}
  .photo-collage.single {{
    grid-template-columns: 1fr;
    grid-template-rows: 268px;
    height: 268px;
  }}
  .photo-collage.empty {{ display: none; }}
  .polaroid-main {{
    position: relative;
    background: #FFFFFF;
    padding: 6px;
    border: 1px solid #EAE0D2;
    border-radius: 10px;
    box-shadow: 0 6px 16px rgba(74, 52, 32, 0.09);
    transform: rotate(-0.6deg);
    height: 274px;
  }}
  .polaroid-main .pic-box {{
    width: 100%;
    height: 260px;
    overflow: hidden;
    border-radius: 6px;
    background: #EFE7DC;
  }}
  .polaroid-tape {{
    position: absolute;
    top: -8px;
    left: 16px;
    width: 54px;
    height: 15px;
    background: var(--tape-pink);
    transform: rotate(-7deg);
    z-index: 2;
  }}
  .polaroid-side {{
    display: grid;
    grid-template-rows: 132px 132px;
    gap: 10px;
    height: 274px;
  }}
  .polaroid-thumb {{
    background: #FFFFFF;
    padding: 5px;
    border: 1px solid #EAE0D2;
    border-radius: 9px;
    box-shadow: 0 4px 12px rgba(74, 52, 32, 0.08);
    height: 132px;
    overflow: hidden;
  }}
  .polaroid-thumb:first-child {{ transform: rotate(0.8deg); }}
  .polaroid-thumb:last-child {{ transform: rotate(-0.6deg); }}
  .polaroid-thumb .pic-box {{
    width: 100%;
    height: 120px;
    overflow: hidden;
    border-radius: 5px;
    background: #EFE7DC;
  }}
  .photo-collage img {{
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center 62%;
    display: block;
  }}

  /* 紧凑一体化手账口碑卡（必点2列 + 避雷/注意并排，零多余空隙） */
  .digest-card {{
    background: #FFFBF0;
    border: 1px solid #EDE0B8;
    border-radius: 14px;
    padding: 12px 14px;
  }}
  .digest-top {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 8px;
  }}
  .sec-label {{
    font-size: 12.5px;
    font-weight: 800;
    color: #9A4A10;
  }}
  .diandian-sticker {{
    background: #FFF0F2;
    color: #BE123C;
    padding: 1px 9px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
  }}
  .must-grid {{
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 6px 16px;
  }}
  .must-row {{
    font-size: 12.6px;
    line-height: 1.48;
    color: var(--ink);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .dish-hl {{
    font-weight: 800;
    background: linear-gradient(180deg, transparent 60%, #FDE68A 60%);
    padding: 0 2px;
  }}
  .dish-sub {{
    color: var(--ink-2);
    font-size: 12px;
  }}

  .digest-bottom {{
    margin-top: 10px;
    padding-top: 9px;
    border-top: 1px dashed #E5D5A8;
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 16px;
  }}
  .digest-bottom.single {{
    grid-template-columns: minmax(0, 1fr);
  }}
  .digest-bottom > div {{
    min-width: 0;
  }}
  .sub-col-title {{
    font-size: 11.8px;
    font-weight: 800;
    margin-bottom: 4px;
  }}
  .sub-col-title.avoid {{ color: #B91C1C; }}
  .sub-col-title.tips {{ color: #26612C; }}
  .compact-list {{
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }}
  .compact-list li {{
    font-size: 12px;
    line-height: 1.48;
    color: var(--ink-2);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .compact-list strong {{
    color: var(--ink);
    font-weight: 700;
  }}

  /* 交互按钮栏（仅 HTML 模式显示） */
  .action-bar {{
    margin-top: 12px;
    padding-top: 10px;
    border-top: 1px dashed #E5D4BE;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .btn-group {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  .act-btn {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 13px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 700;
    text-decoration: none;
    cursor: pointer;
    border: 1px solid #DFC9AE;
    background: #FFFDF8;
    color: var(--ink);
  }}
  .act-btn.primary {{
    background: var(--coral);
    border-color: var(--coral);
    color: #fff;
  }}
  .raw-drawer {{
    display: none;
    margin-top: 10px;
    padding: 12px 14px;
    background: #FAF3E6;
    border: 1px dashed #DFC9AE;
    border-radius: 12px;
    font-size: 12.2px;
    color: var(--ink-2);
    white-space: pre-wrap;
    line-height: 1.6;
  }}
  .raw-drawer.open {{ display: block; }}

  html[data-mode="image"] .interactive-only {{
    display: none !important;
  }}

  .journal-footer {{
    margin-top: 20px;
    text-align: center;
    font-size: 11px;
    color: var(--ink-3);
  }}
</style>
</head>
<body>
<div id="a2ui-root" class="page-shell"></div>

<!-- Standard Google A2UI v1.0 JSONL Payload -->
<script id="a2ui-stream" type="application/a2ui+jsonl">
{jsonl_safe}</script>

<script>
// Google A2UI v1.0 Web Renderer — Compact Xiaohongshu Food Journal Theme
(function() {{
  const rawStream = document.getElementById("a2ui-stream").textContent.trim();
  const messages = rawStream.split(/\\r?\\n/).filter(Boolean).map(line => JSON.parse(line));

  const state = {{ surfaceId: null, dataModel: {{}}, components: new Map() }};
  for (const msg of messages) {{
    if (msg.createSurface) state.surfaceId = msg.createSurface.surfaceId;
    else if (msg.updateDataModel && (msg.updateDataModel.path || "/") === "/") state.dataModel = msg.updateDataModel.value || {{}};
    else if (msg.updateComponents) {{
      for (const comp of (msg.updateComponents.components || [])) state.components.set(comp.id, comp);
    }}
  }}

  function resolve(val) {{
    if (typeof val === "string" && val.startsWith("@path:")) {{
      let cur = state.dataModel;
      for (const s of val.slice(6).split("/").filter(Boolean)) {{
        if (cur == null) return undefined;
        cur = cur[s];
      }}
      return cur;
    }}
    return val;
  }}

  function esc(str) {{
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }}

  const registry = {{
    Column(comp) {{
      const cls = comp.id === "shop_list" ? "shop-list" : "";
      const inner = (comp.children || []).map(renderById).join("");
      return cls ? `<div class="${{cls}}">${{inner}}</div>` : inner;
    }},
    EditorialHeader(comp) {{
      const fullTitle = String(resolve(comp.title) || "");
      const parts = fullTitle.split("·");
      const titleHtml = parts.length > 1
        ? `${{esc(parts[0].trim())}} · <span class="highlight-mark">${{esc(parts.slice(1).join("·").trim())}}</span>`
        : `<span class="highlight-mark">${{esc(fullTitle)}}</span>`;
      return `
        <header class="journal-header">
          <div class="header-tape-left"></div>
          <div class="header-tape-right"></div>
          <div class="header-top">
            <span class="date-stamp">${{esc(resolve(comp.date))}}</span>
            <span class="source-mini">${{esc(resolve(comp.badge))}}</span>
          </div>
          <h1 class="journal-title">${{titleHtml}}</h1>
        </header>`;
    }},
    ChipGroup(comp) {{
      const items = resolve(comp.items) || [];
      return `<div class="chip-group">${{items.map(t => `<span class="chip">${{esc(t)}}</span>`).join("")}}</div>`;
    }},
    RestaurantCard(comp) {{
      const s = resolve(comp.shop) || {{}};
      const topBadge = (s.other_tags || []).find(t => t.includes("榜") || t.includes("米其林") || t.includes("黑珍珠")) || "";
      const childrenHtml = (comp.children || []).map(renderById).join("");
      return `
        <article class="shop-card" id="${{esc(comp.id)}}">
          <div class="card-tape"></div>
          <div class="card-head">
            <div class="head-left">
              <div class="title-line">
                <span class="no-sticker">0${{esc(s.rank)}}</span>
                <h2 class="shop-name">${{esc(s.name)}}</h2>
              </div>
              <div class="meta-line">
                <span class="travel-chip">${{esc(s.travel_icon)}} ${{esc(s.travel_label)}} · ${{esc(s.travel_distance)}}</span>
                <span><strong>人均 ¥${{esc(s.avg_price)}}</strong></span>
                <span>·</span>
                <span>${{esc(s.cuisine)}}${{s.district ? " / " + esc(s.district) : ""}}</span>
                ${{topBadge ? `<span class="rank-tag">${{esc(topBadge)}}</span>` : ""}}
              </div>
            </div>
            <div class="rating-stamp">
              <div class="rating-big">★${{esc(s.rating)}}</div>
              <div class="rating-sub">${{Number(s.review_count || 0).toLocaleString()}} 条点评</div>
            </div>
          </div>
          <div class="hours-strip">
            <span><strong>营业</strong> ${{esc(s.open_hours)}}</span>
            ${{s.address ? `<span><strong>地址</strong> ${{esc(s.address)}}</span>` : ""}}
          </div>
          ${{childrenHtml}}
        </article>`;
    }},
    PhotoCollage(comp) {{
      const photos = (resolve(comp.photos) || []).filter(Boolean);
      const alt = esc(resolve(comp.alt) || "美食实拍");
      if (!photos.length) return `<div class="photo-collage empty"></div>`;
      if (photos.length === 1) {{
        return `
          <div class="photo-collage single" data-collage="1">
            <div class="polaroid-main">
              <div class="polaroid-tape"></div>
              <div class="pic-box"><img src="${{esc(photos[0])}}" alt="${{alt}}" /></div>
            </div>
          </div>`;
      }}
      const p2 = photos[1];
      const p3 = photos[2] || photos[0];
      return `
        <div class="photo-collage" data-collage="3">
          <div class="polaroid-main">
            <div class="polaroid-tape"></div>
            <div class="pic-box"><img src="${{esc(photos[0])}}" alt="${{alt}}" data-slot="main" /></div>
          </div>
          <div class="polaroid-side">
            <div class="polaroid-thumb"><div class="pic-box"><img src="${{esc(p2)}}" alt="${{alt}}" data-slot="s1" /></div></div>
            <div class="polaroid-thumb"><div class="pic-box"><img src="${{esc(p3)}}" alt="${{alt}}" data-slot="s2" /></div></div>
          </div>
        </div>`;
    }},
    DiandianDigest(comp) {{
      const must = resolve(comp.mustTry) || [];
      const avoid = resolve(comp.avoid) || [];
      const tips = resolve(comp.tips) || [];
      const src = resolve(comp.sourceText) || "小红书点点总结";
      const raw = resolve(comp.rawText) || "";
      const cardId = comp.id.replace(/_digest$/, "");

      const mustHtml = must.map(it =>
        `<div class="must-row"><span class="dish-hl">${{esc(it.name)}}</span>${{it.desc ? `<span class="dish-sub"> · ${{esc(it.desc)}}</span>` : ""}}</div>`
      ).join("");

      const renderCompact = (arr, mark) => arr.map(it =>
        `<li>${{mark}} <strong>${{esc(it.name)}}</strong>${{it.desc ? `：${{esc(it.desc)}}` : ""}}</li>`
      ).join("");

      const hasAvoid = avoid.length > 0;
      const hasTips = tips.length > 0;
      const btmCls = (hasAvoid && hasTips) ? "digest-bottom" : "digest-bottom single";

      return `
        <div class="digest-card">
          <div class="digest-top">
            <span class="sec-label">✅ 必点招牌</span>
            <span class="diandian-sticker">小红书点点 · ${{esc(src)}}</span>
          </div>
          ${{must.length ? `<div class="must-grid">${{mustHtml}}</div>` : ""}}
          ${{(hasAvoid || hasTips) ? `
            <div class="${{btmCls}}">
              ${{hasAvoid ? `<div><div class="sub-col-title avoid">⚠️ 避雷提醒</div><ul class="compact-list">${{renderCompact(avoid, "✕")}}</ul></div>` : ""}}
              ${{hasTips ? `<div><div class="sub-col-title tips">💡 注意事项</div><ul class="compact-list">${{renderCompact(tips, "·")}}</ul></div>` : ""}}
            </div>` : ""}}
          ${{raw ? `<div class="raw-drawer interactive-only" id="${{esc(cardId)}}_raw">${{esc(raw)}}</div>` : ""}}
        </div>`;
    }},
    ActionBar(comp) {{
      const dp = resolve(comp.dianpingUrl) || "";
      const nav = resolve(comp.navUrl) || "";
      const hasRaw = Boolean(resolve(comp.hasRawText));
      const cardId = comp.cardId;
      return `
        <div class="action-bar interactive-only">
          <div class="btn-group">
            ${{nav ? `<a class="act-btn primary" href="${{esc(nav)}}" target="_blank" rel="noopener">高德一键导航 ↗</a>` : ""}}
            ${{dp ? `<a class="act-btn" href="${{esc(dp)}}" target="_blank" rel="noopener">大众点评主页 ↗</a>` : ""}}
          </div>
          ${{hasRaw ? `<button class="act-btn" type="button" onclick="toggleDrawer('${{esc(cardId)}}_raw', this)">展开点点全文</button>` : ""}}
        </div>`;
    }},
    FooterNote(comp) {{
      return `<footer class="journal-footer">WhereIsFood · A2UI v1.0 · ${{esc(resolve(comp.generatedAt))}}</footer>`;
    }},
  }};

  function renderById(id) {{
    const comp = state.components.get(id);
    if (!comp) return "";
    const fn = registry[comp.component];
    return fn ? fn(comp) : "";
  }}

  window.toggleDrawer = function(id, btn) {{
    const el = document.getElementById(id);
    if (!el) return;
    const open = el.classList.toggle("open");
    btn.textContent = open ? "收起点点全文" : "展开点点全文";
  }};

  document.getElementById("a2ui-root").innerHTML = renderById("root");

  // Smart photo framing: keep Amap's primary food dish in the hero slot,
  // and center-frame square/portrait food photos around the plate area
  window.addEventListener("load", function() {{
    document.querySelectorAll(".photo-collage img").forEach(im => {{
      const r = (im.naturalWidth && im.naturalHeight) ? (im.naturalWidth / im.naturalHeight) : 1;
      im.style.objectPosition = r <= 1.05 ? "center 68%" : "center 52%";
    }});
  }});
}})();
</script>
</body>
</html>
"""


def _render_a2ui_editorial_html(messages: List[Dict[str, Any]], mode: str = "interactive") -> str:
    """
    Render a self-contained HTML page embedding the standard A2UI v1.0 JSONL stream
    and a zero-dependency native A2UI Web Renderer styled in Warm Cream Magazine Mobile layout.
    mode: 'interactive' (clickable links & expandable full text) | 'image' (clean static export for PNG)
    """
    is_image = mode == "image"
    title = "WhereIsFood · 美食推荐"
    for m in messages:
        if "updateDataModel" in m:
            title = m["updateDataModel"].get("value", {}).get("meta", {}).get("title") or title
            break

    jsonl_safe = serialize_a2ui_jsonl(messages).replace("</script>", "<\\/script>")

    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-mode="{ 'image' if is_image else 'interactive' }">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{title}</title>
<style>
  :root {{
    --paper: #F5EFE6;
    --card: #FFFDF9;
    --ink: #1C1917;
    --ink-2: #57534E;
    --ink-3: #8A8178;
    --rule: #E4DACD;
    --rule-dark: #292524;
    --vermilion: #C24124;
    --vermilion-soft: #F9EAE5;
    --ochre: #B45309;
    --olive: #3F6212;
    --note-bg: #F8F4EC;
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    background: var(--paper);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", sans-serif;
    -webkit-font-smoothing: antialiased;
    line-height: 1.55;
  }}
  .serif {{
    font-family: "Songti SC", "STSong", "Noto Serif SC", Georgia, "Times New Roman", serif;
  }}
  .page-shell {{
    width: 100%;
    max-width: 780px;
    margin: 0 auto;
    padding: 34px 26px 40px;
    background:
      radial-gradient(circle at 90% 4%, rgba(194, 65, 36, 0.06), transparent 34%),
      radial-gradient(circle at 8% 45%, rgba(180, 83, 9, 0.05), transparent 38%),
      var(--paper);
  }}

  /* Magazine Masthead */
  .ed-header {{
    border-top: 3px solid var(--rule-dark);
    border-bottom: 1px solid var(--rule-dark);
    padding: 14px 0 18px;
    margin-bottom: 16px;
  }}
  .ed-kicker {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.16em;
    text-transform: uppercase;
    color: var(--ink-2);
    padding-bottom: 10px;
    border-bottom: 1px solid var(--rule);
    margin-bottom: 14px;
  }}
  .ed-kicker-accent {{
    color: var(--vermilion);
    letter-spacing: 0.1em;
  }}
  .ed-title {{
    margin: 0;
    font-family: "Songti SC", "STSong", "Noto Serif SC", Georgia, serif;
    font-size: 32px;
    font-weight: 900;
    letter-spacing: -0.01em;
    line-height: 1.24;
    color: var(--ink);
  }}
  .ed-subline {{
    margin-top: 10px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    font-size: 12px;
    color: var(--ink-3);
  }}

  /* Minimal Editorial Filter Strip */
  .chip-group {{
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 0 0 28px;
  }}
  .chip {{
    font-size: 12px;
    font-weight: 600;
    color: var(--ink);
    background: transparent;
    border: 1px solid #CFC3B3;
    padding: 4px 12px;
    border-radius: 999px;
  }}
  .chip:first-child {{
    background: var(--ink);
    color: #FFFDF9;
    border-color: var(--ink);
  }}

  /* Editorial Magazine Shop Cards */
  .shop-list {{
    display: flex;
    flex-direction: column;
    gap: 30px;
  }}
  .shop-card {{
    background: var(--card);
    border: 1px solid var(--rule);
    border-radius: 18px;
    overflow: hidden;
    box-shadow: 0 14px 36px rgba(41, 30, 20, 0.07);
  }}

  /* Top Full-Bleed 1+2 Photo Hero */
  .hero-wrap {{
    position: relative;
    background: #E8DFD2;
  }}
  .photo-collage {{
    display: grid;
    grid-template-columns: 2.05fr 1fr;
    grid-template-rows: 264px;
    gap: 3px;
    height: 264px;
    overflow: hidden;
  }}
  .photo-collage.single {{
    grid-template-columns: 1fr;
    grid-template-rows: 248px;
    height: 248px;
  }}
  .photo-collage.empty {{
    height: 64px;
    background: linear-gradient(120deg, #292524, #44403C);
  }}
  .photo-main {{
    width: 100%;
    height: 264px;
    min-height: 0;
    overflow: hidden;
    position: relative;
  }}
  .photo-collage.single .photo-main {{
    height: 248px;
  }}
  .photo-side {{
    display: grid;
    grid-template-rows: 130.5px 130.5px;
    gap: 3px;
    height: 264px;
    min-height: 0;
    overflow: hidden;
  }}
  .photo-thumb {{
    width: 100%;
    height: 130.5px;
    min-height: 0;
    overflow: hidden;
  }}
  .photo-collage img {{
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }}
  .hero-scrim {{
    position: absolute;
    inset: 0;
    background: linear-gradient(180deg, rgba(20,16,13,0.34) 0%, rgba(20,16,13,0) 42%, rgba(20,16,13,0.48) 100%);
    pointer-events: none;
  }}
  .hero-rank {{
    position: absolute;
    top: 14px;
    left: 16px;
    background: rgba(28, 25, 23, 0.84);
    backdrop-filter: blur(8px);
    color: #FFFDF9;
    font-family: Georgia, "Times New Roman", serif;
    font-style: italic;
    font-size: 14px;
    font-weight: 700;
    letter-spacing: 0.06em;
    padding: 4px 12px;
    border-radius: 999px;
    border: 1px solid rgba(255,255,255,0.22);
  }}
  .hero-travel {{
    position: absolute;
    top: 14px;
    right: 16px;
    background: rgba(255, 253, 249, 0.94);
    backdrop-filter: blur(8px);
    color: var(--ink);
    font-size: 12.5px;
    font-weight: 800;
    padding: 5px 12px;
    border-radius: 999px;
    box-shadow: 0 4px 14px rgba(0,0,0,0.18);
  }}
  .hero-travel .dist {{
    color: var(--vermilion);
    font-weight: 700;
    margin-left: 5px;
  }}
  .hero-badge {{
    position: absolute;
    bottom: 12px;
    left: 16px;
    background: rgba(194, 65, 36, 0.92);
    color: #fff;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.03em;
    padding: 3px 10px;
    border-radius: 6px;
  }}

  /* Card Body */
  .card-body {{
    padding: 20px 22px 22px;
  }}
  .title-row {{
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    padding-bottom: 14px;
    border-bottom: 1px solid var(--rule);
  }}
  .shop-name {{
    margin: 0;
    font-family: "Songti SC", "STSong", "Noto Serif SC", Georgia, serif;
    font-size: 22px;
    font-weight: 900;
    color: var(--ink);
    line-height: 1.28;
  }}
  .shop-submeta {{
    margin-top: 6px;
    font-size: 12.5px;
    color: var(--ink-2);
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 10px;
  }}
  .tag-inline {{
    font-size: 11px;
    color: var(--ink-2);
    background: var(--paper);
    padding: 1px 7px;
    border-radius: 4px;
  }}
  .score-stamp {{
    flex-shrink: 0;
    text-align: right;
    padding-left: 14px;
    border-left: 1px solid var(--rule);
  }}
  .score-num {{
    font-family: Georgia, "Times New Roman", serif;
    font-size: 28px;
    font-weight: 700;
    line-height: 1;
    color: var(--vermilion);
  }}
  .score-star {{
    font-size: 13px;
    vertical-align: super;
    margin-right: 1px;
  }}
  .score-sub {{
    margin-top: 4px;
    font-size: 11px;
    color: var(--ink-3);
    white-space: nowrap;
  }}

  .info-strip {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px 18px;
    padding: 10px 0 14px;
    font-size: 12.5px;
    color: var(--ink-2);
    border-bottom: 1px dashed var(--rule);
  }}
  .info-strip strong {{
    color: var(--ink);
    font-weight: 700;
  }}

  /* Editorial Diandian Digest (No clunky alert boxes!) */
  .digest-box {{
    margin-top: 16px;
  }}
  .digest-kicker {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 12px;
  }}
  .digest-label {{
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--ink-3);
  }}
  .diandian-seal {{
    font-size: 11px;
    font-weight: 700;
    color: var(--vermilion);
    background: var(--vermilion-soft);
    padding: 2px 9px;
    border-radius: 999px;
  }}

  /* Must-Try 2-column Menu Grid */
  .must-grid {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px 14px;
    margin-bottom: 16px;
  }}
  .must-item {{
    background: var(--note-bg);
    border-radius: 10px;
    padding: 10px 12px;
    border-left: 3px solid var(--vermilion);
  }}
  .must-name {{
    font-size: 13.5px;
    font-weight: 800;
    color: var(--ink);
    margin-bottom: 2px;
  }}
  .must-desc {{
    font-size: 12px;
    color: var(--ink-2);
    line-height: 1.42;
  }}

  /* Editor Margin Notes: Avoid & Tips */
  .notes-split {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
    padding-top: 12px;
    border-top: 1px solid var(--rule);
  }}
  .notes-split.single-col {{
    grid-template-columns: 1fr;
  }}
  .note-col-title {{
    font-size: 11.5px;
    font-weight: 800;
    letter-spacing: 0.06em;
    margin-bottom: 6px;
    display: flex;
    align-items: center;
    gap: 5px;
  }}
  .note-col-title.avoid {{ color: var(--vermilion); }}
  .note-col-title.tips {{ color: var(--ochre); }}
  .note-list {{
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 5px;
  }}
  .note-list li {{
    font-size: 12.2px;
    line-height: 1.46;
    color: var(--ink-2);
    padding-left: 10px;
    position: relative;
  }}
  .note-list li::before {{
    content: "—";
    position: absolute;
    left: 0;
    color: #C4B7A6;
  }}
  .note-list strong {{
    color: var(--ink);
    font-weight: 700;
  }}

  /* Interactive Action Bar */
  .action-bar {{
    margin-top: 16px;
    padding-top: 14px;
    border-top: 1px solid var(--rule);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .btn-group {{
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .act-btn {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 7px 14px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 700;
    text-decoration: none;
    cursor: pointer;
    border: 1px solid #D6CBBF;
    background: transparent;
    color: var(--ink);
    transition: all 0.15s ease;
  }}
  .act-btn:hover {{
    border-color: var(--ink);
    background: var(--paper);
  }}
  .act-btn.primary {{
    background: var(--ink);
    border-color: var(--ink);
    color: #FFFDF9;
  }}
  .act-btn.primary:hover {{
    background: var(--vermilion);
    border-color: var(--vermilion);
  }}
  .raw-drawer {{
    display: none;
    margin-top: 12px;
    padding: 14px 16px;
    background: var(--note-bg);
    border: 1px solid var(--rule);
    border-radius: 12px;
    font-size: 12.5px;
    color: var(--ink-2);
    white-space: pre-wrap;
    line-height: 1.65;
  }}
  .raw-drawer.open {{ display: block; }}

  html[data-mode="image"] .interactive-only {{
    display: none !important;
  }}

  .footer-note {{
    margin-top: 28px;
    padding-top: 14px;
    border-top: 1px solid var(--rule);
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: var(--ink-3);
    letter-spacing: 0.04em;
  }}
</style>
</head>
<body>
<div id="a2ui-root" class="page-shell"></div>

<!-- Standard Google A2UI v1.0 JSONL Payload -->
<script id="a2ui-stream" type="application/a2ui+jsonl">
{jsonl_safe}</script>

<script>
// Lightweight Google A2UI v1.0 Editorial Magazine Web Renderer
(function() {{
  const rawStream = document.getElementById("a2ui-stream").textContent.trim();
  const messages = rawStream.split(/\\r?\\n/).filter(Boolean).map(line => JSON.parse(line));

  const state = {{ surfaceId: null, dataModel: {{}}, components: new Map() }};
  for (const msg of messages) {{
    if (msg.createSurface) {{
      state.surfaceId = msg.createSurface.surfaceId;
    }} else if (msg.updateDataModel) {{
      const p = msg.updateDataModel.path || "/";
      if (p === "/") state.dataModel = msg.updateDataModel.value || {{}};
    }} else if (msg.updateComponents) {{
      for (const comp of (msg.updateComponents.components || [])) {{
        state.components.set(comp.id, comp);
      }}
    }}
  }}

  function resolve(val) {{
    if (typeof val === "string" && val.startsWith("@path:")) {{
      const segs = val.slice(6).split("/").filter(Boolean);
      let cur = state.dataModel;
      for (const s of segs) {{
        if (cur == null) return undefined;
        cur = cur[s];
      }}
      return cur;
    }}
    return val;
  }}

  function esc(str) {{
    return String(str == null ? "" : str)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }}

  const registry = {{
    Column(comp) {{
      const cls = comp.id === "shop_list" ? "shop-list" : "";
      const inner = (comp.children || []).map(renderById).join("");
      return cls ? `<div class="${{cls}}">${{inner}}</div>` : inner;
    }},
    EditorialHeader(comp) {{
      return `
        <header class="ed-header">
          <div class="ed-kicker">
            <span>WHEREISFOOD · LOCAL FOOD DISPATCH</span>
            <span class="ed-kicker-accent">${{esc(resolve(comp.date))}}</span>
          </div>
          <h1 class="ed-title">${{esc(resolve(comp.title))}}</h1>
          <div class="ed-subline">
            <span>精选指南 · 实地路况 × 真实点评 × 小红书口碑</span>
            <span>${{esc(resolve(comp.badge))}}</span>
          </div>
        </header>`;
    }},
    ChipGroup(comp) {{
      const items = resolve(comp.items) || [];
      return `<div class="chip-group">${{items.map(t => `<span class="chip">${{esc(t)}}</span>`).join("")}}</div>`;
    }},
    RestaurantCard(comp) {{
      const s = resolve(comp.shop) || {{}};
      const photoCompId = (comp.children || []).find(id => id.endsWith("_photos"));
      const restIds = (comp.children || []).filter(id => id !== photoCompId);
      const photoHtml = photoCompId ? renderById(photoCompId) : "";
      const restHtml = restIds.map(renderById).join("");

      const rankNum = String(s.rank || 1).padStart(2, "0");
      const topBadge = (s.other_tags || []).find(t => t.includes("榜") || t.includes("米其林") || t.includes("黑珍珠")) || "";
      const inlineTags = (s.other_tags || []).filter(t => t !== topBadge).slice(0, 2)
        .map(t => `<span class="tag-inline">${{esc(t)}}</span>`).join("");

      return `
        <article class="shop-card" id="${{esc(comp.id)}}">
          <div class="hero-wrap">
            ${{photoHtml}}
            <div class="hero-scrim"></div>
            <div class="hero-rank">No.${{rankNum}}</div>
            <div class="hero-travel">${{esc(s.travel_icon)}} ${{esc(s.travel_label)}}<span class="dist">${{esc(s.travel_distance)}}</span></div>
            ${{topBadge ? `<div class="hero-badge">${{esc(topBadge)}}</div>` : ""}}
          </div>
          <div class="card-body">
            <div class="title-row">
              <div>
                <h2 class="shop-name">${{esc(s.name)}}</h2>
                <div class="shop-submeta">
                  <span><strong>人均 ¥${{esc(s.avg_price)}}</strong></span>
                  <span>·</span>
                  <span>${{esc(s.cuisine)}}${{s.district ? " / " + esc(s.district) : ""}}</span>
                  ${{inlineTags}}
                </div>
              </div>
              <div class="score-stamp">
                <div class="score-num"><span class="score-star">★</span>${{esc(s.rating)}}</div>
                <div class="score-sub">${{Number(s.review_count || 0).toLocaleString()}} 条点评</div>
              </div>
            </div>
            <div class="info-strip">
              <span><strong>营业</strong> ${{esc(s.open_hours)}}</span>
              ${{s.address ? `<span><strong>地址</strong> ${{esc(s.address)}}</span>` : ""}}
            </div>
            ${{restHtml}}
          </div>
        </article>`;
    }},
    PhotoCollage(comp) {{
      const photos = (resolve(comp.photos) || []).filter(Boolean);
      const alt = esc(resolve(comp.alt) || "美食实拍");
      if (!photos.length) return `<div class="photo-collage empty"></div>`;
      if (photos.length === 1) {{
        return `<div class="photo-collage single"><div class="photo-main"><img src="${{esc(photos[0])}}" alt="${{alt}}" /></div></div>`;
      }}
      const p2 = photos[1];
      const p3 = photos[2] || photos[0];
      return `
        <div class="photo-collage">
          <div class="photo-main"><img src="${{esc(photos[0])}}" alt="${{alt}}" /></div>
          <div class="photo-side">
            <div class="photo-thumb"><img src="${{esc(p2)}}" alt="${{alt}}" /></div>
            <div class="photo-thumb"><img src="${{esc(p3)}}" alt="${{alt}}" /></div>
          </div>
        </div>`;
    }},
    DiandianDigest(comp) {{
      const must = resolve(comp.mustTry) || [];
      const avoid = resolve(comp.avoid) || [];
      const tips = resolve(comp.tips) || [];
      const src = resolve(comp.sourceText) || "小红书点点总结";
      const raw = resolve(comp.rawText) || "";
      const cardId = comp.id.replace(/_digest$/, "");

      const mustHtml = must.map(it => `
        <div class="must-item">
          <div class="must-name">${{esc(it.name)}}</div>
          ${{it.desc ? `<div class="must-desc">${{esc(it.desc)}}</div>` : ""}}
        </div>`).join("");

      const renderNotes = (arr) => arr.map(it =>
        `<li><strong>${{esc(it.name)}}</strong>${{it.desc ? `：${{esc(it.desc)}}` : ""}}</li>`
      ).join("");

      const hasAvoid = avoid.length > 0;
      const hasTips = tips.length > 0;
      const splitCls = (hasAvoid && hasTips) ? "notes-split" : "notes-split single-col";

      return `
        <div class="digest-box">
          <div class="digest-kicker">
            <span class="digest-label">RECOMMENDED MENU · 必点清单</span>
            <span class="diandian-seal">小红书点点 · ${{esc(src)}}</span>
          </div>
          ${{must.length ? `<div class="must-grid">${{mustHtml}}</div>` : ""}}
          ${{(hasAvoid || hasTips) ? `
            <div class="${{splitCls}}">
              ${{hasAvoid ? `<div><div class="note-col-title avoid">✕ 避雷提醒</div><ul class="note-list">${{renderNotes(avoid)}}</ul></div>` : ""}}
              ${{hasTips ? `<div><div class="note-col-title tips">✦ 注意事项</div><ul class="note-list">${{renderNotes(tips)}}</ul></div>` : ""}}
            </div>` : ""}}
          ${{raw ? `<div class="raw-drawer interactive-only" id="${{esc(cardId)}}_raw">${{esc(raw)}}</div>` : ""}}
        </div>`;
    }},
    ActionBar(comp) {{
      const dp = resolve(comp.dianpingUrl) || "";
      const nav = resolve(comp.navUrl) || "";
      const hasRaw = Boolean(resolve(comp.hasRawText));
      const cardId = comp.cardId;
      return `
        <div class="action-bar interactive-only">
          <div class="btn-group">
            ${{nav ? `<a class="act-btn primary" href="${{esc(nav)}}" target="_blank" rel="noopener">高德一键导航 ↗</a>` : ""}}
            ${{dp ? `<a class="act-btn" href="${{esc(dp)}}" target="_blank" rel="noopener">大众点评主页 ↗</a>` : ""}}
          </div>
          ${{hasRaw ? `<button class="act-btn" type="button" onclick="toggleDrawer('${{esc(cardId)}}_raw', this)">展开点点原文</button>` : ""}}
        </div>`;
    }},
    FooterNote(comp) {{
      return `<footer class="footer-note"><span>WHEREISFOOD · A2UI v1.0</span><span>${{esc(resolve(comp.generatedAt))}}</span></footer>`;
    }},
  }};

  function renderById(id) {{
    const comp = state.components.get(id);
    if (!comp) return "";
    const fn = registry[comp.component];
    return fn ? fn(comp) : "";
  }}

  window.toggleDrawer = function(id, btn) {{
    const el = document.getElementById(id);
    if (!el) return;
    const open = el.classList.toggle("open");
    btn.textContent = open ? "收起点点原文" : "展开点点原文";
  }};

  document.getElementById("a2ui-root").innerHTML = renderById("root");
}})();
</script>
</body>
</html>
"""


def _find_chrome_binary() -> Optional[str]:
    candidates = [
        "/Users/fengzi/Library/Caches/ms-playwright/chromium-1248/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
    ]
    for c in candidates:
        if os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    # Also scan Playwright cache dynamically
    pw_root = Path.home() / "Library" / "Caches" / "ms-playwright"
    if pw_root.is_dir():
        for match in sorted(pw_root.glob("chromium-*/**/Google Chrome for Testing"), reverse=True):
            if match.is_file() and os.access(match, os.X_OK):
                return str(match)
    return None


class _MinimalCDPClient:
    """Tiny zero-dependency RFC 6455 WebSocket client for local Chrome DevTools Protocol."""

    def __init__(self, ws_url: str) -> None:
        m = re.match(r"^ws://([^:/]+):(\d+)(/.*)$", ws_url)
        if not m:
            raise ValueError(f"Unsupported ws_url: {ws_url}")
        host, port_s, path = m.group(1), m.group(2), m.group(3)
        self.sock = socket.create_connection((host, int(port_s)), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port_s}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP handshake closed")
            buf += chunk
        self._buf = buf.split(b"\r\n\r\n", 1)[1]
        self._msg_id = 0

    def _send_frame(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + mask + masked)

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP socket EOF")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _recv_frame(self) -> Tuple[int, bytes]:
        b1, b2 = self._recv_exact(2)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._recv_exact(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._recv_exact(8))[0]
        mask = self._recv_exact(4) if masked else b""
        data = self._recv_exact(length)
        if masked:
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        return opcode, data

    def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._msg_id += 1
        cid = self._msg_id
        self._send_frame(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            op, data = self._recv_frame()
            if op == 8:
                raise RuntimeError("CDP closed")
            if op == 9:
                # Ping -> Pong
                continue
            if op != 1:
                continue
            msg = json.loads(data.decode("utf-8"))
            if msg.get("id") == cid:
                return msg

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def export_png_from_html(html_path: Path, png_path: Path, width: int = 780, scale: float = 2.0) -> Path:
    """Render an HTML file to an exact-height 2x Retina PNG using local headless Chromium via CDP."""
    chrome = _find_chrome_binary()
    if not chrome:
        raise RuntimeError("未找到本机 Chrome / Playwright Chromium，无法导出 PNG")

    # Pick an ephemeral free local port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    with tempfile.TemporaryDirectory(prefix="wif_shot_", ignore_cleanup_errors=True) as tmpdir:
        proc = subprocess.Popen(
            [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--hide-scrollbars",
                f"--remote-debugging-port={port}",
                f"--user-data-dir={tmpdir}",
                "about:blank",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            # Wait for DevTools JSON endpoint
            ws_url = ""
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=1) as resp:
                        tabs = json.loads(resp.read().decode("utf-8"))
                        for t in tabs:
                            if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                                ws_url = t["webSocketDebuggerUrl"]
                                break
                    if ws_url:
                        break
                except Exception:
                    time.sleep(0.15)
            if not ws_url:
                raise RuntimeError("Headless Chrome DevTools 启动超时")

            cdp = _MinimalCDPClient(ws_url)
            try:
                cdp.call("Page.enable")
                cdp.call(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": width, "height": 1200, "deviceScaleFactor": scale, "mobile": True},
                )
                cdp.call("Page.navigate", {"url": html_path.resolve().as_uri()})
                # Wait for document ready + all external images loaded & decoded (up to 12s)
                for _ in range(48):
                    time.sleep(0.25)
                    res = cdp.call(
                        "Runtime.evaluate",
                        {
                            "expression": (
                                "document.readyState === 'complete' && "
                                "Array.from(document.images).every(img => img.complete && img.naturalWidth > 0)"
                            ),
                            "returnByValue": True,
                        },
                    )
                    if res.get("result", {}).get("result", {}).get("value") is True:
                        break
                cdp.call(
                    "Runtime.evaluate",
                    {
                        "expression": "Promise.all(Array.from(document.images).map(i => i.decode ? i.decode().catch(()=>{}) : Promise.resolve()))",
                        "awaitPromise": True,
                    },
                )
                time.sleep(0.3)

                h_res = cdp.call(
                    "Runtime.evaluate",
                    {
                        "expression": "Math.ceil(document.documentElement.scrollHeight)",
                        "returnByValue": True,
                    },
                )
                full_h = max(600, int(h_res.get("result", {}).get("result", {}).get("value") or 1600))
                cdp.call(
                    "Emulation.setDeviceMetricsOverride",
                    {"width": width, "height": full_h, "deviceScaleFactor": scale, "mobile": True},
                )
                time.sleep(0.15)

                shot = cdp.call(
                    "Page.captureScreenshot",
                    {
                        "format": "png",
                        "clip": {"x": 0, "y": 0, "width": width, "height": full_h, "scale": 1},
                        "captureBeyondViewport": True,
                    },
                )
                b64 = shot.get("result", {}).get("data")
                if not b64:
                    raise RuntimeError("Chrome captureScreenshot 返回空数据")
                png_path.parent.mkdir(parents=True, exist_ok=True)
                png_path.write_bytes(base64.b64decode(b64))
                return png_path
            finally:
                cdp.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass


def export_bundle(
    payload: Dict[str, Any],
    out_dir: Path,
    stem: str = "whereisfood_result",
    title: Optional[str] = None,
    render_png: bool = True,
    theme: str = "journal",
) -> Dict[str, str]:
    """Export standard A2UI JSONL, interactive HTML, and 2x Retina PNG from a single payload."""
    out_dir.mkdir(parents=True, exist_ok=True)
    messages = build_a2ui_messages(payload, title=title)

    jsonl_path = out_dir / f"{stem}.a2ui.jsonl"
    jsonl_path.write_text(serialize_a2ui_jsonl(messages), encoding="utf-8")

    html_path = out_dir / f"{stem}.html"
    html_path.write_text(render_a2ui_html(messages, mode="interactive", theme=theme), encoding="utf-8")

    outputs: Dict[str, str] = {
        "a2ui_jsonl": str(jsonl_path),
        "html": str(html_path),
    }

    if render_png:
        img_html_path = out_dir / f".{stem}.image.html"
        img_html_path.write_text(render_a2ui_html(messages, mode="image", theme=theme), encoding="utf-8")
        png_path = out_dir / f"{stem}.png"
        try:
            export_png_from_html(img_html_path, png_path, width=780, scale=2.0)
            outputs["png"] = str(png_path)
        finally:
            try:
                img_html_path.unlink()
            except Exception:
                pass

    return outputs


def _normalize_copy_items(items: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(items, list):
        return out
    for it in items:
        if isinstance(it, dict):
            name = str(it.get("name") or "").strip()
            desc = str(it.get("desc") or "").strip()
            if name:
                out.append({"name": name, "desc": desc})
        elif isinstance(it, str) and it.strip():
            out.append({"name": it.strip(), "desc": ""})
    return out


def render_from_a2ui_jsonl(
    jsonl_path: Path,
    copy_overrides: Optional[Dict[str, Any]] = None,
    out_dir: Optional[Path] = None,
    stem: Optional[str] = None,
    title: Optional[str] = None,
    render_png: bool = True,
    theme: str = "journal",
) -> Dict[str, str]:
    """
    Load an existing A2UI JSONL file, optionally apply AI-curated concise copy overrides
    (must_try / avoid / tips / title), save updated JSONL, and re-render HTML + 2x PNG.
    """
    raw_lines = [line.strip() for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    messages = [json.loads(line) for line in raw_lines]

    data_model: Optional[Dict[str, Any]] = None
    for m in messages:
        if "updateDataModel" in m and isinstance(m["updateDataModel"].get("value"), dict):
            data_model = m["updateDataModel"]["value"]
            break
    if data_model is None:
        raise ValueError("Invalid A2UI JSONL: missing updateDataModel")

    if title:
        data_model.setdefault("meta", {})["title"] = title

    if copy_overrides:
        if copy_overrides.get("title"):
            data_model.setdefault("meta", {})["title"] = str(copy_overrides["title"]).strip()
        override_shops = copy_overrides.get("shops")
        if isinstance(override_shops, list):
            shops = data_model.get("shops") or []
            for ov in override_shops:
                if not isinstance(ov, dict):
                    continue
                target = None
                ov_id = ov.get("id")
                ov_rank = ov.get("rank")
                ov_name = str(ov.get("name") or "").strip()
                for s in shops:
                    if ov_id and s.get("id") == ov_id:
                        target = s
                        break
                    if ov_rank is not None and s.get("rank") == ov_rank:
                        target = s
                        break
                    if ov_name and s.get("name") == ov_name:
                        target = s
                        break
                if not target:
                    continue
                if "must_try" in ov:
                    target["must_try"] = _normalize_copy_items(ov["must_try"])[:4]
                if "avoid" in ov:
                    target["avoid"] = _normalize_copy_items(ov["avoid"])[:3]
                if "tips" in ov:
                    target["tips"] = _normalize_copy_items(ov["tips"])[:3]
                if ov.get("diandian_source_text"):
                    target["diandian_source_text"] = str(ov["diandian_source_text"]).strip()

    target_dir = out_dir or jsonl_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    default_stem = jsonl_path.name[:-11] if jsonl_path.name.endswith(".a2ui.jsonl") else jsonl_path.stem
    final_stem = stem or default_stem

    out_jsonl = target_dir / f"{final_stem}.a2ui.jsonl"
    out_jsonl.write_text(serialize_a2ui_jsonl(messages), encoding="utf-8")

    html_path = target_dir / f"{final_stem}.html"
    html_path.write_text(render_a2ui_html(messages, mode="interactive", theme=theme), encoding="utf-8")

    outputs: Dict[str, str] = {
        "a2ui_jsonl": str(out_jsonl),
        "html": str(html_path),
    }

    if render_png:
        img_html_path = target_dir / f".{final_stem}.image.html"
        img_html_path.write_text(render_a2ui_html(messages, mode="image", theme=theme), encoding="utf-8")
        png_path = target_dir / f"{final_stem}.png"
        try:
            export_png_from_html(img_html_path, png_path, width=780, scale=2.0)
            outputs["png"] = str(png_path)
        finally:
            try:
                img_html_path.unlink()
            except Exception:
                pass

    return outputs
