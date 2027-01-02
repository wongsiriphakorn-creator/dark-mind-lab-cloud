from __future__ import annotations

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
        "body": "Auto-created for Facebook (9:16) streaming transfer; auto-deleted after transfer.",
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


def get_youtube_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"YouTube OAuth token refresh failed ({resp.status_code}): {resp.text[:300]}")
    return resp.json()["access_token"]


def verify_youtube_direct_auth(access_token: str) -> str:
    resp = requests.get(
        "https://www.googleapis.com/youtube/v3/channels",
        params={"part": "snippet", "mine": "true"},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=20,
    )
    resp.raise_for_status()
    items = resp.json().get("items", [])
    if not items:
        return "Authenticated (no channel snippet returned)"
    ch = items[0]
    return f"{ch['snippet'].get('title', 'Unknown')} ({ch.get('id', '')})"


def upload_youtube_direct(access_token: str, manifest: dict) -> dict:
    """Direct YouTube Data API v3 upload: 16:9 video + 1280x720 thumbnail + Affiliate comment (0 Zapier tasks!)."""
    file_size = VIDEO_YT_PATH.stat().st_size
    init_headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Length": str(file_size),
        "X-Upload-Content-Type": "video/mp4",
    }
    has_ai_photo = any(
        (b.get("visual_mode") == "ai_photo")
        and bool(b.get("ai_image_16x9") or b.get("ai_image_9x16") or b.get("ai_image"))
        for ch in (manifest.get("chapters") or [])
        for b in (ch.get("beats") or [])
    )
    metadata = {
        "snippet": {
            "title": str(manifest["youtube_title"]).strip()[:100],
            "description": str(manifest["youtube_description"]).strip(),
            "tags": list(manifest.get("tags", [])),
            "categoryId": "27",
            "defaultLanguage": "th",
            "defaultAudioLanguage": "th",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": has_ai_photo,
            "embeddable": True,
            "publicStatsViewable": True,
            "license": "youtube",
        },
    }
    print(f"[YouTube Disclosure] containsSyntheticMedia={has_ai_photo}", flush=True)
    init_resp = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "true"},
        headers=init_headers,
        json=metadata,
        timeout=60,
    )
    if not init_resp.ok:
        raise RuntimeError(f"YouTube resumable init failed ({init_resp.status_code}): {init_resp.text[:400]}")
    upload_url = init_resp.headers["Location"]

    chunk_size = 8 * 1024 * 1024  # 8 MB chunks (must be multiple of 256 KB)
    video_data = None
    with open(VIDEO_YT_PATH, "rb") as f:
        offset = 0
        while offset < file_size:
            chunk = f.read(chunk_size)
            end = offset + len(chunk) - 1
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "video/mp4",
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {offset}-{end}/{file_size}",
            }
            put_resp = requests.put(upload_url, headers=headers, data=chunk, timeout=300)
            if put_resp.status_code in (200, 201):
                video_data = put_resp.json()
                break
            elif put_resp.status_code == 308:
                offset = end + 1
            else:
                raise RuntimeError(f"YouTube chunk upload failed ({put_resp.status_code}): {put_resp.text[:400]}")

    if not video_data or not video_data.get("id"):
        raise RuntimeError("YouTube upload completed without returning a video ID.")

    video_id = video_data["id"]
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    print(f"[OK] Direct YouTube 16:9 uploaded (0 Zapier tasks!): {yt_url}", flush=True)

    thumb_applied = False
    if THUMB_PATH.exists() and THUMB_PATH.stat().st_size > 1000:
        t_resp = requests.post(
            "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
            params={"videoId": video_id, "uploadType": "media"},
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "image/jpeg"},
            data=THUMB_PATH.read_bytes(),
            timeout=60,
        )
        if t_resp.ok:
            thumb_applied = True
            print(f"[OK] Direct YouTube custom thumbnail applied (1280x720)", flush=True)
        else:
            print(f"[WARN] YouTube thumbnail failed ({t_resp.status_code}): {t_resp.text[:200]}", flush=True)

    comment_posted = False
    pinned_comment = str(manifest.get("pinned_comment", "")).strip()
    if pinned_comment:
        c_resp = requests.post(
            "https://www.googleapis.com/youtube/v3/commentThreads",
            params={"part": "snippet"},
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {"snippet": {"textOriginal": pinned_comment}},
                }
            },
            timeout=30,
        )
        if c_resp.ok:
            comment_posted = True
            print("[OK] Direct YouTube Affiliate comment posted", flush=True)
        else:
            print(f"[WARN] YouTube comment failed ({c_resp.status_code}): {c_resp.text[:200]}", flush=True)

    return {
        "video_id": video_id,
        "video_url": yt_url,
        "thumbnail_applied": thumb_applied,
        "comment_posted": comment_posted,
    }


