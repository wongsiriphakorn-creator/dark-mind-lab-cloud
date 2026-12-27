import asyncio
import json
import math
import os
import random
import shutil
import struct
import subprocess
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
AUDIO_DIR = BUILD_DIR / "audio"
AUDIO_DIR.mkdir(parents=True, exist_ok=True)

GEMINI_CLI = shutil.which("gemini-api") or str(Path.home() / ".local" / "bin" / "gemini-api")
FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home() / ".local" / "bin" / "ffprobe")

VOICE = "th-th-storyteller-1"
SR = 48000


def write_wav(path: Path, L: list[float], R: list[float]):
    n = min(len(L), len(R))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        buf = bytearray(n * 4)
        for i in range(n):
            l = max(-0.98, min(0.98, L[i]))
            r = max(-0.98, min(0.98, R[i]))
            struct.pack_into("<hh", buf, i * 4, int(l * 32767), int(r * 32767))
        wf.writeframes(buf)


def generate_dark_score_and_sfx(key_index: int = 0):
    """Original royalty-free 48s Dark Noir thriller score in 4 selectable minor keys + 3 cinematic SFX."""
    dur = 48.0
    n = int(dur * SR)
    L = [0.0] * n
    R = [0.0] * n
    # Rotate pitch ratio across 4 distinct cinematic minor keys (Cm, Dm, Am, F#m) so every episode sounds fresh!
    pitch_mult = [1.0, 1.12246, 0.84090, 0.70711][key_index % 4]
    tick_step = [0.75, 0.714, 0.789, 0.732][key_index % 4]
    base_chords = [
        (65.41, 98.00, 155.56),
        (51.91, 103.83, 155.56),
        (58.27, 87.31, 138.59),
        (49.00, 98.00, 146.83),
    ]
    chords = [(r * pitch_mult, f * pitch_mult, t * pitch_mult) for (r, f, t) in base_chords]
    for i in range(n):
        t = i / SR
        c_idx = int(t // 12.0) % len(chords)
        ct = t % 12.0
        root, fifth, top = chords[c_idx]
        env = min(1.0, ct / 1.2) * min(1.0, (12.0 - ct) / 1.2)
        swell = (0.70 + 0.30 * math.sin(2 * math.pi * 0.16 * t)) * (0.45 + 0.55 * env)
        sub = 0.24 * math.sin(2 * math.pi * root * t) + 0.11 * math.sin(2 * math.pi * root * 2 * t)
        mid = 0.09 * math.sin(2 * math.pi * fifth * t + 0.35 * math.sin(0.6 * t))
        pad_l = 0.08 * math.sin(2 * math.pi * top * t)
        pad_r = 0.08 * math.sin(2 * math.pi * (top + 0.55) * t)
        L[i] = (sub + mid + pad_l) * swell
        R[i] = (sub + mid + pad_r) * swell

    rng = random.Random(2026 + key_index * 17)
    step = tick_step
    for k in range(int(dur / step)):
        pos = int(k * step * SR)
        tlen = min(int(0.032 * SR), n - pos)
        freq = 1280.0 if k % 2 == 0 else 940.0
        for j in range(tlen):
            t = j / SR
            s = (0.55 * math.sin(2 * math.pi * freq * t) + 0.45 * rng.uniform(-1, 1)) * math.exp(-t * 115.0) * 0.085
            L[pos + j] += s * (1.1 if k % 2 == 0 else 0.85)
            R[pos + j] += s * (0.85 if k % 2 == 0 else 1.1)

    base_motif = [
        (0.75, 261.63), (3.75, 311.13), (6.75, 392.00), (9.75, 293.66),
        (12.75, 207.65), (15.75, 261.63), (18.75, 311.13), (21.75, 293.66),
        (24.75, 261.63), (27.75, 349.23), (30.75, 311.13), (33.75, 261.63),
        (36.75, 246.94), (39.75, 293.66), (42.75, 392.00), (45.75, 246.94),
    ]
    motif = [(st, f * pitch_mult) for (st, f) in base_motif]
    for st, f in motif:
        pos = int(st * SR)
        plen = min(int(3.0 * SR), n - pos)
        for j in range(plen):
            t = j / SR
            env = min(1.0, t / 0.014) * math.exp(-t * 1.4)
            s = (0.76 * math.sin(2 * math.pi * f * t) + 0.24 * math.sin(2 * math.pi * 2 * f * t) * math.exp(-t * 3.2)) * env * 0.13
            L[pos + j] += s * 0.92
            R[pos + j] += s * 1.08

    al = 0.17
    yl, yr = 0.0, 0.0
    for i in range(n):
        yl += al * (L[i] - yl)
        yr += al * (R[i] - yr)
        L[i], R[i] = yl, yr

    write_wav(AUDIO_DIR / "dark_bgm_loop.wav", L, R)

    rng2 = random.Random(91)
    # Boom
    nb = int(0.85 * SR)
    lb = [0.0] * nb
    ph = 0.0
    for i in range(nb):
        t = i / SR
        f = 95.0 * math.exp(-t * 4.2) + 34.0
        ph += 2 * math.pi * f / SR
        env = min(1.0, t / 0.012) * math.exp(-t * 3.8)
        hit = rng2.uniform(-1, 1) * math.exp(-t * 35.0) * 0.25
        lb[i] = (0.85 * math.sin(ph) + hit) * env * 0.55
    write_wav(AUDIO_DIR / "sfx_boom.wav", lb, lb)

    # Whoosh
    nw = int(0.38 * SR)
    lw = [0.0] * nw
    lp = 0.0
    for i in range(nw):
        u = i / nw
        lp += (0.025 + 0.16 * math.sin(math.pi * u)) * (rng2.uniform(-1, 1) - lp)
        lw[i] = lp * (math.sin(math.pi * u) ** 1.6) * 0.48
    write_wav(AUDIO_DIR / "sfx_whoosh.wav", lw, lw)

    # Ping
    np_ = int(0.55 * SR)
    lp_ = [0.0] * np_
    for i in range(np_):
        t = i / SR
        env = min(1.0, t / 0.005) * math.exp(-t * 5.8)
        lp_[i] = (0.7 * math.sin(2 * math.pi * 1046.5 * t) + 0.3 * math.sin(2 * math.pi * 1568.0 * t)) * env * 0.32
    write_wav(AUDIO_DIR / "sfx_ping.wav", lp_, lp_)
    print("[OK] Generated dark_bgm_loop.wav + cinematic SFX", flush=True)


def get_dur(p: Path) -> float:
    return float(
        subprocess.check_output(
            [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(p)],
            text=True,
        ).strip()
    )


def synthesize_edge_fallback(text: str, out_wav: Path):
    import edge_tts

    clean_text = text.replace("<short pause>", "... ").replace("<long pause>", "... ")
    mp3_path = out_wav.with_suffix(".mp3")

    async def _run():
        comm = edge_tts.Communicate(clean_text, "th-TH-NiwatNeural", rate="-4%")
        await comm.save(str(mp3_path))

    asyncio.run(_run())
    subprocess.run(
        [FFMPEG, "-y", "-i", str(mp3_path), "-ar", "24000", "-ac", "1", str(out_wav)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    mp3_path.unlink(missing_ok=True)


def main():
    script = json.loads((BUILD_DIR / "episode_script.json").read_text(encoding="utf-8"))
    generate_dark_score_and_sfx(int(script.get("music_key_index", 0) or 0))
    chapters = script["chapters"]

    env = os.environ.copy()
    env["GEMINI_NO_KEYRING"] = "true"

    out_chapters = []
    cursor = 0.0
    for idx, ch in enumerate(chapters):
        cid = ch["id"]
        raw_wav = AUDIO_DIR / f"{cid}_raw.wav"
        clean_wav = AUDIO_DIR / f"{cid}.wav"
        made_api_call = False

        if not raw_wav.exists() or raw_wav.stat().st_size < 4000:
            made_api_call = True
            ok = False
            for model in ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]:
                for attempt in range(3):
                    cmd = [
                        GEMINI_CLI,
                        "tts",
                        ch["text"],
                        "-m",
                        model,
                        "-v",
                        VOICE,
                        "--language",
                        "th-TH",
                        "--style",
                        ch.get("style", "calm, deep, intriguing Netflix documentary narrator"),
                        "--out",
                        str(raw_wav),
                    ]
                    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
                    if res.returncode == 0 and raw_wav.exists() and raw_wav.stat().st_size > 4000:
                        ok = True
                        print(f"  [TTS OK] {cid} via {model}", flush=True)
                        break
                    err = (res.stderr or res.stdout).strip()
                    if "per day" in err.lower() or "daily" in err.lower():
                        print(f"  Daily cap on {model}, trying fallback...", flush=True)
                        break
                    print(f"  TTS retry {attempt+1} for {cid} ({model}): {err[:140]}", flush=True)
                    time.sleep(24)
                if ok:
                    break

            if not ok:
                print(f"  [Fallback] Using edge-tts th-TH-NiwatNeural for {cid}", flush=True)
                synthesize_edge_fallback(ch["text"], raw_wav)

        # Studio baritone polish (zero pitch/tempo distortion)
        subprocess.run(
            [
                FFMPEG, "-y",
                "-i", str(raw_wav),
                "-af",
                "silenceremove=start_periods=1:start_silence=0.05:start_threshold=-46dB,"
                "areverse,silenceremove=start_periods=1:start_silence=0.06:start_threshold=-46dB,areverse,"
                "highpass=f=68,equalizer=f=165:t=q:w=1.0:g=2.2,equalizer=f=3200:t=q:w=1.2:g=2.2,"
                "acompressor=threshold=-18dB:ratio=2.4:attack=10:release=90,"
                "loudnorm=I=-15:TP=-1.5:LRA=8,apad=pad_dur=0.55",
                "-ar", "48000", "-ac", "2",
                str(clean_wav),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        dur = get_dur(clean_wav)
        ch_dur = dur + (0.9 if idx == len(chapters) - 1 else 0.35)
        entry = dict(ch)
        entry["audio_file"] = str(clean_wav)
        entry["vo_duration"] = round(dur, 3)
        entry["start"] = round(cursor, 3)
        entry["duration"] = round(ch_dur, 3)
        entry["end"] = round(cursor + ch_dur, 3)
        out_chapters.append(entry)
        cursor += ch_dur
        print(f"  Chapter {cid}: {entry['start']:.1f}s -> {entry['end']:.1f}s ({entry['duration']:.1f}s)", flush=True)

        if made_api_call and idx < len(chapters) - 1:
            time.sleep(21)

    manifest = {
        "episode_id": script["episode_id"],
        "topic_category": script.get("topic_category", "psychology"),
        "hook_style": script.get("hook_style", "pain_diagnosis"),
        "story_structure": script.get("story_structure", "5_hidden_traps"),
        "color_mood": script.get("color_mood") or {},
        "reel_frame_mode": script.get("reel_frame_mode") or {},
        "theme_index": int(script.get("theme_index", 0) or 0),
        "music_key_index": int(script.get("music_key_index", 0) or 0),
        "youtube_title": script["youtube_title"],
        "youtube_description": script["youtube_description"],
        "facebook_caption": script["facebook_caption"],
        "pinned_comment": script.get("pinned_comment", ""),
        "tags": script.get("tags", []),
        "thumbnail": script.get("thumbnail", {}),
        "total_duration": round(cursor, 3),
        "chapters": out_chapters,
    }
    mpath = BUILD_DIR / "manifest.json"
    mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Total duration: {cursor:.2f}s ({cursor/60:.2f} min) -> {mpath}", flush=True)


if __name__ == "__main__":
    main()
