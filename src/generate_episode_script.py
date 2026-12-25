import difflib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUEUE_PATH = ROOT / "episodes_queue.json"
LOG_PATH = ROOT / "published_log.json"
AFFILIATE_PATH = ROOT / "affiliate_catalog.json"
BUILD_DIR = ROOT / "build"
BUILD_DIR.mkdir(parents=True, exist_ok=True)

GEMINI_CLI = shutil.which("gemini-api") or str(Path.home() / ".local" / "bin" / "gemini-api")

VISUAL_ARCHETYPES = [
    ("ch01_hook", "hook_puppet", "#EF4444", "boom"),
    ("ch02_tactic1", "decoy_bars", "#F59E0B", "boom"),
    ("ch03_tactic2", "maze_blueprint", "#EF4444", "whoosh"),
    ("ch04_tactic3", "fomo_oscilloscope", "#EF4444", "ping"),
    ("ch05_tactic4", "anchor_meters", "#F59E0B", "boom"),
    ("ch06_tactic5", "split_comparison", "#EF4444", "whoosh"),
    ("ch07_defense", "defense_shield", "#10B981", "boom"),
]


def call_gemini_text(prompt: str, system: str) -> str:
    models = ["gemini-helium", "gemini-3.5-flash-lite"]
    last_err = ""
    env = os.environ.copy()
    env["GEMINI_NO_KEYRING"] = "true"
    for model in models:
        for attempt in range(3):
            cmd = [
                GEMINI_CLI,
                "generate",
                prompt,
                "-m",
                model,
                "--system",
                system,
                "--stream=false",
                "-o",
                "json",
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, env=env)
            if res.returncode == 0 and res.stdout.strip():
                try:
                    data = json.loads(res.stdout)
                    chunks = []
                    for step in data.get("steps", []):
                        if step.get("type") == "model_output":
                            for c in step.get("content", []):
                                if c.get("type") == "text" and c.get("text"):
                                    chunks.append(c["text"])
                    text = "".join(chunks).strip()
                    if text:
                        return text
                except json.JSONDecodeError:
                    return res.stdout.strip()
            last_err = (res.stderr or res.stdout).strip()
            print(f"[Script Retry] model={model} attempt={attempt+1}: {last_err[:180]}", flush=True)
            time.sleep(12)
    raise RuntimeError(f"Gemini text generation failed: {last_err}")


def extract_json_object(raw: str) -> dict:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object found in response: {raw[:300]}")
    return json.loads(raw[start : end + 1])


