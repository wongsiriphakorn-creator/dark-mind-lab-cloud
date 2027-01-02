from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
import requests
from PIL import Image, ImageEnhance

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ai_visuals import generate_cf_image, has_cloudflare_ai  # noqa: E402
BUILD_DIR = ROOT / "build"
BROLL_DIR = BUILD_DIR / "broll"
BROLL_DIR.mkdir(parents=True, exist_ok=True)
BROLL_HISTORY_PATH = ROOT / "broll_history.json"
BROLL_COOLDOWN_DAYS = 10
BKK_TZ = datetime.timezone(datetime.timedelta(hours=7))


def load_recent_broll_ids(cooldown_days: int = BROLL_COOLDOWN_DAYS) -> set[str]:
    """Returns video IDs used within the last `cooldown_days` (default 10 days) so no clip repeats."""
    if not BROLL_HISTORY_PATH.exists():
        return set()
    try:
        raw = json.loads(BROLL_HISTORY_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return set()
    except Exception:
        return set()
    cutoff = datetime.datetime.now(BKK_TZ) - datetime.timedelta(days=cooldown_days)
    active: set[str] = set()
    for vid_id, ts_str in raw.items():
        try:
            ts = datetime.datetime.fromisoformat(str(ts_str))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=BKK_TZ)
            if ts >= cutoff:
                active.add(str(vid_id))
        except Exception:
            continue
    return active


def record_used_broll_ids(new_ids: set[str], cooldown_days: int = BROLL_COOLDOWN_DAYS) -> None:
    """Persists newly used B-roll video IDs with current timestamp and prunes entries older than `cooldown_days`."""
    now = datetime.datetime.now(BKK_TZ)
    cutoff = now - datetime.timedelta(days=cooldown_days)
    history: dict[str, str] = {}
    if BROLL_HISTORY_PATH.exists():
        try:
            raw = json.loads(BROLL_HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for vid_id, ts_str in raw.items():
                    try:
                        ts = datetime.datetime.fromisoformat(str(ts_str))
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=BKK_TZ)
                        if ts >= cutoff:
                            history[str(vid_id)] = ts.isoformat(timespec="seconds")
                    except Exception:
                        continue
        except Exception:
            pass
    now_iso = now.isoformat(timespec="seconds")
    for vid_id in sorted(new_ids):
        if vid_id:
            history[str(vid_id)] = now_iso
    BROLL_HISTORY_PATH.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

GEMINI_CLI = shutil.which("gemini-api") or str(Path.home() / ".local" / "bin" / "gemini-api")
FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")

HEADERS = {
    "User-Agent": "DarkMindLabCinemaBot/5.0 (https://github.com/wongsiriphakorn-creator/dark-mind-lab-cloud)"
}

# Hard-reject off-topic Pixabay tag-spam (workouts, animals, cartoons, beaches, etc.)
BANNED_TAGS = {
    "workout", "cardio", "fitness", "hiit", "yoga", "gym", "aerobics", "exercise", "stretching",
    "ostrich", "bird", "animal", "wildlife", "zoo", "safari", "dog", "cat", "puppy", "kitten",
    "horse", "cow", "fish", "shark", "whale", "insect", "butterfly", "bee", "duck", "chicken",
    "cartoon", "animation", "animated", "chalkboard", "chalk-drawing", "sketch", "illustration",
    "clipart", "vector", "3d-render", "stop-motion", "comic", "anime", "drawing",
    "wedding", "bride", "groom", "baby", "toddler", "infant", "kids", "playground", "kindergarten",
    "beach", "bikini", "swim", "swimming", "pool", "vacation", "resort", "tropical", "surfing",
    "christmas", "santa", "halloween", "pumpkin", "easter", "valentine", "fireworks", "party",
    "cooking", "recipe", "pizza", "burger", "baking", "cake", "kitchen", "chef",
    "flower", "flowers", "rose", "tulip", "garden", "bloom", "blossom", "botanical",
    "soccer", "football", "basketball", "tennis", "golf", "baseball", "stadium",
    "fashion-model", "runway", "straw-hat", "makeup", "nail-polish", "hairdresser",
    "drone", "aerial", "timelapse-clouds", "clouds", "waterfall", "volcano",
}

