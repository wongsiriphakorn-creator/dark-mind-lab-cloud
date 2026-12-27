from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import time
from io import BytesIO
from pathlib import Path
import requests
from PIL import Image, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
BROLL_DIR = BUILD_DIR / "broll"
BROLL_DIR.mkdir(parents=True, exist_ok=True)

FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")

HEADERS = {
    "User-Agent": "DarkMindLabCinemaBot/2.0 (https://github.com/wongsiriphakorn-creator/dark-mind-lab-cloud)"
}

# Curated moody late-night urban / introspective / psychology cinema video search terms
# Matches the exact viral real-footage aesthetic (subway, night street, skyline, crosswalk, lone thinker, office, rain)
CINEMA_VIDEO_QUERIES = [
    "city night street",
    "subway train station",
    "walking alone night",
    "city skyline night",
    "pedestrians crosswalk city",
    "person looking city night",
    "rain window night",
    "office desk night",
    "coffee shop dark",
    "thinking alone window",
    "driving night city lights",
    "silhouette twilight river",
    "chess dark",
    "library books dark",
    "business meeting office",
    "urban evening street",
    "lonely street lights",
    "clock ticking dark",
    "smartphone night dark",
    "financial district skyline",
]

FALLBACK_PHOTO_QUERIES = [
    "city skyline night",
    "chess pieces",
    "office building glass",
    "clock gears",
    "library books",
    "modern architecture dark",
    "financial district night",
]


def probe_duration(video_path: Path) -> float:
    try:
        out = subprocess.check_output(
            [
                FFPROBE, "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            text=True,
        ).strip()
        return float(out)
    except Exception:
        return 0.0


def pick_best_pixabay_video_url(hit: dict) -> tuple[str, int, int] | None:
    """Selects a landscape HD/720p-1080p MP4 stream from a Pixabay video hit (fast download & crisp quality)."""
    vids = hit.get("videos") or {}
    # Prefer medium (usually 1280x720 or 1920x1080 ~3-8 MB) then large (1920x1080) then small
    for tier in ("medium", "large", "small"):
        info = vids.get(tier) or {}
        url = str(info.get("url") or "").strip()
        w = int(info.get("width") or 0)
        h = int(info.get("height") or 0)
        if url and w >= 960 and h >= 540 and w > h:
            return url, w, h
    for tier in ("large", "medium", "small"):
        info = vids.get(tier) or {}
        url = str(info.get("url") or "").strip()
        w = int(info.get("width") or 0)
        h = int(info.get("height") or 0)
        if url and w >= 640 and w >= h:
            return url, w, h
    return None


def search_pixabay_videos(query: str, api_key: str, per_page: int = 18) -> list[dict]:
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


def fetch_pexels_videos(query: str, api_key: str, per_page: int = 12) -> list[dict]:
    if not api_key:
        return []
    try:
        r = requests.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": api_key, **HEADERS},
            params={"query": query[:95], "orientation": "landscape", "per_page": per_page},
            timeout=20,
        )
        if r.status_code != 200:
            return []
        out = []
        for v in r.json().get("videos") or []:
            dur = int(v.get("duration") or 0)
            if dur < 5:
                continue
            files = sorted(
                [f for f in (v.get("video_files") or []) if (f.get("width") or 0) >= 960 and (f.get("width") or 0) > (f.get("height") or 0)],
                key=lambda x: abs((x.get("width") or 0) - 1280),
            )
            if files:
                f0 = files[0]
                out.append({
                    "id": f"pexels_{v['id']}",
                    "duration": dur,
                    "dl_url": f0["link"],
                    "w": f0.get("width", 1280),
                    "h": f0.get("height", 720),
                })
        return out
    except Exception as exc:
        print(f"  [Pexels video error] {query}: {exc}", flush=True)
        return []


def download_video_clip(url: str, out_path: Path) -> bool:
    try:
        with requests.get(url, headers=HEADERS, stream=True, timeout=60) as r:
            if r.status_code != 200:
                return False
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=262144):
                    if chunk:
                        f.write(chunk)
        if out_path.exists() and out_path.stat().st_size > 150000 and probe_duration(out_path) >= 3.5:
            return True
        out_path.unlink(missing_ok=True)
    except Exception as exc:
        print(f"  [Video DL skip] {out_path.name}: {exc}", flush=True)
        out_path.unlink(missing_ok=True)
    return False


