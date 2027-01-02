from __future__ import annotations

import datetime
import difflib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build_mission"
AUDIO_DIR = BUILD_DIR / "audio"
CLIPS_DIR = BUILD_DIR / "clips"
FONTS_DIR = ROOT / "fonts"
AFFILIATE_PATH = ROOT / "affiliate_catalog.json"
PLAYBOOK_PATH = ROOT / "viral_playbook.json"
LOG_PATH = ROOT / "mission_reels_log.json"

GEMINI_CLI = shutil.which("gemini-api") or str(Path.home() / ".local" / "bin" / "gemini-api")
FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")

sys.path.insert(0, str(ROOT / "src"))
from fetch_broll import (  # noqa: E402
    fetch_scene_aligned_clips,
    fetch_wikimedia_photo,
    grade_dark_noir,
)
from render_video_and_thumb import (  # noqa: E402
    CINEMA_GRADE,
    hex_to_ass_c,
    make_fallback_photo_clip,
    normalize_video_slice,
)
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
    """Weighted rotation favoring real-data winning categories (body_language, dark_psychology, workplace, relationships) while still covering all 7 Shopee books."""
    by_cat = {catalog["default_book"]["category"]: catalog["default_book"]}
    for b in catalog.get("books", []):
        by_cat[b["category"]] = b
    order = [
        "body_language_lies",      # Proven #1 winner (1,037 views!)
        "workplace_power",         # Proven #2 winner (147 views!)
        "relationship_attraction", # Proven rising winner (83 views in hours!)
        "dark_psychology",         # Core brand bestseller (9% commission!)
        "body_language_lies",      # Double-weight #1 winner
        "money_finance",
        "habits_dopamine",
        "negotiation_persuasion",
    ]
    cat = order[(reel_num - 1) % len(order)]
    return by_cat.get(cat, catalog["default_book"])


def load_reel_variety(reel_num: int) -> tuple[dict, dict, dict, str]:
    pb = json.loads(PLAYBOOK_PATH.read_text(encoding="utf-8")) if PLAYBOOK_PATH.exists() else {}
    hooks = pb.get("hook_formulas") or [{"id": "pain_diagnosis", "name": "Diagnosis Hook", "instruction": "Open with a sharp relatable pain hook in 3 seconds."}]
    moods = pb.get("color_moods") or [{"id": "midnight_amber", "accent": "#F59E0B", "ffmpeg_grade": CINEMA_GRADE}]
    frames = pb.get("reel_frame_modes") or [{"id": "letterbox_16x9", "box_w": 1080, "box_h": 608, "box_y": 656, "brand_y": 594, "sub_y": 1328}]
    ctas = pb.get("share_ctas") or ["กดเซฟไว้เตือนตัวเอง หรือส่งต่อให้คนที่คุณเป็นห่วงดูนะครับ"]
    return (
        hooks[(reel_num - 1) % len(hooks)],
        moods[(reel_num - 1) % len(moods)],
        frames[(reel_num - 1) % len(frames)],
        ctas[(reel_num - 1) % len(ctas)],
    )