def mark_published(manifest: dict, slot: str, yt_result: dict | None = None):
    ep_id = manifest["episode_id"]
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    for item in queue:
        if item["episode_id"] == ep_id:
            item["status"] = "published"
    QUEUE_PATH.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    log = json.loads(LOG_PATH.read_text(encoding="utf-8")) if LOG_PATH.exists() else []
    bkk_tz = datetime.timezone(datetime.timedelta(hours=7))
    entry = {
        "episode_id": ep_id,
        "title": manifest["youtube_title"],
        "duration_sec": manifest["total_duration"],
        "formats": ["youtube_16x9", "facebook_9x16"],
        "published_at": datetime.datetime.now(bkk_tz).isoformat(timespec="seconds"),
        "slot": slot,
    }
    if yt_result and yt_result.get("video_url"):
        entry["youtube_url"] = yt_result["video_url"]
    log.append(entry)
    LOG_PATH.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    webhook_url = os.environ.get("ZAPIER_WEBHOOK_URL", "").strip()
    yt_client_id = os.environ.get("YOUTUBE_CLIENT_ID", "").strip()
    yt_client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET", "").strip()
    yt_refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN", "").strip()
    has_direct_yt = bool(yt_client_id and yt_client_secret and yt_refresh_token)

    dry_run = os.environ.get("DRY_RUN", "false").lower() == "true"
    targets = [t.strip().lower() for t in os.environ.get("TARGETS", "youtube,facebook").split(",") if t.strip()]
    slot = os.environ.get("PUBLISH_SLOT", "scheduled")

    if dry_run:
        assert VIDEO_YT_PATH.exists() and VIDEO_YT_PATH.stat().st_size > 100000, "Missing 16:9 YouTube video"
        assert VIDEO_FB_PATH.exists() and VIDEO_FB_PATH.stat().st_size > 100000, "Missing 9:16 Facebook video"
        assert THUMB_PATH.exists() and THUMB_PATH.stat().st_size > 10000, "Missing 1280x720 thumbnail"
        if has_direct_yt and "youtube" in targets:
            access_token = get_youtube_access_token(yt_client_id, yt_client_secret, yt_refresh_token)
            ch_info = verify_youtube_direct_auth(access_token)
            print(f"[DRY RUN OK] Direct YouTube API verified (0 Zapier tasks!): {ch_info}", flush=True)
        fb_targets = [t for t in targets if not (has_direct_yt and t == "youtube")]
        if fb_targets and webhook_url:
            payload = {
                "episode_id": manifest["episode_id"],
                "title": manifest["youtube_title"],
                "description": manifest["youtube_description"],
                "facebook_description": manifest["facebook_caption"],
                "tags": manifest.get("tags", []),
                "facebook_video_url": "https://example.com/dry-run-9x16.mp4",
                "privacy_status": "public",
                "targets": fb_targets,
                "dry_run": True,
            }
            r = requests.post(webhook_url, json=payload, timeout=30)
            r.raise_for_status()
            print(f"[DRY RUN OK] Zapier 1-task Facebook webhook ({r.status_code}) targets={fb_targets}", flush=True)
        print(
            f"[DRY RUN OK] Verified 16:9 ({VIDEO_YT_PATH.stat().st_size/1e6:.1f} MB) + "
            f"9:16 ({VIDEO_FB_PATH.stat().st_size/1e6:.1f} MB) + thumb",
            flush=True,
        )
        return

    yt_result = None
    zapier_targets = list(targets)

    # 1) Direct YouTube Data API v3 upload (0 Zapier tasks! Free 100 uploads/day!)
    if "youtube" in targets and has_direct_yt:
        access_token = get_youtube_access_token(yt_client_id, yt_client_secret, yt_refresh_token)
        yt_result = upload_youtube_direct(access_token, manifest)
        zapier_targets = [t for t in zapier_targets if t != "youtube"]

    # 2) Remaining targets (normally ONLY ["facebook"] = 1 Zapier task/episode = 60/100 free tasks/month!)
    if zapier_targets:
        if not webhook_url:
            raise RuntimeError("Missing ZAPIER_WEBHOOK_URL environment variable for remaining targets.")
        staging_repo = os.environ.get("STAGING_REPO", "").strip() or os.environ.get("GITHUB_REPOSITORY", "").strip()
        staging_token = os.environ.get("STAGING_TOKEN", "").strip() or os.environ.get("GITHUB_TOKEN", "").strip()
        if not staging_repo or not staging_token:
            raise RuntimeError("Missing GITHUB_REPOSITORY or GITHUB_TOKEN for temporary transfer asset.")

        tag = f"temp-{manifest['episode_id'].lower().replace('.', '')}-{int(time.time())}"
        release = create_temp_release(staging_repo, staging_token, tag)
        release_id = release["id"]
        upload_tmpl = release["upload_url"]

        try:
            yt_url = upload_release_asset(upload_tmpl, staging_token, VIDEO_YT_PATH, "video/mp4") if "youtube" in zapier_targets else ""
            fb_url = upload_release_asset(upload_tmpl, staging_token, VIDEO_FB_PATH, "video/mp4") if "facebook" in zapier_targets else ""
            thumb_url = upload_release_asset(upload_tmpl, staging_token, THUMB_PATH, "image/jpeg") if "youtube" in zapier_targets else ""
            print(f"[OK] Staged assets for targets={zapier_targets} ({tag})", flush=True)

            payload = {
                "episode_id": manifest["episode_id"],
                "title": manifest["youtube_title"],
                "description": manifest["youtube_description"],
                "facebook_description": manifest["facebook_caption"],
                "tags": manifest.get("tags", []),
                "youtube_video_url": yt_url,
                "facebook_video_url": fb_url,
                "video_url": fb_url or yt_url,
                "thumbnail_url": thumb_url,
                "pinned_comment": manifest.get("pinned_comment", "") if "youtube" in zapier_targets else "",
                "privacy_status": "public",
                "targets": zapier_targets,
                "dry_run": False,
            }
            r = requests.post(webhook_url, json=payload, timeout=30)
            r.raise_for_status()
            print(f"[OK] Triggered Zapier ({r.status_code}) for targets={zapier_targets}: {r.text[:200]}", flush=True)

            wait_sec = int(os.environ.get("CLEANUP_WAIT_SECONDS", "90"))
            print(f"Waiting {wait_sec}s for Facebook (9:16) transfer before cleanup...", flush=True)
            time.sleep(wait_sec)
        finally:
            cleanup_temp_release(staging_repo, staging_token, release_id, tag)

    mark_published(manifest, slot, yt_result=yt_result)


if __name__ == "__main__":
    main()