CATEGORY_FALLBACKS: dict[str, list[str]] = {
    "money": ["counting money", "credit card", "stock market", "cash wallet", "shopping mall", "business finance"],
    "money_finance": ["counting money", "credit card", "stock market", "cash wallet", "reading book", "business finance"],
    "workplace": ["business meeting", "office laptop", "office worker", "businessman office", "typing laptop", "office desk"],
    "workplace_power": ["business meeting", "office laptop", "businessman office", "office worker", "typing laptop", "reading book"],
    "relationship": ["couple talking", "lonely window", "smartphone night", "cafe conversation", "couple walking", "coffee table"],
    "relationship_attraction": ["couple talking", "couple walking", "cafe conversation", "smartphone night", "coffee table", "reading book"],
    "negotiation": ["business handshake", "business meeting", "chess game", "signing contract", "cafe conversation", "office desk"],
    "negotiation_persuasion": ["business handshake", "business meeting", "chess game", "signing contract", "reading book", "office desk"],
    "body_language": ["human eye", "man thinking", "woman thinking", "business meeting", "cafe conversation", "serious man"],
    "body_language_lies": ["human eye", "man thinking", "woman thinking", "business meeting", "serious man", "reading book"],
    "habits": ["smartphone night", "writing notebook", "clock ticking", "office desk", "reading book", "working laptop"],
    "habits_dopamine": ["smartphone night", "writing notebook", "clock ticking", "working laptop", "reading book", "man thinking"],
    "marketing": ["shopping mall", "supermarket shopping", "credit card", "online shopping", "coffee shop", "store window"],
    "psychology": ["man thinking", "chess game", "writing notebook", "human eye", "night city", "reading book"],
    "dark_psychology": ["chess game", "man thinking", "human eye", "business meeting", "reading book", "night city"],
    "reading_people_faces": ["human eye", "serious man", "cafe conversation", "business meeting", "woman thinking", "reading book"],
    "boundaries_people_pleasing": ["office worker", "man thinking", "lonely window", "walking city", "cafe conversation", "reading book"],
    "toxic_people_workplace": ["business meeting", "office desk", "stressed man", "office laptop", "typing laptop", "reading book"],
    "toxic_relationship_redflags": ["couple talking", "smartphone night", "lonely window", "woman thinking", "night city", "reading book"],
    "emotional_mastery_eq": ["deep breath", "man thinking", "office worker", "rain window", "coffee cup", "reading book"],
    "influence_mind_games": ["chess game", "business meeting", "business handshake", "cafe conversation", "serious man", "reading book"],
    "communication_persuasion": ["cafe conversation", "business meeting", "couple talking", "business handshake", "coffee shop", "reading book"],
    "overthinking_anxiety": ["smartphone night", "lonely window", "clock ticking", "man thinking", "night city", "reading book"],
    "thinking_bias_traps": ["chess game", "man thinking", "writing notebook", "clock ticking", "office desk", "reading book"],
    "wealth_money_mindset": ["counting money", "stock market", "business finance", "office laptop", "city skyline", "reading book"],
    "focus_deep_work": ["smartphone night", "working laptop", "writing notebook", "clock ticking", "coffee desk", "reading book"],
    "quiet_confidence_charisma": ["walking city", "businessman office", "coffee shop", "serious man", "sunset window", "reading book"],
    "self_worth_subtle_art": ["sunrise window", "walking city", "coffee cup", "writing notebook", "woman smiling", "reading book"],
}

CINEMA_VIDEO_QUERIES = CATEGORY_FALLBACKS["psychology"]
FALLBACK_PHOTO_QUERIES = ["chess pieces", "office building glass", "library books", "clock gears", "city skyline night"]


def probe_duration(video_path: Path) -> float:
    try:
        out = subprocess.check_output(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
            text=True,
        ).strip()
        return float(out)
    except Exception:
        return 0.0


def pick_best_pixabay_video_url(hit: dict, allow_portrait: bool = False) -> tuple[str, int, int] | None:
    """Selects fast-downloading HD/720p MP4 (prefers 1280x720 ~2-12MB for fast multi-beat cloud cuts)."""
    vids = hit.get("videos") or {}
    for tier in ("medium", "small", "large"):
        info = vids.get(tier) or {}
        url = str(info.get("url") or "").strip()
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        size_b = int(info.get("size") or 0)
        if not url or (size_b > 28_000_000):
            continue
        if allow_portrait:
            if max(w, h) >= 960 and min(w, h) >= 540:
                return url, w, h
        else:
            if w >= 960 and h >= 540 and w > h:
                return url, w, h
    for tier in ("small", "medium", "large"):
        info = vids.get(tier) or {}
        url = str(info.get("url") or "").strip()
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        if url and max(w, h) >= 640 and (allow_portrait or w >= h):
            return url, w, h
    return None


