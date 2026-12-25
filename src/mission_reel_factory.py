from __future__ import annotations

import asyncio
import datetime
import difflib
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build_mission"
AUDIO_DIR = BUILD_DIR / "audio"
FONTS_DIR = ROOT / "fonts"
AFFILIATE_PATH = ROOT / "affiliate_catalog.json"
LOG_PATH = ROOT / "mission_reels_log.json"

GEMINI_CLI = shutil.which("gemini-api") or str(Path.home() / ".local" / "bin" / "gemini-api")
FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")

sys.path.insert(0, str(ROOT / "src"))
from fetch_broll import fetch_wikimedia_photo, grade_dark_noir  # noqa: E402
from generate_audio_and_vo import generate_dark_score_and_sfx, synthesize_edge_fallback  # noqa: E402
import generate_audio_and_vo as vo_mod  # noqa: E402

START_DATE_BKK = datetime.date(2027, 1, 1)
BKK_TZ = datetime.timezone(datetime.timedelta(hours=7))
VOICE = "th-th-storyteller-1"
W, H, FPS = 1080, 1920, 24


def normalize_text(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(s or "").lower())


def is_too_similar(cand: str, existing: list[str]) -> bool:
    cn = normalize_text(cand)
    if not cn:
        return True
    for ex in existing:
        en = normalize_text(ex)
        if not en:
            continue
        if cn == en or cn in en or en in cn:
            return True
        if difflib.SequenceMatcher(None, cn, en).ratio() >= 0.58:
            return True
    return False


def call_gemini_text(prompt: str, system: str) -> str:
    env = os.environ.copy()
    env["GEMINI_NO_KEYRING"] = "true"
    last_err = ""
    for model in ["gemini-helium", "gemini-3.5-flash-lite"]:
        for attempt in range(3):
            res = subprocess.run(
                [GEMINI_CLI, "generate", prompt, "-m", model, "--system", system, "--stream=false", "-o", "json"],
                capture_output=True,
                text=True,
                env=env,
            )
            if res.returncode == 0 and res.stdout.strip():
                try:
                    data = json.loads(res.stdout)
                    chunks = [
                        c["text"]
                        for s in data.get("steps", [])
                        if s.get("type") == "model_output"
                        for c in s.get("content", [])
                        if c.get("type") == "text" and c.get("text")
                    ]
                    if chunks:
                        return "".join(chunks).strip()
                except json.JSONDecodeError:
                    return res.stdout.strip()
            last_err = (res.stderr or res.stdout).strip()
            time.sleep(10)
    raise RuntimeError(f"Gemini text failed: {last_err}")


def extract_json(raw: str) -> dict:
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    return json.loads(raw[raw.find("{") : raw.rfind("}") + 1])


