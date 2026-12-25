import datetime
import json
import os
import time
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
QUEUE_PATH = ROOT / "episodes_queue.json"
LOG_PATH = ROOT / "published_log.json"

VIDEO_YT_PATH = BUILD_DIR / "episode_youtube_16x9.mp4"
VIDEO_FB_PATH = BUILD_DIR / "episode_facebook_9x16.mp4"
THUMB_PATH = BUILD_DIR / "thumbnail.jpg"
MANIFEST_PATH = BUILD_DIR / "manifest.json"


def gh_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def create_temp_release(repo: str, token: str, tag: str) -> dict:
    url = f"https://api.github.com/repos/{repo}/releases"
    payload = {
        "tag_name": tag,
        "name": f"Temporary staging transfer ({tag})",
        "body": "Auto-created for Zapier YouTube (16:9) + Facebook (9:16) streaming; auto-deleted after transfer.",
        "draft": False,
        "prerelease": True,
    }
    resp = requests.post(url, headers=gh_headers(token), json=payload, timeout=30)
    resp.raise_for_status()
    return resp.json()


def upload_release_asset(upload_url_tmpl: str, token: str, filepath: Path, content_type: str) -> str:
    upload_url = upload_url_tmpl.split("{")[0] + f"?name={filepath.name}"
    headers = gh_headers(token)
    headers["Content-Type"] = content_type
    with open(filepath, "rb") as f:
        resp = requests.post(upload_url, headers=headers, data=f, timeout=240)
    resp.raise_for_status()
    return resp.json()["browser_download_url"]


def cleanup_temp_release(repo: str, token: str, release_id: int, tag: str):
    try:
        requests.delete(
            f"https://api.github.com/repos/{repo}/releases/{release_id}",
            headers=gh_headers(token),
            timeout=20,
        )
        requests.delete(
            f"https://api.github.com/repos/{repo}/git/refs/tags/{tag}",
            headers=gh_headers(token),
            timeout=20,
        )
        print(f"[OK] Cleaned up temporary staging release & tag ({tag})", flush=True)
    except Exception as exc:
        print(f"[WARN] Cleanup failed (non-fatal): {exc}", flush=True)


def mark_published(manifest: dict, slot: str):
    ep_id = manifest["episode_id"]
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    for item in queue:
        if item["episode_id"] == ep_id:
            item["status"] = "published"
    QUEUE_PATH.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    log = json.loads(LOG_PATH.read_text(encoding="utf-8")) if LOG_PATH.exists() else []
    bkk_tz = datetime.timezone(datetime.timedelta(hours=7))
    log.append(
        {
            "episode_id": ep_id,
            "title": manifest["youtube_title"],
            "duration_sec": manifest["total_duration"],
            "formats": ["youtube_16x9", "facebook_9x16"],
            "published_at": datetime.datetime.now(bkk_tz).isoformat(timespec="seconds"),
            "slot": slot,
        }
    )
    LOG_PATH.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    webhook_url = os.environ.get("ZAPIER_WEBHOOK_URL", "").strip()
    if not webhook_url:
        raise RuntimeError("Missing ZAPIER_WEBHOOK_URL environment variable.")

    dry_run = os.environ.get("DRY_RUN", "false").lower() == "true"
    targets = [t.strip() for t in os.environ.get("TARGETS", "youtube,facebook").split(",") if t.strip()]
    slot = os.environ.get("PUBLISH_SLOT", "scheduled")

    if dry_run:
        assert VIDEO_YT_PATH.exists() and VIDEO_YT_PATH.stat().st_size > 100000, "Missing 16:9 YouTube video"
        assert VIDEO_FB_PATH.exists() and VIDEO_FB_PATH.stat().st_size > 100000, "Missing 9:16 Facebook video"
        assert THUMB_PATH.exists() and THUMB_PATH.stat().st_size > 10000, "Missing 1280x720 thumbnail"
        payload = {
            "episode_id": manifest["episode_id"],
            "title": manifest["youtube_title"],
            "description": manifest["youtube_description"],
            "facebook_description": manifest["facebook_caption"],
            "tags": manifest.get("tags", []),
            "youtube_video_url": "https://example.com/dry-run-16x9.mp4",
            "facebook_video_url": "https://example.com/dry-run-9x16.mp4",
            "thumbnail_url": "https://example.com/dry-run-thumb.jpg",
            "pinned_comment": manifest.get("pinned_comment", ""),
            "privacy_status": "public",
            "targets": targets,
            "dry_run": True,
        }
        r = requests.post(webhook_url, json=payload, timeout=30)
        r.raise_for_status()
        print(
            f"[DRY RUN OK] Verified 16:9 ({VIDEO_YT_PATH.stat().st_size/1e6:.1f} MB) + "
            f"9:16 ({VIDEO_FB_PATH.stat().st_size/1e6:.1f} MB) + thumb; webhook ({r.status_code}): {r.text[:160]}",
            flush=True,
        )
        return

    staging_repo = os.environ.get("STAGING_REPO", "").strip() or os.environ.get("GITHUB_REPOSITORY", "").strip()
    staging_token = os.environ.get("STAGING_TOKEN", "").strip() or os.environ.get("GITHUB_TOKEN", "").strip()
    if not staging_repo or not staging_token:
        raise RuntimeError("Missing GITHUB_REPOSITORY or GITHUB_TOKEN for temporary transfer asset.")

    tag = f"temp-{manifest['episode_id'].lower().replace('.', '')}-{int(time.time())}"
    release = create_temp_release(staging_repo, staging_token, tag)
    release_id = release["id"]
    upload_tmpl = release["upload_url"]

    try:
        yt_url = upload_release_asset(upload_tmpl, staging_token, VIDEO_YT_PATH, "video/mp4")
        fb_url = upload_release_asset(upload_tmpl, staging_token, VIDEO_FB_PATH, "video/mp4")
        thumb_url = upload_release_asset(upload_tmpl, staging_token, THUMB_PATH, "image/jpeg")
        print(f"[OK] Staged dual-format 16:9 + 9:16 + thumbnail assets ({tag})", flush=True)

        payload = {
            "episode_id": manifest["episode_id"],
            "title": manifest["youtube_title"],
            "description": manifest["youtube_description"],
            "facebook_description": manifest["facebook_caption"],
            "tags": manifest.get("tags", []),
            "youtube_video_url": yt_url,
            "facebook_video_url": fb_url,
            "video_url": yt_url,
            "thumbnail_url": thumb_url,
            "pinned_comment": manifest.get("pinned_comment", ""),
            "privacy_status": "public",
            "targets": targets,
            "dry_run": False,
        }
        r = requests.post(webhook_url, json=payload, timeout=30)
        r.raise_for_status()
        print(f"[OK] Triggered Zapier Dual-Format Publisher ({r.status_code}): {r.text[:200]}", flush=True)

        wait_sec = int(os.environ.get("CLEANUP_WAIT_SECONDS", "120"))
        print(f"Waiting {wait_sec}s for Zapier YouTube (16:9) + Facebook (9:16) transfer before cleanup...", flush=True)
        time.sleep(wait_sec)
        mark_published(manifest, slot)
    finally:
        cleanup_temp_release(staging_repo, staging_token, release_id, tag)


if __name__ == "__main__":
    main()
