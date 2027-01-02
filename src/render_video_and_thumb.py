from __future__ import annotations

import concurrent.futures
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from ai_visuals import animate_ai_image_clip  # noqa: E402
from audio_sync import compute_aligned_beat_timings  # noqa: E402
BUILD_DIR = ROOT / "build"
AUDIO_DIR = BUILD_DIR / "audio"
FONTS_DIR = ROOT / "fonts"

OUT_YT_16X9 = BUILD_DIR / "episode_youtube_16x9.mp4"
OUT_FB_9X16 = BUILD_DIR / "episode_facebook_9x16.mp4"
OUT_THUMB = BUILD_DIR / "thumbnail.jpg"

FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")
FPS = 24

# Crisp high-contrast OpenDurian / Netflix documentary look (bright enough for instant Frame 0 clarity, dark enough for yellow/white typography to pop!)
CINEMA_GRADE = (
    "eq=contrast=1.08:saturation=0.88:brightness=-0.03,"
    "vignette=PI/5.0:eval=init"
)


def hex_to_ass_c(hx: str) -> str:
    h = hx.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"&H{b:02X}{g:02X}{r:02X}&"


def fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = min(99, int(round((sec - math.floor(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def esc_ass(s: str) -> str:
    return str(s or "").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def probe_duration(p: Path) -> float:
    try:
        return float(
            subprocess.check_output(
                [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(p)],
                text=True,
            ).strip()
        )
    except Exception:
        return 0.0


def compute_beat_schedule(ch: dict) -> list[dict]:
    """
    Computes exact synchronized timing for EVERY 4-5s beat inside a chapter so that:
    VIDEO SHOT CUT == YELLOW POP-WORD == FULL SENTENCE SUBTITLE AT THE EXACT SAME MILLISECOND!
    """
    t0 = float(ch["start"])
    ch_dur = float(ch["duration"])
    beats_raw = ch.get("beats") or []
    if not beats_raw:
        caps = ch.get("captions") or [[ch.get("title", ""), ch.get("title_hl", "")]]
        beats_raw = [
            {
                "caption": c[0] if isinstance(c, list) else str(c),
                "pop_word": (c[1] if isinstance(c, list) and len(c) > 1 else ""),
            }
            for c in caps
        ]

    vids = [Path(v) for v in (ch.get("broll_videos") or []) if v and Path(v).exists()]
    ch_audio = Path(ch["audio_file"]) if ch.get("audio_file") and Path(ch["audio_file"]).exists() else None
    timings, used_sync = compute_aligned_beat_timings(ch_audio, beats_raw, ch_dur, min_beat_dur=1.0)
    if used_sync:
        print(f"  [AudioSync OK] {ch.get('id', 'ch')} aligned {len(timings)} beats to real voiceover SRT", flush=True)

    scheduled = []
    for i, b in enumerate(beats_raw):
        rel_s, rel_e = timings[i]
        dur = round(max(0.5, rel_e - rel_s), 3)
        vp = vids[i % len(vids)] if vids else None
        # If cycling back to an earlier video, offset start so it shows a fresh part of the clip
        clip_offset = 0.3 if i < len(vids) else 4.5
        # Pick native aspect AI image first if present (16x9 / 9x16), else shared 1x1 open-matte AI image
        ai_16 = Path(b["ai_image_16x9"]) if b.get("ai_image_16x9") and Path(b["ai_image_16x9"]).exists() else None
        ai_9 = Path(b["ai_image_9x16"]) if b.get("ai_image_9x16") and Path(b["ai_image_9x16"]).exists() else None
        ai_sq = Path(b["ai_image"]) if b.get("ai_image") and Path(b["ai_image"]).exists() else None
        scheduled.append({
            "idx": i,
            "start": round(t0 + rel_s, 3),
            "end": round(t0 + rel_e, 3),
            "duration": dur,
            "caption": esc_ass(b.get("caption", "")),
            "pop_word": esc_ass(b.get("pop_word", "")),
            "visual_mode": str(b.get("visual_mode") or "real_video"),
            "ai_image_16x9": ai_16 or ai_sq,
            "ai_image_9x16": ai_9 or ai_sq,
            "video": vp,
            "offset": clip_offset,
        })
    return scheduled


def normalize_video_slice(
    src_video: Path,
    target_dur: float,
    out_mp4: Path,
    width: int,
    height: int,
    fade_in: bool = False,
    grade: str | None = None,
    start_offset: float = 0.3,
):
    """Normalizes a real live-action HD clip to exact Full-Screen 16:9 or 9:16 cinema dimensions (fast parallel-safe)."""
    src_dur = probe_duration(src_video)
    fade_f = ",fade=t=in:st=0:d=0.18" if fade_in else ""
    active_grade = (grade or CINEMA_GRADE).strip()
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"fps={FPS},setsar=1,{active_grade}{fade_f},format=yuv420p"
    )
    if src_dur <= 0 or src_dur < target_dur + 0.4:
        in_flags = ["-stream_loop", "-1"]
    elif src_dur > target_dur + start_offset + 0.8:
        in_flags = ["-ss", f"{start_offset:.2f}"]
    else:
        in_flags = []

    cmd = [
        FFMPEG, "-y", *in_flags, "-i", str(src_video),
        "-t", f"{target_dur:.3f}", "-an", "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_fallback_photo_clip(photo_path: Path | None, target_dur: float, out_mp4: Path, width: int, height: int):
    frames = max(24, int(round(target_dur * FPS)))
    if photo_path and photo_path.exists():
        vf = (
            f"scale={int(width * 1.12)}:{int(height * 1.12)}:force_original_aspect_ratio=increase,"
            f"crop={int(width * 1.12)}:{int(height * 1.12)},"
            f"zoompan=z='min(zoom+0.0007,1.10)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={FPS},"
            f"{CINEMA_GRADE},format=yuv420p"
        )
        cmd = [
            FFMPEG, "-y", "-loop", "1", "-i", str(photo_path),
            "-t", f"{target_dur:.3f}", "-an", "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    else:
        cmd = [
            FFMPEG, "-y", "-f", "lavfi", "-i", f"color=c=0x0b0f19:s={width}x{height}:r={FPS}",
            "-t", f"{target_dur:.3f}", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def build_synced_montage(manifest: dict, width: int, height: int, tag: str) -> tuple[Path, list[list[dict]]]:
    """
    Renders ALL beat-synced fast-cut slices (3.5-5s each) in parallel across 4 CPU workers
    for exact 1-to-1 Speech-to-Visual Sync in BOTH 16:9 YouTube and Full-Screen 9:16 Reels!
    """
    seg_dir = BUILD_DIR / f"segs_{tag}"
    seg_dir.mkdir(parents=True, exist_ok=True)
    mood_grade = (manifest.get("color_mood") or {}).get("ffmpeg_grade") or CINEMA_GRADE

    all_chapter_beats: list[list[dict]] = []
    tasks = []
    ordered_seg_paths: list[Path] = []

    ai_moves = ("push_in", "slow_pan_right", "pull_out")
    ai_counter = 0
    for ch_idx, ch in enumerate(manifest["chapters"]):
        cid = ch["id"]
        beats = compute_beat_schedule(ch)
        all_chapter_beats.append(beats)
        photo = Path(ch["broll_image"]) if ch.get("broll_image") else None
        for bi, b in enumerate(beats):
            out_seg = seg_dir / f"{cid}_b{bi+1:02d}.mp4"
            ordered_seg_paths.append(out_seg)
            ai_img = b.get("ai_image_16x9") if width >= height else b.get("ai_image_9x16")
            vm = b.get("visual_mode") or "real_video"
            move = ai_moves[ai_counter % len(ai_moves)]
            if ai_img and vm in ("ai_photo", "ai_cartoon"):
                ai_counter += 1
            # NEVER fade in on frame 0:00 (ch_idx==0 and bi==0) so Cover & Hook are instant bright video!
            tasks.append((b["video"], photo, ai_img, vm, move, b["duration"], out_seg, width, height, False, mood_grade, b["offset"]))

    def _run_one(item):
        vp, photo, ai_img, vm, move, dur, out_seg, w, h, fi, gr, off = item
        if ai_img and ai_img.exists() and vm in ("ai_photo", "ai_cartoon"):
            animate_ai_image_clip(ai_img, dur, out_seg, w, h, style=vm, move=move, fps=FPS)
        elif vp and vp.exists():
            normalize_video_slice(vp, dur, out_seg, w, h, fade_in=fi, grade=gr, start_offset=off)
        else:
            make_fallback_photo_clip(photo, dur, out_seg, w, h)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(_run_one, tasks))

    concat_txt = BUILD_DIR / f"concat_{tag}.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in ordered_seg_paths) + "\n", encoding="utf-8")

    master_raw = BUILD_DIR / f"master_{tag}_raw.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(master_raw)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print(f"[OK] Assembled OpenDurian Fast-Cut {tag} montage ({len(ordered_seg_paths)} synced beats) -> {master_raw.name}", flush=True)
    return master_raw, all_chapter_beats


def build_opendurian_ass_9x16(manifest: dict, all_chapter_beats: list[list[dict]]) -> Path:
    """
    OpenDurian How-To Viral Full-Screen 9:16 Style:
    - Full-bleed 1080x1920 real live-action HD video (NO black bars!)
    - Top-right clean brand pill: DARK MIND LAB
    - INSTANT Frame 0 (0:00:00.00) bold 78pt Yellow-White Hook Cover Headline (zero black screen, high Reels-grid CTR!)
    - Dual-Layer Kinetic Captions synced to the exact millisecond of every 4-5s video cut:
        * Layer 1 (Eye-level y=960): Huge 76pt bright yellow (#FACC15) 1-3 word PUNCH POPUP with crisp thick black outline!
        * Layer 2 (Lower-third y=1440): Crisp 52pt bold white full sentence with thick black outline (100% clear of FB UI!)
    - Subtle animated gold progress rail along very top (y=12)
    """
    W, H = 1080, 1920
    ass_path = Path("/tmp/opendurian_9x16.ass")
    total_dur = float(manifest["total_duration"])
    dur_ms = int(round(total_dur * 1000))
    acc = "&H0015CCFA&"  # Vibrant viral OpenDurian Yellow (#FACC15 in BGR)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Brand,Kanit,26,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,2.0,0,1,2,0,9,40,48,118,1
Style: CoverBadge,Kanit,34,&H0015CCFA,&H0015CCFA,&H00000000,&H80000000,1,0,0,0,100,100,2.0,0,1,4,2,5,55,55,0,1
Style: CoverTitle,Kanit,76,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,7,4,5,55,55,0,1
Style: ChBanner,Kanit,52,&H0015CCFA,&H0015CCFA,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,5.5,3,5,60,60,0,1
Style: PopWord,Kanit,76,&H0015CCFA,&H0015CCFA,&H00000000,&H90000000,1,0,0,0,100,100,0.5,0,1,7,4,5,60,60,0,1
Style: SubFull,Kanit,52,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,5.5,3,5,55,55,0,1
Style: Vec,Kanit,20,&H0015CCFA,&H0015CCFA,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = [
        # Subtle top-right frosted pill behind brand name (OpenDurian signature!)
        f"Dialogue: 10,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H48&\\bord0\\shad0\\p1}}m 745 106 l 1044 106 l 1044 156 l 745 156{{\\p0}}",
        f"Dialogue: 12,0:00:00.00,{fmt_ass_time(total_dur)},Brand,,0,0,0,,DARK MIND LAB",
        # Hair-thin yellow progress rail along very top edge
        f"Dialogue: 15,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\clip(0,0,0,10)\\t(0,{dur_ms},\\clip(0,0,1080,10))\\p1}}m 0 0 l 1080 0 l 1080 8 l 0 8{{\\p0}}",
    ]

    for ch_idx, ch in enumerate(manifest["chapters"]):
        t0, t1 = float(ch["start"]), float(ch["end"])
        title = esc_ass(ch.get("title", ""))[:36]
        hl = esc_ass(ch.get("title_hl", ""))
        kicker = esc_ass(ch.get("kicker", ""))
        styled_title = title.replace(hl, f"{{\\1c{acc}}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in title) else f"{{\\1c{acc}}}{title}"

        if ch_idx == 0:
            # INSTANT Frame 0 (0:00:00.00) OpenDurian Viral Cover Headline!
            c_end = min(t1 - 0.3, 3.2)
            # Soft dark scrim behind upper title so cover text is 100% crisp on ANY footage
            ev.append(
                f"Dialogue: 13,0:00:00.00,{fmt_ass_time(c_end)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c&H000000&\\alpha&H55&\\bord0\\shad0\\fad(0,260)\\p1}}m 0 310 l 1080 310 l 1080 650 l 0 650{{\\p0}}"
            )
            if kicker:
                ev.append(f"Dialogue: 16,0:00:00.00,{fmt_ass_time(c_end)},CoverBadge,,0,0,0,,{{\\an5\\pos(540,368)\\fad(0,260)}}{kicker}")
            ev.append(f"Dialogue: 18,0:00:00.00,{fmt_ass_time(c_end)},CoverTitle,,0,0,0,,{{\\an5\\pos(540,510)\\fad(0,260)}}{styled_title}")
        else:
            # Crisp animated Chapter Topic Pill at top-center (y=360) for 3.2s on every key point!
            c_end = min(t1 - 0.3, t0 + 3.2)
            ev.append(
                f"Dialogue: 13,{fmt_ass_time(t0)},{fmt_ass_time(c_end)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H40&\\bord0\\shad0\\clip(60,305,60,425)\\t(0,260,\\clip(60,305,1020,425))\\fad(100,260)\\p1}}m 60 310 l 1020 310 l 1020 420 l 60 420{{\\p0}}"
            )
            ev.append(
                f"Dialogue: 15,{fmt_ass_time(t0)},{fmt_ass_time(c_end)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\fad(100,260)\\p1}}m 60 310 l 74 310 l 74 420 l 60 420{{\\p0}}"
            )
            ev.append(
                f"Dialogue: 18,{fmt_ass_time(t0 + 0.05)},{fmt_ass_time(c_end)},ChBanner,,0,0,0,,"
                f"{{\\an5\\pos(548,365)\\fad(140,260)}}{styled_title}"
            )

        # Dual-Layer Beat-Synced Captions!
        beats = all_chapter_beats[ch_idx] if ch_idx < len(all_chapter_beats) else []
        for bi, b in enumerate(beats):
            cs, ce = b["start"], max(b["start"] + 0.4, b["end"] - 0.04)
            cap = b["caption"]
            pw = b["pop_word"]

            # Layer 1: Huge Yellow Eye-Level Punch Popup (skip on first beat of ch0 while big cover title is showing)
            if pw and not (ch_idx == 0 and bi == 0):
                ev.append(
                    f"Dialogue: 24,{fmt_ass_time(cs)},{fmt_ass_time(ce)},PopWord,,0,0,0,,"
                    f"{{\\an5\\pos(540,940)\\fscx88\\fscy88\\t(0,110,\\fscx104\\fscy104)\\t(110,190,\\fscx100\\fscy100)\\fad(60,60)}}{pw}"
                )

            # Layer 2: Crisp Full Sentence Subtitle at Lower Third (y=1430) with highlighted keyword
            styled_cap = cap.replace(pw, f"{{\\1c{acc}}}{pw}{{\\1c&HFFFFFF&}}", 1) if (pw and pw in cap) else cap
            ev.append(
                f"Dialogue: 22,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubFull,,0,0,0,,"
                f"{{\\an5\\pos(540,1430)\\fad(60,60)}}{styled_cap}"
            )

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def build_opendurian_ass_16x9(manifest: dict, all_chapter_beats: list[list[dict]]) -> Path:
    """
    Full-Screen 1920x1080 YouTube Pro Fast-Cut Documentary Style:
    - Fast 4-5s beat-synced real HD video cuts
    - Top-right clean brand pill: DARK MIND LAB
    - Animated Documentary Chapter Topic Cards (3.8s)
    - Dual-Layer Kinetic YouTube Text: Yellow Keyword Punch Callout + Crisp 54pt Lower-Third Subtitle
    """
    W, H = 1920, 1080
    ass_path = Path("/tmp/opendurian_16x9.ass")
    total_dur = float(manifest["total_duration"])
    dur_ms = int(round(total_dur * 1000))
    acc = "&H0015CCFA&"  # Vibrant Yellow (#FACC15)

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Brand,Kanit,26,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,2.5,0,1,2,0,9,40,60,46,1
Style: Kicker,Kanit,30,&H0015CCFA,&H0015CCFA,&H00000000,&H80000000,1,0,0,0,100,100,2.4,0,1,3,1,4,80,80,0,1
Style: ChTitle,Kanit,66,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,5,3,4,80,80,0,1
Style: PopWord,Kanit,66,&H0015CCFA,&H0015CCFA,&H00000000,&H90000000,1,0,0,0,100,100,0.5,0,1,6,3,5,120,120,0,1
Style: SubFull,Kanit,54,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,5,2,5,120,120,0,1
Style: Vec,Kanit,20,&H0015CCFA,&H0015CCFA,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = [
        f"Dialogue: 10,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H48&\\bord0\\shad0\\p1}}m 1560 36 l 1875 36 l 1875 84 l 1560 84{{\\p0}}",
        f"Dialogue: 12,0:00:00.00,{fmt_ass_time(total_dur)},Brand,,0,0,0,,DARK MIND LAB",
        f"Dialogue: 15,0:00:00.00,{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\clip(0,1072,0,1080)\\t(0,{dur_ms},\\clip(0,1072,1920,1080))\\p1}}m 0 1074 l 1920 1074 l 1920 1080 l 0 1080{{\\p0}}",
    ]

    for ch_idx, ch in enumerate(manifest["chapters"]):
        t0, t1 = float(ch["start"]), float(ch["end"])
        card_end = min(t1 - 0.3, t0 + 3.8)
        kicker = esc_ass(ch.get("kicker", ""))
        title = esc_ass(ch.get("title", ""))[:44]
        hl = esc_ass(ch.get("title_hl", ""))
        styled_title = title.replace(hl, f"{{\\1c{acc}}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in title) else f"{{\\1c{acc}}}{title}"

        # Animated Documentary Chapter Card (instant on ch0!)
        fade_in_ms = 0 if ch_idx == 0 else 150
        ev.append(
            f"Dialogue: 14,{fmt_ass_time(t0)},{fmt_ass_time(card_end)},Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H38&\\bord0\\shad0\\fad({fade_in_ms},300)\\p1}}m 72 86 l 1200 86 l 1200 248 l 72 248{{\\p0}}"
        )
        ev.append(
            f"Dialogue: 15,{fmt_ass_time(t0)},{fmt_ass_time(card_end)},Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\fad({fade_in_ms},300)\\p1}}m 72 86 l 84 86 l 84 248 l 72 248{{\\p0}}"
        )
        if kicker:
            ev.append(f"Dialogue: 16,{fmt_ass_time(t0)},{fmt_ass_time(card_end)},Kicker,,0,0,0,,{{\\an4\\pos(108,124)\\fad({fade_in_ms},300)}}{kicker}")
        ev.append(f"Dialogue: 17,{fmt_ass_time(t0)},{fmt_ass_time(card_end)},ChTitle,,0,0,0,,{{\\an4\\pos(108,194)\\fad({fade_in_ms},300)}}{styled_title}")

        beats = all_chapter_beats[ch_idx] if ch_idx < len(all_chapter_beats) else []
        for bi, b in enumerate(beats):
            cs, ce = b["start"], max(b["start"] + 0.4, b["end"] - 0.04)
            cap = b["caption"]
            pw = b["pop_word"]

            if pw and not (ch_idx == 0 and bi == 0):
                ev.append(
                    f"Dialogue: 24,{fmt_ass_time(cs)},{fmt_ass_time(ce)},PopWord,,0,0,0,,"
                    f"{{\\an5\\pos(960,845)\\fscx90\\fscy90\\t(0,110,\\fscx103\\fscy103)\\t(110,180,\\fscx100\\fscy100)\\fad(60,60)}}{pw}"
                )
            styled_cap = cap.replace(pw, f"{{\\1c{acc}}}{pw}{{\\1c&HFFFFFF&}}", 1) if (pw and pw in cap) else cap
            ev.append(
                f"Dialogue: 22,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubFull,,0,0,0,,"
                f"{{\\an5\\pos(960,965)\\fad(60,60)}}{styled_cap}"
            )

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def mix_audio(manifest: dict) -> Path:
    total_dur = float(manifest["total_duration"])
    out_wav = BUILD_DIR / "master_audio.wav"
    inputs = ["-stream_loop", "-1", "-i", str(AUDIO_DIR / "dark_bgm_loop.wav")]
    fade_out = max(1.0, total_dur - 2.0)
    filters = [
        f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,volume=0.22,"
        f"afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out:.3f}:d=2.0[bgm]"
    ]
    labels = ["[bgm]"]
    idx = 1
    for ch in manifest["chapters"]:
        inputs += ["-i", str(ch["audio_file"])]
        d_ms = int(round((float(ch["start"]) + 0.08) * 1000))
        filters.append(f"[{idx}:a]adelay={d_ms}|{d_ms},volume=1.10[vo{idx}]")
        labels.append(f"[vo{idx}]")
        idx += 1

        sfx = ch.get("sfx") or "boom"
        sfx_file = AUDIO_DIR / f"sfx_{sfx}.wav"
        if sfx_file.exists():
            inputs += ["-i", str(sfx_file)]
            sd_ms = int(round(float(ch["start"]) * 1000))
            filters.append(f"[{idx}:a]adelay={sd_ms}|{sd_ms},volume=0.38[sfx{idx}]")
            labels.append(f"[sfx{idx}]")
            idx += 1

    filters.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.92:attack=5:release=50[aout]"
    )
    subprocess.run(
        [FFMPEG, "-y", *inputs, "-filter_complex", ";".join(filters), "-map", "[aout]", "-ar", "48000", "-ac", "2", str(out_wav)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return out_wav


def render_thumbnail(manifest: dict):
    """High-CTR 1280x720 OpenDurian-inspired bold yellow-white YouTube Thumbnail on real video frame."""
    tw, th = 1280, 720
    base = Image.new("RGB", (tw, th), (8, 10, 14))
    broll_path = manifest["chapters"][0].get("broll_image")
    if broll_path and Path(broll_path).exists():
        base = ImageOps.fit(Image.open(broll_path).convert("RGB"), (tw, th), method=Image.Resampling.LANCZOS)

    im = base.convert("RGBA")
    d = ImageDraw.Draw(im)
    for x in range(0, 900, 8):
        a = int(232 * (1.0 - x / 900.0))
        d.rectangle([(x, 0), (x + 8, th)], fill=(6, 8, 12, a))
    for y in range(460, th, 8):
        a = int(205 * ((y - 460) / 260.0))
        d.rectangle([(0, y), (tw, y + 8)], fill=(6, 8, 12, a))
    d.rectangle([(64, 150), (76, 535)], fill=(250, 204, 21, 250))

    base_png = BUILD_DIR / "thumb_base.png"
    im.convert("RGB").save(base_png)

    th_meta = manifest.get("thumbnail", {}) or {}
    badge = esc_ass(th_meta.get("badge", "DARK MIND LAB"))
    line1 = esc_ass(th_meta.get("line1", manifest["chapters"][0].get("title", "จิตวิทยาด้านมืด")))
    line2 = esc_ass(th_meta.get("line2", manifest["chapters"][0].get("title_hl", "รู้ทันก่อนสาย")))
    sub = esc_ass(th_meta.get("sub", "รหัสจิตวิทยา • DARK MIND LAB"))

    thumb_ass = Path("/tmp/dark_thumb.ass")
    thumb_ass.write_text(
        f"""[Script Info]
ScriptType: v4.00+
PlayResX: {tw}
PlayResY: {th}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Badge,Kanit,30,&H0015CCFA,&H0015CCFA,&H00000000,&H00000000,1,0,0,0,100,100,3.0,0,1,2,0,4,0,0,0,1
Style: L1,Kanit,92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,7,4,4,60,60,0,1
Style: L2,Kanit,98,&H0015CCFA,&H0015CCFA,&H00000000,&H90000000,1,0,0,0,100,100,0.4,0,1,7,4,4,60,60,0,1
Style: Sub,Kanit,36,&H00E2E8F0,&H00E2E8F0,&H00000000,&H80000000,1,0,0,0,100,100,0.6,0,1,3,1,4,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 10,0:00:00.00,0:00:05.00,Badge,,0,0,0,,{{\\an4\\pos(98,178)}}{badge}
Dialogue: 10,0:00:00.00,0:00:05.00,L1,,0,0,0,,{{\\an4\\pos(98,295)}}{line1}
Dialogue: 10,0:00:00.00,0:00:05.00,L2,,0,0,0,,{{\\an4\\pos(98,425)}}{line2}
Dialogue: 10,0:00:00.00,0:00:05.00,Sub,,0,0,0,,{{\\an4\\pos(98,515)}}{sub}
""",
        encoding="utf-8",
    )
    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [FFMPEG, "-y", "-i", str(base_png), "-vf", f"ass='{thumb_ass}':fontsdir='{fonts_esc}'", "-frames:v", "1", "-q:v", "2", str(OUT_THUMB)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print(f"[OK] Rendered 1280x720 high-CTR YouTube thumbnail -> {OUT_THUMB}", flush=True)


def main():
    manifest = json.loads((BUILD_DIR / "manifest.json").read_text(encoding="utf-8"))
    print(f"Rendering OPENDURIAN PRO FULL-SCREEN DUAL-FORMAT episode {manifest['episode_id']} ({manifest['total_duration']:.1f}s @ {FPS}fps)...", flush=True)

    master_wav = mix_audio(manifest)
    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")

    # 1) Full-Screen 16:9 YouTube (1920x1080) with beat-synced fast cuts + dual kinetic captions
    master_16x9, beats_16 = build_synced_montage(manifest, 1920, 1080, "16x9")
    ass_16x9 = build_opendurian_ass_16x9(manifest, beats_16)
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(master_16x9), "-i", str(master_wav),
            "-vf", f"ass='{ass_16x9}':fontsdir='{fonts_esc}',format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(OUT_YT_16X9),
        ],
        check=True,
    )
    print(f"[SUCCESS] YouTube 16:9 OpenDurian Pro ({OUT_YT_16X9.stat().st_size/1e6:.1f} MB) -> {OUT_YT_16X9}", flush=True)

    # 2) Full-Screen 9:16 Facebook Reels (1080x1920 edge-to-edge real HD footage, zero black bars!)
    master_9x16, beats_9 = build_synced_montage(manifest, 1080, 1920, "9x16")
    ass_9x16 = build_opendurian_ass_9x16(manifest, beats_9)
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(master_9x16), "-i", str(master_wav),
            "-vf", f"ass='{ass_9x16}':fontsdir='{fonts_esc}',format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "20", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(OUT_FB_9X16),
        ],
        check=True,
    )
    print(f"[SUCCESS] Facebook 9:16 OpenDurian Pro ({OUT_FB_9X16.stat().st_size/1e6:.1f} MB) -> {OUT_FB_9X16}", flush=True)

    render_thumbnail(manifest)


if __name__ == "__main__":
    main()
