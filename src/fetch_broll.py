from __future__ import annotations

import json
import os
import time
from io import BytesIO
from pathlib import Path
import requests
from PIL import Image, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
BROLL_DIR = BUILD_DIR / "broll"
BROLL_DIR.mkdir(parents=True, exist_ok=True)

HEADERS = {
    "User-Agent": "DarkMindLabDocumentaryBot/1.0 (https://github.com/wongsiriphakorn-creator/dark-mind-lab-cloud)"
}

FALLBACK_QUERIES = [
    "city skyline night",
    "chess pieces",
    "office building glass",
    "clock gears",
    "smartphone screen",
    "library books",
    "padlock security",
    "modern architecture dark",
    "financial district night",
    "corridor shadow",
]


def fetch_pexels_photo(query: str, api_key: str) -> bytes | None:
    try:
        r = requests.get(
            "https://api.pexels.com/v1/search",
            headers={"Authorization": api_key, **HEADERS},
            params={"query": query, "per_page": 5, "orientation": "landscape"},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        photos = r.json().get("photos", [])
        for p in photos:
            url = (p.get("src") or {}).get("large2x") or (p.get("src") or {}).get("large")
            if url:
                img_r = requests.get(url, headers=HEADERS, timeout=20)
                if img_r.status_code == 200 and len(img_r.content) > 25000:
                    return img_r.content
    except Exception as exc:
        print(f"  [Pexels skip] {query}: {exc}", flush=True)
    return None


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
        r = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            headers=HEADERS,
            params=params,
            timeout=15,
        )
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
            w = int(info.get("width", 0) or 0)
            h = int(info.get("height", 0) or 0)
            title = str(page.get("title", "")).lower()
            if mime not in ("image/jpeg", "image/png"):
                continue
            if w < 800 or h < 500:
                continue
            if any(bad in title for bad in ("logo", "icon", "flag", "map", "chart", "diagram", "signature", "coat_of_arms")):
                continue
            dl_url = info.get("thumburl") or info.get("url")
            if not dl_url or dl_url in used_urls:
                continue
            # Prefer photographic landscape aspect ratios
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
    """Grades documentary photo into moody high-contrast Dark Noir aesthetic."""
    im = Image.open(BytesIO(raw_bytes)).convert("RGB")
    # Desaturate slightly & boost editorial contrast
    im = ImageEnhance.Color(im).enhance(0.42)
    im = ImageEnhance.Contrast(im).enhance(1.28)
    im = ImageEnhance.Brightness(im).enhance(0.48)
    # Apply subtle cinematic shadow tint (cool obsidian + deep shadow)
    tint = Image.new("RGB", im.size, (10, 16, 28))
    im = Image.blend(im, tint, 0.28)
    # Subtle soft depth-of-field blur so foreground typography & infographics pop razor-sharp
    im = im.filter(ImageFilter.GaussianBlur(radius=1.4))
    im.save(out_path, format="JPEG", quality=90)


def main():
    manifest_path = BUILD_DIR / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    pexels_key = os.environ.get("PEXELS_API_KEY", "").strip()
    used_urls: set[str] = set()
    fetched_count = 0

    for idx, ch in enumerate(manifest["chapters"]):
        cid = ch["id"]
        out_jpg = BROLL_DIR / f"{cid}.jpg"
        query = str(ch.get("broll_query") or "").strip() or FALLBACK_QUERIES[idx % len(FALLBACK_QUERIES)]

        raw = None
        if pexels_key:
            raw = fetch_pexels_photo(query, pexels_key)
        if not raw:
            raw = fetch_wikimedia_photo(query, used_urls)
        if not raw and len(query.split()) > 1:
            # Simplify to first 1-2 concrete nouns for much higher Wikimedia hit rate
            short_q = " ".join(query.split()[:2])
            raw = fetch_wikimedia_photo(short_q, used_urls)
        if not raw:
            fb_q = FALLBACK_QUERIES[idx % len(FALLBACK_QUERIES)]
            raw = fetch_wikimedia_photo(fb_q, used_urls)
        if not raw:
            raw = fetch_wikimedia_photo(FALLBACK_QUERIES[(idx + 5) % len(FALLBACK_QUERIES)], used_urls)

        if raw:
            try:
                grade_dark_noir(raw, out_jpg)
                ch["broll_image"] = str(out_jpg)
                fetched_count += 1
                print(f"  [B-ROLL OK] {cid} ({query}) -> {out_jpg.name}", flush=True)
            except Exception as exc:
                print(f"  [B-ROLL Grade Fail] {cid}: {exc}", flush=True)
                ch["broll_image"] = None
        else:
            print(f"  [B-ROLL Fallback] {cid}: using procedural Noir canvas", flush=True)
            ch["broll_image"] = None
        time.sleep(0.4)

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Documentary B-roll fetched for {fetched_count}/{len(manifest['chapters'])} chapters", flush=True)


if __name__ == "__main__":
    main()
