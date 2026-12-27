from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageOps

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

# Moody late-night cinematic dark-warm film grade (matches viral introspective Reel aesthetic)
# eval=init computes vignette mask once on frame 0 -> 4x faster on cloud CPU with identical cinema look!
CINEMA_GRADE = (
    "eq=contrast=1.08:saturation=0.72:brightness=-0.04,"
    "colorbalance=rs=0.04:gs=0.01:bs=-0.04,"
    "vignette=PI/4.5:eval=init"
)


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


def normalize_video_slice(src_video: Path, target_dur: float, out_mp4: Path, width: int, height: int):
    """Normalizes a real live-action HD stock clip to exact 16:9 cinema dimensions, 24fps, moody dark-warm grade."""
    src_dur = probe_duration(src_video)
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"fps={FPS},setsar=1,{CINEMA_GRADE},format=yuv420p"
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
    """Fallback slow Ken-Burns clip only if no video clips were fetched."""
    frames = max(24, int(round(target_dur * FPS)))
    if photo_path and photo_path.exists():
        vf = (
            f"scale={int(width * 1.12)}:{int(height * 1.12)}:force_original_aspect_ratio=increase,"
            f"crop={int(width * 1.12)}:{int(height * 1.12)},"
            f"zoompan=z='min(zoom+0.0005,1.10)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={width}x{height}:fps={FPS},"
            f"{CINEMA_GRADE},format=yuv420p"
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
    """Assembles the entire episode's real live-action HD cinematic montage at 1920x1080 24fps."""
    seg_dir = BUILD_DIR / "cinema_segs"
    seg_dir.mkdir(parents=True, exist_ok=True)
    seg_paths: list[Path] = []

    for ch in manifest["chapters"]:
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
                normalize_video_slice(vp, sdur, out_seg, 1920, 1080)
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
        [
            FFMPEG, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-c", "copy", str(master_raw),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print(f"[OK] Assembled real live-action 16:9 cinema montage ({len(seg_paths)} shots) -> {master_raw.name}", flush=True)
    return master_raw


def build_minimalist_ass_9x16(manifest: dict) -> Path:
    """
    Exact match to viral minimalist late-night Reel layout:
    - 1080x1920 solid #000000 canvas
    - Centered 16:9 real video box at y=656..1264 (1080x608)
    - Subtle small uppercase channel tag above frame (y=594)
    - Clean understated white Thai single-line subtitles below frame (y=1326)
    - Clean opening episode title for first 3.5s only (fades out cleanly)
    """
    W, H = 1080, 1920
    ass_path = Path("/tmp/dark_cinema_9x16.ass")
    total_dur = float(manifest["total_duration"])

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Brand,Kanit,24,&H30FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,3.5,0,1,0,0,5,60,60,0,1
Style: IntroTitle,Kanit,42,&H10FFFFFF,&H00FFFFFF,&H80000000,&H00000000,1,0,0,0,100,100,0.5,0,1,0,0,5,70,70,0,1
Style: SubMinimal,Kanit,38,&H00FFFFFF,&H00FFFFFF,&H90000000,&H00000000,0,0,0,0,100,100,0.4,0,1,0.5,0,5,70,70,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = [
        f"Dialogue: 10,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Brand,,0,0,0,,{{\\an5\\pos(540,594)}}DARK MIND LAB"
    ]

    # Subtle opening hook title for first 3.5 seconds only (above brand tag)
    ep_title = esc_ass(manifest["chapters"][0].get("title") or manifest.get("youtube_title", ""))[:44]
    if ep_title:
        ev.append(
            f"Dialogue: 12,{fmt_ass_time(0.2)},{fmt_ass_time(3.6)},IntroTitle,,0,0,0,,"
            f"{{\\an5\\pos(540,515)\\fad(280,350)}}{ep_title}"
        )

    for ch in manifest["chapters"]:
        t0, t1, vo_dur = float(ch["start"]), float(ch["end"]), float(ch["vo_duration"])
        caps = ch.get("captions", [])
        if not caps:
            continue
        weights = [max(5, len(c[0] if isinstance(c, list) else str(c))) for c in caps]
        tot_w = max(1, sum(weights))
        cur, usable = t0 + 0.14, max(2.0, vo_dur - 0.45)
        for ci, item in enumerate(caps):
            ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
            cs, ce = cur, min(t1 - 0.06, cur + usable * (weights[ci] / tot_w))
            cur = ce
            ev.append(
                f"Dialogue: 20,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubMinimal,,0,0,0,,"
                f"{{\\an5\\pos(540,1326)\\fad(100,80)}}{ctxt}"
            )

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def build_minimalist_ass_16x9(manifest: dict) -> Path:
    """
    Full-screen 1920x1080 YouTube Cinema Documentary style:
    - Real live-action HD video full screen
    - Subtle small DARK MIND LAB watermark top-left
    - Clean readable white Thai subtitles along lower third (y=965)
    - Subtle 3.5s chapter title at the start of each chapter (bottom-left above subtitle)
    """
    W, H = 1920, 1080
    ass_path = Path("/tmp/dark_cinema_16x9.ass")
    total_dur = float(manifest["total_duration"])

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Brand,Kanit,24,&H45FFFFFF,&H00FFFFFF,&H90000000,&H00000000,0,0,0,0,100,100,3.5,0,1,1,0,7,76,76,56,1
Style: ChTitle,Kanit,46,&H10FFFFFF,&H00FFFFFF,&H75000000,&H80000000,1,0,0,0,100,100,0.5,0,1,2,2,5,120,120,0,1
Style: SubMinimal,Kanit,52,&H00FFFFFF,&H00FFFFFF,&H60000000,&H90000000,0,0,0,0,100,100,0.4,0,1,2.2,2,5,120,120,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = [
        f"Dialogue: 10,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Brand,,0,0,0,,DARK MIND LAB"
    ]

    for idx, ch in enumerate(manifest["chapters"]):
        t0, t1, vo_dur = float(ch["start"]), float(ch["end"]), float(ch["vo_duration"])
        ch_title = esc_ass(ch.get("title", ""))[:52]
        if ch_title:
            show_end = min(t1 - 0.2, t0 + (3.8 if idx == 0 else 3.0))
            ev.append(
                f"Dialogue: 14,{fmt_ass_time(t0 + 0.15)},{fmt_ass_time(show_end)},ChTitle,,0,0,0,,"
                f"{{\\an5\\pos(960,118)\\fad(280,320)}}{ch_title}"
            )

        caps = ch.get("captions", [])
        if not caps:
            continue
        weights = [max(5, len(c[0] if isinstance(c, list) else str(c))) for c in caps]
        tot_w = max(1, sum(weights))
        cur, usable = t0 + 0.14, max(2.0, vo_dur - 0.45)
        for ci, item in enumerate(caps):
            ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
            cs, ce = cur, min(t1 - 0.06, cur + usable * (weights[ci] / tot_w))
            cur = ce
            ev.append(
                f"Dialogue: 20,{fmt_ass_time(cs)},{fmt_ass_time(ce)},SubMinimal,,0,0,0,,"
                f"{{\\an5\\pos(960,965)\\fad(100,80)}}{ctxt}"
            )

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def mix_audio(manifest: dict) -> Path:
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

    filters.append(
        f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.92:attack=5:release=50[aout]"
    )
    subprocess.run(
        [FFMPEG, "-y", *inputs, "-filter_complex", ";".join(filters), "-map", "[aout]", "-ar", "48000", "-ac", "2", str(out_wav)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return out_wav


def render_thumbnail(manifest: dict):
    """Generates clean high-CTR 1280x720 cinematic documentary YouTube Thumbnail from real video frame."""
    tw, th = 1280, 720
    base = Image.new("RGB", (tw, th), (8, 10, 14))
    broll_path = manifest["chapters"][0].get("broll_image")
    if broll_path and Path(broll_path).exists():
        broll = ImageOps.fit(Image.open(broll_path).convert("RGB"), (tw, th), method=Image.Resampling.LANCZOS)
        base = broll

    im = base.convert("RGBA")
    d = ImageDraw.Draw(im)
    # Clean cinematic dark gradient on left & bottom so Thai headline pops effortlessly
    for x in range(0, 880, 8):
        a = int(228 * (1.0 - x / 880.0))
        d.rectangle([(x, 0), (x + 8, th)], fill=(6, 8, 12, a))
    for y in range(460, th, 8):
        a = int(200 * ((y - 460) / 260.0))
        d.rectangle([(0, y), (tw, y + 8)], fill=(6, 8, 12, a))

    # Minimal accent bar next to headline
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
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print(f"[OK] Rendered 1280x720 real-cinema thumbnail -> {OUT_THUMB}", flush=True)


def main():
    manifest = json.loads((BUILD_DIR / "manifest.json").read_text(encoding="utf-8"))
    print(f"Rendering REAL LIVE-ACTION CINEMA DUAL-FORMAT episode {manifest['episode_id']} ({manifest['total_duration']:.1f}s @ {FPS}fps)...", flush=True)

    master_raw_16x9 = build_master_16x9_montage(manifest)
    master_wav = mix_audio(manifest)
    ass_16x9 = build_minimalist_ass_16x9(manifest)
    ass_9x16 = build_minimalist_ass_9x16(manifest)
    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")

    # 1) Full-screen 16:9 YouTube Cinema (1920x1080) borderless pure cinema + crisp minimalist subtitles
    vf_yt = f"ass='{ass_16x9}':fontsdir='{fonts_esc}',format=yuv420p"
    subprocess.run(
        [
            FFMPEG, "-y", "-i", str(master_raw_16x9), "-i", str(master_wav),
            "-vf", vf_yt,
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "19", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(OUT_YT_16X9),
        ],
        check=True,
    )
    print(f"[SUCCESS] YouTube 16:9 Cinema ({OUT_YT_16X9.stat().st_size/1e6:.1f} MB) -> {OUT_YT_16X9}", flush=True)

    # 2) 9:16 Facebook Minimalist Letterbox Cinema (1080x1920 pure #000000 + centered 1080x608 16:9 video at y=656)
    vf_fb = (
        f"scale=1080:608:flags=lanczos,"
        f"pad=1080:1920:0:656:color=black,"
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
    print(f"[SUCCESS] Facebook 9:16 Minimalist Cinema ({OUT_FB_9X16.stat().st_size/1e6:.1f} MB) -> {OUT_FB_9X16}", flush=True)

    render_thumbnail(manifest)


if __name__ == "__main__":
    main()
