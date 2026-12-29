from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Dict

PATCH_MARKER = "location.pathname.startsWith('/ai_chat')"
DP_PHOTO_PATCH_MARKER = "WHEREISFOOD_DP_REAL_PHOTOS_V1"


def is_xhs_ask_patched() -> bool:
    ask_js = Path.home() / ".opencli" / "clis" / "xiaohongshu" / "ask.js"
    if not ask_js.is_file():
        return False
    try:
        return PATCH_MARKER in ask_js.read_text(encoding="utf-8")
    except Exception:
        return False


def is_dianping_shop_patched() -> bool:
    shop_js = Path.home() / ".opencli" / "clis" / "dianping" / "shop.js"
    if not shop_js.is_file():
        return False
    try:
        return DP_PHOTO_PATCH_MARKER in shop_js.read_text(encoding="utf-8")
    except Exception:
        return False


def ensure_dianping_shop_patched() -> Dict[str, str]:
    """
    Idempotently eject and patch ~/.opencli/clis/dianping/shop.js so `opencli dianping shop`
    extracts verified real-food/real-environment photos from the shop page (preferring
    diner review photos and excluding ads, nearby shops, group-buy banners, avatars, and icons).
    """
    opencli_bin = shutil.which("opencli") or str(Path.home() / ".local" / "bin" / "opencli")
    if not Path(opencli_bin).is_file():
        return {"status": "skipped", "reason": "opencli not installed"}

    shop_js = Path.home() / ".opencli" / "clis" / "dianping" / "shop.js"
    if not shop_js.is_file():
        subprocess.run([opencli_bin, "adapter", "eject", "dianping"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if not shop_js.is_file():
        return {"status": "skipped", "reason": "dianping adapter eject failed"}

    text = shop_js.read_text(encoding="utf-8")
    if DP_PHOTO_PATCH_MARKER in text:
        return {"status": "already_patched", "path": str(shop_js)}

    old_ret = """    return {
        ok: true,
        name,
        rating: ratingText,
        reviewsRaw,
        priceRaw: (priceMatch && priceMatch[0]) || '',
        breakdown,
        features,
        address,
        subway,
        hours: (hoursMatch && hoursMatch[0]) || '',
        rank: (rankMatch && rankMatch[0]) || '',
        url: location.href,
    };"""

    new_ret = """    // WHEREISFOOD_DP_REAL_PHOTOS_V1: Extract verified real photos of THIS shop only.
    const blockedUrlRe = /(adunion|\\/deal\\/|travelcube|scarlett|ingee|codeman|dpmobile|userheadpicbackend|avatar|default|placeholder|logo|icon)/i;
    const isRealPhotoEl = (img, minW, minH, allowPng) => {
        if (!img) return '';
        const src = (img.currentSrc || img.getAttribute('src') || img.getAttribute('data-src') || img.getAttribute('data-lazyload') || '').trim();
        if (!src || !/^https?:\\/\\//i.test(src) || blockedUrlRe.test(src)) return '';
        if (!allowPng && /\\.png(\\?|%|$)/i.test(src)) return '';
        if (img.closest('.shopItem, .masonry-column, #shop-tuan, .tuanInfo, .meal-item-container, .avatar-container, .pendant, .stars-container, .emoji-container, .header-download, .rankPanel')) {
            return '';
        }
        const nw = Number(img.naturalWidth || 0);
        const nh = Number(img.naturalHeight || 0);
        if (nw > 0 && nh > 0) {
            if (nw < minW || nh < minH) return '';
            const ratio = nw / nh;
            if (ratio < 0.45 || ratio > 2.4) return '';
        }
        return src;
    };
    const photos = [];
    const seenPhotos = new Set();
    const pushPhoto = (url) => {
        if (!url) return;
        const norm = url.split('%40')[0].split('@')[0].split('?')[0];
        if (seenPhotos.has(norm)) return;
        seenPhotos.add(norm);
        photos.push(url);
    };
    // Priority 1: Diner-uploaded real food/environment photos in review cards
    for (const img of Array.from(document.querySelectorAll('.pic-list-container .image-item-wrapper img'))) {
        const src = isRealPhotoEl(img, 240, 240, false);
        if (src) pushPhoto(src);
        if (photos.length >= 4) break;
    }
    // Priority 2: Shop head cover photo (only if diner photos < 4)
    if (photos.length < 4) {
        for (const img of Array.from(document.querySelectorAll('#shop-head .rightPanel img, .shop-head .rightPanel img'))) {
            const src = isRealPhotoEl(img, 300, 200, false);
            if (src) pushPhoto(src);
            if (photos.length >= 4) break;
        }
    }

    return {
        ok: true,
        name,
        rating: ratingText,
        reviewsRaw,
        priceRaw: (priceMatch && priceMatch[0]) || '',
        breakdown,
        features,
        address,
        subway,
        hours: (hoursMatch && hoursMatch[0]) || '',
        rank: (rankMatch && rankMatch[0]) || '',
        photos,
        url: location.href,
    };"""

    old_fields = """            ['features', (data.features || []).join(', ')],
            ['url', data.url || url],"""

    new_fields = """            ['features', (data.features || []).join(', ')],
            ['photos', JSON.stringify(data.photos || [])],
            ['url', data.url || url],"""

    if old_ret not in text or old_fields not in text:
        return {"status": "skipped", "reason": "upstream dianping shop.js layout changed"}

    patched = text.replace(old_ret, new_ret, 1).replace(old_fields, new_fields, 1)
    shop_js.write_text(patched, encoding="utf-8")
    return {"status": "patched", "path": str(shop_js)}


def ensure_all_opencli_patches() -> Dict[str, Dict[str, str]]:
    return {
        "xiaohongshu_ask": ensure_xhs_ask_patched(),
        "dianping_shop": ensure_dianping_shop_patched(),
    }


def ensure_xhs_ask_patched() -> Dict[str, str]:
    """
    Idempotently eject and patch ~/.opencli/clis/xiaohongshu/ask.js so `opencli xiaohongshu ask`
    handles Xiaohongshu /ai_chat SPA URL changes and empty sendMessage() return values.
    """
    opencli_bin = shutil.which("opencli") or str(Path.home() / ".local" / "bin" / "opencli")
    if not Path(opencli_bin).is_file():
        return {"status": "skipped", "reason": "opencli not installed"}

    ask_js = Path.home() / ".opencli" / "clis" / "xiaohongshu" / "ask.js"
    if not ask_js.is_file():
        subprocess.run([opencli_bin, "adapter", "eject", "xiaohongshu"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if not ask_js.is_file():
        return {"status": "skipped", "reason": "xiaohongshu adapter eject failed"}

    text = ask_js.read_text(encoding="utf-8")
    if PATCH_MARKER in text:
        return {"status": "already_patched", "path": str(ask_js)}

    old_block_1 = """        const startingUrl = location.href;
        const start = new URL(startingUrl);
        const current = () => location.href === startingUrl;
        if (start.origin !== 'https://${XHS_WEB_HOST}' || !['/ai_chat', '/ai_chat/'].includes(start.pathname)) {
          return { ok: false, error: 'target_navigated' };
        }
        let dispatched = false;
        const simplifyText = (value, max = 6000) => {
          const text = String(value || '');
          return text.length > max ? text.slice(0, max) : text;
        };
        const latestRound = (store, scenes, msgId) => {
          const rounds = typeof store.getSceneRounds === 'function'
            ? store.getSceneRounds(scenes.AiChat)
            : (Array.isArray(store.rounds) ? store.rounds : []);
          return [...rounds].reverse().find((round) => round?.aiMessage?.msgId === msgId) || null;
        };"""

    new_block_1 = """        const startingUrl = location.href;
        const start = new URL(startingUrl);
        const current = () => location.origin === start.origin && location.pathname.startsWith('/ai_chat');
        if (start.origin !== 'https://${XHS_WEB_HOST}' || !start.pathname.startsWith('/ai_chat')) {
          return { ok: false, error: 'target_navigated' };
        }
        let dispatched = false;
        const simplifyText = (value, max = 6000) => {
          const text = String(value || '');
          return text.length > max ? text.slice(0, max) : text;
        };
        const latestRound = (store, scenes, msgId) => {
          const rounds = typeof store.getSceneRounds === 'function'
            ? store.getSceneRounds(scenes.AiChat)
            : (Array.isArray(store.rounds) ? store.rounds : []);
          if (msgId) {
            const matched = [...rounds].reverse().find((round) => round?.aiMessage?.msgId === msgId);
            if (matched) return matched;
          }
          return rounds.length > 0 ? rounds[rounds.length - 1] : null;
        };"""

    old_block_2 = """          dispatched = true;
          const msgId = await store.sendMessage(conversationId, prompt, {
            skipImmediateUI: true,
            skipHistory: true,
            visible: false,
          });
          if (!msgId) {
            return { ok: false, error: 'send_message_failed' };
          }

          const deadline = Date.now() + timeoutMs;
          let round = null;
          let finished = false;
          while (Date.now() < deadline) {
            await sleep(1000);
            if (!current()) return { ok: false, error: 'send_message_failed' };
            round = latestRound(store, scenes, msgId);
            const answer = round?.aiMessage?.text || '';
            if (round?.aiMessage?.isFinished && answer) {
              finished = true;
              break;
            }
          }
          round = round || latestRound(store, scenes, msgId);
          const aiMessage = round?.aiMessage || {};"""

    new_block_2 = """          dispatched = true;
          let msgId = '';
          try {
            const ret = await store.sendMessage(conversationId, prompt, {
              skipImmediateUI: true,
              skipHistory: true,
              visible: false,
            });
            if (typeof ret === 'string') msgId = ret;
            else if (ret && typeof ret === 'object') msgId = String(ret.msgId || ret.message_id || ret.id || '');
          } catch {
            // Continue to poll store in case sendMessage threw after dispatching
          }

          const deadline = Date.now() + timeoutMs;
          let round = null;
          let finished = false;
          while (Date.now() < deadline) {
            await sleep(1000);
            if (!current()) return { ok: false, error: 'send_message_failed' };
            round = latestRound(store, scenes, msgId);
            if (!msgId && round?.aiMessage?.msgId) {
              msgId = String(round.aiMessage.msgId);
            }
            const answer = round?.aiMessage?.text || (Array.isArray(round?.aiMessage?.dataFragments)
              ? round.aiMessage.dataFragments.map((fragment) => fragment?.text || '').join('')
              : '');
            if (round?.aiMessage?.isFinished && answer) {
              finished = true;
              break;
            }
          }
          round = round || latestRound(store, scenes, msgId);
          const aiMessage = round?.aiMessage || {};
          if (!msgId && aiMessage.msgId) msgId = String(aiMessage.msgId);
          if (!msgId) msgId = conversationId;"""

    if old_block_1 not in text or old_block_2 not in text:
        return {"status": "skipped", "reason": "upstream ask.js layout changed"}

    patched = text.replace(old_block_1, new_block_1, 1).replace(old_block_2, new_block_2, 1)
    ask_js.write_text(patched, encoding="utf-8")
    return {"status": "patched", "path": str(ask_js)}