def tag_tokens(tags_str: str) -> set[str]:
    parts = re.split(r"[,;\s]+", str(tags_str or "").lower())
    return {p.strip() for p in parts if p.strip()}


def is_clean_relevant_hit(hit: dict, query: str) -> tuple[bool, int]:
    q_words = {w.strip().lower() for w in re.split(r"[\s\-]+", query) if len(w.strip()) >= 3}
    t_raw = str(hit.get("tags") or "").lower()
    t_set = tag_tokens(t_raw)
    t_phrases = {p.strip() for p in t_raw.split(",") if p.strip()}

    for bad in BANNED_TAGS:
        if (bad in t_set or bad in t_phrases) and bad not in q_words:
            return False, -100

    score = 0
    for qw in q_words:
        if qw in t_set or any(qw in tp for tp in t_phrases):
            score += 3
        elif qw.rstrip("s") in t_set:
            score += 2
    if t_set & {"cinematic", "dark", "moody", "serious", "business", "office", "portrait", "people", "man", "woman", "night", "indoor", "book", "money", "phone"}:
        score += 1
    return True, score


def search_pixabay_videos(query: str, api_key: str, per_page: int = 30, page: int = 1) -> list[dict]:
    if not api_key:
        return []
    try:
        r = requests.get(
            "https://pixabay.com/api/videos/",
            headers=HEADERS,
            params={
                "key": api_key,
                "q": query[:95],
                "video_type": "film",
                "per_page": per_page,
                "page": page,
                "safesearch": "true",
                "order": "popular",
            },
            timeout=20,
        )
        if r.status_code != 200:
            print(f"  [Pixabay HTTP {r.status_code}] {query}: {r.text[:120]}", flush=True)
            return []
        return r.json().get("hits") or []
    except Exception as exc:
        print(f"  [Pixabay error] {query}: {exc}", flush=True)
        return []


def ai_rank_clip_for_beat(beat_context: str, query: str, candidates: list[dict]) -> int | str | None:
    """Returns int video ID, None (explicit AI rejection), or 'UNAVAILABLE' (no key/transient error -> use Layer 1+2 score)."""
    if not candidates or not os.environ.get("GEMINI_API_KEY"):
        return "UNAVAILABLE"
    listing = "\n".join(f"- ID {c['id']}: {c.get('tags', '')}" for c in candidates[:10])
    prompt = (
        f"You are a strict viral video editor (OpenDurian How-To style) selecting B-roll for a Thai psychology clip.\n"
        f"Exact spoken Thai beat: {beat_context}\n"
        f"Desired visual: {query}\n\n"
        f"Candidate stock video clips (by ID and tags):\n{listing}\n\n"
        f"Rules:\n"
        f"1. Pick ONLY ONE ID whose tags genuinely match this exact spoken beat or mood.\n"
        f"2. NEVER pick unrelated clips (no workouts, no animals, no cartoons, no beach/vacation, no party).\n"
        f"3. Return null ONLY if every single clip is clearly wrong/unrelated.\n"
        f"Return ONLY raw JSON: {{\"best_id\": 12345}} or {{\"best_id\": null}}"
    )
    env = os.environ.copy()
    env["GEMINI_NO_KEYRING"] = "true"
    try:
        res = subprocess.run(
            [GEMINI_CLI, "generate", prompt, "-m", "gemini-3.5-flash-lite", "--stream=false", "-o", "json"],
            capture_output=True, text=True, env=env, timeout=22,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            txt = "".join(
                c["text"]
                for s in data.get("steps", [])
                if s.get("type") == "model_output"
                for c in s.get("content", [])
                if c.get("type") == "text" and c.get("text")
            ).strip()
            m = re.search(r"\{.*\}", txt, re.S)
            if m:
                bid = json.loads(m.group(0)).get("best_id")
                return int(bid) if bid is not None else None
    except Exception:
        pass
    return "UNAVAILABLE"


def download_video_clip(url: str, out_path: Path) -> bool:
    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=60) as r:
            if r.status_code != 200:
                return False
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=262144):
                    if chunk:
                        f.write(chunk)
        if out_path.exists() and out_path.stat().st_size > 100000 and probe_duration(out_path) >= 2.5:
            return True
        out_path.unlink(missing_ok=True)
    except Exception as exc:
        print(f"  [Video DL skip] {out_path.name}: {exc}", flush=True)
        out_path.unlink(missing_ok=True)
    return False


