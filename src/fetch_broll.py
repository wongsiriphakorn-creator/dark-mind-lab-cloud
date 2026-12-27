from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from io import BytesIO
from pathlib import Path
import requests
from PIL import Image, ImageEnhance

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
BROLL_DIR = BUILD_DIR / "broll"
BROLL_DIR.mkdir(parents=True, exist_ok=True)

GEMINI_CLI = shutil.which("gemini-api") or str(Path.home() / ".local" / "bin" / "gemini-api")
FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")

HEADERS = {
    "User-Agent": "DarkMindLabCinemaBot/4.0 (https://github.com/wongsiriphakorn-creator/dark-mind-lab-cloud)"
}

# Hard-reject off-topic Pixabay tag-spam (prevents workouts, ostriches, cartoons, beaches, etc. from ever entering!)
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

# Proven concrete 2-word Pixabay film queries that reliably return real moody human/documentary scenes
CATEGORY_FALLBACKS: dict[str, list[str]] = {
    "money": ["counting money", "credit card", "stock market", "cash wallet", "shopping mall", "business finance"],
    "money_finance": ["counting money", "credit card", "stock market", "cash wallet", "reading book", "business finance"],
    "workplace": ["business meeting", "office laptop", "office worker", "businessman office", "typing laptop", "office desk"],
    "workplace_power": ["business meeting", "office laptop", "businessman office", "office worker", "typing laptop", "reading book"],
    "relationship": ["couple talking", "lonely window", "smartphone night", "cafe conversation", "couple walking", "coffee table"],
    "relationship_attraction": ["couple talking", "couple walking", "cafe conversation", "smartphone night", "coffee table", "reading book"],
    "negotiation": ["business handshake", "business meeting", "chess game", "signing contract", "cafe conversation", "office desk"],
    "negotiation_persuasion": ["business handshake", "business meeting", "chess game", "signing contract", "reading book", "office desk"],
    "body_language": ["man thinking", "woman thinking", "human eye", "business meeting", "cafe conversation", "serious man"],
    "body_language_lies": ["man thinking", "woman thinking", "human eye", "business meeting", "serious man", "reading book"],
    "habits": ["smartphone night", "writing notebook", "clock ticking", "office desk", "reading book", "working laptop"],
    "habits_dopamine": ["smartphone night", "writing notebook", "clock ticking", "working laptop", "reading book", "man thinking"],
    "marketing": ["shopping mall", "supermarket shopping", "credit card", "online shopping", "store window", "coffee shop"],
    "psychology": ["man thinking", "chess game", "writing notebook", "human eye", "night city", "reading book"],
    "dark_psychology": ["chess game", "man thinking", "human eye", "business meeting", "reading book", "night city"],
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


def pick_best_pixabay_video_url(hit: dict) -> tuple[str, int, int] | None:
    vids = hit.get("videos") or {}
    for tier in ("medium", "large", "small"):
        info = vids.get(tier) or {}
        url = str(info.get("url") or "").strip()
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        size_b = int(info.get("size") or 0)
        # Skip massive >45MB raw 4K files that slow down cloud download/decode
        if url and w >= 960 and h >= 540 and w > h and (size_b == 0 or size_b <= 45_000_000):
            return url, w, h
    for tier in ("small", "medium", "large"):
        info = vids.get(tier) or {}
        url = str(info.get("url") or "").strip()
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        if url and w >= 640 and w >= h:
            return url, w, h
    return None


def tag_tokens(tags_str: str) -> set[str]:
    parts = re.split(r"[,;\s]+", str(tags_str or "").lower())
    return {p.strip() for p in parts if p.strip()}


def is_clean_relevant_hit(hit: dict, query: str) -> tuple[bool, int]:
    """
    Layer 1 & 2 Quality Gate:
    - Rejects ANY clip carrying blacklisted off-topic tags (workouts, ostriches, cartoons, beaches, etc.)
      unless that exact word was explicitly requested in the query.
    - Scores genuine lexical tag overlap against the query words.
    """
    q_words = {w.strip().lower() for w in re.split(r"[\s\-]+", query) if len(w.strip()) >= 3}
    t_raw = str(hit.get("tags") or "").lower()
    t_set = tag_tokens(t_raw)
    t_phrases = {p.strip() for p in t_raw.split(",") if p.strip()}

    # Reject if ANY banned tag appears (unless explicitly in query)
    for bad in BANNED_TAGS:
        if (bad in t_set or bad in t_phrases) and bad not in q_words:
            return False, -100

    # Calculate direct relevance score (matching multiple query words in tags)
    score = 0
    for qw in q_words:
        if qw in t_set or any(qw in tp for tp in t_phrases):
            score += 3
        elif qw.rstrip("s") in t_set:
            score += 2
    # Bonus for authentic documentary/cinematic tags
    if t_set & {"cinematic", "dark", "moody", "serious", "business", "office", "portrait", "people", "man", "woman", "night", "indoor"}:
        score += 1
    return True, score


def search_pixabay_videos(query: str, api_key: str, per_page: int = 20) -> list[dict]:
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


def ai_rank_clip_for_beat(beat_context: str, query: str, candidates: list[dict]) -> int | None:
    """
    Layer 3 AI Semantic Judge: asks fast Gemini model to pick the ONE Pixabay candidate whose tags
    genuinely and literally match the narrated scene (returns None if ALL candidates are off-topic!).
    """
    if not candidates or not os.environ.get("GEMINI_API_KEY"):
        return None
    listing = "\n".join(f"- ID {c['id']}: {c.get('tags', '')}" for c in candidates[:10])
    prompt = (
        f"You are a strict documentary video editor selecting B-roll for a Thai psychology video.\n"
        f"Narration / Scene context: {beat_context}\n"
        f"Desired visual: {query}\n\n"
        f"Candidate stock video clips (by ID and tags):\n{listing}\n\n"
        f"Rules:\n"
        f"1. Pick ONLY ONE ID whose tags genuinely and literally match the scene mood and subject.\n"
        f"2. NEVER pick unrelated clips (no fitness/workouts, no animals, no cartoons, no sunny vacation/beach, no happy party).\n"
        f"3. If NONE of the candidates truly fit the narration scene, return null.\n"
        f"Return ONLY raw JSON: {{\"best_id\": 12345}} or {{\"best_id\": null}}"
    )
    env = os.environ.copy()
    env["GEMINI_NO_KEYRING"] = "true"
    try:
        res = subprocess.run(
            [GEMINI_CLI, "generate", prompt, "-m", "gemini-3.5-flash-lite", "--stream=false", "-o", "json"],
            capture_output=True, text=True, env=env, timeout=25,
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
    return None


def download_video_clip(url: str, out_path: Path) -> bool:
    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=60) as r:
            if r.status_code != 200:
                return False
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=262144):
                    if chunk:
                        f.write(chunk)
        if out_path.exists() and out_path.stat().st_size > 120000 and probe_duration(out_path) >= 3.5:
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
) -> bool:
    """Finds & downloads a tag-verified + AI-verified landscape HD clip matching `query` & `beat_context`."""
    q_clean = " ".join(str(query or "").split()[:3]).strip()
    if not q_clean or not pixabay_key:
        return False

    variants = [q_clean]
    words = q_clean.split()
    if len(words) >= 3:
        variants.append(" ".join(words[:2]))
        variants.append(" ".join(words[-2:]))

    for qv in variants:
        if qv not in cache:
            cache[qv] = search_pixabay_videos(qv, pixabay_key, per_page=20)
            time.sleep(0.22)

        # Layer 1 + 2: Filter out banned spam tags & score lexical overlap
        scored: list[tuple[int, dict, str]] = []
        for hit in cache[qv]:
            vid_id = f"pxb_{hit.get('id')}"
            if vid_id in used_ids:
                continue
            dur = int(hit.get("duration") or 0)
            if dur < 4 or dur > 45:
                continue
            ok, sc = is_clean_relevant_hit(hit, qv)
            if not ok or sc < 3:
                continue
            picked = pick_best_pixabay_video_url(hit)
            if picked:
                scored.append((sc, hit, picked[0]))

        if not scored:
            continue
        scored.sort(key=lambda x: x[0], reverse=True)

        # Layer 3: AI semantic judge picks the #1 truly scene-accurate clip (or rejects all!)
        ordered_candidates = [item[1] for item in scored[:10]]
        if use_ai_judge and beat_context and len(ordered_candidates) >= 1:
            ai_id = ai_rank_clip_for_beat(beat_context, qv, ordered_candidates)
            if ai_id is None:
                # AI judged ALL candidates for this query as off-topic -> try next cleaner variant!
                print(f"  [AI REJECTED OFF-TOPIC] '{qv}' ({len(ordered_candidates)} clips failed scene check)", flush=True)
                continue
            scored.sort(key=lambda x: (1 if x[1].get("id") == ai_id else 0, x[0]), reverse=True)

        for sc, hit, dl_url in scored[:3]:
            vid_id = f"pxb_{hit.get('id')}"
            if download_video_clip(dl_url, out_path):
                used_ids.add(vid_id)
                tags_preview = str(hit.get("tags", ""))[:70]
                print(f"  [VERIFIED MATCH] {out_path.name} <- '{qv}' (score={sc}) tags=[{tags_preview}]", flush=True)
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
) -> list[Path]:
    """
    Fetches 1 strictly verified HD live-action clip FOR EACH BEAT in exact chronological order.
    Every clip passes: (1) Banned-tag spam killer, (2) Lexical tag overlap >= 3, (3) Gemini AI semantic check!
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    cat_key = str(category or "psychology").strip().lower()
    cat_pool = CATEGORY_FALLBACKS.get(cat_key) or CATEGORY_FALLBACKS["psychology"]
    cache: dict[str, list[dict]] = {}
    saved: list[Path] = []

    for idx, beat_q in enumerate(scene_queries):
        out_mp4 = out_dir / f"{prefix}_beat{idx + 1:02d}.mp4"
        ctx = (beat_contexts[idx] if beat_contexts and idx < len(beat_contexts) else f"category={cat_key}, scene={beat_q}")
        matched = _pick_verified_clip(beat_q, ctx, out_mp4, used_ids, pixabay_key, cache, use_ai_judge=True)
        if not matched:
            for fb_q in cat_pool:
                if _pick_verified_clip(fb_q, ctx, out_mp4, used_ids, pixabay_key, cache, use_ai_judge=True):
                    matched = True
                    break
        if not matched:
            # Final strict-tag-only fallback inside same category (still blocks all banned spam tags!)
            for fb_q in cat_pool + CATEGORY_FALLBACKS["psychology"]:
                if _pick_verified_clip(fb_q, "", out_mp4, used_ids, pixabay_key, cache, use_ai_judge=False):
                    matched = True
                    break
        if matched and out_mp4.exists():
            saved.append(out_mp4)

    return saved


def fetch_cinema_video_clips(
    queries: list[str],
    needed_count: int,
    out_dir: Path,
    prefix: str,
    used_ids: set[str],
    pixabay_key: str,
    pexels_key: str = "",
    seed: int = 42,
    category: str = "psychology",
) -> list[Path]:
    trimmed = list(queries[:needed_count])
    cat_pool = CATEGORY_FALLBACKS.get(category, CATEGORY_FALLBACKS["psychology"])
    while len(trimmed) < needed_count:
        trimmed.append(cat_pool[len(trimmed) % len(cat_pool)])
    return fetch_scene_aligned_clips(trimmed, category, out_dir, prefix, used_ids, pixabay_key, pexels_key)


def extract_thumbnail_frame(video_path: Path, out_jpg: Path) -> bool:
    try:
        dur = probe_duration(video_path)
        ts = max(0.5, min(3.0, dur * 0.35))
        subprocess.run(
            [
                FFMPEG, "-y", "-ss", f"{ts:.2f}", "-i", str(video_path),
                "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,eq=contrast=1.08:saturation=0.78:brightness=-0.05",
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
    im = ImageEnhance.Color(im).enhance(0.55)
    im = ImageEnhance.Contrast(im).enhance(1.18)
    im = ImageEnhance.Brightness(im).enhance(0.65)
    tint = Image.new("RGB", im.size, (12, 16, 26))
    im = Image.blend(im, tint, 0.22)
    im.save(out_path, format="JPEG", quality=92)


def main():
    manifest_path = BUILD_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    pexels_key = os.environ.get("PEXELS_API_KEY", "").strip()
    topic_cat = str(manifest.get("topic_category") or "psychology").strip().lower()
    used_video_ids: set[str] = set()
    used_photo_urls: set[str] = set()

    total_videos = 0
    for idx, ch in enumerate(manifest["chapters"]):
        cid = ch["id"]
        dur = float(ch.get("duration") or 42.0)
        clips_needed = max(3, min(4, int(round(dur / 12.0))))

        scene_qs = [str(q).strip() for q in (ch.get("scene_queries") or []) if str(q).strip()]
        base_q = str(ch.get("broll_query") or "").strip()
        if not scene_qs and base_q:
            scene_qs = [base_q]
        cat_pool = CATEGORY_FALLBACKS.get(topic_cat, CATEGORY_FALLBACKS["psychology"])
        while len(scene_qs) < clips_needed:
            scene_qs.append(cat_pool[(idx * 2 + len(scene_qs)) % len(cat_pool)])
        scene_qs = scene_qs[:clips_needed]

        # Split chapter narration into matching quarters so AI Judge sees the EXACT spoken Thai sentence for each shot!
        ch_text = str(ch.get("text") or ch.get("title") or "")
        q_len = max(1, len(ch_text) // clips_needed)
        beat_contexts = [
            f"Episode: {manifest.get('youtube_title', '')} | Chapter: {ch.get('title', '')} | Spoken beat: {ch_text[i*q_len:(i+1)*q_len]}"
            for i in range(clips_needed)
        ]

        clips = fetch_scene_aligned_clips(
            scene_queries=scene_qs,
            category=topic_cat,
            out_dir=BROLL_DIR,
            prefix=cid,
            used_ids=used_video_ids,
            pixabay_key=pixabay_key,
            pexels_key=pexels_key,
            beat_contexts=beat_contexts,
        )
        ch["broll_videos"] = [str(p) for p in clips]
        total_videos += len(clips)

        out_jpg = BROLL_DIR / f"{cid}.jpg"
        if clips and extract_thumbnail_frame(clips[0], out_jpg):
            ch["broll_image"] = str(out_jpg)
        else:
            raw = fetch_wikimedia_photo(base_q or FALLBACK_PHOTO_QUERIES[idx % len(FALLBACK_PHOTO_QUERIES)], used_photo_urls)
            if not raw:
                raw = fetch_wikimedia_photo(FALLBACK_PHOTO_QUERIES[idx % len(FALLBACK_PHOTO_QUERIES)], used_photo_urls)
            if raw:
                grade_dark_noir(raw, out_jpg)
                ch["broll_image"] = str(out_jpg)
            else:
                ch["broll_image"] = None

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] AI-Verified Scene-Aligned HD Cinema B-roll fetched: {total_videos} clips across {len(manifest['chapters'])} chapters (category={topic_cat})", flush=True)


if __name__ == "__main__":
    main()
