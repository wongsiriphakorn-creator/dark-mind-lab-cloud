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
PLAYBOOK_PATH = ROOT / "viral_playbook.json"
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


# 20 rich adult Thai psychology subdomains aligned 1-to-1 with our 20 verified Shopee Mall Extra Comm books!
SUBDOMAINS = [
    "Body Language, Micro-expressions & Spotting Hidden Lies from Posture and Feet",
    "Workplace Politics, Toxic Coworkers & Quietly Handling Annoying People",
    "Boundaries, People-Pleasing & Having the Courage to Say No Without Guilt",
    "Influence, Persuasion & Subtle Mind Games People Use in Meetings",
    "Relationship Psychology, One-Sided Effort & What Nobody Teaches About Love",
    "Reading People Instantly, Mindreading Cues & Spotting Fake Smiles",
    "Executive Presence, Quiet Leadership & Earning Respect at Work",
    "Emotional Mastery, Staying Calm Under Provocation & High EQ in Adult Life",
    "Behavioral Money Traps, Impulse Spending & Retail Psychology",
    "Dark Psychology Secrets, Covert Manipulation & Psychological Defense",
    "Surviving Toxic People, Gaslighting & Silent Red Flags in Relationships",
    "Negotiation Tactics, Salary Bargaining & Never Losing Leverage",
    "Overthinking at Night, Perfectionism & Releasing Unnecessary Worry",
    "Everyday Communication Hacks, Instant Rapport & Speaking So People Listen",
    "Dopamine Traps, Smartphone Addiction & Reclaiming Deep Focus",
    "Cognitive Biases, Fast vs Slow Brain Traps & Smarter Life Decisions",
    "Quiet Confidence, Self-Respect & Overcoming Impostor Syndrome",
    "Wealth Mindset, Escaping the Rat Race & Financial Psychology",
    "Habit Loops, Breaking Procrastination & 1% Compounding Self-Discipline",
    "Self-Worth, Protecting Your Energy & Positive Psychological Resilience",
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
    ep_num_m = re.search(r"(\d+)", ep_id)
    ep_num = int(ep_num_m.group(1)) if ep_num_m else 2

    pb = json.loads(PLAYBOOK_PATH.read_text(encoding="utf-8")) if PLAYBOOK_PATH.exists() else {}
    hooks = pb.get("hook_formulas") or []
    structs = pb.get("story_structures") or []
    moods = pb.get("color_moods") or []
    frames = pb.get("reel_frame_modes") or []
    ctas = pb.get("share_ctas") or []

    hook_pick = hooks[ep_num % len(hooks)] if hooks else {"id": "pain_diagnosis", "name": "Diagnosis Hook", "instruction": "Open immediately with a sharp relatable pain hook."}
    struct_pick = structs[(ep_num // 1) % len(structs)] if structs else {"id": "5_hidden_traps", "name": "5 Hidden Traps", "instruction": "Ch1 Hook -> Ch2-6 five psychological mechanisms -> Ch7 defense."}
    mood_pick = moods[ep_num % len(moods)] if moods else {"id": "midnight_amber", "accent": "#F59E0B", "ffmpeg_grade": "eq=contrast=1.08:saturation=0.72:brightness=-0.04,colorbalance=rs=0.04:gs=0.01:bs=-0.04,vignette=PI/4.5:eval=init"}
    frame_pick = frames[ep_num % len(frames)] if frames else {"id": "letterbox_16x9", "box_w": 1080, "box_h": 608, "box_y": 656, "brand_y": 594, "sub_y": 1328}
    cta_pick = ctas[ep_num % len(ctas)] if ctas else "กดเซฟคลิปนี้ไว้เตือนสติ หรือแชร์ให้คนที่คุณเป็นห่วงดูนะครับ"

    system_prompt = (
        "You are the lead Thai scriptwriter for the high-retention adult psychology & mindset documentary channel "
        "'รหัสจิตวิทยา - Dark Mind Lab' (target audience: Thai working adults aged 22-45, Netflix/Vox dark documentary style, "
        "deeply relatable, zero robotic clichés, engineered for high watch-time, saves, and shares). "
        "You ALWAYS return ONLY strictly valid JSON with no markdown fences and no commentary."
    )

    user_prompt = f"""Write a complete 5-minute (~310-340 seconds spoken) Thai Dark Psychology / Mindset documentary episode for:
- Episode ID: {ep_id}
- Topic: {topic}
- Core Concepts to Cover: {angle}

MANDATORY ANTI-MONOTONY VIRAL PLAYBOOK FOR THIS EPISODE (Do NOT repeat generic formulas!):
- **Opening 3-Second Hook Formula ({hook_pick['name']}):** {hook_pick['instruction']}
- **NEVER** start with "สวัสดีครับ วันนี้เราจะมา..." — hit the psychological Hook on the very first second!
- **NO ENGLISH ACADEMIC JARGON IN HEADLINE/HOOK:** NEVER put academic terms like "Halo Effect", "Zeigarnik Effect", "Cognitive Bias" in `youtube_title`, Chapter 1 `title`, or the first 3 seconds — always describe the raw, painful, relatable everyday Thai adult moment (target audience: 88% aged 25-54)!
- **Storytelling Arc ({struct_pick['name']}):** {struct_pick['instruction']}
- **Natural High-Class Closing (NO FORCED CTAs!):** Include at least ONE hauntingly relatable, quotable 'mirror truth' line. End Chapter 7 using this natural closing style: "{cta_pick}". **STRICTLY FORBID** forced robotic commands like "พิมพ์ 'เคย' หรือ 'ไม่เคย'", "พิมพ์เลข 1", "กดไลก์กดแชร์กดติดตาม" in the spoken voiceover — make viewers genuinely respect the channel and WANT to follow on their own! (Put a gentle, natural conversational question in `facebook_caption` / `youtube_description` instead.)

Requirements:
1. Exactly 7 chapters following the chosen Storytelling Arc above:
   - Chapter 1: Magnetic 3-Second Hook (using {hook_pick['name']}) + open curiosity loop
   - Chapters 2 to 6: 5 distinct, fresh psychological mechanisms / signs / myth-reversals (vivid real Thai adult life examples, zero filler)
   - Chapter 7: Actionable Defense/Mindset Rule + sharp share-trigger closing (no rambling outro!)
2. Spoken Thai (`text`) for each chapter:
   - Natural Bangkok adult documentary narrator style using "คุณ" and polite "ครับ"
   - 125-155 Thai words per chapter (so all 7 chapters total ~5 minutes of smooth speech!)
   - Spell out numbers in spoken Thai words inside `text` (e.g., "เจ็ดสิบแปดเปอร์เซ็นต์", "ยี่สิบสี่ชั่วโมง") so TTS reads fluently with zero glitches!
   - Include 2-3 `<short pause>` tags per chapter at dramatic beats.
   - NO markdown symbols (`**`, `#`, `*`), NO parentheses, NO brackets inside `text`.
3. **TRIPLE-HYBRID OPENDURIAN FAST-CUT BEAT-BY-BEAT SYNC (`beats`):**
   - Break EACH chapter's spoken `text` chronologically into **8 short 4-5 second beats** (`beats` array of 8 objects) so every single spoken sentence cuts IMMEDIATELY to a matching visual + dual-layer kinetic Thai caption!
   - **TRIPLE-HYBRID VISUAL MIX PER CHAPTER (CRITICAL!):** Across the 8 beats of EACH chapter, combine ALL 3 visual formats intentionally:
     * **5-6 beats (`"visual_mode": "real_video"`):** Everyday live-action movement from Pixabay (always use `"real_video"` on Beat 1 of Chapter 1 for instant motion!).
     * **1 beat (`"visual_mode": "ai_photo"`):** High-emotion relatable Thai adult cinema scene (e.g., lying in bed scrolling phone at night, office meeting tension, subtle body language under table, dramatic reveal) — write a vivid English `"ai_prompt"` (describe Thai adult subject, expression, setting, lighting; NO text inside image!).
     * **1 beat (`"visual_mode": "ai_cartoon"`):** Crystal-clear 2D editorial cartoon psychology metaphor/diagram (e.g., shadowy puppet-master pulling golden strings, glowing emotional brain pulled by a magnet, smiling mask hiding cold eyes, cartoon feet pointing to exit door, emerald energy shield blocking toxic arrows) — write a vivid English `"ai_prompt"` (describe 2D cartoon characters/objects and visual metaphor clearly; NO text or speech words inside image!).
   - Each beat object MUST contain:
     - `"caption"`: short natural Thai subtitle phrase matching that exact 4-5s beat (max 30 chars)
     - `"pop_word"`: 1-3 punchy Thai highlight words from `caption` (max 14 chars, e.g. `"แฮ็กสมอง"`, `"ปลายเท้าชี้"`, `"โดนเอาเปรียบ"`) that pop BIG in bright yellow mid-screen! (Leave `""` on calm connective beats so pops feel impactful on ~60% of beats.)
     - `"visual_mode"`: `"real_video"` | `"ai_photo"` | `"ai_cartoon"` (EXACTLY 1 `"ai_photo"` + 1 `"ai_cartoon"` per chapter, rest `"real_video"`!)
     - `"visual_query"`: **EXACTLY 2 simple concrete visual English words** that Pixabay actually has real film footage of, LITERALLY depicting what that beat says! (Required on EVERY beat as fallback too: e.g. `"business meeting"`, `"office laptop"`, `"human eye"`, `"man thinking"`, `"cafe conversation"`, `"counting money"`, `"credit card"`, `"smartphone night"`, `"couple talking"`, `"shopping mall"`, `"chess game"`, `"reading book"`, `"writing notebook"`, `"serious man"`, `"walking city"`.)
     - `"ai_prompt"`: vivid 1-sentence English visual scene prompt ONLY when `visual_mode` is `"ai_photo"` or `"ai_cartoon"` (otherwise `""`).
   - Also output `topic_category`: one of `"money"`, `"workplace"`, `"relationship"`, `"negotiation"`, `"body_language"`, `"habits"`, `"marketing"`, `"psychology"`.

Return ONLY this exact JSON schema:
{{
  "episode_id": "{ep_id}",
  "topic_category": "money | workplace | relationship | negotiation | body_language | habits | marketing | psychology",
  "youtube_title": "{ep_id}: ... (max 95 chars, compelling everyday Thai title, NO English academic jargon)",
  "youtube_description": "3 short engaging Thai paragraphs + 1-word binary comment question + hashtags",
  "facebook_caption": "Punchy Thai Facebook Reels caption + 1-word binary comment CTA + 5 hashtags",
  "tags": ["จิตวิทยา", "จิตวิทยาด้านมืด", "พัฒนาตัวเอง", "รหัสจิตวิทยา", "...3 more topic tags"],
  "thumbnail": {{
    "badge": "{ep_id} • DARK MIND LAB",
    "line1": "2-4 punchy Thai words",
    "line2": "2-4 punchy Thai words (yellow highlight)",
    "sub": "short subline max 34 chars"
  }},
  "chapters": [
    {{
      "kicker": "{ep_id} • DARK MIND LAB",
      "title": "short Thai chapter headline (max 34 chars, NO English jargon)",
      "title_hl": "exact substring of title to highlight in yellow",
      "sub": "short Thai subheadline (max 38 chars)",
      "style": "sharp, engaging, warm Thai adult psychology storyteller (OpenDurian How-To energy)",
      "text": "125-155 spoken Thai words with <short pause>",
      "beats": [
        {{"caption": "short phrase 1", "pop_word": "คำเน้น1", "visual_mode": "real_video", "visual_query": "two words", "ai_prompt": ""}},
        {{"caption": "short phrase 2", "pop_word": "คำเน้น2", "visual_mode": "ai_photo", "visual_query": "two words", "ai_prompt": "A 30-year-old Thai corporate worker sitting across a cafe table noticing subtle tension, dramatic warm lighting"}},
        {{"caption": "short phrase 3", "pop_word": "คำเน้น3", "visual_mode": "ai_cartoon", "visual_query": "two words", "ai_prompt": "A sly dark-suited cartoon figure pulling golden puppet strings over an unsuspecting shopper"}}
      ]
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
            # Deterministic per-episode visual mood, framing, hook & music key rotation (360 non-repeating combos!)
            script["theme_index"] = ep_num % 4
            script["music_key_index"] = ep_num % 4
            script["hook_style"] = hook_pick["id"]
            script["story_structure"] = struct_pick["id"]
            script["color_mood"] = mood_pick
            script["reel_frame_mode"] = frame_pick
            ep_accent = mood_pick.get("accent", "#F59E0B")

            # Bind deterministic visual archetypes & sanitize speech
            for idx, (cid, vis, accent, sfx) in enumerate(VISUAL_ARCHETYPES):
                ch = chapters[idx]
                ch["id"] = cid
                ch["visual"] = vis
                ch["accent"] = "#10B981" if idx == 6 else ep_accent
                ch["title_hl_color"] = ch["accent"]
                ch["sfx"] = sfx
                ch["text"] = clean_spoken_thai(ch["text"])
                if not ch.get("title_hl") or ch["title_hl"] not in ch.get("title", ""):
                    ch["title_hl"] = ch.get("title", "")[:10]
                beats = ch.get("beats") or []
                if beats:
                    # Enforce Triple-Hybrid quota per chapter: at most 1 ai_photo + 1 ai_cartoon (fits free 95 imgs/day Cloudflare quota!)
                    photo_used, cartoon_used = 0, 0
                    for bi, b in enumerate(beats):
                        vm = str(b.get("visual_mode") or "real_video").strip().lower()
                        if vm not in ("real_video", "ai_photo", "ai_cartoon"):
                            vm = "real_video"
                        if idx == 0 and bi == 0:
                            vm = "real_video"  # Frame 0 always opens with instant live motion!
                        if vm == "ai_photo":
                            if photo_used >= 1:
                                vm = "real_video"
                            else:
                                photo_used += 1
                        elif vm == "ai_cartoon":
                            if cartoon_used >= 1:
                                vm = "real_video"
                            else:
                                cartoon_used += 1
                        b["visual_mode"] = vm
                        b["ai_prompt"] = str(b.get("ai_prompt") or "").strip() if vm != "real_video" else ""
                    # Guarantee at least 1 ai_photo and 1 ai_cartoon per chapter if model forgot
                    if photo_used == 0 and len(beats) >= 3:
                        beats[2]["visual_mode"] = "ai_photo"
                        beats[2]["ai_prompt"] = f"Thai adult in modern Bangkok experiencing {ch.get('title', topic)} in a moody dramatic scene, expressive eyes"
                    if cartoon_used == 0 and len(beats) >= 6:
                        beats[5]["visual_mode"] = "ai_cartoon"
                        beats[5]["ai_prompt"] = f"Clear symbolic 2D cartoon psychology metaphor illustrating {ch.get('title', topic)} with expressive characters and glowing accents"

                    ch["captions"] = [[str(b.get("caption", "")).strip(), str(b.get("pop_word", "")).strip()] for b in beats if str(b.get("caption", "")).strip()]
                    ch["scene_queries"] = [str(b.get("visual_query", "")).strip() for b in beats if str(b.get("visual_query", "")).strip()]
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
