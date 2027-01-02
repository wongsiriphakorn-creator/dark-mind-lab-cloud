from __future__ import annotations

import concurrent.futures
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
from ai_visuals import animate_ai_image_clip, generate_cf_image, has_cloudflare_ai  # noqa: E402
from audio_sync import compute_aligned_beat_timings  # noqa: E402
from fetch_broll import (  # noqa: E402
    BROLL_COOLDOWN_DAYS,
    CATEGORY_FALLBACKS,
    fetch_scene_aligned_clips,
    fetch_wikimedia_photo,
    grade_dark_noir,
    load_recent_broll_ids,
    record_used_broll_ids,
)
from render_video_and_thumb import (  # noqa: E402
    CINEMA_GRADE,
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
                capture_output=True, text=True, env=env,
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
    """Rotates cleanly across ALL 20 verified Shopee Mall + Extra Comm books (zero repeat across 4 full days of 5 Reels/day!)."""
    by_cat = {catalog["default_book"]["category"]: catalog["default_book"]}
    for b in catalog.get("books", []):
        by_cat[b["category"]] = b
    # Interleaved high-variety sequence: alternates top viral pillars (body language, workplace, boundaries, toxic people, relationships, dark psych, money, EQ, focus)
    order = [
        "body_language_lies",          # 1. จิตวิทยารู้ใจคนจากท่าทาง (4.9★, 7% Extra)
        "toxic_people_workplace",      # 2. จิตวิทยาตีเนียน จัดการคนน่ารำคาญ (5.0★, 7% Extra)
        "boundaries_people_pleasing",  # 3. กล้าที่จะถูกเกลียด (5.0★, 7K+ sold, 7% Extra)
        "influence_mind_games",        # 4. HBR การโน้มน้าวจูงใจคน (4.9★, 11% Extra!)
        "relationship_attraction",     # 5. เรื่องที่ไม่มีใครสอนเกี่ยวกับความรัก (5.0★, 10K+ sold, 7% Extra)
        "reading_people_faces",        # 6. จิตวิทยาอ่านใจคนขั้นสุด MINDREADER (5.0★, 7K+ sold, 7% Extra)
        "workplace_power",             # 7. HBR การแสดงภาวะผู้นำ (4.9★, 11% Extra!)
        "emotional_mastery_eq",        # 8. คนน่าโมโหคนนั้น จะยั่วอารมณ์ฉันไม่ได้ (5.0★, 1K+ sold, 7% Extra)
        "money_finance",               # 9. The Psychology of Money (4.9★, 3K+ sold, 7% Extra)
        "dark_psychology",             # 10. จิตวิทยา Top Secret รู้แล้วเหยียบไว้ (5.0★, 7% Extra)
        "toxic_relationship_redflags", # 11. วิธีรอดพ้นจาก "คนเป็นพิษ" (4.9★, 7% Extra)
        "negotiation_persuasion",      # 12. กลยุทธ์การเจรจาต่อรอง HBE (5.0★, 11% Extra!)
        "overthinking_anxiety",        # 13. คิดมากไปทำไม (5.0★, 7% Extra)
        "communication_persuasion",    # 14. เทคนิคพูดพร้อมใช้ (5.0★, 9% Extra!)
        "focus_deep_work",             # 15. ใด ๆ ในโลกล้วน...โดพามีน (4.9★, 1K+ sold, 6% Extra)
        "thinking_bias_traps",         # 16. THINKING, FAST AND SLOW (4.9★, ฿55/order!, 7% Extra)
        "quiet_confidence_charisma",   # 17. Confidence 8 ขั้นตอนสร้างความมั่นใจ (5.0★, 7% Extra)
        "wealth_money_mindset",        # 18. พ่อรวยสอนลูก ฉบับ 25 ปี (4.9★, 7% Extra)
        "habits_dopamine",             # 19. Atomic Habits (4.9★, 9K+ sold, 7% Extra)
        "self_worth_subtle_art",       # 20. Good Vibes, Good Life (5.0★, 40K+ sold, 7% Extra)
    ]
    cat = order[(reel_num - 1) % len(order)]
    return by_cat.get(cat, catalog["default_book"])


def load_reel_variety(reel_num: int) -> tuple[dict, dict, str]:
    pb = json.loads(PLAYBOOK_PATH.read_text(encoding="utf-8")) if PLAYBOOK_PATH.exists() else {}
    hooks = pb.get("hook_formulas") or [{"id": "body_language_secret", "name": "Hidden Cue Hook", "instruction": "Open immediately with a sharp human cue."}]
    moods = pb.get("color_moods") or [{"id": "midnight_amber", "accent": "#FACC15", "ffmpeg_grade": CINEMA_GRADE}]
    ctas = pb.get("share_ctas") or ["คุณเคยเจอคนแบบนี้ไหม? พิมพ์ 'เคย' หรือ 'ไม่เคย' ด้านล่างครับ"]
    return (
        hooks[(reel_num - 1) % len(hooks)],
        moods[(reel_num - 1) % len(moods)],
        ctas[(reel_num - 1) % len(ctas)],
    )


def generate_mission_script(reel_id: str, book: dict, past_titles: list[str], hook_pick: dict, share_cta: str) -> dict:
    system = (
        "You are a viral Thai psychology & self-development Facebook Reels creator modeled after 'OpenDurian How-To' (170K followers) "
        "for 'รหัสจิตวิทยา - Dark Mind Lab'. Write fast-paced, deeply relatable 45-55 second vertical Reels where EVERY 4-second beat "
        "pairs a crisp Thai phrase with a literal real-life video clip and a 1-3 word yellow popup keyword. "
        "NEVER open with 'สวัสดีครับ วันนี้เราจะมา...'. Return ONLY raw valid JSON, no markdown."
    )
    for attempt in range(5):
        prompt = f"""Write ONE 100% UNIQUE 45-55 second OpenDurian-style Facebook Reel ({reel_id}) focused DIRECTLY on this book:
- Book Title: {book['book_title']}
- Category: {book['category']}

MANDATORY DATA-DRIVEN VIRAL RULES:
- **Opening 2-Second Hook ({hook_pick['name']}):** {hook_pick['instruction']}
- **NO ENGLISH ACADEMIC JARGON** in title or first 3 seconds — lead with an everyday Thai adult moment (audience is 88% aged 25-54)!
- Include ONE quotable 'mirror truth' line that triggers Saves & Shares!
- **NATURAL HIGH-CLASS CLOSING (ZERO FORCED CTAs!):**
  * End the spoken Reel using this natural closing style: "{share_cta}".
  * **STRICTLY FORBID** forced robotic commands like "พิมพ์ 'เคย' หรือ 'ไม่เคย'", "พิมพ์เลข 1", "กดเซฟ", "กดแชร์", "กดติดตาม" in `speech`!
  * Mention the tagged book casually and smoothly like a smart friend sharing a good read (e.g., "เรื่องนี้มีขยายความละเอียดมากในหนังสือที่แปะไว้ข้างล่าง ลองเข้าไปดูเพิ่มเติมได้นะครับ"), then end cleanly with a sharp Mic-Drop or soft curiosity line so viewers naturally respect the page and hit Follow!
  * Keep `facebook_caption` warm and conversational (2 sharp lines + 1 natural open question + 4 hashtags, NO forced "พิมพ์ 1"!).

STRICT ANTI-REPEAT: Must NOT repeat or overlap any previous Reel title below:
{json.dumps(past_titles, ensure_ascii=False)}

OPENDURIAN FAST-CUT BEAT-BY-BEAT STRUCTURE (CRITICAL!):
- Break the entire 45-55s Reel into **10 to 12 short chronological beats** (~4 seconds each!).
- Concatenate all `caption` lines cleanly into a natural, fluent 115-145 word Thai narration (`speech`, with numbers spelled out in Thai words and 2 `<short pause>` tags, ZERO markdown symbols).
- **TRIPLE-HYBRID VISUAL MIX (ALL 3 FORMATS IN ONE REEL!):** Across the 10-12 beats:
  * **Beat 1 MUST be `"visual_mode": "real_video"`** for instant moving live-action hook!
  * **1 beat** MUST be `"visual_mode": "ai_photo"` (relatable emotional Thai adult cinema scene, e.g. scrolling phone in bed at night, tense Bangkok cafe talk, subtle body language) with vivid English `"ai_prompt"` (NO text!).
  * **2 beats** MUST be `"visual_mode": "ai_cartoon"` (crystal-clear 2D editorial cartoon psychology metaphors/diagrams — e.g. puppet strings, glowing brain hack, smiling mask hiding cold eyes, feet pointing to exit door) with vivid English `"ai_prompt"` (NO text!).
  * **All remaining beats (7-9 beats)** are `"visual_mode": "real_video"` (Pixabay real HD footage, ending with `"open book"` / `"reading book"` on the final book beat!).
- For EACH beat object in `beats`:
  1. `"caption"`: crisp single-line Thai phrase matching that exact 4s spoken beat (max 28 chars)
  2. `"pop_word"`: 1-3 punchy Thai highlight words from `caption` (max 14 chars) to pop HUGE in yellow mid-screen! (Use `""` on 3-4 softer beats so punch words stand out!)
  3. `"visual_mode"`: `"real_video"` | `"ai_photo"` | `"ai_cartoon"` (EXACTLY 1 `"ai_photo"` + 2 `"ai_cartoon"`, rest `"real_video"`!)
  4. `"visual_query"`: **EXACTLY 2 simple concrete English words** that Pixabay actually has real film footage of, LITERALLY matching what THAT 4s beat says! (Required on EVERY beat as fallback too: e.g. `"human eye"`, `"office meeting"`, `"cafe conversation"`, `"smartphone night"`, `"man thinking"`, `"couple talking"`, `"counting money"`, `"walking city"`, `"open book"`.)
  5. `"ai_prompt"`: vivid 1-sentence English visual scene prompt ONLY when `visual_mode` is `"ai_photo"` or `"ai_cartoon"` (otherwise `""`).

Return ONLY this JSON:
{{
  "title": "punchy 2-6 word Thai cover hook (max 34 chars, NO English jargon)",
  "title_hl": "exact 2-3 word substring of title to highlight in yellow",
  "speech": "115-145 spoken Thai words with <short pause>, casual friend-like book mention, ending smoothly with a Mic-Drop or soft curiosity line (ZERO forced commands like พิมพ์ 1)",
  "beats": [
    {{"caption": "short phrase 1", "pop_word": "คำเน้น1", "visual_mode": "real_video", "visual_query": "human eye", "ai_prompt": ""}},
    {{"caption": "short phrase 2", "pop_word": "คำเน้น2", "visual_mode": "ai_photo", "visual_query": "cafe conversation", "ai_prompt": "A 30-year-old Thai corporate worker smiling politely across a cafe table while feet angle toward the exit door"}},
    {{"caption": "short phrase 3", "pop_word": "คำเน้น3", "visual_mode": "ai_cartoon", "visual_query": "man thinking", "ai_prompt": "A 2D cartoon colleague lifting a happy paper mask to reveal cold scheming eyes underneath"}},
    {{"caption": "รายละเอียดเต็มๆ อยู่ในหนังสือข้างล่างครับ", "pop_word": "หนังสือข้างล่าง", "visual_mode": "real_video", "visual_query": "open book", "ai_prompt": ""}}
  ],
  "facebook_caption": "2 sharp Thai lines + 1 warm natural conversation question + 4 hashtags (NO forced พิมพ์ 1 and NO external Lazada/TikTok links!)"
}}"""
        raw = call_gemini_text(prompt, system)
        data = extract_json(raw)
        title = str(data.get("title", "")).strip()
        if not is_too_similar(title, past_titles) and len(data.get("beats") or []) >= 6:
            data["speech"] = clean_speech(data["speech"])
            if not data.get("title_hl") or data["title_hl"] not in title:
                data["title_hl"] = title[-min(12, len(title)):]
            # Enforce exact Triple-Hybrid budget: max 1 ai_photo + 2 ai_cartoon per Mission Reel (15 AI imgs/day total!)
            beats = data["beats"]
            p_cnt, c_cnt = 0, 0
            for bi, b in enumerate(beats):
                vm = str(b.get("visual_mode") or "real_video").strip().lower()
                if vm not in ("real_video", "ai_photo", "ai_cartoon") or bi == 0 or bi == len(beats) - 1:
                    vm = "real_video"
                if vm == "ai_photo":
                    if p_cnt >= 1:
                        vm = "real_video"
                    else:
                        p_cnt += 1
                elif vm == "ai_cartoon":
                    if c_cnt >= 2:
                        vm = "real_video"
                    else:
                        c_cnt += 1
                b["visual_mode"] = vm
                b["ai_prompt"] = str(b.get("ai_prompt") or "").strip() if vm != "real_video" else ""
            if p_cnt == 0 and len(beats) >= 4:
                beats[2]["visual_mode"] = "ai_photo"
                beats[2]["ai_prompt"] = f"Relatable 30-year-old Thai adult in modern Bangkok experiencing {title}, moody dramatic lighting"
            if c_cnt == 0 and len(beats) >= 7:
                beats[5]["visual_mode"] = "ai_cartoon"
                beats[5]["ai_prompt"] = f"Expressive 2D cartoon psychology metaphor illustrating {title} with bold outlines and glowing yellow accents"
            if c_cnt < 2 and len(beats) >= 8:
                t_idx = 6 if beats[6].get("visual_mode") == "real_video" else 4
                if beats[t_idx].get("visual_mode") == "real_video":
                    beats[t_idx]["visual_mode"] = "ai_cartoon"
                    beats[t_idx]["ai_prompt"] = f"2D cartoon brain mechanism diagram showing the hidden psychological trigger behind {title}"
            return data
        print(f"[Dedup/Validate Retry {attempt+1}] Retrying Reel script: {title}", flush=True)
    raise RuntimeError("Could not generate a unique OpenDurian Mission Reel script after 5 attempts.")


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
                    "--style", "sharp, engaging, warm, persuasive Thai psychology storyteller with crisp pacing (OpenDurian How-To style), clear Bangkok Thai",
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
            "silenceremove=start_periods=1:start_silence=0.04:start_threshold=-46dB,"
            "areverse,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-46dB,areverse,"
            "highpass=f=68,equalizer=f=165:t=q:w=1.0:g=2.2,equalizer=f=3200:t=q:w=1.2:g=2.2,"
            "acompressor=threshold=-18dB:ratio=2.4:attack=10:release=90,"
            "loudnorm=I=-15:TP=-1.5:LRA=8,apad=pad_dur=0.5",
            "-ar", "48000", "-ac", "2", str(out_wav),
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def render_opendurian_mission_reel(
    script: dict,
    book: dict,
    vo_wav: Path,
    bgm_wav: Path,
    video_clips: list[Path],
    fallback_photo: Path | None,
    out_mp4: Path,
    mood_pick: dict,
):
    """
    OpenDurian How-To Full-Screen 9:16 Viral Mission Reel:
    - 100% Full-Bleed 1080x1920 real live-action HD footage (zero black bars!)
    - 10-12 fast-cut 3.5-5s shots synchronized to the exact millisecond of each spoken beat!
    - INSTANT Frame 0 (0:00:00.00) bold 76pt Yellow-White Cover Hook (zero black frame!)
    - Dual-Layer Kinetic Captions: Huge 76pt Yellow mid-screen Punch Popup + 52pt bold white lower-third sentence
    - Top-right sleek DARK MIND LAB pill + final 6.5s Shopee Book Tag CTA bar + Boom/Ping SFX!
    """
    vo_dur = get_dur(vo_wav)
    total_dur = min(85.0, vo_dur + 0.6)
    dur_ms = int(round(total_dur * 1000))
    mood_grade = mood_pick.get("ffmpeg_grade") or CINEMA_GRADE
    acc = "&H0015CCFA&"  # Vibrant Viral Yellow (#FACC15)

    beats_raw = script.get("beats") or []
    timings, used_sync = compute_aligned_beat_timings(vo_wav, beats_raw, total_dur, min_beat_dur=1.0)
    print(f"[AudioSync] Mission Reel {'REAL SRT ALIGNED' if used_sync else 'char-weight fallback'} ({len(timings)} beats)", flush=True)

    scheduled = []
    for i, b in enumerate(beats_raw):
        s_t, e_t = timings[i]
        dur = round(max(0.5, e_t - s_t), 3)
        vp = video_clips[i % len(video_clips)] if video_clips else None
        off = 0.3 if i < len(video_clips) else 4.2
        ai_p = Path(b["ai_image"]) if b.get("ai_image") and Path(b["ai_image"]).exists() else None
        scheduled.append({
            "idx": i,
            "start": s_t,
            "end": e_t,
            "duration": dur,
            "caption": esc_ass(b.get("caption", "")),
            "pop_word": esc_ass(b.get("pop_word", "")),
            "visual_mode": str(b.get("visual_mode") or "real_video"),
            "ai_image": ai_p,
            "video": vp,
            "offset": off,
        })

    seg_dir = BUILD_DIR / "reel_segs"
    seg_dir.mkdir(parents=True, exist_ok=True)
    seg_paths: list[Path] = []
    tasks = []
    ai_moves = ("push_in", "slow_pan_right", "pull_out")
    ai_c = 0
    for b in scheduled:
        sp = seg_dir / f"seg_{b['idx']+1:02d}.mp4"
        seg_paths.append(sp)
        mv = ai_moves[ai_c % len(ai_moves)]
        if b["ai_image"] and b["visual_mode"] in ("ai_photo", "ai_cartoon"):
            ai_c += 1
        tasks.append((b["video"], b["ai_image"], b["visual_mode"], mv, fallback_photo, b["duration"], sp, mood_grade, b["offset"]))

    def _run_slice(item):
        vp, ai_img, vm, mv, fb, dur, sp, gr, off = item
        if ai_img and ai_img.exists() and vm in ("ai_photo", "ai_cartoon"):
            animate_ai_image_clip(ai_img, dur, sp, W, H, style=vm, move=mv, fps=FPS)
        elif vp and vp.exists():
            normalize_video_slice(vp, dur, sp, W, H, fade_in=False, grade=gr, start_offset=off)
        else:
            make_fallback_photo_clip(fb, dur, sp, W, H)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(_run_slice, tasks))

    concat_txt = BUILD_DIR / "reel_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in seg_paths) + "\n", encoding="utf-8")

    raw_full_mp4 = BUILD_DIR / "reel_full_9x16.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(raw_full_mp4)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    book_short = esc_ass(book["book_title"])[:36]
    title_clean = esc_ass(script.get("title", ""))[:36]
    title_hl = esc_ass(script.get("title_hl", ""))
    styled_title = title_clean.replace(title_hl, f"{{\\1c{acc}}}{title_hl}{{\\1c&HFFFFFF&}}", 1) if (title_hl and title_hl in title_clean) else f"{{\\1c{acc}}}{title_clean}"

    ass_lines = [
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n",
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Brand,Kanit,26,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,2.0,0,1,2,0,9,40,48,118,1",
        "Style: CoverBadge,Kanit,34,&H0015CCFA,&H0015CCFA,&H00000000,&H80000000,1,0,0,0,100,100,2.0,0,1,4,2,5,55,55,0,1",
        "Style: CoverTitle,Kanit,76,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,7,4,5,55,55,0,1",
        "Style: PopWord,Kanit,76,&H0015CCFA,&H0015CCFA,&H00000000,&H90000000,1,0,0,0,100,100,0.5,0,1,7,4,5,60,60,0,1",
        "Style: SubFull,Kanit,52,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,5.5,3,5,55,55,0,1",
        "Style: BookHint,Kanit,34,&H0015CCFA,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,4,2,5,55,55,0,1",
        "Style: Vec,Kanit,20,&H0015CCFA,&H0015CCFA,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1\n",
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        # Sleek top-right pill + brand
        f"Dialogue: 10,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H48&\\bord0\\shad0\\p1}}m 745 106 l 1044 106 l 1044 156 l 745 156{{\\p0}}",
        f"Dialogue: 12,0:00:00.00,{fmt_ass_time(total_dur)},Brand,,0,0,0,,DARK MIND LAB",
        # Top yellow progress rail
        f"Dialogue: 15,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\clip(0,0,0,10)\\t(0,{dur_ms},\\clip(0,0,1080,10))\\p1}}m 0 0 l 1080 0 l 1080 8 l 0 8{{\\p0}}",
    ]

    # INSTANT Frame 0 (0:00:00.00) Viral OpenDurian Cover Headline (first 3.0s)
    if title_clean:
        ass_lines.append(
            f"Dialogue: 13,0:00:00.00,0:00:03.00,Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c&H000000&\\alpha&H55&\\bord0\\shad0\\fad(0,260)\\p1}}m 0 320 l 1080 320 l 1080 650 l 0 650{{\\p0}}"
        )
        ass_lines.append("Dialogue: 16,0:00:00.00,0:00:03.00,CoverBadge,,0,0,0,,{\\an5\\pos(540,378)\\fad(0,260)}รหัสจิตวิทยา  •  DARK MIND LAB")
        ass_lines.append(f"Dialogue: 18,0:00:00.00,0:00:03.00,CoverTitle,,0,0,0,,{{\\an5\\pos(540,515)\\fad(0,260)}}{styled_title}")

    # Shopee Book CTA bar during the final 6.5s (safely above Facebook bottom caption UI!)
    cta_start = max(1.0, total_dur - 6.5)
    ass_lines.append(
        f"Dialogue: 14,{fmt_ass_time(cta_start)},{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H32&\\bord0\\shad0\\fad(250,200)\\p1}}m 54 1500 l 1026 1500 l 1026 1574 l 54 1574{{\\p0}}"
    )
    ass_lines.append(
        f"Dialogue: 16,{fmt_ass_time(cta_start)},{fmt_ass_time(total_dur)},BookHint,,0,0,0,,"
        f"{{\\an5\\pos(540,1537)\\fad(250,200)}}หนังสือในคลิป: {book_short}  •  ดูแท็กด้านล่าง"
    )

    # Dual-Layer Beat-Synced Captions!
    for bi, b in enumerate(scheduled):
        cs, ce = b["start"], max(b["start"] + 0.4, b["end"] - 0.04)
        cap, pw = b["caption"], b["pop_word"]
        if pw and bi > 0:
            ass_lines.append(
                f"Dialogue: 24,{fmt_ass_time(cs)},{fmt_ass_time(ce)},PopWord,,0,0,0,,"
                f"{{\\an5\\pos(540,940)\\fscx88\\fscy88\\t(0,110,\\fscx104\\fscy104)\\t(110,190,\\fscx100\\fscy100)\\fad(60,60)}}{pw}"
            )
        styled_cap = cap.replace(pw, f"{{\\1c{acc}}}{pw}{{\\1c&HFFFFFF&}}", 1) if (pw and pw in cap) else cap
        ass_lines.append(
            f"Dialogue: 22,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubFull,,0,0,0,,"
            f"{{\\an5\\pos(540,1410)\\fad(60,60)}}{styled_cap}"
        )

    ass_path = Path("/tmp/mission_reel.ass")
    ass_path.write_text("\n".join(ass_lines) + "\n", encoding="utf-8")

    # Mix VO + ambient score + crisp boom on hook + soft ping at midpoint!
    mixed_wav = BUILD_DIR / "reel_audio.wav"
    fade_out = max(1.0, total_dur - 1.4)
    boom_wav = AUDIO_DIR / "sfx_boom.wav"
    ping_wav = AUDIO_DIR / "sfx_ping.wav"
    mix_inputs = ["-stream_loop", "-1", "-i", str(bgm_wav), "-i", str(vo_wav)]
    mix_filters = [
        f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,volume=0.22,afade=t=in:st=0:d=0.5,afade=t=out:st={fade_out:.3f}:d=1.4[bgm]",
        "[1:a]adelay=60|60,volume=1.12[vo]",
    ]
    mix_labels = ["[bgm]", "[vo]"]
    mi = 2
    if boom_wav.exists():
        mix_inputs += ["-i", str(boom_wav)]
        mix_filters.append(f"[{mi}:a]volume=0.36[boom]")
        mix_labels.append("[boom]")
        mi += 1
    if ping_wav.exists() and total_dur >= 16.0:
        mix_inputs += ["-i", str(ping_wav)]
        p_ms = int(round(total_dur * 0.50 * 1000))
        mix_filters.append(f"[{mi}:a]adelay={p_ms}|{p_ms},volume=0.30[ping]")
        mix_labels.append("[ping]")
        mi += 1
    mix_filters.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.92[aout]")
    subprocess.run(
        [FFMPEG, "-y", *mix_inputs, "-filter_complex", ";".join(mix_filters), "-map", "[aout]", "-ar", "48000", "-ac", "2", str(mixed_wav)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(raw_full_mp4), "-i", str(mixed_wav),
            "-vf", f"ass='{ass_path}':fontsdir='{fonts_esc}',format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(out_mp4),
        ],
        check=True,
    )
    print(f"[SUCCESS] OpenDurian Full-Screen Mission Reel ({total_dur:.1f}s, {len(seg_paths)} fast cuts, {out_mp4.stat().st_size/1e6:.1f} MB) -> {out_mp4}", flush=True)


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
            "body": "Auto-generated OpenDurian-style 45-55s Full-Screen 9:16 Facebook Reels ready for 1-tap mobile download & Shopee product tagging.",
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
                requests.delete(f"https://api.github.com/repos/{repo}/releases/assets/{asset['id']}", headers=gh_headers(token), timeout=15)
        except Exception:
            continue


