from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

GEMINI_CLI = shutil.which("gemini-api") or str(Path.home() / ".local" / "bin" / "gemini-api")
FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")

_SRT_CACHE: dict[str, list[tuple[float, float, str]]] = {}

_THAI_DIGITS = {
    "0": "ศูนย์", "1": "หนึ่ง", "2": "สอง", "3": "สาม", "4": "สี่",
    "5": "ห้า", "6": "หก", "7": "เจ็ด", "8": "แปด", "9": "เก้า",
}


def _norm_thai(text: str) -> str:
    s = re.sub(r"<[^>]+>", "", str(text or ""))
    s = re.sub(r"[\s\.,!?;:\-\—–\"'()\[\]{}…/\\|•·🎬🌿📚✨🛒]+", "", s).lower()
    for d, w in _THAI_DIGITS.items():
        s = s.replace(d, w)
    return s


def _parse_srt_time(ts: str) -> float:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", ts.strip())
    if not m:
        return 0.0
    h, mn, sc, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    return h * 3600.0 + mn * 60.0 + sc + ms / 1000.0


def parse_srt_text(srt_text: str) -> list[tuple[float, float, str]]:
    segments: list[tuple[float, float, str]] = []
    blocks = re.split(r"\r?\n\r?\n+", srt_text.strip())
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        time_line_idx = 1 if "-->" in lines[1] else (0 if "-->" in lines[0] else -1)
        if time_line_idx == -1:
            continue
        parts = lines[time_line_idx].split("-->")
        if len(parts) != 2:
            continue
        t0 = _parse_srt_time(parts[0])
        t1 = _parse_srt_time(parts[1])
        txt = " ".join(lines[time_line_idx + 1 :]).strip()
        if txt and t1 > t0:
            segments.append((t0, t1, txt))
    return segments