def clean_speech(text: str) -> str:
    text = re.sub(r"[*_`#\[\]()]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def esc_ass(s: str) -> str:
    return str(s or "").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = min(99, int(round((sec - math.floor(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def get_dur(p: Path) -> float:
    return float(
        subprocess.check_output(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(p)],
            text=True,
        ).strip()
    )


def pick_book(catalog: dict, reel_num: int) -> dict:
    all_books = [catalog["default_book"]] + list(catalog.get("books", []))
    return all_books[(reel_num - 1) % len(all_books)]


def generate_mission_script(reel_id: str, book: dict, past_titles: list[str]) -> dict:
    system = (
        "You are a high-converting Thai Facebook Reels creator for 'รหัสจิตวิทยา - Dark Mind Lab'. "
        "Write punchy 45-55 second vertical Reels that hook adults in the FIRST 5 SECONDS with one jaw-dropping insight "
        "directly from a specific Thai psychology/finance book, then lead naturally to tapping the tagged Shopee book. "
        "Return ONLY raw valid JSON, no markdown."
    )
    for attempt in range(5):
        prompt = f"""Write ONE 100% UNIQUE 45-55 second Facebook Reels script ({reel_id}) focused DIRECTLY on this book:
- Book Title: {book['book_title']}
- Category: {book['category']}

STRICT ANTI-REPEAT: Must NOT repeat or overlap any previous Reel title/angle below:
{json.dumps(past_titles, ensure_ascii=False)}

Requirements for Shopee Facebook Reels Mission compliance:
1. Hook in the FIRST 5 SECONDS (shocking relatable adult question or counterintuitive psychology fact from this exact book).
2. Body (115-145 spoken Thai words total — reads in ~45-55 seconds):
   - Natural Bangkok adult narrator ("คุณ" / "ครับ"), spell out numbers in Thai words, include 2 `<short pause>` tags, ZERO markdown symbols.
   - End with a clear natural CTA to tap the Shopee product tag below (e.g., "ใครอยากอ่านหลักการเต็มๆ จากเล่มนี้ กดดูหนังสือที่ผมปักแท็กไว้ด้านล่างได้เลยครับ คุ้มค่ามากจริงๆ").
3. 8-10 punchy Thai kinetic subtitles (`captions`) as `[line, highlight_word]`, max 32 chars each.
4. `facebook_caption`: 2 short punchy lines + 5 Thai hashtags (NO external URLs from Lazada/TikTok/other apps — strictly clean for Facebook Reels Mission!).
5. `broll_query`: 2 English concrete photography words matching the book's theme (e.g. "chess dark", "city night", "money wallet", "office shadow").

Return ONLY this JSON:
{{
  "title": "short catchy Thai Reel headline (max 48 chars)",
  "title_hl": "exact highlight substring of title",
  "hook_badge": "3-4 punchy Thai words (e.g. '1 ความลับจากหนังสือเล่มนี้')",
  "broll_query": "2 English words",
  "speech": "115-145 spoken Thai words with <short pause>",
  "captions": [["short line 1", "hl1"], ["short line 2", "hl2"]],
  "facebook_caption": "2-line Thai Reels caption + 5 hashtags"
}}"""
        raw = call_gemini_text(prompt, system)
        data = extract_json(raw)
        title = str(data.get("title", "")).strip()
        if not is_too_similar(title, past_titles):
            data["speech"] = clean_speech(data["speech"])
            if not data.get("title_hl") or data["title_hl"] not in title:
                data["title_hl"] = title[:10]
            return data
        print(f"[Dedup Retry {attempt+1}] Rejected similar Reel title: {title}", flush=True)
    raise RuntimeError("Could not generate a unique Mission Reel script after 5 attempts.")


def synthesize_vo(speech: str, out_wav: Path):
    raw_wav = out_wav.with_name("reel_raw.wav")
    env = os.environ.copy()
    env["GEMINI_NO_KEYRING"] = "true"
    ok = False
    for model in ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]:
        for attempt in range(3):
            res = subprocess.run(
                [
                    GEMINI_CLI, "tts", speech,
                    "-m", model, "-v", VOICE, "--language", "th-TH",
                    "--style", "sharp, engaging, intriguing adult psychology narrator, strong first-5-second hook, clear Bangkok Thai",
                    "--out", str(raw_wav),
                ],
                capture_output=True, text=True, env=env,
            )
            if res.returncode == 0 and raw_wav.exists() and raw_wav.stat().st_size > 4000:
                ok = True
                print(f"[TTS OK] Mission Reel via {model}", flush=True)
                break
            err = (res.stderr or res.stdout).strip()
            if "per day" in err.lower() or "daily" in err.lower():
                break
            time.sleep(20)
        if ok:
            break
    if not ok:
        print("[TTS Fallback] Using edge-tts th-TH-NiwatNeural", flush=True)
        synthesize_edge_fallback(speech, raw_wav)

    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(raw_wav),
            "-af",
            "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-46dB,"
            "areverse,silenceremove=start_periods=1:start_silence=0.06:start_threshold=-46dB,areverse,"
            "highpass=f=68,equalizer=f=165:t=q:w=1.0:g=2.2,equalizer=f=3200:t=q:w=1.2:g=2.2,"
            "acompressor=threshold=-18dB:ratio=2.4:attack=10:release=90,"
            "loudnorm=I=-15:TP=-1.5:LRA=8,apad=pad_dur=0.6",
            "-ar", "48000", "-ac", "2", str(out_wav),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def render_mission_reel(script: dict, book: dict, vo_wav: Path, bgm_wav: Path, boom_wav: Path, broll_jpg: Path | None, out_mp4: Path, reel_num: int):
    vo_dur = get_dur(vo_wav)
    total_dur = min(85.0, vo_dur + 0.8)
    frames = int(round(total_dur * FPS))

    base = Image.new("RGB", (W, H), (10, 13, 22))
    if broll_jpg and broll_jpg.exists():
        broll = ImageOps.fit(Image.open(broll_jpg).convert("RGB"), (W, H), method=Image.Resampling.LANCZOS)
        base = Image.blend(base, broll, 0.55)
    im = base.convert("RGBA")
    d = ImageDraw.Draw(im)
    for y in range(0, H, 8):
        if y < 520:
            d.rectangle([(0, y), (W, y + 8)], fill=(9, 12, 20, int(220 * (1.0 - y / 520.0))))
        elif y > 1250:
            d.rectangle([(0, y), (W, y + 8)], fill=(9, 12, 20, int(235 * min(1.0, (y - 1250) / 420.0))))
    for x in range(0, W, 90):
        d.line([(x, 0), (x, H)], fill=(255, 255, 255, 9), width=1)
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([(180, 560), (900, 1260)], fill=(239, 68, 68, 52))
    gd.ellipse([(260, 480), (820, 1080)], fill=(245, 158, 11, 44))
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(radius=46)))
    hd = ImageDraw.Draw(im)
    hd.rectangle([(84, 102), (996, 108)], fill=(255, 255, 255, 48))
    hd.rounded_rectangle([(120, 1540), (960, 1650)], radius=18, fill=(18, 24, 38, 225), outline=(245, 158, 11, 210), width=3)
    bg_rgb = im.convert("RGB")

    raw_mp4 = BUILD_DIR / "reel_raw.mp4"
    cmd = [
        FFMPEG, "-y", "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        str(raw_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cx, cy = 540, 910
    for fi in range(frames):
        t = fi / FPS
        frame = bg_rgb.copy()
        dr = ImageDraw.Draw(frame, "RGBA")
        for r, a in [(190, 95), (275, 55)]:
            dr.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=(245, 158, 11, a), width=3)
        ang = (t * 36.0) % 360.0
        dr.arc([(cx - 230, cy - 230), (cx + 230, cy + 230)], ang, ang + 110, fill=(239, 68, 68, 225), width=5)
        dr.arc([(cx - 230, cy - 230), (cx + 230, cy + 230)], ang + 180, ang + 290, fill=(245, 158, 11, 225), width=5)
        bob = int(math.sin(t * 2.2) * 10)
        dr.rounded_rectangle([(385, 725 + bob), (695, 1095 + bob)], radius=18, fill=(16, 20, 32, 245), outline=(245, 158, 11, 235), width=5)
        dr.rectangle([(410, 728 + bob), (426, 1092 + bob)], fill=(239, 68, 68, 220))
        dr.rounded_rectangle([(452, 775 + bob), (668, 800 + bob)], radius=6, fill=(245, 158, 11, 200))
        dr.rounded_rectangle([(452, 825 + bob), (620, 842 + bob)], radius=6, fill=(255, 255, 255, 90))
        for k in range(15):
            bh = int(16 + 26 * abs(math.sin(t * 7.0 + k * 0.55)))
            bx = 445 + k * 16
            dr.rounded_rectangle([(bx, 1030 + bob - bh), (bx + 8, 1030 + bob + bh)], radius=4, fill=(239, 68, 68, 210))
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("FFmpeg raw reel render failed")

    dur_ms = int(round(total_dur * 1000))
    t_clean = esc_ass(script["title"])
    hl_clean = esc_ass(script["title_hl"])
    styled_title = t_clean.replace(hl_clean, f"{{\\1c&H0B9EF5&}}{hl_clean}{{\\1c&HFFFFFF&}}", 1) if hl_clean in t_clean else t_clean
    book_short = esc_ass(book["book_title"])[:38]

    ass_lines = [
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n",
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Tag,Kanit,26,&H55FFFFFF,&H00FFFFFF,&H80000000,&H00000000,1,0,0,0,100,100,3.0,0,1,2,0,8,60,60,136,1",
        "Style: Badge,Kanit,32,&H004444EF,&H004444EF,&H60000000,&H00000000,1,0,0,0,100,100,2.0,0,1,2,0,8,60,60,210,1",
        "Style: Title,Kanit,66,&H00FFFFFF,&H00FFFFFF,&H30080A10,&H90000000,1,0,0,0,100,100,0.5,0,1,4,4,8,65,65,264,1",
        "Style: Cap,Kanit,60,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H95000000,1,0,0,0,100,100,0.5,0,1,7,4,5,80,80,0,1",
        "Style: BookBar,Kanit,30,&H000B9EF5,&H000B9EF5,&H00080A10,&H80000000,1,0,0,0,100,100,0.5,0,1,2,0,5,130,130,0,1",
        "Style: Vec,Kanit,20,&H004444EF,&H004444EF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1\n",
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        f"Dialogue: 12,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,{{\\an7\\pos(0,0)\\1c&H4444EF&\\bord0\\shad0\\clip(84,98,84,112)\\t(0,{dur_ms},\\clip(84,98,996,112))\\p1}}m 84 102 l 996 102 l 996 108 l 84 108{{\\p0}}",
        f"Dialogue: 12,0:00:00.00,{fmt_ass_time(total_dur)},Tag,,0,0,0,,@รหัสจิตวิทยา  •  DARK MIND LAB",
        f"Dialogue: 12,0:00:00.00,{fmt_ass_time(total_dur)},Badge,,0,0,0,,{esc_ass(script.get('hook_badge', '1 ความลับจากหนังสือเล่มนี้'))}",
        f"Dialogue: 12,0:00:00.00,{fmt_ass_time(total_dur)},Title,,0,0,0,,{{\\an8\\move(540,284,540,264,0,260)}}{styled_title}",
        f"Dialogue: 14,0:00:00.00,{fmt_ass_time(total_dur)},BookBar,,0,0,0,,{{\\an5\\pos(540,1595)}}📖 พิกัดหนังสือในแท็กสินค้า: {book_short}",
    ]

    caps = script.get("captions", [])
    weights = [max(5, len(c[0])) for c in caps]
    tot_w = max(1, sum(weights))
    cur, usable = 0.15, max(2.0, vo_dur - 0.45)
    for ci, item in enumerate(caps):
        ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
        hl = esc_ass(item[1] if (isinstance(item, list) and len(item) > 1) else "")
        cs, ce = cur, min(total_dur - 0.1, cur + usable * (weights[ci] / tot_w))
        cur = ce
        styled = ctxt.replace(hl, f"{{\\1c&H0B9EF5&}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in ctxt) else ctxt
        ass_lines.append(f"Dialogue: 25,{fmt_ass_time(cs)},{fmt_ass_time(ce)},Cap,,0,0,0,,{{\\an5\\pos(540,1365)\\fad(100,80)}}{styled}")

    ass_path = Path("/tmp/mission_reel.ass")
    ass_path.write_text("\n".join(ass_lines) + "\n", encoding="utf-8")

    mixed_wav = BUILD_DIR / "reel_audio.wav"
    fade_out = max(1.0, total_dur - 1.5)
    subprocess.run(
        [
            FFMPEG, "-y",
            "-stream_loop", "-1", "-i", str(bgm_wav),
            "-i", str(vo_wav),
            "-i", str(boom_wav),
            "-filter_complex",
            f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,volume=0.26,afade=t=in:st=0:d=0.5,afade=t=out:st={fade_out:.3f}:d=1.5[bgm];"
            f"[1:a]adelay=100|100,volume=1.10[vo];"
            f"[2:a]volume=0.45[sfx];"
            f"[bgm][vo][sfx]amix=inputs=3:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.92[aout]",
            "-map", "[aout]", "-ar", "48000", "-ac", "2", str(mixed_wav),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(raw_mp4), "-i", str(mixed_wav),
            "-vf", f"ass='{ass_path}':fontsdir='{fonts_esc}',format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "19", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    print(f"[SUCCESS] Mission Reel ({total_dur:.1f}s, {out_mp4.stat().st_size/1e6:.1f} MB) -> {out_mp4}", flush=True)


def gh_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def get_or_create_monthly_release(repo: str, token: str, month_tag: str) -> dict:
    r = requests.get(f"https://api.github.com/repos/{repo}/releases/tags/{month_tag}", headers=gh_headers(token), timeout=20)
    if r.status_code == 200:
        return r.json()
    c = requests.post(
        f"https://api.github.com/repos/{repo}/releases",
        headers=gh_headers(token),
        json={
            "tag_name": month_tag,
            "name": f"Mission Reels Drop ({month_tag})",
            "body": "Auto-generated 45-60s Facebook Reels ready for 1-tap mobile download & Shopee product tagging (auto-pruned after 7 days).",
            "draft": False,
            "prerelease": True,
        },
        timeout=30,
    )
    c.raise_for_status()
    return c.json()


def prune_old_assets(repo: str, token: str, release: dict, keep_days: int = 7):
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=keep_days)
    for asset in release.get("assets", []):
        created = asset.get("created_at", "")
        try:
            dt = datetime.datetime.fromisoformat(created.replace("Z", "+00:00"))
            if dt < cutoff:
                requests.delete(
                    f"https://api.github.com/repos/{repo}/releases/assets/{asset['id']}",
                    headers=gh_headers(token),
                    timeout=15,
                )
        except Exception:
            continue


def send_ntfy_push(topic: str, reel_id: str, slot: str, title: str, caption: str, book: dict, mp4_url: str):
    """Sends 100% free mobile push notification via ntfy.sh JSON API with 1-tap MP4 download button (0 Zapier tasks!)."""
    body_lines = [
        f"🎬 {title}",
        "",
        f"🏷️ ติดแท็ก Shopee (1 ชิ้น): {book['book_title']}",
        "",
        "📋 แคปชันพร้อม Copy:",
        caption,
        "",
        "⚡ 20 วิบนมือถือ: แตะ 'โหลดคลิป MP4' ด้านล่าง → โพสต์เป็น Facebook Reel (สาธารณะ) → วางแคปชัน + ติดแท็กหนังสือ 1 ชิ้น",
    ]
    actions = [{"action": "view", "label": "📥 โหลดคลิป MP4", "url": mp4_url}]
    if book.get("shopee_url"):
        actions.append({"action": "view", "label": "🛒 ดูหนังสือ Shopee", "url": book["shopee_url"]})

    payload = {
        "topic": topic,
        "title": f"🎬 Mission Reel {reel_id} ({slot} น.) พร้อมโพสต์!",
        "message": "\n".join(body_lines),
        "priority": 4,
        "tags": ["clapper", "moneybag"],
        "click": mp4_url,
        "actions": actions,
    }
    resp = requests.post("https://ntfy.sh", json=payload, timeout=25)
    resp.raise_for_status()
    print(f"[OK] Sent free ntfy mobile push ({resp.status_code}) -> topic={topic[:8]}***", flush=True)


def main():
    now_bkk = datetime.datetime.now(BKK_TZ)
    force_run = os.environ.get("FORCE_RUN", "false").lower() == "true"
    dry_run = os.environ.get("DRY_RUN", "false").lower() == "true"
    slot = os.environ.get("REEL_SLOT", "08:00")

    if now_bkk.date() < START_DATE_BKK and not force_run:
        print(f"[DORMANT] Today is {now_bkk.date()} (Asia/Bangkok). Mission Reel 2027 auto-starts on {START_DATE_BKK}. Skipping cleanly.", flush=True)
        return

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    vo_mod.AUDIO_DIR = AUDIO_DIR

    catalog = json.loads(AFFILIATE_PATH.read_text(encoding="utf-8"))
    log = json.loads(LOG_PATH.read_text(encoding="utf-8")) if LOG_PATH.exists() else []
    reel_num = len(log) + 1
    reel_id = f"MR.{reel_num:03d}"
    book = pick_book(catalog, reel_num)
    past_titles = [item.get("title", "") for item in log]

    print(f"Generating {reel_id} (slot={slot}) for book: {book['book_title']}", flush=True)
    script = generate_mission_script(reel_id, book, past_titles)

    generate_dark_score_and_sfx(reel_num % 4)
    vo_wav = AUDIO_DIR / "reel_vo.wav"
    synthesize_vo(script["speech"], vo_wav)

    broll_jpg = BUILD_DIR / "broll.jpg"
    raw_img = fetch_wikimedia_photo(script.get("broll_query", "city night"), set())
    if not raw_img:
        raw_img = fetch_wikimedia_photo("library books", set())
    if raw_img:
        grade_dark_noir(raw_img, broll_jpg)
    else:
        broll_jpg = None

    date_str = now_bkk.strftime("%Y%m%d")
    safe_file_name = f"{date_str}_{reel_id.replace('.', '')}_{book['category']}.mp4"
    out_mp4 = BUILD_DIR / safe_file_name
    render_mission_reel(script, book, vo_wav, AUDIO_DIR / "dark_bgm_loop.wav", AUDIO_DIR / "sfx_boom.wav", broll_jpg, out_mp4, reel_num)

    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not ntfy_topic:
        raise RuntimeError("Missing NTFY_TOPIC secret.")

    if dry_run:
        print(f"[DRY RUN OK] Mission Reel {reel_id} verified ({out_mp4.stat().st_size/1e6:.1f} MB); ntfy topic configured (0 Zapier tasks!)", flush=True)
        return

    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    month_tag = f"mission-reels-{now_bkk.strftime('%Y-%m')}"
    rel = get_or_create_monthly_release(repo, token, month_tag)
    prune_old_assets(repo, token, rel, keep_days=7)

    up_url = rel["upload_url"].split("{")[0] + f"?name={safe_file_name}"
    hdr = gh_headers(token)
    hdr["Content-Type"] = "video/mp4"
    with open(out_mp4, "rb") as f:
        asset_r = requests.post(up_url, headers=hdr, data=f, timeout=180)
    asset_r.raise_for_status()
    mp4_url = asset_r.json()["browser_download_url"]

    send_ntfy_push(ntfy_topic, reel_id, slot, script["title"], script["facebook_caption"], book, mp4_url)

    log.append({
        "reel_id": reel_id,
        "title": script["title"],
        "book_title": book["book_title"],
        "category": book["category"],
        "slot": slot,
        "mp4_url": mp4_url,
        "created_at": now_bkk.isoformat(timespec="seconds"),
    })
    LOG_PATH.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