def send_ntfy_push(topic: str, reel_id: str, actual_bkk_time: str, title: str, caption: str, book: dict, mp4_url: str, silent: bool = False, has_ai_photo: bool = False):
    shopee_url = str(book.get("shopee_url") or "").strip()
    body_lines = [
        f"🎬 {title}",
        "",
        f"🏷️ หนังสือ (Extra Comm): {book['book_title']}",
        *(["🔗 ลิงก์ติดแท็ก Shopee (ก๊อปปี้ไปวางได้เลย):", shopee_url] if shopee_url else []),
        *(["🤖 เปิดสวิตช์ 'AI Info / ข้อมูล AI' ตอนโพสต์ด้วยนะครับ (กัน Meta ลดการมองเห็น)"] if has_ai_photo else []),
        "",
        "⚡ 10 วิบนมือถือ:",
        "1) แตะ '📥 โหลดคลิป MP4' ด้านล่าง",
        "2) กดค้างที่การ์ดลิงก์ Shopee ถัดไปเพื่อ Copy ลิงก์ไปวางปักตะกร้าได้เลย",
        "3) กดค้างที่การ์ดแคปชันเพื่อ Copy วางโพสต์!",
    ]
    actions = [{"action": "view", "label": "📥 โหลดคลิป MP4", "url": mp4_url}]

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

    # Silent 1-tap copy card for PURE Shopee Affiliate URL (long-press card in ntfy -> copies ONLY the link!)
    if shopee_url:
        r_link = requests.post(
            "https://ntfy.sh",
            json={
                "topic": topic,
                "title": f"🔗 กดค้างเพื่อ Copy ลิงก์ Shopee ({reel_id})",
                "message": shopee_url,
                "priority": 2,
                "tags": ["link"],
            },
            timeout=20,
        )
        r_link.raise_for_status()

    # Silent 1-tap copy card for PURE Facebook Caption WITH Hook Headline on Line 1!
    cap_clean = caption.strip()
    if cap_clean:
        full_post_caption = cap_clean if cap_clean.startswith(title) or f"🎬 {title}" in cap_clean else f"🎬 {title}\n\n{cap_clean}"
        r_cap = requests.post(
            "https://ntfy.sh",
            json={
                "topic": topic,
                "title": f"📋 กดค้างเพื่อ Copy แคปชัน ({reel_id})",
                "message": full_post_caption,
                "priority": 2,
                "tags": ["memo"],
            },
            timeout=20,
        )
        r_cap.raise_for_status()

    print(f"[OK] Sent free ntfy mobile push + 1-tap copy cards ({resp.status_code}, silent={silent}, time={actual_bkk_time}) -> topic={topic[:8]}***", flush=True)