def generate_mission_script(reel_id: str, book: dict, past_titles: list[str], hook_pick: dict, share_cta: str) -> dict:
    system = (
        "You are a viral late-night introspective Thai Facebook Reels creator for 'รหัสจิตวิทยา - Dark Mind Lab'. "
        "Write calm, deeply relatable, thought-provoking 45-55 second vertical Reels engineered for HIGH SHARES, SAVES, and "
        "natural Shopee book conversion. NEVER open with 'สวัสดีครับ วันนี้เราจะมา...'. Return ONLY raw valid JSON, no markdown."
    )
    for attempt in range(5):
        prompt = f"""Write ONE 100% UNIQUE 45-55 second Facebook Reels script ({reel_id}) focused DIRECTLY on this book:
- Book Title: {book['book_title']}
- Category: {book['category']}

MANDATORY DATA-DRIVEN VIRAL RULES FOR THIS REEL:
- **Opening 2-Second Hook ({hook_pick['name']}):** {hook_pick['instruction']}
- **NO ENGLISH ACADEMIC JARGON** in title or first 3 seconds — lead with a sharp, everyday Thai adult symptom/human cue (audience is 88% aged 25-54)!
- Include ONE deeply quotable 'mirror truth' sentence that makes viewers hit Save/Share!
- **1-WORD COMMENT TRIGGER (CRITICAL):** End BOTH the spoken ending AND `facebook_caption` with this easy 1-word binary question to unlock comments & viral reach: "{share_cta}"

STRICT ANTI-REPEAT: Must NOT repeat or overlap any previous Reel title/angle below:
{json.dumps(past_titles, ensure_ascii=False)}

Requirements for Viral Minimalist Cinema + Shopee Facebook Reels Mission compliance:
1. Hook in the FIRST 5 SECONDS (calm, piercing adult question or counterintuitive truth from this exact book).
2. Body (115-145 spoken Thai words total — reads in ~45-55 seconds):
   - Calm, sincere Bangkok adult narrator ("คุณ" / "ครับ"), spell out numbers in Thai words, include 2 `<short pause>` tags, ZERO markdown symbols.
   - End with a natural, non-salesy CTA pointing to the Shopee product tag below (e.g., "ใครอยากอ่านแนวคิดเต็มๆ จากเล่มนี้ ลองกดดูหนังสือที่ผมปักแท็กไว้ด้านล่างได้เลยครับ เปลี่ยนมุมมองชีวิตได้จริง").
3. 10-14 short, natural single-line Thai subtitle phrases (`captions`) — each as `[phrase, keyword_to_highlight]` where `keyword_to_highlight` is an exact 1-3 word key phrase inside `phrase` (or empty string `""` for normal beats). Max 26 chars per phrase!
4. `key_callout`: ONE punchy 3-6 word Thai key insight/rule (max 30 chars) that will slide in as an animated dark-glass callout badge mid-video!
5. `facebook_caption`: 1-2 reflective Thai lines + 4 Thai hashtags (NO external URLs from Lazada/TikTok/other apps — strictly clean for Facebook Reels Mission!).
6. `scene_queries`: ORDERED array of 4 concrete, filmable 2-3 word English stock-video queries strictly matching the 4 chronological quarters of THIS exact script:
   - Index 0 (0-12s Hook): exact visual of the hook scenario you just wrote
   - Index 1 (12-25s Real-life Problem): exact visual of the problem/situation described
   - Index 2 (25-38s Psychological Insight): exact visual of the key insight/turning point
   - Index 3 (38-52s Book Recommendation CTA): cinematic reading/book visual (e.g. "open book desk", "reading book coffee", "turning book pages") so viewers see a real book right as you recommend the Shopee book!
   NEVER use unrelated random city/subway scenes unless the script actually talks about them!

Return ONLY this JSON:
{{
  "title": "short catchy Thai Reel headline (max 42 chars)",
  "key_callout": "punchy 3-6 word Thai key takeaway",
  "scene_queries": ["shot 1 matching hook", "shot 2 matching problem", "shot 3 matching insight", "open book desk"],
  "speech": "115-145 spoken Thai words with <short pause>",
  "captions": [["short phrase 1", "key word"], ["short phrase 2", ""]],
  "facebook_caption": "1-2 reflective Thai lines + 4 hashtags"
}}"""
        raw = call_gemini_text(prompt, system)
        data = extract_json(raw)
        title = str(data.get("title", "")).strip()
        if not is_too_similar(title, past_titles):
            data["speech"] = clean_speech(data["speech"])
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
                    "--style", "calm, deep, reflective late-night Thai adult storyteller, sincere and captivating, clear Bangkok Thai",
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
            "highpass=f=68,equalizer=f=165:t=q:w=1.0:g=2.2,equalizer=f=3200:t=q:w=1.2:g=2.0,"
            "acompressor=threshold=-18dB:ratio=2.4:attack=10:release=90,"
            "loudnorm=I=-15:TP=-1.5:LRA=8,apad=pad_dur=0.6",
            "-ar", "48000", "-ac", "2", str(out_wav),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def render_minimalist_cinema_reel(
    script: dict,
    book: dict,
    vo_wav: Path,
    bgm_wav: Path,
    video_clips: list[Path],
    fallback_photo: Path | None,
    out_mp4: Path,
    mood_pick: dict,
    frame_pick: dict,
):
    """
    Viral minimalist cinema Reel with rotating film color mood, rotating framing geometry,
    animated opening hook reveal, frosted mid-reel callout pill, kinetic highlighted keywords, and boom/ping SFX!
    """
    vo_dur = get_dur(vo_wav)
    total_dur = min(85.0, vo_dur + 0.8)

    bw = int(frame_pick.get("box_w", 1080))
    bh = int(frame_pick.get("box_h", 608))
    by = int(frame_pick.get("box_y", 656))
    brand_y = int(frame_pick.get("brand_y", by - 56))
    sub_y = int(frame_pick.get("sub_y", by + bh + 78))
    book_y = sub_y + 84
    prog_y = by + bh - 3
    rule_y = brand_y - 42
    title_y = rule_y - 64
    pill_top = by + 28
    pill_bot = pill_top + 60
    pill_mid = pill_top + 30
    mood_grade = mood_pick.get("ffmpeg_grade") or CINEMA_GRADE
    acc = hex_to_ass_c(mood_pick.get("accent", "#F59E0B"))

    seg_dir = BUILD_DIR / "reel_segs"
    seg_dir.mkdir(parents=True, exist_ok=True)
    seg_paths: list[Path] = []

    if video_clips:
        n = len(video_clips)
        base_slice = total_dur / n
        rem = total_dur
        for i, vp in enumerate(video_clips):
            sdur = rem if i == n - 1 else round(base_slice, 3)
            rem = max(0.3, rem - sdur)
            sp = seg_dir / f"seg_{i+1:02d}.mp4"
            # CRITICAL: fade_in=False on ALL Mission Reel shots (especially i==0!) so Frame 0:00 is instant bright real cinema (fixes 63% 2s drop-off & black covers!)
            normalize_video_slice(vp, sdur, sp, bw, bh, fade_in=False, grade=mood_grade)
            seg_paths.append(sp)
    else:
        sp = seg_dir / "seg_fb.mp4"
        make_fallback_photo_clip(fallback_photo, total_dur, sp, bw, bh)
        seg_paths.append(sp)

    concat_txt = BUILD_DIR / "reel_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in seg_paths) + "\n", encoding="utf-8")

    box_mp4 = BUILD_DIR / "reel_16x9_box.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(box_mp4)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    book_short = esc_ass(book["book_title"])[:34]
    dur_ms = int(round(total_dur * 1000))
    title_clean = esc_ass(script.get("title", ""))[:32]
    callout_clean = esc_ass(script.get("key_callout", ""))[:32]

    ass_lines = [
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n",
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Brand,Kanit,24,&H35FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,3.5,0,1,0,0,5,60,60,0,1",
        "Style: HookTitle,Kanit,62,&H00FFFFFF,&H00FFFFFF,&H70000000,&H00000000,1,0,0,0,100,100,0.4,0,1,2.5,1,5,50,50,0,1",
        "Style: CalloutText,Kanit,32,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0.5,0,1,0,0,5,40,40,0,1",
        "Style: SubMinimal,Kanit,50,&H00FFFFFF,&H00FFFFFF,&H80000000,&H00000000,1,0,0,0,100,100,0.4,0,1,1.2,0,5,55,55,0,1",
        f"Style: BookHint,Kanit,32,{acc},&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0.4,0,1,0,0,5,55,55,0,1",
        f"Style: Vec,Kanit,20,{acc},{acc},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1\n",
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        f"Dialogue: 10,0:00:00.00,{fmt_ass_time(total_dur)},Brand,,0,0,0,,{{\\an5\\pos(540,{brand_y})}}DARK MIND LAB",
        f"Dialogue: 15,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c{acc}\\alpha&H40&\\bord0\\shad0\\clip(0,{prog_y - 1},0,{prog_y + 4})\\t(0,{dur_ms},\\clip(0,{prog_y - 1},1080,{prog_y + 4}))\\p1}}m 0 {prog_y} l 1080 {prog_y} l 1080 {prog_y + 3} l 0 {prog_y + 3}{{\\p0}}",
    ]

    # INSTANT Frame 0 (0:00:00.00) bold hook headline + accent bar (NO fade-in delay!) so Reels cover & 0-2s scroll-stop POP immediately!
    if title_clean:
        ass_lines.append(
            f"Dialogue: 16,0:00:00.00,0:00:03.80,Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\fad(0,300)\\p1}}m 300 {rule_y} l 780 {rule_y} l 780 {rule_y + 4} l 300 {rule_y + 4}{{\\p0}}"
        )
        ass_lines.append(
            f"Dialogue: 18,0:00:00.00,0:00:03.80,HookTitle,,0,0,0,,"
            f"{{\\an5\\pos(540,{title_y})\\fad(0,320)}}{title_clean}"
        )

    if callout_clean and total_dur >= 16.0:
        p0 = total_dur * 0.48
        p1 = min(total_dur - 4.0, p0 + 3.8)
        ass_lines.append(
            f"Dialogue: 16,{fmt_ass_time(p0)},{fmt_ass_time(p1)},Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c&H10141E&\\alpha&H38&\\bord0\\shad0\\clip(40,{pill_top - 4},40,{pill_bot + 4})\\t(0,300,\\clip(40,{pill_top - 4},960,{pill_bot + 4}))\\fad(150,300)\\p1}}m 40 {pill_top} l 740 {pill_top} l 740 {pill_bot} l 40 {pill_bot}{{\\p0}}"
        )
        ass_lines.append(
            f"Dialogue: 17,{fmt_ass_time(p0)},{fmt_ass_time(p1)},Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\fad(150,300)\\p1}}m 40 {pill_top} l 48 {pill_top} l 48 {pill_bot} l 40 {pill_bot}{{\\p0}}"
        )
        ass_lines.append(
            f"Dialogue: 18,{fmt_ass_time(p0 + 0.08)},{fmt_ass_time(p1)},CalloutText,,0,0,0,,"
            f"{{\\an4\\move(54,{pill_mid},68,{pill_mid},0,260)\\fad(200,300)}}{callout_clean}"
        )

    cta_start = max(1.0, total_dur - 6.5)
    ass_lines.append(
        f"Dialogue: 14,{fmt_ass_time(cta_start)},{fmt_ass_time(total_dur)},BookHint,,0,0,0,,"
        f"{{\\an5\\pos(540,{book_y})\\fad(350,250)}}หนังสือในคลิป: {book_short}  •  ดูที่แท็กสินค้าด้านล่าง"
    )

    caps = script.get("captions", [])
    parsed_caps = []
    for c in caps:
        if isinstance(c, list):
            txt = esc_ass(c[0])
            kw = esc_ass(c[1]) if len(c) > 1 else ""
        else:
            txt, kw = esc_ass(str(c)), ""
        if txt:
            parsed_caps.append((txt, kw))
    weights = [max(4, len(t)) for t, _ in parsed_caps]
    tot_w = max(1, sum(weights))
    cur, usable = 0.14, max(2.0, vo_dur - 0.40)
    for ci, (ctxt, kw) in enumerate(parsed_caps):
        cs, ce = cur, min(total_dur - 0.08, cur + usable * (weights[ci] / tot_w))
        cur = ce
        styled = ctxt.replace(kw, f"{{\\b1\\1c{acc}}}{kw}{{\\b0\\1c&HFFFFFF&}}", 1) if (kw and kw in ctxt) else ctxt
        ass_lines.append(
            f"Dialogue: 22,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubMinimal,,0,0,0,,"
            f"{{\\an5\\pos(540,{sub_y})\\fscx97\\fscy97\\t(0,130,\\fscx100\\fscy100)\\fad(85,70)}}{styled}"
        )

    ass_path = Path("/tmp/mission_reel.ass")
    ass_path.write_text("\n".join(ass_lines) + "\n", encoding="utf-8")

    # Mix VO + ambient score + subtle boom on hook + soft ping on mid-reel key insight callout!
    mixed_wav = BUILD_DIR / "reel_audio.wav"
    fade_out = max(1.0, total_dur - 1.5)
    boom_wav = AUDIO_DIR / "sfx_boom.wav"
    ping_wav = AUDIO_DIR / "sfx_ping.wav"
    mix_inputs = ["-stream_loop", "-1", "-i", str(bgm_wav), "-i", str(vo_wav)]
    mix_filters = [
        f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,volume=0.22,afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out:.3f}:d=1.5[bgm]",
        "[1:a]adelay=100|100,volume=1.10[vo]",
    ]
    mix_labels = ["[bgm]", "[vo]"]
    mi = 2
    if boom_wav.exists():
        mix_inputs += ["-i", str(boom_wav)]
        mix_filters.append(f"[{mi}:a]volume=0.38[boom]")
        mix_labels.append("[boom]")
        mi += 1
    if ping_wav.exists() and callout_clean and total_dur >= 16.0:
        mix_inputs += ["-i", str(ping_wav)]
        p_ms = int(round(total_dur * 0.48 * 1000))
        mix_filters.append(f"[{mi}:a]adelay={p_ms}|{p_ms},volume=0.32[ping]")
        mix_labels.append("[ping]")
        mi += 1
    mix_filters.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.92[aout]")
    subprocess.run(
        [FFMPEG, "-y", *mix_inputs, "-filter_complex", ";".join(mix_filters), "-map", "[aout]", "-ar", "48000", "-ac", "2", str(mixed_wav)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    vf = f"pad=1080:1920:0:{by}:color=black,ass='{ass_path}':fontsdir='{fonts_esc}',format=yuv420p"
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(box_mp4), "-i", str(mixed_wav),
            "-vf", vf,
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "19", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    print(f"[SUCCESS] Real-Cinema Mission Reel ({total_dur:.1f}s, {len(seg_paths)} shots, {out_mp4.stat().st_size/1e6:.1f} MB) -> {out_mp4}", flush=True)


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
            "body": "Auto-generated 45-55s minimalist cinematic Facebook Reels ready for 1-tap mobile download & Shopee product tagging.",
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


def send_ntfy_push(topic: str, reel_id: str, actual_bkk_time: str, title: str, caption: str, book: dict, mp4_url: str, silent: bool = False):
    """Sends 100% free mobile push notification via ntfy.sh JSON API with real Bangkok time & quiet-hours safety."""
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
        "title": f"🎬 Mission Reel {reel_id} ({actual_bkk_time} น.) พร้อมโพสต์!",
        "message": "\n".join(body_lines),
        "priority": 2 if silent else 4,
        "tags": ["clapper", "moneybag"],
        "click": mp4_url,
        "actions": actions,
    }
    resp = requests.post("https://ntfy.sh", json=payload, timeout=25)
    resp.raise_for_status()
    print(f"[OK] Sent free ntfy mobile push ({resp.status_code}, silent={silent}, time={actual_bkk_time}) -> topic={topic[:8]}***", flush=True)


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
    CLIPS_DIR.mkdir(parents=True, exist_ok=True)
    vo_mod.AUDIO_DIR = AUDIO_DIR

    catalog = json.loads(AFFILIATE_PATH.read_text(encoding="utf-8"))
    log = json.loads(LOG_PATH.read_text(encoding="utf-8")) if LOG_PATH.exists() else []
    reel_num = len(log) + 1
    reel_id = f"MR.{reel_num:03d}"
    book = pick_book(catalog, reel_num)
    past_titles = [item.get("title", "") for item in log]

    hook_pick, mood_pick, frame_pick, share_cta = load_reel_variety(reel_num)
    print(f"Generating Real-Cinema {reel_id} (slot={slot}, hook={hook_pick['id']}, mood={mood_pick['id']}, frame={frame_pick['id']}) for book: {book['book_title']}", flush=True)
    script = generate_mission_script(reel_id, book, past_titles, hook_pick, share_cta)

    generate_dark_score_and_sfx(reel_num % 4)
    vo_wav = AUDIO_DIR / "reel_vo.wav"
    synthesize_vo(script["speech"], vo_wav)

    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    pexels_key = os.environ.get("PEXELS_API_KEY", "").strip()
    scene_qs = [str(q).strip() for q in (script.get("scene_queries") or script.get("broll_queries") or []) if str(q).strip()]
    if len(scene_qs) < 3:
        scene_qs = [book["category"].replace("_", " "), "person thinking window", "writing notebook desk"]
    # Ensure final shot (Book CTA) visually matches reading/books if not already
    if len(scene_qs) < 4:
        scene_qs.append("reading book coffee")
    scene_qs = scene_qs[:4]

    speech_txt = str(script.get("speech") or script.get("title") or "")
    q_len = max(1, len(speech_txt) // max(1, len(scene_qs)))
    beat_contexts = [
        f"Mission Reel: {script.get('title', '')} | Book: {book['book_title']} | Beat: {speech_txt[i*q_len:(i+1)*q_len]}"
        for i in range(len(scene_qs))
    ]
    video_clips = fetch_scene_aligned_clips(
        scene_queries=scene_qs,
        category=book["category"],
        out_dir=CLIPS_DIR,
        prefix=reel_id.replace(".", ""),
        used_ids=set(),
        pixabay_key=pixabay_key,
        pexels_key=pexels_key,
        beat_contexts=beat_contexts,
    )

    fallback_photo = None
    if not video_clips:
        broll_jpg = BUILD_DIR / "broll.jpg"
        raw_img = fetch_wikimedia_photo("city night", set()) or fetch_wikimedia_photo("library books", set())
        if raw_img:
            grade_dark_noir(raw_img, broll_jpg)
            fallback_photo = broll_jpg

    date_str = now_bkk.strftime("%Y%m%d")
    safe_file_name = f"{date_str}_{reel_id.replace('.', '')}_{book['category']}.mp4"
    out_mp4 = BUILD_DIR / safe_file_name
    render_minimalist_cinema_reel(
        script=script,
        book=book,
        vo_wav=vo_wav,
        bgm_wav=AUDIO_DIR / "dark_bgm_loop.wav",
        video_clips=video_clips,
        fallback_photo=fallback_photo,
        out_mp4=out_mp4,
        mood_pick=mood_pick,
        frame_pick=frame_pick,
    )

    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not ntfy_topic:
        raise RuntimeError("Missing NTFY_TOPIC secret.")

    if dry_run:
        print(f"[DRY RUN OK] Real-Cinema Mission Reel {reel_id} verified ({out_mp4.stat().st_size/1e6:.1f} MB, {len(video_clips)} HD clips); ntfy ready", flush=True)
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

    now_send_bkk = datetime.datetime.now(BKK_TZ)
    actual_time_str = now_send_bkk.strftime("%H:%M")
    is_quiet_hours = now_send_bkk.hour >= 22 or now_send_bkk.hour < 7
    send_ntfy_push(ntfy_topic, reel_id, actual_time_str, script["title"], script["facebook_caption"], book, mp4_url, silent=is_quiet_hours)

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
