from __future__ import annotations

import base64
import os
import shutil
import subprocess
import time
from pathlib import Path
import requests

FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
FPS = 24

CARTOON_STYLE_PREFIX = (
    "Modern sleek 2D editorial cartoon illustration for an adult psychology explainer video, "
    "clean crisp black ink outlines, rich flat cel-shading, expressive stylish 2D animated character art, "
    "dark midnight navy and deep slate background with warm golden-yellow and coral-red accent highlights, "
    "clean center-focused composition, zero text, zero letters, zero speech words, no watermark. "
)

CINEMA_PHOTO_STYLE_PREFIX = (
    "Ultra-realistic cinematic film still, shot on 35mm lens, shallow depth of field, "
    "Southeast Asian Thai adult setting in modern Bangkok, dramatic natural rim lighting, "
    "deep dark teal and warm amber Netflix documentary color grading, clean center-focused composition, "
    "photorealistic, zero text, zero letters, no watermark. "
)

CARTOON_GRADE = "eq=contrast=1.04:saturation=1.06:brightness=-0.02,vignette=PI/6.0:eval=init"
PHOTO_GRADE = "eq=contrast=1.06:saturation=0.92:brightness=-0.02,vignette=PI/5.0:eval=init,noise=alls=4:allf=t"


def has_cloudflare_ai() -> bool:
    return bool(
        os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        and os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    )


def build_styled_prompt(raw_prompt: str, style: str) -> str:
    clean = " ".join(str(raw_prompt or "").strip().split())
    if not clean:
        clean = "A thoughtful Thai adult in a moody modern office realizing a hidden psychological truth"
    prefix = CARTOON_STYLE_PREFIX if style == "ai_cartoon" else CINEMA_PHOTO_STYLE_PREFIX
    return prefix + clean


def generate_cf_image(
    prompt: str,
    style: str,
    out_path: Path,
    width: int = 1024,
    height: int = 1024,
    seed: int | None = None,
) -> Path | None:
    """
    Generates a watermark-free photorealistic cinema still ('ai_photo') or 2D editorial cartoon ('ai_cartoon')
    via Cloudflare Workers AI free tier (@cf/black-forest-labs/flux-2-klein-4b, fallback flux-1-schnell).
    Returns out_path on success, or None cleanly so the pipeline falls back to verified Pixabay HD video.
    """
    acc = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    tok = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not acc or not tok:
        return None

    full_prompt = build_styled_prompt(prompt, style)
    headers = {"Authorization": f"Bearer {tok}"}
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # 1) Primary: FLUX.2 Klein 4B (~104 neurons/MP -> ~95 free images/day, sharp 2D + photorealism!)
    url_f2 = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-2-klein-4b"
    files = {
        "prompt": (None, full_prompt),
        "width": (None, str(width)),
        "height": (None, str(height)),
        "steps": (None, "4"),
    }
    if seed is not None:
        files["seed"] = (None, str(int(seed)))

    for attempt in range(2):
        try:
            r = requests.post(url_f2, headers=headers, files=files, timeout=75)
            if r.status_code == 200:
                ct = r.headers.get("Content-Type", "")
                if "application/json" in ct:
                    img_b64 = (r.json().get("result") or {}).get("image")
                    if img_b64:
                        out_path.write_bytes(base64.b64decode(img_b64))
                        print(f"  [AI {style}] FLUX.2 -> {out_path.name} ({width}x{height})", flush=True)
                        return out_path
                elif len(r.content) > 10000:
                    out_path.write_bytes(r.content)
                    print(f"  [AI {style}] FLUX.2 bin -> {out_path.name} ({width}x{height})", flush=True)
                    return out_path
            elif r.status_code in (401, 403, 429):
                print(f"  [AI Quota/Auth {r.status_code}] {r.text[:160]} — falling back to Pixabay video", flush=True)
                return None
            else:
                print(f"  [AI Retry {attempt+1}] HTTP {r.status_code}: {r.text[:140]}", flush=True)
                time.sleep(2)
        except Exception as exc:
            print(f"  [AI Error {attempt+1}] {exc}", flush=True)
            time.sleep(2)

    # 2) Secondary fallback: FLUX.1 Schnell (JSON payload)
    url_f1 = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/@cf/black-forest-labs/flux-1-schnell"
    try:
        r = requests.post(
            url_f1,
            headers={**headers, "Content-Type": "application/json"},
            json={"prompt": full_prompt, "steps": 4},
            timeout=75,
        )
        if r.status_code == 200:
            img_b64 = (r.json().get("result") or {}).get("image")
            if img_b64:
                out_path.write_bytes(base64.b64decode(img_b64))
                print(f"  [AI {style}] FLUX.1 fallback -> {out_path.name}", flush=True)
                return out_path
    except Exception as exc:
        print(f"  [AI FLUX.1 Error] {exc}", flush=True)

    return None


def animate_ai_image_clip(
    img_path: Path,
    target_dur: float,
    out_mp4: Path,
    width: int,
    height: int,
    style: str = "ai_photo",
    move: str = "push_in",
    fps: int = FPS,
):
    """
    Animates an AI-generated still (2D Cartoon or Photorealistic Cinema) with jitter-free 1.5x oversampled
    24fps Ken Burns camera motion (push_in / pull_out / slow_pan_right) + tailored visual grading.
    """
    frames = max(24, int(round(target_dur * fps)))
    ow, oh = int(width * 1.5), int(height * 1.5)
    denom = max(1, frames - 1)

    if move == "pull_out":
        zp = f"zoompan=z='1.11-0.09*on/{denom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps={fps}"
    elif move == "slow_pan_right":
        zp = f"zoompan=z='1.09':x='(iw-iw/zoom)*on/{denom}':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps={fps}"
    else:  # push_in
        zp = f"zoompan=z='1.01+0.10*on/{denom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={width}x{height}:fps={fps}"

    grade = CARTOON_GRADE if style == "ai_cartoon" else PHOTO_GRADE
    vf = (
        f"scale={ow}:{oh}:force_original_aspect_ratio=increase:flags=lanczos,"
        f"crop={ow}:{oh},"
        f"{zp},"
        f"setsar=1,{grade},format=yuv420p"
    )
    cmd = [
        FFMPEG, "-y", "-i", str(img_path),
        "-t", f"{target_dur:.3f}", "-an", "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