def transcribe_audio_to_srt(audio_path: Path) -> list[tuple[float, float, str]]:
    """Transcribes local WAV/MP3 via gemini-api transcribe (gemini-transcribe-1) and caches segments."""
    if not audio_path or not audio_path.exists():
        return []
    key = str(audio_path.resolve())
    if key in _SRT_CACHE:
        return _SRT_CACHE[key]
    if not os.environ.get("GEMINI_API_KEY"):
        return []

    env = os.environ.copy()
    env["GEMINI_NO_KEYRING"] = "true"
    try:
        with tempfile.TemporaryDirectory(prefix="geosync_") as td:
            td_path = Path(td)
            tmp_mp3 = td_path / "vo.mp3"
            tmp_srt = td_path / "vo.srt"
            subprocess.run(
                [FFMPEG, "-y", "-i", str(audio_path), "-vn", "-ar", "16000", "-ac", "1", "-b:a", "48k", str(tmp_mp3)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            )
            res = subprocess.run(
                [GEMINI_CLI, "transcribe", "-i", str(tmp_mp3), "--format", "srt", "--no-speakers", "--out", str(tmp_srt)],
                capture_output=True, text=True, env=env, timeout=45,
            )
            if res.returncode == 0 and tmp_srt.exists():
                segs = parse_srt_text(tmp_srt.read_text(encoding="utf-8", errors="ignore"))
                if segs:
                    _SRT_CACHE[key] = segs
                    return segs
            else:
                err = (res.stderr or res.stdout).strip()[:160]
                print(f"  [AudioSync fallback] transcribe failed for {audio_path.name}: {err}", flush=True)
    except Exception as exc:
        print(f"  [AudioSync fallback] {audio_path.name}: {exc}", flush=True)
    return []


def align_beats_with_srt(
    beats_raw: list[dict],
    srt_segments: list[tuple[float, float, str]],
    total_dur: float,
    min_beat_dur: float = 1.0,
) -> list[tuple[float, float]] | None:
    """
    Aligns each beat's caption monotonically against real transcribed SRT segments.
    Returns list of (start_s, end_s) covering [0.0, total_dur] continuously, or None if alignment fails.
    """
    n = len(beats_raw)
    if n == 0 or not srt_segments:
        return None

    # Build continuous character-to-time map across the real spoken audio
    full_chars: list[str] = []
    char_times: list[float] = []
    for t0, t1, txt in srt_segments:
        norm = _norm_thai(txt)
        if not norm:
            continue
        L = len(norm)
        for ci, ch in enumerate(norm):
            frac = ci / max(1, L)
            full_chars.append(ch)
            char_times.append(t0 + (t1 - t0) * frac)

    full_text = "".join(full_chars)
    T = len(full_text)
    if T < 10:
        return None

    # Match each beat monotonically forward in full_text
    matched_starts: list[float | None] = [None] * n
    cursor = 0
    matched_count = 0

    for i, b in enumerate(beats_raw):
        cap = _norm_thai(b.get("caption") or "")
        if len(cap) < 3:
            continue

        # Search window: allow skipping ahead up to ~45% of remaining transcript
        rem_beats = max(1, n - i)
        max_advance = max(120, int((T - cursor) * min(0.65, 2.5 / rem_beats)))
        search_end = min(T, cursor + max_advance)
        window = full_text[cursor:search_end]
        if not window:
            continue

        found_rel: int | None = None
        # 1) Fast exact prefix anchor (10 chars -> 7 chars -> 5 chars)
        for plen in (10, 7, 5):
            if len(cap) >= plen:
                idx = window.find(cap[:plen])
                if idx != -1:
                    found_rel = idx
                    break

        # 2) Fuzzy sliding window fallback (handles minor transcription spelling variations)
        if found_rel is None:
            wlen = min(len(cap), len(window))
            if wlen >= 4:
                best_ratio = 0.0
                best_pos = -1
                step = 2 if len(window) > 60 else 1
                for pos in range(0, max(1, len(window) - wlen + 1), step):
                    cand = window[pos : pos + wlen]
                    r = difflib.SequenceMatcher(None, cap[:wlen], cand).ratio()
                    if r > best_ratio:
                        best_ratio = r
                        best_pos = pos
                if best_ratio >= 0.48 and best_pos >= 0:
                    found_rel = best_pos

        if found_rel is not None:
            abs_pos = cursor + found_rel
            matched_starts[i] = char_times[abs_pos]
            cursor = min(T - 1, abs_pos + max(4, min(len(cap) // 2, 18)))
            matched_count += 1

    # Require at least 40% of beats matched to trust audio alignment
    if matched_count < max(2, int(n * 0.4)):
        return None

    # Anchor first beat at 0.0 so frame 0 has zero dead gap
    starts: list[float] = [0.0] * n
    starts[0] = 0.0
    for i in range(1, n):
        if matched_starts[i] is not None:
            starts[i] = float(matched_starts[i])
        else:
            starts[i] = -1.0

    # Interpolate any unmatched beats smoothly between nearest matched neighbors
    weights = [max(5, len(_norm_thai(b.get("caption") or ""))) for b in beats_raw]
    i = 1
    while i < n:
        if starts[i] >= 0.0:
            i += 1
            continue
        prev_idx = i - 1
        prev_t = starts[prev_idx]
        nxt_idx = i + 1
        while nxt_idx < n and starts[nxt_idx] < 0.0:
            nxt_idx += 1
        nxt_t = starts[nxt_idx] if nxt_idx < n else total_dur
        span_w = sum(weights[prev_idx:nxt_idx])
        acc_w = 0
        for k in range(prev_idx + 1, nxt_idx):
            acc_w += weights[k - 1]
            starts[k] = prev_t + (nxt_t - prev_t) * (acc_w / max(1, span_w))
        i = nxt_idx

    # Enforce strictly monotonic starts with safe minimum beat duration
    eff_min = min(min_beat_dur, total_dur / max(1, n + 1))
    starts[0] = 0.0
    for i in range(1, n):
        max_allowed = total_dur - eff_min * (n - i)
        starts[i] = max(starts[i - 1] + eff_min, min(starts[i], max_allowed))

    out: list[tuple[float, float]] = []
    for i in range(n):
        s = round(starts[i], 3)
        e = round(total_dur if i == n - 1 else starts[i + 1], 3)
        out.append((s, max(s + 0.3, e)))
    return out


def compute_aligned_beat_timings(
    audio_path: Path | None,
    beats_raw: list[dict],
    total_dur: float,
    min_beat_dur: float = 1.0,
) -> tuple[list[tuple[float, float]], bool]:
    """
    Returns ([(start_s, end_s), ...], used_real_audio_sync).
    Uses real gemini-transcribe-1 SRT alignment when available; falls back cleanly to character weights.
    """
    n = len(beats_raw)
    if n == 0:
        return [], False

    if audio_path and audio_path.exists():
        segs = transcribe_audio_to_srt(audio_path)
        if segs:
            aligned = align_beats_with_srt(beats_raw, segs, total_dur, min_beat_dur=min_beat_dur)
            if aligned:
                return aligned, True

    # Graceful fallback: character-weighted distribution
    weights = [max(5, len(str(b.get("caption") or ""))) for b in beats_raw]
    tot_w = max(1, sum(weights))
    out: list[tuple[float, float]] = []
    cur = 0.0
    rem = total_dur
    for i in range(n):
        dur = round(rem, 3) if i == n - 1 else round(total_dur * (weights[i] / tot_w), 3)
        dur = max(1.0, dur)
        rem = max(0.2, rem - dur)
        out.append((round(cur, 3), round(cur + dur, 3)))
        cur += dur
    return out, False
