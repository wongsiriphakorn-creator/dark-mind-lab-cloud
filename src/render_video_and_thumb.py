from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageOps

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
AUDIO_DIR = BUILD_DIR / "audio"
FONTS_DIR = ROOT / "fonts"

OUT_YT_16X9 = BUILD_DIR / "episode_youtube_16x9.mp4"
OUT_FB_9X16 = BUILD_DIR / "episode_facebook_9x16.mp4"
OUT_THUMB = BUILD_DIR / "thumbnail.jpg"

FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")
FPS = 24

# Moody late-night cinematic dark-warm film grade (eval=init -> 4x faster on cloud CPU!)
CINEMA_GRADE = (
    "eq=contrast=1.08:saturation=0.72:brightness=-0.04,"
    "colorbalance=rs=0.04:gs=0.01:bs=-0.04,"
    "vignette=PI/4.5:eval=init"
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


def normalize_video_slice(src_video: Path, target_dur: float, out_mp4: Path, width: int, height: int, fade_in: bool = True, grade: str | None = None):
    """Normalizes a real live-action HD clip to exact cinema dimensions with episode-specific film LUT + smooth dip-fade."""
    src_dur = probe_duration(src_video)
    fade_f = ",fade=t=in:st=0:d=0.28" if fade_in else ""
    active_grade = (grade or CINEMA_GRADE).strip()
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"fps={FPS},setsar=1,{active_grade}{fade_f},format=yuv420p"
    )
    in_flags = ["-stream_loop", "-1"] if (src_dur <= 0 or src_dur < target_dur + 0.5) else (["-ss", "0.4"] if src_dur > target_dur + 1.5 else [])
    cmd = [
        FFMPEG, "-y",
        *in_flags,
        "-i", str(src_video),
        "-t", f"{target_dur:.3f}",
        "-an",
        "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_fallback_photo_clip(photo_path: Path | None, target_dur: float, out_mp4: Path, width: int, height: int):
    frames = max(24, int(round(target_dur * FPS)))
    if photo_path and photo_path.exists():
        vf = (
            f"scale={int(width * 1.12)}:{int(height * 1.12)}:force_original_aspect_ratio=increase,"
            f"crop={int(width * 1.12)}:{int(height * 1.12)},"
            f"zoompan=z='min(zoom+0.0005,1.10)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={FPS},"
            f"{CINEMA_GRADE},fade=t=in:st=0:d=0.28,format=yuv420p"
        )
        cmd = [
            FFMPEG, "-y", "-loop", "1", "-i", str(photo_path),
            "-t", f"{target_dur:.3f}", "-an", "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    else:
        cmd = [
            FFMPEG, "-y", "-f", "lavfi", "-i", f"color=c=0x0a0d14:s={width}x{height}:r={FPS}",
            "-t", f"{target_dur:.3f}", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def build_master_16x9_montage(manifest: dict) -> Path:
    seg_dir = BUILD_DIR / "cinema_segs"
    seg_dir.mkdir(parents=True, exist_ok=True)
    seg_paths: list[Path] = []
    mood_grade = (manifest.get("color_mood") or {}).get("ffmpeg_grade") or CINEMA_GRADE

    for ch_idx, ch in enumerate(manifest["chapters"]):
        cid = ch["id"]
        ch_dur = float(ch["duration"])
        vids = [Path(v) for v in (ch.get("broll_videos") or []) if v and Path(v).exists()]

        if vids:
            n = len(vids)
            base_slice = ch_dur / n
            rem = ch_dur
            for i, vp in enumerate(vids):
                sdur = rem if i == n - 1 else round(base_slice, 3)
                rem = max(0.2, rem - sdur)
                out_seg = seg_dir / f"{cid}_s{i+1:02d}.mp4"
                # CRITICAL: NEVER fade from black on ch_idx==0, i==0 so Frame 0:00 is instant bright cinema (fixes 63% 2s drop-off & black covers!)
                normalize_video_slice(vp, sdur, out_seg, 1920, 1080, fade_in=(i == 0 and ch_idx > 0), grade=mood_grade)
                seg_paths.append(out_seg)
        else:
            out_seg = seg_dir / f"{cid}_fb.mp4"
            photo = Path(ch["broll_image"]) if ch.get("broll_image") else None
            make_fallback_photo_clip(photo, ch_dur, out_seg, 1920, 1080)
            seg_paths.append(out_seg)

    concat_txt = BUILD_DIR / "cinema_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in seg_paths) + "\n", encoding="utf-8")

    master_raw = BUILD_DIR / "master_cinema_16x9_raw.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(master_raw)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print(f"[OK] Assembled real live-action 16:9 cinema montage ({len(seg_paths)} shots) -> {master_raw.name}", flush=True)
    return master_raw


def build_minimalist_ass_9x16(manifest: dict) -> Path:
    """
    Minimalist Late-Night Cinema + Tasteful Key-Topic Motion Graphics (9:16),
    dynamically adapting to the episode's rotating framing mode (16:9 letterbox / 2.25:1 anamorphic / 3:2 tall editorial)
    and rotating cinema accent color so no two episodes feel repetitive!
    """
    W, H = 1080, 1920
    ass_path = Path("/tmp/dark_cinema_9x16.ass")
    total_dur = float(manifest["total_duration"])
    dur_ms = int(round(total_dur * 1000))
    fm = manifest.get("reel_frame_mode") or {}
    box_h = int(fm.get("box_h", 608))
    box_y = int(fm.get("box_y", 656))
    brand_y = int(fm.get("brand_y", box_y - 56))
    sub_y = int(fm.get("sub_y", box_y + box_h + 78))
    prog_y = box_y + box_h - 3
    rule_y = brand_y - 38
    sub_hdr_y = rule_y - 42
    title_y = rule_y - 114
    kicker_y = rule_y - 186
    pill_top = box_y + 28
    pill_bot = pill_top + 60
    pill_mid = pill_top + 30
    mood_acc = hex_to_ass_c((manifest.get("color_mood") or {}).get("accent", "#F59E0B"))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Brand,Kanit,24,&H35FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,3.5,0,1,0,0,5,60,60,0,1
Style: Kicker,Kanit,28,{mood_acc},{mood_acc},&H00000000,&H00000000,1,0,0,0,100,100,2.4,0,1,0,0,5,55,55,0,1
Style: TopicTitle,Kanit,64,&H00FFFFFF,&H00FFFFFF,&H70000000,&H00000000,1,0,0,0,100,100,0.4,0,1,2.5,1,5,50,50,0,1
Style: TopicSub,Kanit,34,&H18E2E8F0,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0.4,0,1,0,0,5,60,60,0,1
Style: CalloutText,Kanit,32,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0.5,0,1,0,0,5,40,40,0,1
Style: SubMinimal,Kanit,50,&H00FFFFFF,&H00FFFFFF,&H80000000,&H00000000,1,0,0,0,100,100,0.4,0,1,1.2,0,5,55,55,0,1
Style: Vec,Kanit,20,{mood_acc},{mood_acc},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = [
        f"Dialogue: 10,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Brand,,0,0,0,,{{\\an5\\pos(540,{brand_y})}}DARK MIND LAB",
        f"Dialogue: 15,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c{mood_acc}\\alpha&H40&\\bord0\\shad0\\clip(0,{prog_y - 1},0,{prog_y + 4})\\t(0,{dur_ms},\\clip(0,{prog_y - 1},1080,{prog_y + 4}))\\p1}}m 0 {prog_y} l 1080 {prog_y} l 1080 {prog_y + 3} l 0 {prog_y + 3}{{\\p0}}",
    ]

    for ch_idx, ch in enumerate(manifest["chapters"]):
        t0, t1, vo_dur = float(ch["start"]), float(ch["end"]), float(ch["vo_duration"])
        acc = hex_to_ass_c(ch.get("accent") or (manifest.get("color_mood") or {}).get("accent", "#F59E0B"))
        card_end = min(t1 - 0.3, t0 + 4.0)

        kicker = esc_ass(ch.get("kicker", ""))
        title = esc_ass(ch.get("title", ""))[:44]
        hl = esc_ass(ch.get("title_hl", ""))
        sub = esc_ass(ch.get("sub", ""))[:48]
        styled_title = title.replace(hl, f"{{\\1c{acc}}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in title) else title

        # Frame 0 (ch_idx==0): INSTANT visibility at 0:00:00.00 (no fade-in delay!) so Facebook's 0:00 cover & 0-2s hook POP immediately!
        if ch_idx == 0:
            ev.append(
                f"Dialogue: 16,0:00:00.00,{fmt_ass_time(card_end)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\fad(0,320)\\p1}}m 300 {rule_y} l 780 {rule_y} l 780 {rule_y + 4} l 300 {rule_y + 4}{{\\p0}}"
            )
            if kicker:
                ev.append(f"Dialogue: 17,0:00:00.00,{fmt_ass_time(card_end)},Kicker,,0,0,0,,{{\\an5\\pos(540,{kicker_y})\\1c{acc}\\fad(0,300)}}{kicker}")
            if title:
                ev.append(f"Dialogue: 18,0:00:00.00,{fmt_ass_time(card_end)},TopicTitle,,0,0,0,,{{\\an5\\pos(540,{title_y})\\fad(0,320)}}{styled_title}")
            if sub:
                ev.append(f"Dialogue: 17,0:00:00.00,{fmt_ass_time(card_end)},TopicSub,,0,0,0,,{{\\an5\\pos(540,{sub_hdr_y})\\fad(0,320)}}{sub}")
        else:
            ev.append(
                f"Dialogue: 16,{fmt_ass_time(t0 + 0.05)},{fmt_ass_time(card_end)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\clip(540,{rule_y - 3},540,{rule_y + 6})\\t(0,360,\\clip(300,{rule_y - 3},780,{rule_y + 6}))\\fad(120,320)\\p1}}m 300 {rule_y} l 780 {rule_y} l 780 {rule_y + 4} l 300 {rule_y + 4}{{\\p0}}"
            )
            if kicker:
                ev.append(
                    f"Dialogue: 17,{fmt_ass_time(t0 + 0.08)},{fmt_ass_time(card_end)},Kicker,,0,0,0,,"
                    f"{{\\an5\\move(540,{kicker_y + 15},540,{kicker_y},0,280)\\1c{acc}\\fad(200,300)}}{kicker}"
                )
            if title:
                ev.append(
                    f"Dialogue: 18,{fmt_ass_time(t0 + 0.14)},{fmt_ass_time(card_end)},TopicTitle,,0,0,0,,"
                    f"{{\\an5\\move(540,{title_y + 18},540,{title_y},0,320)\\fscx96\\fscy96\\t(0,260,\\fscx100\\fscy100)\\fad(200,320)}}{styled_title}"
                )
            if sub:
                ev.append(
                    f"Dialogue: 17,{fmt_ass_time(t0 + 0.24)},{fmt_ass_time(card_end)},TopicSub,,0,0,0,,"
                    f"{{\\an5\\move(540,{sub_hdr_y + 14},540,{sub_hdr_y},0,300)\\fad(220,320)}}{sub}"
                )

        if vo_dur >= 14.0 and sub:
            pill_t0 = t0 + vo_dur * 0.44
            pill_t1 = min(t1 - 0.5, pill_t0 + 3.8)
            ev.append(
                f"Dialogue: 16,{fmt_ass_time(pill_t0)},{fmt_ass_time(pill_t1)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c&H10141E&\\alpha&H38&\\bord0\\shad0\\clip(40,{pill_top - 4},40,{pill_bot + 4})\\t(0,320,\\clip(40,{pill_top - 4},1040,{pill_bot + 4}))\\fad(150,320)\\p1}}m 40 {pill_top} l 760 {pill_top} l 760 {pill_bot} l 40 {pill_bot}{{\\p0}}"
            )
            ev.append(
                f"Dialogue: 17,{fmt_ass_time(pill_t0)},{fmt_ass_time(pill_t1)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\fad(150,320)\\p1}}m 40 {pill_top} l 48 {pill_top} l 48 {pill_bot} l 40 {pill_bot}{{\\p0}}"
            )
            ev.append(
                f"Dialogue: 18,{fmt_ass_time(pill_t0 + 0.08)},{fmt_ass_time(pill_t1)},CalloutText,,0,0,0,,"
                f"{{\\an4\\move(54,{pill_mid},68,{pill_mid},0,280)\\fad(200,320)}}{sub[:36]}"
            )

        caps = ch.get("captions", [])
        if not caps:
            continue
        weights = [max(5, len(c[0] if isinstance(c, list) else str(c))) for c in caps]
        tot_w = max(1, sum(weights))
        cur, usable = t0 + 0.14, max(2.0, vo_dur - 0.45)
        for ci, item in enumerate(caps):
            ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
            kw = esc_ass(item[1] if (isinstance(item, list) and len(item) > 1) else "")
            cs, ce = cur, min(t1 - 0.06, cur + usable * (weights[ci] / tot_w))
            cur = ce
            if kw and kw in ctxt:
                styled_cap = ctxt.replace(kw, f"{{\\b1\\1c{acc}}}{kw}{{\\b0\\1c&HFFFFFF&}}", 1)
            else:
                styled_cap = ctxt
            ev.append(
                f"Dialogue: 22,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubMinimal,,0,0,0,,"
                f"{{\\an5\\pos(540,{sub_y})\\fscx97\\fscy97\\t(0,130,\\fscx100\\fscy100)\\fad(85,70)}}{styled_cap}"
            )

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def build_minimalist_ass_16x9(manifest: dict) -> Path:
    """
    Full-screen 1920x1080 YouTube Cinema Documentary + Animated Key-Topic Cards & Callouts:
    - Sleek 3px bottom cinema progress line
    - Animated left-aligned documentary lower-third/upper-third Topic Card on every chapter start (4s)
    - Mid-chapter frosted Key-Insight Callout Badge sliding into top-right (3.8s)
    - Crisp minimalist white Thai subtitles with kinetic gold/crimson keyword highlight!
    """
    W, H = 1920, 1080
    ass_path = Path("/tmp/dark_cinema_16x9.ass")
    total_dur = float(manifest["total_duration"])
    dur_ms = int(round(total_dur * 1000))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Brand,Kanit,24,&H45FFFFFF,&H00FFFFFF,&H90000000,&H00000000,0,0,0,0,100,100,3.5,0,1,1,0,7,76,76,56,1
Style: Kicker,Kanit,28,&H000B9EF5,&H000B9EF5,&H80000000,&H00000000,1,0,0,0,100,100,2.8,0,1,1.5,1,4,80,80,0,1
Style: ChTitle,Kanit,64,&H00FFFFFF,&H00FFFFFF,&H70000000,&H80000000,1,0,0,0,100,100,0.4,0,1,3,2,4,80,80,0,1
Style: ChSub,Kanit,34,&H15E2E8F0,&H00FFFFFF,&H80000000,&H00000000,0,0,0,0,100,100,0.4,0,1,2,1,4,80,80,0,1
Style: CalloutText,Kanit,30,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0.5,0,1,0,0,4,40,40,0,1
Style: SubMinimal,Kanit,52,&H00FFFFFF,&H00FFFFFF,&H50000000,&H90000000,0,0,0,0,100,100,0.4,0,1,2.6,2,5,120,120,0,1
Style: Vec,Kanit,20,&H000B9EF5,&H000B9EF5,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = [
        f"Dialogue: 10,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Brand,,0,0,0,,DARK MIND LAB",
        # Sleek 4px cinema progress rail along the very bottom edge (y=1076..1080)
        f"Dialogue: 15,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Vec,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H0B9EF5&\\alpha&H35&\\bord0\\shad0\\clip(0,1074,0,1080)\\t(0,{dur_ms},\\clip(0,1074,1920,1080))\\p1}}m 0 1076 l 1920 1076 l 1920 1080 l 0 1080{{\\p0}}",
    ]

    for ch in manifest["chapters"]:
        t0, t1, vo_dur = float(ch["start"]), float(ch["end"]), float(ch["vo_duration"])
        acc = hex_to_ass_c(ch.get("accent", "#F59E0B"))
        card_end = min(t1 - 0.3, t0 + 4.2)

        kicker = esc_ass(ch.get("kicker", ""))
        title = esc_ass(ch.get("title", ""))[:46]
        hl = esc_ass(ch.get("title_hl", ""))
        sub = esc_ass(ch.get("sub", ""))[:52]
        styled_title = title.replace(hl, f"{{\\1c{acc}}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in title) else title

        # Animated Documentary Chapter Card (frosted obsidian panel + vertical gold bar sweeping down)
        ev.append(
            f"Dialogue: 14,{fmt_ass_time(t0 + 0.05)},{fmt_ass_time(card_end)},Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H35&\\bord0\\shad0\\clip(76,126,76,332)\\t(0,340,\\clip(76,126,1180,332))\\fad(150,350)\\p1}}m 76 128 l 1160 128 l 1160 328 l 76 328{{\\p0}}"
        )
        ev.append(
            f"Dialogue: 15,{fmt_ass_time(t0 + 0.05)},{fmt_ass_time(card_end)},Vec,,0,0,0,,"
            f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\clip(76,128,88,128)\\t(0,320,\\clip(76,128,88,328))\\fad(150,350)\\p1}}m 76 128 l 86 128 l 86 328 l 76 328{{\\p0}}"
        )
        if kicker:
            ev.append(
                f"Dialogue: 16,{fmt_ass_time(t0 + 0.12)},{fmt_ass_time(card_end)},Kicker,,0,0,0,,"
                f"{{\\an4\\move(96,162,114,162,0,280)\\1c{acc}\\fad(200,320)}}{kicker}"
            )
        if title:
            ev.append(
                f"Dialogue: 17,{fmt_ass_time(t0 + 0.18)},{fmt_ass_time(card_end)},ChTitle,,0,0,0,,"
                f"{{\\an4\\move(96,228,114,228,0,300)\\fad(220,320)}}{styled_title}"
            )
        if sub:
            ev.append(
                f"Dialogue: 16,{fmt_ass_time(t0 + 0.28)},{fmt_ass_time(card_end)},ChSub,,0,0,0,,"
                f"{{\\an4\\move(96,292,114,292,0,300)\\fad(240,320)}}{sub}"
            )

        # Mid-chapter Key-Insight Callout Badge sliding cleanly into top-right
        if vo_dur >= 14.0 and sub:
            pill_t0 = t0 + vo_dur * 0.44
            pill_t1 = min(t1 - 0.5, pill_t0 + 3.8)
            ev.append(
                f"Dialogue: 14,{fmt_ass_time(pill_t0)},{fmt_ass_time(pill_t1)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c&H0A0E18&\\alpha&H32&\\bord0\\shad0\\clip(1844,54,1844,122)\\t(0,320,\\clip(1020,54,1844,122))\\fad(150,320)\\p1}}m 1040 58 l 1844 58 l 1844 118 l 1040 118{{\\p0}}"
            )
            ev.append(
                f"Dialogue: 15,{fmt_ass_time(pill_t0)},{fmt_ass_time(pill_t1)},Vec,,0,0,0,,"
                f"{{\\an7\\pos(0,0)\\1c{acc}\\bord0\\shad0\\fad(150,320)\\p1}}m 1040 58 l 1048 58 l 1048 118 l 1040 118{{\\p0}}"
            )
            ev.append(
                f"Dialogue: 16,{fmt_ass_time(pill_t0 + 0.08)},{fmt_ass_time(pill_t1)},CalloutText,,0,0,0,,"
                f"{{\\an4\\move(1090,88,1068,88,0,280)\\fad(200,320)}}{sub[:40]}"
            )

        caps = ch.get("captions", [])
        if not caps:
            continue
        weights = [max(5, len(c[0] if isinstance(c, list) else str(c))) for c in caps]
        tot_w = max(1, sum(weights))
        cur, usable = t0 + 0.14, max(2.0, vo_dur - 0.45)
        for ci, item in enumerate(caps):
            ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
            kw = esc_ass(item[1] if (isinstance(item, list) and len(item) > 1) else "")
            cs, ce = cur, min(t1 - 0.06, cur + usable * (weights[ci] / tot_w))
            cur = ce
            styled_cap = ctxt.replace(kw, f"{{\\b1\\1c{acc}}}{kw}{{\\b0\\1c&HFFFFFF&}}", 1) if (kw and kw in ctxt) else ctxt
            ev.append(
                f"Dialogue: 22,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubMinimal,,0,0,0,,"
                f"{{\\an5\\pos(960,965)\\fscx98\\fscy98\\t(0,130,\\fscx100\\fscy100)\\fad(85,70)}}{styled_cap}"
            )

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def mix_audio(manifest: dict) -> Path:
    """Mixes studio Thai VO + ambient score + subtle cinematic SFX (boom/whoosh on chapter reveals, ping on insight callouts!)."""
    total_dur = float(manifest["total_duration"])
    out_wav = BUILD_DIR / "master_audio.wav"
    inputs = ["-stream_loop", "-1", "-i", str(AUDIO_DIR / "dark_bgm_loop.wav")]
    fade_out = max(1.0, total_dur - 2.2)
    filters = [
        f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,volume=0.24,"
        f"afade=t=in:st=0:d=0.8,afade=t=out:st={fade_out:.3f}:d=2.2[bgm]"
    ]
    labels = ["[bgm]"]
    idx = 1
    for ch in manifest["chapters"]:
        inputs += ["-i", str(ch["audio_file"])]
        d_ms = int(round((float(ch["start"]) + 0.12) * 1000))
        filters.append(f"[{idx}:a]adelay={d_ms}|{d_ms},volume=1.08[vo{idx}]")
        labels.append(f"[vo{idx}]")
        idx += 1

        # Subtle cinema impact SFX on every key topic reveal!
        sfx = ch.get("sfx") or "boom"
        sfx_file = AUDIO_DIR / f"sfx_{sfx}.wav"
        if sfx_file.exists():
            inputs += ["-i", str(sfx_file)]
            sd_ms = int(round(float(ch["start"]) * 1000))
            filters.append(f"[{idx}:a]adelay={sd_ms}|{sd_ms},volume=0.40[sfx{idx}]")
            labels.append(f"[sfx{idx}]")
            idx += 1

        # Crisp soft ping SFX when mid-chapter Key-Insight Callout slides in!
        vo_dur = float(ch.get("vo_duration", 0))
        ping_file = AUDIO_DIR / "sfx_ping.wav"
        if vo_dur >= 14.0 and ping_file.exists():
            inputs += ["-i", str(ping_file)]
            p_ms = int(round((float(ch["start"]) + vo_dur * 0.44) * 1000))
            filters.append(f"[{idx}:a]adelay={p_ms}|{p_ms},volume=0.32[png{idx}]")
            labels.append(f"[png{idx}]")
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
    tw, th = 1280, 720
    base = Image.new("RGB", (tw, th), (8, 10, 14))
    broll_path = manifest["chapters"][0].get("broll_image")
    if broll_path and Path(broll_path).exists():
        base = ImageOps.fit(Image.open(broll_path).convert("RGB"), (tw, th), method=Image.Resampling.LANCZOS)

    im = base.convert("RGBA")
    d = ImageDraw.Draw(im)
    for x in range(0, 880, 8):
        a = int(228 * (1.0 - x / 880.0))
        d.rectangle([(x, 0), (x + 8, th)], fill=(6, 8, 12, a))
    for y in range(460, th, 8):
        a = int(200 * ((y - 460) / 260.0))
        d.rectangle([(0, y), (tw, y + 8)], fill=(6, 8, 12, a))
    d.rectangle([(64, 150), (74, 520)], fill=(245, 158, 11, 240))

    base_png = BUILD_DIR / "thumb_base.png"
    im.convert("RGB").save(base_png)

    th_meta = manifest.get("thumbnail", {}) or {}
    badge = esc_ass(th_meta.get("badge", "DARK MIND LAB"))
    line1 = esc_ass(th_meta.get("line1", manifest["chapters"][0].get("title", "จิตวิทยาด้านมืด")))
    line2 = esc_ass(th_meta.get("line2", manifest["chapters"][0].get("title_hl", "ความจริงที่ไม่มีใครบอก")))
    sub = esc_ass(th_meta.get("sub", "รหัสจิตวิทยา • DARK MIND LAB"))

    thumb_ass = Path("/tmp/dark_thumb.ass")
    thumb_ass.write_text(
        f"""[Script Info]
ScriptType: v4.00+
PlayResX: {tw}
PlayResY: {th}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Badge,Kanit,28,&H30FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,3.5,0,1,1,0,4,0,0,0,1
Style: L1,Kanit,88,&H00FFFFFF,&H00FFFFFF,&H0006080C,&H90000000,1,0,0,0,100,100,0.5,0,1,5,4,4,60,60,0,1
Style: L2,Kanit,92,&H000B9EF5,&H000B9EF5,&H0006080C,&H90000000,1,0,0,0,100,100,0.5,0,1,5,4,4,60,60,0,1
Style: Sub,Kanit,34,&H00CBD5E1,&H00CBD5E1,&H0006080C,&H80000000,0,0,0,0,100,100,0.8,0,1,2,1,4,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 10,0:00:00.00,0:00:05.00,Badge,,0,0,0,,{{\\an4\\pos(96,178)}}{badge}
Dialogue: 10,0:00:00.00,0:00:05.00,L1,,0,0,0,,{{\\an4\\pos(96,295)}}{line1}
Dialogue: 10,0:00:00.00,0:00:05.00,L2,,0,0,0,,{{\\an4\\pos(96,418)}}{line2}
Dialogue: 10,0:00:00.00,0:00:05.00,Sub,,0,0,0,,{{\\an4\\pos(96,506)}}{sub}
""",
        encoding="utf-8",
    )
    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [FFMPEG, "-y", "-i", str(base_png), "-vf", f"ass='{thumb_ass}':fontsdir='{fonts_esc}'", "-frames:v", "1", "-q:v", "2", str(OUT_THUMB)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    print(f"[OK] Rendered 1280x720 real-cinema thumbnail -> {OUT_THUMB}", flush=True)


def main():
    manifest = json.loads((BUILD_DIR / "manifest.json").read_text(encoding="utf-8"))
    print(f"Rendering REAL-CINEMA + TOPIC MOTION FX DUAL-FORMAT episode {manifest['episode_id']} ({manifest['total_duration']:.1f}s @ {FPS}fps)...", flush=True)

    master_raw_16x9 = build_master_16x9_montage(manifest)
    master_wav = mix_audio(manifest)
    ass_16x9 = build_minimalist_ass_16x9(manifest)
    ass_9x16 = build_minimalist_ass_9x16(manifest)
    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")

    # 1) Full-screen 16:9 YouTube Cinema (borderless + animated topic cards + callout badges + kinetic keywords)
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(master_raw_16x9), "-i", str(master_wav),
            "-vf", f"ass='{ass_16x9}':fontsdir='{fonts_esc}',format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "19", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(OUT_YT_16X9),
        ],
        check=True,
    )
    print(f"[SUCCESS] YouTube 16:9 Cinema + FX ({OUT_YT_16X9.stat().st_size/1e6:.1f} MB) -> {OUT_YT_16X9}", flush=True)

    # 2) 9:16 Facebook Minimalist Cinema + Animated Topic Reveals & Rotating Framing Mode
    fm = manifest.get("reel_frame_mode") or {}
    bw, bh, by = int(fm.get("box_w", 1080)), int(fm.get("box_h", 608)), int(fm.get("box_y", 656))
    vf_fb = (
        f"scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
        f"pad=1080:1920:0:{by}:color=black,"
        f"ass='{ass_9x16}':fontsdir='{fonts_esc}',format=yuv420p"
    )
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(master_raw_16x9), "-i", str(master_wav),
            "-vf", vf_fb,
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "19", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(OUT_FB_9X16),
        ],
        check=True,
    )
    print(f"[SUCCESS] Facebook 9:16 Cinema + FX ({OUT_FB_9X16.stat().st_size/1e6:.1f} MB) -> {OUT_FB_9X16}", flush=True)

    render_thumbnail(manifest)


if __name__ == "__main__":
    main()