def fetch_cinema_video_clips(
    queries: list[str],
    needed_count: int,
    out_dir: Path,
    prefix: str,
    used_ids: set[str],
    pixabay_key: str,
    pexels_key: str = "",
    seed: int = 42,
) -> list[Path]:
    """Downloads `needed_count` distinct live-action HD landscape MP4 clips for cinematic montage."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    pool = list(queries)
    extras = list(CINEMA_VIDEO_QUERIES)
    rng.shuffle(extras)
    pool.extend(extras)

    saved: list[Path] = []
    cache: dict[str, list[dict]] = {}

    for q in pool:
        if len(saved) >= needed_count:
            break
        q_clean = " ".join(str(q or "").split()[:4]).strip()
        if not q_clean:
            continue

        candidates: list[tuple[str, str]] = []
        if pixabay_key:
            if q_clean not in cache:
                cache[q_clean] = search_pixabay_videos(q_clean, pixabay_key, per_page=18)
                time.sleep(0.25)
            hits = list(cache[q_clean])
            rng.shuffle(hits)
            for hit in hits:
                vid_id = f"pxb_{hit.get('id')}"
                if vid_id in used_ids:
                    continue
                dur = int(hit.get("duration") or 0)
                if dur < 5 or dur > 45:
                    continue
                picked = pick_best_pixabay_video_url(hit)
                if picked:
                    candidates.append((vid_id, picked[0]))

        if not candidates and pexels_key:
            for item in fetch_pexels_videos(q_clean, pexels_key):
                if item["id"] not in used_ids:
                    candidates.append((item["id"], item["dl_url"]))

        # Take up to 2 clips per topic query so the montage has visual variety
        taken_this_q = 0
        for vid_id, url in candidates:
            if len(saved) >= needed_count or taken_this_q >= 2:
                break
            out_mp4 = out_dir / f"{prefix}_clip{len(saved) + 1:02d}_{vid_id}.mp4"
            if download_video_clip(url, out_mp4):
                used_ids.add(vid_id)
                saved.append(out_mp4)
                taken_this_q += 1
                print(f"  [VIDEO OK] {out_mp4.name} ({q_clean}, {out_mp4.stat().st_size/1e6:.1f} MB)", flush=True)

    return saved


def extract_thumbnail_frame(video_path: Path, out_jpg: Path) -> bool:
    """Extracts a sharp cinematic frame from a real HD video clip for YouTube Thumbnail."""
    try:
        dur = probe_duration(video_path)
        ts = max(0.5, min(3.0, dur * 0.35))
        subprocess.run(
            [
                FFMPEG, "-y", "-ss", f"{ts:.2f}", "-i", str(video_path),
                "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,eq=contrast=1.08:saturation=0.78:brightness=-0.05",
                "-frames:v", "1", "-q:v", "2", str(out_jpg),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return out_jpg.exists() and out_jpg.stat().st_size > 10000
    except Exception:
        return False


def fetch_wikimedia_photo(query: str, used_urls: set[str]) -> bytes | None:
    try:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrlimit": 12,
            "gsrsearch": f"{query} filetype:bitmap",
            "prop": "imageinfo",
            "iiprop": "url|size|mime",
            "iiurlwidth": 1600,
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
    except Exception as exc:
        print(f"  [Wikimedia skip] {query}: {exc}", flush=True)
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
    used_video_ids: set[str] = set()
    used_photo_urls: set[str] = set()

    total_videos = 0
    for idx, ch in enumerate(manifest["chapters"]):
        cid = ch["id"]
        dur = float(ch.get("duration") or 40.0)
        # Slow contemplative cinematic pacing (~9-11s per shot, matching viral reference Reel!)
        clips_needed = max(3, min(6, int(round(dur / 10.5))))
        base_q = str(ch.get("broll_query") or "").strip()
        q_list = []
        if base_q:
            q_list.append(base_q)
            if len(base_q.split()) > 1:
                q_list.append(base_q.split()[0] + " night")
        q_list.append(CINEMA_VIDEO_QUERIES[(idx * 3) % len(CINEMA_VIDEO_QUERIES)])
        q_list.append(CINEMA_VIDEO_QUERIES[(idx * 3 + 1) % len(CINEMA_VIDEO_QUERIES)])

        clips = fetch_cinema_video_clips(
            queries=q_list,
            needed_count=clips_needed,
            out_dir=BROLL_DIR,
            prefix=cid,
            used_ids=used_video_ids,
            pixabay_key=pixabay_key,
            pexels_key=pexels_key,
            seed=100 + idx * 17,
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
    print(f"[OK] Real HD Cinematic Video B-roll fetched: {total_videos} clips across {len(manifest['chapters'])} chapters", flush=True)


if __name__ == "__main__":
    main()