def main():
    now_bkk = datetime.datetime.now(BKK_TZ)
    force_run = os.environ.get("FORCE_RUN", "false").lower() == "true"
    dry_run = os.environ.get("DRY_RUN", "false").lower() == "true"
    slot = os.environ.get("REEL_SLOT", "08:00")

    if now_bkk.date() < START_DATE_BKK and not force_run:
        print(f"[DORMANT] Today is {now_bkk.date()} (Asia/Bangkok). Skipping cleanly.", flush=True)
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

    hook_pick, mood_pick, share_cta = load_reel_variety(reel_num)
    print(f"Generating OpenDurian Pro {reel_id} (slot={slot}, hook={hook_pick['id']}, mood={mood_pick['id']}) for book: {book['book_title']}", flush=True)
    script = generate_mission_script(reel_id, book, past_titles, hook_pick, share_cta)

    generate_dark_score_and_sfx(reel_num % 4)
    vo_wav = AUDIO_DIR / "reel_vo.wav"
    synthesize_vo(script["speech"], vo_wav)

    pixabay_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    beats = script.get("beats") or []
    cat_pool = CATEGORY_FALLBACKS.get(book["category"], CATEGORY_FALLBACKS["psychology"])
    scene_qs = []
    beat_contexts = []
    for bi, b in enumerate(beats):
        q = str(b.get("visual_query") or "").strip() or cat_pool[bi % len(cat_pool)]
        scene_qs.append(q)
        beat_contexts.append(f"Reel: {script.get('title', '')} | Book: {book['book_title']} | Spoken beat: {b.get('caption', '')}")

    cooldown_ids = load_recent_broll_ids(BROLL_COOLDOWN_DAYS)
    reel_used_ids: set[str] = set(cooldown_ids)
    print(f"[10-Day B-Roll Cooldown] Blocking {len(cooldown_ids)} background videos used in the last {BROLL_COOLDOWN_DAYS} days.", flush=True)

    video_clips = fetch_scene_aligned_clips(
        scene_queries=scene_qs,
        category=book["category"],
        out_dir=CLIPS_DIR,
        prefix=reel_id.replace(".", ""),
        used_ids=reel_used_ids,
        pixabay_key=pixabay_key,
        beat_contexts=beat_contexts,
        allow_portrait=True,  # Full-Screen 9:16 accepts crisp portrait & landscape HD clips!
    )
    if not dry_run:
        newly_used_ids = reel_used_ids - cooldown_ids
        record_used_broll_ids(newly_used_ids, BROLL_COOLDOWN_DAYS)
        print(f"[10-Day B-Roll Cooldown] Recorded {len(newly_used_ids)} new video IDs -> broll_history.json", flush=True)

    # Triple-Hybrid AI Visuals (1x ai_photo + 2x ai_cartoon in native 768x1344 = 3 free Cloudflare imgs/Reel!)
    if has_cloudflare_ai():
        ai_dir = BUILD_DIR / "ai_scenes"
        ai_dir.mkdir(parents=True, exist_ok=True)
        ai_ok = 0
        for bi, b in enumerate(beats):
            vm = str(b.get("visual_mode") or "real_video").strip().lower()
            if vm not in ("ai_photo", "ai_cartoon"):
                continue
            prompt = str(b.get("ai_prompt") or "").strip() or f"{script.get('title', '')} - {b.get('caption', '')}"
            p_img = generate_cf_image(
                prompt=prompt,
                style=vm,
                out_path=ai_dir / f"{reel_id.replace('.', '')}_b{bi+1:02d}_{vm}.jpg",
                width=768,
                height=1344,
                seed=reel_num * 100 + bi * 11,
            )
            if p_img:
                b["ai_image"] = str(p_img)
                ai_ok += 1
        print(f"[Triple-Hybrid Reel] Generated {ai_ok} native 9:16 Cloudflare AI scenes for {reel_id}", flush=True)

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
    render_opendurian_mission_reel(
        script=script,
        book=book,
        vo_wav=vo_wav,
        bgm_wav=AUDIO_DIR / "dark_bgm_loop.wav",
        video_clips=video_clips,
        fallback_photo=fallback_photo,
        out_mp4=out_mp4,
        mood_pick=mood_pick,
    )

    ntfy_topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not ntfy_topic:
        raise RuntimeError("Missing NTFY_TOPIC secret.")

    if dry_run:
        print(f"[DRY RUN OK] OpenDurian Pro Mission Reel {reel_id} verified ({out_mp4.stat().st_size/1e6:.1f} MB, {len(video_clips)} fast cuts)", flush=True)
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
    has_ai_photo = any(b.get("visual_mode") == "ai_photo" and b.get("ai_image") for b in beats)
    send_ntfy_push(ntfy_topic, reel_id, actual_time_str, script["title"], script["facebook_caption"], book, mp4_url, silent=is_quiet_hours, has_ai_photo=has_ai_photo)

    log.append({
        "reel_id": reel_id,
        "title": script["title"],
        "book_title": book["book_title"],
        "category": book["category"],
        "slot": slot,
        "mp4_url": mp4_url,
        "created_at": now_send_bkk.isoformat(timespec="seconds"),
    })
    LOG_PATH.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