def _pick_verified_clip(
    query: str,
    beat_context: str,
    out_path: Path,
    used_ids: set[str],
    pixabay_key: str,
    cache: dict[str, list[dict]],
    use_ai_judge: bool = True,
    allow_portrait: bool = False,
) -> bool:
    q_clean = " ".join(str(query or "").split()[:3]).strip()
    if not q_clean or not pixabay_key:
        return False

    variants = [q_clean]
    words = q_clean.split()
    if len(words) >= 3:
        variants.append(" ".join(words[:2]))
        variants.append(" ".join(words[-2:]))

    for qv in variants:
        for page_num in (1, 2, 3):
            cache_key = f"{qv}::p{page_num}"
            if cache_key not in cache:
                cache[cache_key] = search_pixabay_videos(qv, pixabay_key, per_page=30, page=page_num)
                time.sleep(0.18)
            hits = cache[cache_key]
            if not hits:
                break

            scored: list[tuple[int, dict, str]] = []
            for hit in hits:
                vid_id = f"pxb_{hit.get('id')}"
                if vid_id in used_ids:
                    continue
                dur = int(hit.get("duration") or 0)
                if dur < 3 or dur > 45:
                    continue
                ok, sc = is_clean_relevant_hit(hit, qv)
                if not ok or sc < 3:
                    continue
                picked = pick_best_pixabay_video_url(hit, allow_portrait=allow_portrait)
                if picked:
                    scored.append((sc, hit, picked[0]))

            if not scored:
                continue
            scored.sort(key=lambda x: x[0], reverse=True)

            ordered_candidates = [item[1] for item in scored[:10]]
            if use_ai_judge and beat_context and len(ordered_candidates) >= 1:
                ai_res = ai_rank_clip_for_beat(beat_context, qv, ordered_candidates)
                if ai_res is None:
                    print(f"  [AI REJECTED OFF-TOPIC] '{qv}' p{page_num} ({len(ordered_candidates)} clips failed check)", flush=True)
                    break
                if isinstance(ai_res, int):
                    scored.sort(key=lambda x: (1 if x[1].get("id") == ai_res else 0, x[0]), reverse=True)

            for sc, hit, dl_url in scored[:3]:
                vid_id = f"pxb_{hit.get('id')}"
                if download_video_clip(dl_url, out_path):
                    used_ids.add(vid_id)
                    tags_preview = str(hit.get("tags", ""))[:65]
                    print(f"  [VERIFIED BEAT] {out_path.name} <- '{qv}' p{page_num} (score={sc}) tags=[{tags_preview}]", flush=True)
                    return True

    return False