def clean_spoken_thai(text: str) -> str:
    # Remove markdown formatting that TTS might read aloud; preserve <short pause>
    text = re.sub(r"[*_`#\[\]()]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


SUBDOMAINS = [
    "Behavioral Economics & Money Traps",
    "Workplace Politics & Office Manipulation",
    "Negotiation & High-Stakes Persuasion",
    "Body Language, Micro-expressions & Lie Detection",
    "Relationship Psychology & Attachment Dynamics",
    "Social Engineering, Scams & Digital Influence",
    "Cognitive Biases & Decision Science",
    "Power Dynamics, Status & Leadership Psychology",
    "Habit Loops, Dopamine & Attention Hijacking",
    "Marketing, Pricing & Consumer Mind Control",
]


def normalize_text(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(s or "").lower())


def is_too_similar(candidate: str, existing_list: list[str]) -> bool:
    cand_norm = normalize_text(candidate)
    if not cand_norm:
        return True
    for ex in existing_list:
        ex_norm = normalize_text(ex)
        if not ex_norm:
            continue
        if cand_norm == ex_norm or cand_norm in ex_norm or ex_norm in cand_norm:
            return True
        if difflib.SequenceMatcher(None, cand_norm, ex_norm).ratio() >= 0.58:
            return True
    return False


def ensure_next_episode() -> dict:
    queue = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
    published = json.loads(LOG_PATH.read_text(encoding="utf-8")) if LOG_PATH.exists() else []
    published_ids = {str(p.get("episode_id", "")).lower() for p in published}
    all_used_topics = [p.get("title", "") for p in published] + [q.get("topic", "") for q in queue]

    override_id = os.environ.get("EPISODE_ID", "").strip()
    if override_id:
        for item in queue:
            if item["episode_id"].lower() == override_id.lower():
                return item

    for item in queue:
        if item.get("status", "pending") == "pending" and item["episode_id"].lower() not in published_ids:
            return item

    # Queue exhausted -> auto-invent a 100% unique, non-repeating episode via Gemini!
    max_ep_num = 1
    for item in queue + published:
        m = re.search(r"(\d+)", str(item.get("episode_id", "")))
        if m:
            max_ep_num = max(max_ep_num, int(m.group(1)))
    next_num = max_ep_num + 1
    ep_id = f"EP.{next_num:02d}"
    domain = SUBDOMAINS[next_num % len(SUBDOMAINS)]

    for attempt in range(5):
        prompt = (
            f"Create ONE 100% ORIGINAL adult Thai Dark Psychology / Behavioral Economics video topic for {ep_id}.\n"
            f"Target Sub-domain: {domain}\n"
            f"STRICT RULE: It MUST be completely different in topic, angle, and title from EVERY single past episode below:\n"
            f"{json.dumps(all_used_topics, ensure_ascii=False)}\n"
            "Return ONLY valid JSON: {\"topic\": \"...\", \"angle\": \"5 distinct named psychological principles + 1 practical defense rule\"}"
        )
        raw = call_gemini_text(prompt, "Return ONLY raw valid JSON, no markdown.")
        invented = extract_json_object(raw)
        cand_topic = str(invented.get("topic", "")).strip()
        if not is_too_similar(cand_topic, all_used_topics):
            new_entry = {
                "episode_id": ep_id,
                "topic": cand_topic,
                "angle": str(invented.get("angle", "")).strip(),
                "status": "pending",
            }
            queue.append(new_entry)
            QUEUE_PATH.write_text(json.dumps(queue, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[Unique Topic Verified] {ep_id}: {cand_topic}", flush=True)
            return new_entry
        print(f"[Dedup Retry {attempt+1}] Rejected too-similar topic: {cand_topic}", flush=True)
        domain = SUBDOMAINS[(next_num + attempt + 1) % len(SUBDOMAINS)]

    raise RuntimeError("Could not invent a sufficiently unique non-repeating topic after 5 attempts.")


def generate_full_script(ep: dict) -> dict:
    ep_id = ep["episode_id"]
    topic = ep["topic"]
    angle = ep["angle"]

    system_prompt = (
        "You are the lead Thai scriptwriter for the adult Dark Psychology Noir documentary channel "
        "'รหัสจิตวิทยา - Dark Mind Lab' (target audience: Thai working adults aged 22-45, Netflix/Vox dark documentary style, "
        "sharp, intelligent, suspenseful, zero childish tone). "
        "You ALWAYS return ONLY strictly valid JSON with no markdown fences and no commentary."
    )

    user_prompt = f"""Write a complete 5-minute (~310-340 seconds spoken) Thai Dark Psychology documentary episode for:
- Episode ID: {ep_id}
- Topic: {topic}
- Core Concepts to Cover: {angle}

Requirements:
1. Exactly 7 chapters:
   - Chapter 1: Hook (relatable adult scenario + reveal why their brain gets hijacked)
   - Chapters 2 to 6: 5 distinct psychological tactics / mechanisms (each with a crisp English/Thai concept name, vivid real-life adult Thai example, and research insight)
   - Chapter 7: Practical Defense Rule + strong CTA asking viewers to comment 1-5, save the video, and follow '@รหัสจิตวิทยา - Dark Mind Lab'
2. Spoken Thai (`text`) for each chapter:
   - Natural Bangkok adult documentary narrator style using "คุณ" and polite "ครับ"
   - 125-155 Thai words per chapter (so all 7 chapters total ~5 minutes of smooth speech!)
   - Spell out numbers in spoken Thai words inside `text` (e.g., "เจ็ดสิบแปดเปอร์เซ็นต์", "ยี่สิบสี่ชั่วโมง") so TTS reads fluently with zero glitches!
   - Include 2-3 `<short pause>` tags per chapter at dramatic beats.
   - NO markdown symbols (`**`, `#`, `*`), NO parentheses, NO brackets inside `text`.
3. Kinetic subtitles (`captions`): 6 to 8 short punchy Thai subtitle lines per chapter (max 38 characters per line), each as `[full_line, highlight_phrase]` where `highlight_phrase` is an exact substring of `full_line`.
4. Dynamic infographic labels (`diagram`) for each chapter (short punchy Thai, max 24 chars per label):
   - Ch1 (`hook_puppet`): {{"badge": "2-4 words"}}
   - Ch2 (`decoy_bars`): {{"col1_top": "short", "col1_bot": "short", "col2_top": "short", "col2_bot": "short", "col3_top": "short", "col3_bot": "short", "arrow_label": "short", "bar_label": "short stat label", "bar_pct": 78}}
   - Ch3 (`maze_blueprint`): {{"entry": "จุดเริ่ม", "goal": "เป้าหมายจริง", "lane1": "ด่าน 1: ...", "lane2": "ด่าน 2: ...", "lane3": "ด่าน 3: ...", "footer": "สรุปสั้น 1 บรรทัด"}}
   - Ch4 (`fomo_oscilloscope`): {{"top_label": "ALERT", "metric_big": "00:04:59", "row1": "short warning 1", "row2": "short warning 2", "cta_btn": "กับดักอารมณ์", "wave_label": "ระดับความเครียด / อะดรีนาลีน"}}
   - Ch5 (`anchor_meters`): {{"top_tag": "ภาพลวงตา", "strike_val": "ค่าหลอก", "real_val": "ความจริง", "meter1_label": "เหตุผล", "meter1_val": "ลดลง", "meter2_label": "อารมณ์", "meter2_val": "90%", "meter2_pct": 90}}
   - Ch6 (`split_comparison`): {{"left_title": "ฝั่ง A", "left_mid": "คำสั้น", "left_sub": "ผลกระทบสูง", "right_title": "ฝั่ง B", "right_mid": "คำสั้น", "right_sub": "ไร้สัญญาณเตือน", "stat_label": "ความต่างที่งานวิจัยพบ", "stat_val": "+80%", "stat_pct": 80}}
   - Ch7 (`defense_shield`): {{"shield_big": "3 วิ", "shield_sub": "DEFENSE", "cta_bar": "กดเซฟไว้เตือนสติ • กดติดตาม @รหัสจิตวิทยา"}}

Return ONLY this exact JSON schema:
{{
  "episode_id": "{ep_id}",
  "youtube_title": "{ep_id}: ... (max 95 chars, compelling Thai click-worthy title)",
  "youtube_description": "3 short engaging Thai paragraphs + comment question + hashtags",
  "facebook_caption": "Punchy Thai Facebook Reels/Video caption + comment CTA + 6 hashtags",
  "tags": ["จิตวิทยา", "จิตวิทยาด้านมืด", "พัฒนาตัวเอง", "รหัสจิตวิทยา", "...3 more topic tags"],
  "thumbnail": {{
    "badge": "{ep_id} • DARK PSYCHOLOGY",
    "line1": "2-4 punchy Thai words",
    "line2": "2-4 punchy Thai words (red/gold highlight)",
    "sub": "short subline max 34 chars"
  }},
  "chapters": [
    {{
      "kicker": "{ep_id} • DARK PSYCHOLOGY",
      "title": "short Thai chapter headline (max 24 chars)",
      "title_hl": "exact substring of title to highlight",
      "sub": "short Thai subheadline (max 38 chars)",
      "broll_query": "2-3 English documentary photo keywords (e.g. 'corporate meeting shadow', 'chess board', 'stock market chart', 'smartphone night')",
      "style": "calm, deep, intriguing Netflix documentary narrator",
      "text": "125-155 spoken Thai words with <short pause>",
      "captions": [["short line 1", "highlight 1"], ["short line 2", "highlight 2"]],
      "diagram": {{}}
    }}
  ]
}}"""

    for attempt in range(3):
        raw = call_gemini_text(user_prompt, system_prompt)
        try:
            script = extract_json_object(raw)
            chapters = script.get("chapters", [])
            if len(chapters) != 7:
                raise ValueError(f"Expected 7 chapters, got {len(chapters)}")
            # Deterministic per-episode visual theme & music key variation (zero repetition!)
            ep_num_m = re.search(r"(\d+)", ep_id)
            ep_num = int(ep_num_m.group(1)) if ep_num_m else 2
            script["theme_index"] = ep_num % 4
            script["music_key_index"] = ep_num % 4

            # Bind deterministic visual archetypes & sanitize speech
            for idx, (cid, vis, accent, sfx) in enumerate(VISUAL_ARCHETYPES):
                ch = chapters[idx]
                ch["id"] = cid
                ch["visual"] = vis
                ch["accent"] = accent
                ch["title_hl_color"] = accent
                ch["sfx"] = sfx
                ch["text"] = clean_spoken_thai(ch["text"])
                if not ch.get("title_hl") or ch["title_hl"] not in ch.get("title", ""):
                    ch["title_hl"] = ch.get("title", "")[:10]
                if not ch.get("captions"):
                    ch["captions"] = [[ch["title"], ch["title_hl"]]]
                ch.setdefault("diagram", {})
            script["episode_id"] = ep_id
            script["youtube_title"] = str(script.get("youtube_title", f"{ep_id}: {topic}"))[:100]
            return script
        except Exception as exc:
            print(f"[Script Validation Retry {attempt+1}] {exc}", flush=True)
            time.sleep(5)

    raise RuntimeError("Failed to produce valid 7-chapter JSON script after 3 attempts.")


def build_affiliate_block(topic: str, angle: str) -> tuple[str, str]:
    """Matches episode topic to best-fit Thai psychology/finance book and builds Affiliate CTA block if a real URL is configured."""
    if not AFFILIATE_PATH.exists():
        return "", ""
    catalog = json.loads(AFFILIATE_PATH.read_text(encoding="utf-8"))
    haystack = f"{topic} {angle}".lower()
    chosen = catalog.get("default_book", {})
    for b in catalog.get("books", []):
        if any(kw.lower() in haystack for kw in b.get("keywords", [])):
            chosen = b
            break

    shopee = (chosen.get("shopee_url") or os.environ.get("DEFAULT_SHOPEE_AFFILIATE_URL", "")).strip()
    lazada = (chosen.get("lazada_url") or os.environ.get("DEFAULT_LAZADA_AFFILIATE_URL", "")).strip()
    if not shopee and not lazada:
        return "", ""

    lines = [
        "",
        "—",
        chosen.get("cta_text", "📚 หนังสือแนะนำสำหรับตอนนี้:"),
        f"📖 {chosen.get('book_title', 'จิตวิทยาสายดาร์ก')}",
    ]
    if shopee:
        lines.append(f"🛒 พิกัด Shopee: {shopee}")
    if lazada:
        lines.append(f"🛒 พิกัด Lazada: {lazada}")

    block = "\n".join(lines)
    comment = (
        f"📌 สำหรับคนที่อยากศึกษาเรื่องนี้แบบเจาะลึก {chosen.get('cta_text', 'แนะนำหนังสือเล่มนี้ครับ:')}\n"
        f"📖 {chosen.get('book_title', '')}\n"
        + (f"🛒 Shopee: {shopee}\n" if shopee else "")
        + (f"🛒 Lazada: {lazada}\n" if lazada else "")
        + "เพื่อนๆ เคยเจอข้อไหนในชีวิตจริง คอมเมนต์คุยกันได้เลยครับ 👇"
    ).strip()
    return block, comment


def main():
    ep = ensure_next_episode()
    print(f"Generating script for {ep['episode_id']}: {ep['topic']}", flush=True)
    script = generate_full_script(ep)
    aff_block, pinned_comment = build_affiliate_block(ep["topic"], ep["angle"])
    if aff_block:
        script["youtube_description"] = script["youtube_description"].rstrip() + "\n" + aff_block
        script["facebook_caption"] = script["facebook_caption"].rstrip() + "\n" + aff_block
        script["pinned_comment"] = pinned_comment
        print("[OK] Attached topic-matched Affiliate book CTA to descriptions & comment", flush=True)
    else:
        script["pinned_comment"] = ""
    out_path = BUILD_DIR / "episode_script.json"
    out_path.write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Saved episode script -> {out_path}", flush=True)


if __name__ == "__main__":
    main()