def fetch_scene_aligned_clips(
    scene_queries: list[str],
    category: str,
    out_dir: Path,
    prefix: str,
    used_ids: set[str],
    pixabay_key: str,
    pexels_key: str = "",
    beat_contexts: list[str] | None = None,
    allow_portrait: bool = False,
) -> list[Path]:
    """
    Fetches 1 strictly verified HD live-action clip FOR EVERY 3.5-5s BEAT in exact chronological order!
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    cat_key = str(category or "psychology").strip().lower()
    cat_pool = CATEGORY_FALLBACKS.get(cat_key) or CATEGORY_FALLBACKS["psychology"]
    cache: dict[str, list[dict]] = {}
    saved: list[Path] = []

    for idx, beat_q in enumerate(scene_queries):
        out_mp4 = out_dir / f"{prefix}_beat{idx + 1:02d}.mp4"
        ctx = (beat_contexts[idx] if beat_contexts and idx < len(beat_contexts) else f"category={cat_key}, scene={beat_q}")
        matched = _pick_verified_clip(beat_q, ctx, out_mp4, used_ids, pixabay_key, cache, use_ai_judge=True, allow_portrait=allow_portrait)
        if not matched:
            for fb_q in cat_pool:
                if _pick_verified_clip(fb_q, ctx, out_mp4, used_ids, pixabay_key, cache, use_ai_judge=True, allow_portrait=allow_portrait):
                    matched = True
                    break
        if not matched:
            for fb_q in cat_pool + CATEGORY_FALLBACKS["psychology"]:
                if _pick_verified_clip(fb_q, "", out_mp4, used_ids, pixabay_key, cache, use_ai_judge=False, allow_portrait=allow_portrait):
                    matched = True
                    break
        if matched and out_mp4.exists():
            saved.append(out_mp4)

    return saved


def extract_thumbnail_frame(video_path: Path, out_jpg: Path) -> bool:
    try:
        dur = probe_duration(video_path)
        ts = max(0.5, min(2.5, dur * 0.35))
        subprocess.run(
            [
                FFMPEG, "-y", "-ss", f"{ts:.2f}", "-i", str(video_path),
                "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,eq=contrast=1.08:saturation=0.82:brightness=-0.03",
                "-frames:v", "1", "-q:v", "2", str(out_jpg),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return out_jpg.exists() and out_jpg.stat().st_size > 10000
    except Exception:
        return False


def fetch_wikimedia_photo(query: str, used_urls: set[str]) -> bytes | None:
    try:
        params = {
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrlimit": 12, "gsrsearch": f"{query} filetype:bitmap",
            "prop": "imageinfo", "iiprop": "url|size|mime", "iiurlwidth": 1600,
        }
        r = requests.get("https://commons.wikimedia.org/w/api.php", headers=HEADERS, params=params, timeout=15)
        if r.status_code != 200:
            return None
        pages = (r.json().get("query") or {}).get("pages") or {}
        candidates = []
        for page in pages.values():
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            mime = str(info.get("mime", "")).lower()
            w, h = int(info.get("width", 0) or 0), int(info.get("height", 0) or 0)
            title = str(page.get("title", "")).lower()
            if mime not in ("image/jpeg", "image/png") or w < 800 or h < 500:
                continue
            if any(bad in title for bad in ("logo", "icon", "flag", "map", "chart", "diagram", "signature", "coat_of_arms")):
                continue
            dl_url = info.get("thumburl") or info.get("url")
            if not dl_url or dl_url in used_urls:
                continue
            aspect = w / max(1, h)
            if 0.6 <= aspect <= 2.4:
                candidates.append((abs(aspect - 1.5), dl_url))
        candidates.sort(key=lambda x: x[0])
        for _, url in candidates[:4]:
            try:
                img_r = requests.get(url, headers=HEADERS, timeout=20)
                if img_r.status_code == 200 and len(img_r.content) > 25000:
                    used_urls.add(url)
                    return img_r.content
            except Exception:
                continue
    except Exception:
        return None
    return None


def grade_dark_noir(raw_bytes: bytes, out_path: Path):
    im = Image.open(BytesIO(raw_bytes)).convert("RGB")
    im = ImageEnhance.Color(im).enhance(0.65)
    im = ImageEnhance.Contrast(im).enhance(1.15)
    im = ImageEnhance.Brightness(im).enhance(0.72)
    im.save(out_path, format="JPEG", quality=92)


def main():
    manifest_path = BUILD_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    topic_cat = str(manifest.get("topic_category") or "psychology").strip().lower()
    cooldown_ids = load_recent_broll_ids(BROLL_COOLDOWN_DAYS)
    used_video_ids: set[str] = set(cooldown_ids)
    used_photo_urls: set[str] = set()
    print(f"[10-Day B-Roll Cooldown] Blocking {len(cooldown_ids)} background videos used in the last {BROLL_COOLDOWN_DAYS} days.", flush=True)

    total_videos = 0
    total_ai_imgs = 0
    ai_enabled = has_cloudflare_ai()
    ai_dir = BROLL_DIR / "ai_scenes"
    ai_dir.mkdir(parents=True, exist_ok=True)
    if ai_enabled:
        print("[Triple-Hybrid] Cloudflare Workers AI enabled (FLUX.2 Klein 4B — real video + ai_photo + ai_cartoon!)", flush=True)

    for idx, ch in enumerate(manifest["chapters"]):
        cid = ch["id"]
        dur = float(ch.get("duration") or 44.0)
        # OpenDurian fast-cut pacing: ~5-6s per shot (7-8 shots per 45s chapter = ~50+ fresh shots per 5-min episode!)
        beats = ch.get("beats") or []
        if beats:
            scene_qs = [str(b.get("visual_query") or "").strip() for b in beats]
            beat_contexts = [
                f"Episode: {manifest.get('youtube_title', '')} | Chapter: {ch.get('title', '')} | Spoken line: {b.get('caption', '')}"
                for b in beats
            ]
            # Fill any missing query cleanly from category pool
            cat_pool = CATEGORY_FALLBACKS.get(topic_cat, CATEGORY_FALLBACKS["psychology"])
            for bi, q in enumerate(scene_qs):
                if not q:
                    scene_qs[bi] = cat_pool[(idx * 3 + bi) % len(cat_pool)]
        else:
            clips_needed = max(6, min(9, int(round(dur / 5.5))))
            scene_qs = [str(q).strip() for q in (ch.get("scene_queries") or []) if str(q).strip()]
            cat_pool = CATEGORY_FALLBACKS.get(topic_cat, CATEGORY_FALLBACKS["psychology"])
            while len(scene_qs) < clips_needed:
                scene_qs.append(cat_pool[(idx * 3 + len(scene_qs)) % len(cat_pool)])
            scene_qs = scene_qs[:clips_needed]
            ch_text = str(ch.get("text") or ch.get("title") or "")
            q_len = max(1, len(ch_text) // len(scene_qs))
            beat_contexts = [
                f"Episode: {manifest.get('youtube_title', '')} | Chapter: {ch.get('title', '')} | Spoken beat: {ch_text[i*q_len:(i+1)*q_len]}"
                for i in range(len(scene_qs))
            ]

        clips = fetch_scene_aligned_clips(
            scene_queries=scene_qs,
            category=topic_cat,
            out_dir=BROLL_DIR,
            prefix=cid,
            used_ids=used_video_ids,
            pixabay_key=pixabay_key,
            beat_contexts=beat_contexts,
            allow_portrait=False,  # Landscape HD works cleanly for BOTH YouTube 16:9 AND center-cropped Full-Screen 9:16!
        )
        ch["broll_videos"] = [str(p) for p in clips]
        total_videos += len(clips)

        # Triple-Hybrid AI Scene Generation (Ch1: native 16x9 + 9x16; Ch2-7: center-framed 1024x1024 -> only 16 AI imgs/ep!)
        hero_thumb_16x9: Path | None = None
        if ai_enabled and beats:
            for bi, b in enumerate(beats):
                vm = str(b.get("visual_mode") or "real_video").strip().lower()
                if vm not in ("ai_photo", "ai_cartoon"):
                    continue
                prompt = str(b.get("ai_prompt") or "").strip() or f"{ch.get('title', '')} - {b.get('caption', '')}"
                seed_base = (idx + 1) * 100 + bi * 7
                if idx == 0:
                    p16 = generate_cf_image(prompt, vm, ai_dir / f"{cid}_b{bi+1:02d}_{vm}_16x9.jpg", width=1344, height=768, seed=seed_base)
                    p9 = generate_cf_image(prompt, vm, ai_dir / f"{cid}_b{bi+1:02d}_{vm}_9x16.jpg", width=768, height=1344, seed=seed_base + 1)
                    if p16:
                        b["ai_image_16x9"] = str(p16)
                        total_ai_imgs += 1
                        if vm == "ai_photo" or hero_thumb_16x9 is None:
                            hero_thumb_16x9 = p16
                    if p9:
                        b["ai_image_9x16"] = str(p9)
                        total_ai_imgs += 1
                else:
                    psq = generate_cf_image(prompt, vm, ai_dir / f"{cid}_b{bi+1:02d}_{vm}_1x1.jpg", width=1024, height=1024, seed=seed_base)
                    if psq:
                        b["ai_image"] = str(psq)
                        total_ai_imgs += 1

        out_jpg = BROLL_DIR / f"{cid}.jpg"
        if idx == 0 and hero_thumb_16x9 and hero_thumb_16x9.exists():
            shutil.copy2(hero_thumb_16x9, out_jpg)
            ch["broll_image"] = str(out_jpg)
            print(f"[Thumbnail Hero] Using bespoke 16:9 AI Cinema Hero Shot -> {out_jpg.name}", flush=True)
        elif clips and extract_thumbnail_frame(clips[0], out_jpg):
            ch["broll_image"] = str(out_jpg)
        else:
            raw = fetch_wikimedia_photo(FALLBACK_PHOTO_QUERIES[idx % len(FALLBACK_PHOTO_QUERIES)], used_photo_urls)
            if raw:
                grade_dark_noir(raw, out_jpg)
                ch["broll_image"] = str(out_jpg)
            else:
                ch["broll_image"] = None

    newly_used_ids = used_video_ids - cooldown_ids
    record_used_broll_ids(newly_used_ids, BROLL_COOLDOWN_DAYS)
    print(f"[10-Day B-Roll Cooldown] Recorded {len(newly_used_ids)} new video IDs -> {BROLL_HISTORY_PATH.name}", flush=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Triple-Hybrid B-roll fetched: {total_videos} verified clips + {total_ai_imgs} AI scenes across {len(manifest['chapters'])} chapters (category={topic_cat})", flush=True)


if __name__ == "__main__":
    main()
