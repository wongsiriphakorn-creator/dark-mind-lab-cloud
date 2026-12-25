import concurrent.futures
import json
import math
import os
import random
import shutil
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build"
AUDIO_DIR = BUILD_DIR / "audio"
FONTS_DIR = ROOT / "fonts"
OUT_VIDEO = BUILD_DIR / "episode.mp4"
OUT_THUMB = BUILD_DIR / "thumbnail.jpg"

FFMPEG = shutil.which("ffmpeg") or str(Path.home() / ".local" / "bin" / "ffmpeg")
W, H = 1080, 1920
FPS = 30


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


def ease_out_cubic(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 1.0 - (1.0 - u) ** 3


THEMES = [
    {"bg_top": (18, 24, 38), "bg_edge": (8, 10, 18)},   # 0: Obsidian Navy Noir
    {"bg_top": (26, 16, 26), "bg_edge": (11, 8, 14)},   # 1: Blood Velvet Noir
    {"bg_top": (14, 28, 34), "bg_edge": (7, 12, 16)},   # 2: Deep Midnight Cyan Noir
    {"bg_top": (24, 22, 16), "bg_edge": (10, 10, 8)},   # 3: Dark Gold Graphite Noir
]


def make_chapter_backdrop(visual: str, theme_index: int = 0) -> Image.Image:
    th = THEMES[theme_index % len(THEMES)]
    t0, e0 = th["bg_top"], th["bg_edge"]
    im = Image.new("RGBA", (W, H), (*e0, 255))
    d = ImageDraw.Draw(im)
    for y in range(0, H, 4):
        u = abs(y - 940) / 980.0
        r = int(t0[0] + (e0[0] - t0[0]) * u)
        g = int(t0[1] + (e0[1] - t0[1]) * u)
        b = int(t0[2] + (e0[2] - t0[2]) * u)
        d.rectangle([(0, y), (W, y + 4)], fill=(r, g, b, 255))

    grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for x in range(0, W, 90):
        gd.line([(x, 0), (x, H)], fill=(255, 255, 255, 8), width=1)
    for y in range(0, H, 90):
        gd.line([(0, y), (W, y)], fill=(255, 255, 255, 8), width=1)
    im.alpha_composite(grid)

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gld = ImageDraw.Draw(glow)
    if visual == "hook_puppet":
        gld.polygon([(440, 380), (640, 380), (960, 1400), (120, 1400)], fill=(245, 158, 11, 38))
        gld.ellipse([(220, 620), (860, 1260)], fill=(239, 68, 68, 46))
    elif visual == "decoy_bars":
        gld.polygon([(680, 420), (880, 420), (1020, 1260), (540, 1260)], fill=(245, 158, 11, 44))
        gld.ellipse([(600, 720), (960, 1140)], fill=(245, 158, 11, 62))
        gld.ellipse([(390, 820), (690, 1120)], fill=(239, 68, 68, 40))
    elif visual == "maze_blueprint":
        gld.ellipse([(140, 520), (940, 1260)], fill=(239, 68, 68, 34))
        gld.ellipse([(640, 520), (960, 820)], fill=(245, 158, 11, 52))
    elif visual == "fomo_oscilloscope":
        gld.ellipse([(200, 520), (880, 1240)], fill=(239, 68, 68, 52))
    elif visual == "anchor_meters":
        gld.ellipse([(180, 560), (900, 1180)], fill=(245, 158, 11, 48))
        gld.ellipse([(240, 540), (840, 860)], fill=(239, 68, 68, 36))
    elif visual == "split_comparison":
        gld.ellipse([(90, 660), (520, 1160)], fill=(239, 68, 68, 44))
        gld.ellipse([(560, 660), (990, 1160)], fill=(56, 189, 248, 46))
    elif visual == "defense_shield":
        gld.polygon([(420, 380), (660, 380), (920, 1340), (160, 1340)], fill=(16, 185, 129, 44))
        gld.ellipse([(260, 640), (820, 1200)], fill=(16, 185, 129, 55))

    glow = glow.filter(ImageFilter.GaussianBlur(radius=46))
    im.alpha_composite(glow)

    hud = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hud)
    hd.rectangle([(84, 102), (996, 108)], fill=(255, 255, 255, 42))
    bc = (16, 185, 129, 140) if visual == "defense_shield" else (245, 158, 11, 130)
    for (x0, y0, dx, dy) in [(54, 154, 34, 34), (W - 54, 154, -34, 34), (54, 1650, 34, -34), (W - 54, 1650, -34, -34)]:
        hd.line([(x0, y0), (x0 + dx, y0)], fill=bc, width=3)
        hd.line([(x0, y0), (x0, y0 + dy)], fill=bc, width=3)
    im.alpha_composite(hud)
    return im


def draw_floating_motes(d: ImageDraw.ImageDraw, t: float, accent_rgb=(245, 158, 11)):
    rng = random.Random(77)
    for i in range(24):
        bx = rng.randint(70, W - 70)
        by = rng.randint(420, 1480)
        r = 2 + (i % 3)
        y = 420 + ((by - 420 - int(t * (14 + (i % 4) * 5))) % 1060)
        x = bx + math.sin(t * 1.1 + i) * 14
        col = (*accent_rgb, 115) if i % 2 == 0 else (239, 68, 68, 95)
        d.ellipse([(x - r, y - r), (x + r, y + r)], fill=col)


def anim_hook_puppet(d: ImageDraw.ImageDraw, t: float, dur: float, diag: dict):
    draw_floating_motes(d, t)
    cx, cy = 540, 930
    for r, a in [(190, 95), (275, 58), (365, 32)]:
        d.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=(245, 158, 11, a), width=2)
    ang = (t * 28.0) % 360.0
    d.arc([(cx - 230, cy - 230), (cx + 230, cy + 230)], ang, ang + 95, fill=(239, 68, 68, 210), width=5)
    d.arc([(cx - 230, cy - 230), (cx + 230, cy + 230)], ang + 180, ang + 275, fill=(239, 68, 68, 210), width=5)

    sway = math.sin(t * 1.6) * 18.0
    tilt = math.sin(t * 1.6) * 16.0
    x1, y1 = 360 + sway, 545 - tilt
    x2, y2 = 720 + sway, 575 + tilt
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    d.line([(x1, y1), (x2, y2)], fill=(245, 158, 11, 235), width=8)
    d.line([(mx - 65, my + 34), (mx + 65, my - 34)], fill=(245, 158, 11, 235), width=8)
    d.ellipse([(mx - 10, my - 10), (mx + 10, my + 10)], fill=(239, 68, 68, 255))

    l_lift = -tilt * 0.65
    r_lift = tilt * 0.65
    strings = [
        ((mx, my), (540, 742)),
        ((x1 + 55, y1 + 8), (435, 920 + l_lift * 0.4)),
        ((x2 - 55, y2 - 8), (645, 920 + r_lift * 0.4)),
        ((x1 + 10, y1 + 2), (370, 1085 + l_lift)),
        ((x2 - 10, y2 - 2), (710, 1085 + r_lift)),
    ]
    for p0, p1 in strings:
        d.line([p0, p1], fill=(250, 204, 21, 155), width=2)
        d.ellipse([(p1[0] - 5, p1[1] - 5), (p1[0] + 5, p1[1] + 5)], fill=(239, 68, 68, 235))

    sil = (14, 18, 28, 255)
    rim = (245, 158, 11, 220)
    d.ellipse([(490, 725), (590, 835)], fill=sil, outline=rim, width=3)
    d.rectangle([(520, 825), (560, 868)], fill=sil)
    torso = [
        (540, 855), (430, 888), (362, 1090 + l_lift), (408, 1105 + l_lift),
        (450, 975), (435, 1295), (645, 1295), (630, 975),
        (672, 1105 + r_lift), (718, 1090 + r_lift), (650, 888),
    ]
    d.polygon(torso, fill=sil, outline=rim, width=3)

    pr = 20 + 6 * math.sin(t * 5.0)
    d.ellipse([(540 - pr, 775 - pr), (540 + pr, 775 + pr)], fill=(239, 68, 68, 225))
    d.ellipse([(530, 765), (550, 785)], fill=(255, 225, 185, 245))
    d.rectangle([(180, 1275), (900, 1305)], fill=(9, 12, 20, 225))


def anim_decoy_bars(d: ImageDraw.ImageDraw, t: float, dur: float, diag: dict):
    draw_floating_motes(d, t)
    d.rectangle([(60, 1110), (1020, 1116)], fill=(245, 158, 11, 150))
    cols = [
        (230, 128, 185, (148, 163, 184, 210), (30, 38, 54, 255), 0.15),
        (525, 146, 235, (239, 68, 68, 255), (42, 24, 34, 255), 0.45),
        (815, 164, 295, (245, 158, 11, 255), (42, 34, 22, 255), 0.75),
    ]
    base_y = 1110
    for idx, (cx, w, ch, bcol, fcol, delay) in enumerate(cols):
        u = ease_out_cubic((t - delay) / 0.65)
        cur_h = max(14, int(ch * u))
        y_top = base_y - cur_h
        d.rounded_rectangle([(cx - w // 2, y_top), (cx + w // 2, base_y)], radius=16, fill=fcol, outline=bcol, width=4)
        if u > 0.5:
            band_c = (239, 68, 68, 80) if idx == 1 else ((245, 158, 11, 100) if idx == 2 else (148, 163, 184, 42))
            d.rounded_rectangle([(cx - w // 2 + 12, y_top + 18), (cx + w // 2 - 12, y_top + 78)], radius=10, fill=band_c)

    if t > 1.2:
        pulse = int(160 + 95 * math.sin(t * 5.0))
        d.rounded_rectangle([(435, 815), (615, 1126)], radius=16, outline=(239, 68, 68, pulse), width=4)
        d.arc([(540, 685), (805, 845)], 200, 340, fill=(245, 158, 11, 255), width=5)
        d.polygon([(804, 748), (780, 730), (792, 768)], fill=(245, 158, 11, 255))

    pct = max(20, min(98, int(diag.get("bar_pct", 78) or 78))) / 100.0
    d.rounded_rectangle([(110, 1205), (970, 1300)], radius=16, fill=(18, 24, 38, 230), outline=(245, 158, 11, 150), width=2)
    d.rounded_rectangle([(140, 1262), (940, 1282)], radius=8, fill=(255, 255, 255, 32))
    bar_u = ease_out_cubic((t - 2.0) / 1.8)
    fill_w = max(12, int(800 * pct * bar_u))
    d.rounded_rectangle([(140, 1262), (140 + fill_w, 1282)], radius=8, fill=(245, 158, 11, 255))


def anim_maze_blueprint(d: ImageDraw.ImageDraw, t: float, dur: float, diag: dict):
    draw_floating_motes(d, t, (239, 68, 68))
    mx0, my0, mx1, my1 = 130, 540, 950, 1180
    d.rounded_rectangle([(mx0, my0), (mx1, my1)], radius=20, fill=(14, 19, 32, 235), outline=(148, 163, 184, 180), width=4)

    shelves = [
        (210, 950, 720, 1020, (239, 68, 68, 85)),
        (360, 780, 870, 850, (245, 158, 11, 85)),
        (210, 620, 680, 690, (239, 68, 68, 85)),
    ]
    for sx0, sy0, sx1, sy1, col in shelves:
        d.rounded_rectangle([(sx0, sy0), (sx1, sy1)], radius=10, fill=col, outline=(245, 158, 11, 190), width=3)

    pulse = int(170 + 85 * math.sin(t * 4.5))
    d.rounded_rectangle([(725, 575), (920, 695)], radius=12, fill=(16, 185, 129, 75), outline=(16, 185, 129, pulse), width=4)
    d.rounded_rectangle([(180, 1152), (340, 1196)], radius=8, fill=(245, 158, 11, 235))

    waypoints = [
        (260, 1150), (260, 1075), (840, 1075), (840, 905),
        (240, 905), (240, 735), (820, 735), (820, 645),
    ]
    segs = []
    tot_len = 0.0
    for i in range(len(waypoints) - 1):
        p0, p1 = waypoints[i], waypoints[i + 1]
        l = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        segs.append((p0, p1, l))
        tot_len += l

    u_path = min(1.0, ((t % 8.5) / 6.2))
    target_d = tot_len * ease_out_cubic(u_path)
    drawn = 0.0
    cur_pt = waypoints[0]
    for p0, p1, l in segs:
        if drawn + l <= target_d:
            d.line([p0, p1], fill=(245, 158, 11, 240), width=6)
            drawn += l
            cur_pt = p1
        else:
            rem = max(0.0, target_d - drawn)
            frac = rem / max(1.0, l)
            nx = p0[0] + (p1[0] - p0[0]) * frac
            ny = p0[1] + (p1[1] - p0[1]) * frac
            d.line([p0, (nx, ny)], fill=(245, 158, 11, 240), width=6)
            cur_pt = (nx, ny)
            break

    d.ellipse([(cur_pt[0] - 16, cur_pt[1] - 16), (cur_pt[0] + 16, cur_pt[1] + 16)], fill=(239, 68, 68, 110))
    d.ellipse([(cur_pt[0] - 9, cur_pt[1] - 9), (cur_pt[0] + 9, cur_pt[1] + 9)], fill=(255, 255, 255, 255), outline=(239, 68, 68, 255), width=3)

    d.rounded_rectangle([(130, 1218), (950, 1312)], radius=16, fill=(18, 24, 38, 230), outline=(239, 68, 68, 160), width=2)
    clk_x, clk_y = 205, 1265
    d.ellipse([(clk_x - 28, clk_y - 28), (clk_x + 28, clk_y + 28)], outline=(245, 158, 11, 230), width=4)
    a_hand = t * 2.5
    d.line([(clk_x, clk_y), (clk_x + 18 * math.cos(a_hand), clk_y + 18 * math.sin(a_hand))], fill=(255, 255, 255, 230), width=3)
    d.line([(clk_x - 26, clk_y - 26), (clk_x + 26, clk_y + 26)], fill=(239, 68, 68, 255), width=5)


def anim_fomo_oscilloscope(d: ImageDraw.ImageDraw, t: float, dur: float, diag: dict):
    draw_floating_motes(d, t, (239, 68, 68))
    px0, py0, px1, py1 = 235, 535, 845, 1130
    d.rounded_rectangle([(px0, py0), (px1, py1)], radius=38, fill=(16, 20, 32, 245), outline=(148, 163, 184, 160), width=5)
    d.rounded_rectangle([(460, py0 + 14), (620, py0 + 32)], radius=9, fill=(9, 12, 20, 255))

    flash = int(175 + 80 * math.sin(t * 7.0))
    d.rounded_rectangle([(280, 595), (800, 745)], radius=18, fill=(239, 68, 68, 45), outline=(239, 68, 68, flash), width=4)
    d.rounded_rectangle([(280, 795), (800, 885)], radius=16, fill=(24, 28, 42, 240), outline=(245, 158, 11, 150), width=2)
    d.rounded_rectangle([(310, 848), (770, 866)], radius=8, fill=(255, 255, 255, 30))
    d.rounded_rectangle([(310, 848), (420, 866)], radius=8, fill=(239, 68, 68, 255))

    d.rounded_rectangle([(280, 920), (800, 995)], radius=16, fill=(24, 28, 42, 240), outline=(239, 68, 68, 140), width=2)
    dot_r = 9 + 4 * math.sin(t * 8.0)
    d.ellipse([(325 - dot_r, 957 - dot_r), (325 + dot_r, 957 + dot_r)], fill=(239, 68, 68, 255))

    btn_s = int(4 * math.sin(t * 6.0))
    d.rounded_rectangle([(300 - btn_s, 1025 - btn_s // 2), (780 + btn_s, 1098 + btn_s // 2)], radius=20, fill=(239, 68, 68, 245))

    d.rounded_rectangle([(110, 1175), (970, 1315)], radius=16, fill=(14, 18, 30, 235), outline=(239, 68, 68, 175), width=2)
    pts = []
    for x in range(130, 950, 8):
        phase = ((x - 130) / 140.0 - t * 2.2) % 1.0
        if 0.42 < phase < 0.48:
            dy = -52 * math.sin((phase - 0.42) / 0.06 * math.pi)
        elif 0.48 <= phase < 0.54:
            dy = 28 * math.sin((phase - 0.48) / 0.06 * math.pi)
        elif 0.34 < phase <= 0.42:
            dy = -10 * math.sin((phase - 0.34) / 0.08 * math.pi)
        else:
            dy = 3 * math.sin(x * 0.08 + t * 6.0)
        pts.append((x, 1252 + dy))
    d.line(pts, fill=(239, 68, 68, 255), width=4)


def anim_anchor_meters(d: ImageDraw.ImageDraw, t: float, dur: float, diag: dict):
    draw_floating_motes(d, t)
    d.rounded_rectangle([(155, 550), (925, 955)], radius=28, fill=(16, 22, 36, 240), outline=(245, 158, 11, 180), width=4)
    d.ellipse([(520, 575), (560, 615)], fill=(9, 12, 20, 255), outline=(245, 158, 11, 180), width=3)

    su = ease_out_cubic((t - 0.6) / 0.55)
    if su > 0:
        sx0, sy0 = 330, 725
        sx1, sy1 = 330 + 420 * su, 725 - 68 * su
        d.line([(sx0, sy0), (sx1, sy1)], fill=(239, 68, 68, 255), width=11)

    if t > 1.0:
        pulse = int(175 + 80 * math.sin(t * 4.5))
        d.rounded_rectangle([(270, 775), (810, 915)], radius=18, fill=(245, 158, 11, 35), outline=(245, 158, 11, pulse), width=4)

    d.rounded_rectangle([(120, 1015), (960, 1295)], radius=20, fill=(16, 22, 36, 235), outline=(148, 163, 184, 130), width=2)
    u = ease_out_cubic((t - 1.6) / 1.8)
    m2_pct = max(25, min(98, int(diag.get("meter2_pct", 90) or 90))) / 100.0
    d.rounded_rectangle([(160, 1105), (920, 1132)], radius=10, fill=(255, 255, 255, 28))
    d.rounded_rectangle([(160, 1105), (160 + max(16, int(760 * (0.85 - 0.63 * u))), 1132)], radius=10, fill=(239, 68, 68, 235))
    d.rounded_rectangle([(160, 1228), (920, 1255)], radius=10, fill=(255, 255, 255, 28))
    d.rounded_rectangle([(160, 1228), (160 + max(16, int(760 * m2_pct * u)), 1255)], radius=10, fill=(16, 185, 129, 255))


def anim_split_comparison(d: ImageDraw.ImageDraw, t: float, dur: float, diag: dict):
    draw_floating_motes(d, t, (56, 189, 248))
    d.rounded_rectangle([(75, 560), (515, 1120)], radius=24, fill=(28, 18, 26, 235), outline=(239, 68, 68, 210), width=4)
    d.rounded_rectangle([(155, 675), (435, 815)], radius=14, fill=(45, 26, 36, 255), outline=(239, 68, 68, 230), width=4)
    lpts = [(x, 965 + 36 * math.sin(x * 0.14 + t * 9.0) * math.cos(x * 0.05 - t * 4.0)) for x in range(110, 480, 10)]
    d.line(lpts, fill=(239, 68, 68, 255), width=4)

    d.rounded_rectangle([(565, 560), (1005, 1120)], radius=24, fill=(16, 26, 40, 235), outline=(56, 189, 248, 210), width=4)
    cx, cy = 785, 745
    for k in range(3):
        u = (t * 0.8 + k * 0.33) % 1.0
        rr = int(32 + u * 92)
        a = int(230 * (1.0 - u))
        d.ellipse([(cx - rr, cy - rr), (cx + rr, cy + rr)], outline=(56, 189, 248, a), width=4)
    d.rounded_rectangle([(cx - 56, cy - 46), (cx + 56, cy + 46)], radius=14, fill=(22, 38, 60, 255), outline=(56, 189, 248, 255), width=4)
    rpts = [(x, 965 + 3 * math.sin(x * 0.06 + t * 3.0)) for x in range(600, 970, 12)]
    d.line(rpts, fill=(56, 189, 248, 245), width=4)

    spct = max(25, min(98, int(diag.get("stat_pct", 80) or 80))) / 100.0
    d.rounded_rectangle([(110, 1185), (970, 1300)], radius=18, fill=(18, 24, 38, 235), outline=(245, 158, 11, 175), width=3)
    d.rounded_rectangle([(145, 1255), (935, 1278)], radius=9, fill=(255, 255, 255, 30))
    bu = ease_out_cubic((t - 1.5) / 1.8)
    d.rounded_rectangle([(145, 1255), (145 + max(14, int(790 * spct * bu)), 1278)], radius=9, fill=(239, 68, 68, 255))


def anim_defense_shield(d: ImageDraw.ImageDraw, t: float, dur: float, diag: dict):
    draw_floating_motes(d, t, (16, 185, 129))
    cx, cy = 540, 865
    for r, a in [(220, 110), (305, 65)]:
        d.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=(16, 185, 129, a), width=3)
    ang = (-t * 24.0) % 360.0
    d.arc([(cx - 260, cy - 260), (cx + 260, cy + 260)], ang, ang + 115, fill=(245, 158, 11, 225), width=5)
    d.arc([(cx - 260, cy - 260), (cx + 260, cy + 260)], ang + 180, ang + 295, fill=(16, 185, 129, 225), width=5)

    for sx in (420, 540, 660):
        d.line([(sx, 505), (sx + math.sin(t * 3 + sx) * 14, 595)], fill=(245, 158, 11, 145), width=3)

    pulse = 1.0 + 0.025 * math.sin(t * 3.5)
    sw, sh = 175 * pulse, 210 * pulse
    shield = [
        (cx, cy - sh), (cx + sw, cy - sh * 0.62), (cx + sw * 0.88, cy + sh * 0.25),
        (cx, cy + sh), (cx - sw * 0.88, cy + sh * 0.25), (cx - sw, cy - sh * 0.62),
    ]
    d.polygon(shield, fill=(14, 38, 36, 240), outline=(16, 185, 129, 255), width=7)
    inner = [(cx + (px - cx) * 0.84, cy + (py - cy) * 0.84) for (px, py) in shield]
    d.polygon(inner, outline=(245, 158, 11, 210), width=3)
    d.rounded_rectangle([(125, 1165), (955, 1280)], radius=20, fill=(14, 34, 34, 235), outline=(16, 185, 129, 210), width=3)


ANIM_DISPATCH = {
    "hook_puppet": anim_hook_puppet,
    "decoy_bars": anim_decoy_bars,
    "maze_blueprint": anim_maze_blueprint,
    "fomo_oscilloscope": anim_fomo_oscilloscope,
    "anchor_meters": anim_anchor_meters,
    "split_comparison": anim_split_comparison,
    "defense_shield": anim_defense_shield,
}


def render_chapter(ch: dict, theme_index: int = 0) -> str:
    cid = ch["id"]
    out_mp4 = BUILD_DIR / f"{cid}_raw.mp4"
    dur = ch["duration"]
    frames = int(round(dur * FPS))
    vis = ch.get("visual", "hook_puppet")
    backdrop = make_chapter_backdrop(vis, theme_index)
    anim_fn = ANIM_DISPATCH.get(vis, anim_hook_puppet)
    diag = ch.get("diagram", {}) or {}

    cmd = [
        FFMPEG, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for fi in range(frames):
        t = fi / FPS
        frame = backdrop.copy()
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        anim_fn(d, t, dur, diag)
        frame.alpha_composite(layer)
        proc.stdin.write(frame.convert("RGB").tobytes())

    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError(f"FFmpeg failed on {cid}")
    return str(out_mp4)


def build_ass(manifest: dict) -> Path:
    ass_path = BUILD_DIR / "overlays.ass"
    total_dur = manifest["total_duration"]
    dur_ms = int(round(total_dur * 1000))

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Tag,Kanit,26,&H45FFFFFF,&H00FFFFFF,&H80000000,&H00000000,1,0,0,0,100,100,3.0,0,1,2,0,8,60,60,136,1
Style: Kicker,Kanit,30,&H000B9EF5,&H000B9EF5,&H60000000,&H00000000,1,0,0,0,100,100,3.0,0,1,2,0,8,60,60,210,1
Style: Title,Kanit,68,&H00FFFFFF,&H00FFFFFF,&H30080A10,&H90000000,1,0,0,0,100,100,0.5,0,1,4,4,8,65,65,260,1
Style: Sub,Kanit,36,&H00CBD5E1,&H00CBD5E1,&H50080A10,&H80000000,0,0,0,0,100,100,0.5,0,1,2.5,2,8,65,65,356,1
Style: Cap,Kanit,56,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H95000000,1,0,0,0,100,100,0.5,0,1,6.5,4,5,80,80,0,1
Style: Label,Kanit,32,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H80000000,1,0,0,0,100,100,0.5,0,1,3,0,5,30,30,0,1
Style: BigStat,Kanit,62,&H000B9EF5,&H000B9EF5,&H00080A10,&H80000000,1,0,0,0,100,100,1.0,0,1,4,2,5,30,30,0,1
Style: SmallLabel,Kanit,26,&H00CBD5E1,&H00CBD5E1,&H00080A10,&H80000000,1,0,0,0,100,100,0.5,0,1,2,0,5,30,30,0,1
Style: VectorShape,Kanit,20,&H004444EF,&H004444EF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    bar_shape = "m 84 102 l 996 102 l 996 108 l 84 108"
    ev.append(
        f"Dialogue: 12,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},VectorShape,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H4444EF&\\bord0\\shad0\\clip(84,98,84,112)\\t(0,{dur_ms},\\clip(84,98,996,112))\\p1}}{bar_shape}{{\\p0}}"
    )
    ev.append(f"Dialogue: 12,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Tag,,0,0,0,,@รหัสจิตวิทยา  •  DARK MIND LAB")

    for ch in manifest["chapters"]:
        t0, t1 = ch["start"], ch["end"]
        vo_dur = ch["vo_duration"]
        acc = hex_to_ass_c(ch.get("accent", "#EF4444"))
        hl_c = hex_to_ass_c(ch.get("title_hl_color", ch.get("accent", "#EF4444")))

        t_clean = esc_ass(ch.get("title", ""))
        hl_clean = esc_ass(ch.get("title_hl", ""))
        title_txt = t_clean.replace(hl_clean, f"{{\\1c{hl_c}}}{hl_clean}{{\\1c&HFFFFFF&}}", 1) if (hl_clean and hl_clean in t_clean) else t_clean

        ev.append(f"Dialogue: 10,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Kicker,,0,0,0,,{{\\1c{acc}\\fad(220,160)}}{esc_ass(ch.get('kicker', ''))}")
        ev.append(f"Dialogue: 10,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Title,,0,0,0,,{{\\an8\\move(540,280,540,260,0,280)\\fad(220,160)}}{title_txt}")
        ev.append(f"Dialogue: 10,{fmt_ass_time(t0 + 0.12)},{fmt_ass_time(t1)},Sub,,0,0,0,,{{\\an8\\move(540,372,540,356,0,280)\\fad(220,160)}}{esc_ass(ch.get('sub', ''))}")

        vis = ch.get("visual", "hook_puppet")
        dg = ch.get("diagram", {}) or {}
        if vis == "decoy_bars":
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.4)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(230,975)\\fad(200,150)}}{esc_ass(dg.get('col1_top', 'A'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(230,1152)\\fad(200,150)}}{esc_ass(dg.get('col1_bot', 'ทางเลือก 1'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.7)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(525,925)\\1c&H4444EF&\\fad(200,150)}}{esc_ass(dg.get('col2_top', 'TRAP'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.7)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(525,1152)\\1c&H4444EF&\\fad(200,150)}}{esc_ass(dg.get('col2_bot', 'ตัวล่อ'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(815,870)\\1c&H0B9EF5&\\fad(200,150)}}{esc_ass(dg.get('col3_top', 'TARGET'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(815,1152)\\1c&H0B9EF5&\\fad(200,150)}}{esc_ass(dg.get('col3_bot', 'เป้าหมายจริง'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(672,665)\\1c&H0B9EF5&\\fad(200,150)}}{esc_ass(dg.get('arrow_label', 'กับดักสมอง'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4\\pos(142,1235)\\fad(200,150)}}{esc_ass(dg.get('bar_label', 'ผลกระทบทางจิตวิทยา:'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.5)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an6\\pos(938,1235)\\1c&H0B9EF5&\\fad(200,150)}}{int(dg.get('bar_pct', 78) or 78)}%")

        elif vis == "maze_blueprint":
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(260,1173)\\1c&H10141E&\\bord0}}{esc_ass(dg.get('entry', 'จุดเริ่ม'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(822,635)\\1c&H81B910&}}{esc_ass(dg.get('goal', 'เป้าหมาย'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(465,985)\\1c&HFFFFFF&}}{esc_ass(dg.get('lane1', 'ด่าน 1'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(615,815)\\1c&HFFFFFF&}}{esc_ass(dg.get('lane2', 'ด่าน 2'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(445,655)\\1c&HFFFFFF&}}{esc_ass(dg.get('lane3', 'ด่าน 3'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.8)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an4\\pos(265,1265)\\1c&H0B9EF5&}}{esc_ass(dg.get('footer', 'สมองถูกลดความระวังตัว'))}")

        elif vis == "fomo_oscilloscope":
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(540,625)\\1c&H4444EF&}}{esc_ass(dg.get('top_label', 'ALERT'))}")
            ev.append(f"Dialogue: 15,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5\\pos(540,695)\\1c&H4444EF&}}{esc_ass(dg.get('metric_big', 'HIGH RISK'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(540,822)\\1c&H0B9EF5&}}{esc_ass(dg.get('row1', 'แรงกดดันทางจิตวิทยา'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4\\pos(355,957)\\1c&HFFFFFF&}}{esc_ass(dg.get('row2', 'ปิดสวิตช์เหตุผลทันที'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(540,1062)\\1c&HFFFFFF&}}{esc_ass(dg.get('cta_btn', 'กับดักอารมณ์'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4\\pos(135,1198)\\1c&H4444EF&}}{esc_ass(dg.get('wave_label', 'ระดับอะดรีนาลีน / ความกลัว'))}")

        elif vis == "anchor_meters":
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(540,635)\\1c&H94A3B8&}}{esc_ass(dg.get('top_tag', 'ภาพลวงตา'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5\\pos(540,695)\\1c&H94A3B8&}}{esc_ass(dg.get('strike_val', 'ภาพหลอก'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.8)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5\\pos(540,845)\\1c&H0B9EF5&\\fs72\\fad(220,150)}}{esc_ass(dg.get('real_val', 'ความจริง'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4\\pos(162,1072)\\1c&H4444EF&}}{esc_ass(dg.get('meter1_label', 'สมองส่วนเหตุผล'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an6\\pos(918,1072)\\1c&H4444EF&}}{esc_ass(dg.get('meter1_val', 'ลดฮวบ'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4\\pos(162,1195)\\1c&H81B910&}}{esc_ass(dg.get('meter2_label', 'อิทธิพลทางจิตวิทยา'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an6\\pos(918,1195)\\1c&H81B910&}}{esc_ass(dg.get('meter2_val', '90%'))}")

        elif vis == "split_comparison":
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(295,612)\\1c&H4444EF&}}{esc_ass(dg.get('left_title', 'แบบเดิม'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(295,745)\\1c&HFFFFFF&}}{esc_ass(dg.get('left_mid', 'เตือนภัย'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(295,882)\\1c&H4444EF&}}{esc_ass(dg.get('left_sub', 'สมองตื่นตัว'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(785,612)\\1c&HF8BD38&}}{esc_ass(dg.get('right_title', 'กับดักแนบเนียน'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(785,745)\\1c&HFFFFFF&}}{esc_ass(dg.get('right_mid', 'เงียบ'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(785,882)\\1c&HF8BD38&}}{esc_ass(dg.get('right_sub', 'ไม่ทันรู้ตัว'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4\\pos(145,1222)\\1c&HFFFFFF&}}{esc_ass(dg.get('stat_label', 'ผลกระทบที่พบในงานวิจัย'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an6\\pos(935,1222)\\1c&H4444EF&}}{esc_ass(dg.get('stat_val', '+80%'))}")

        elif vis == "defense_shield":
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5\\pos(540,842)\\1c&H81B910&\\fs84}}{esc_ass(dg.get('shield_big', 'SHIELD'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5\\pos(540,932)\\1c&H0B9EF5&}}{esc_ass(dg.get('shield_sub', 'DEFENSE'))}")
            ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.6)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5\\pos(540,1222)\\1c&H81B910&}}{esc_ass(dg.get('cta_bar', 'กดเซฟไว้เตือนสติ • กดติดตาม @รหัสจิตวิทยา'))}")

        caps = ch.get("captions", [])
        weights = [max(5, len(c[0])) for c in caps]
        tot_w = max(1, sum(weights))
        cur = t0 + 0.15
        usable = max(2.0, vo_dur - 0.55)
        for ci, item in enumerate(caps):
            ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
            hl = esc_ass(item[1] if (isinstance(item, list) and len(item) > 1) else "")
            cdur = usable * (weights[ci] / tot_w)
            cs, ce = cur, min(t1 - 0.08, cur + cdur)
            cur = ce
            styled = ctxt.replace(hl, f"{{\\1c{acc}}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in ctxt) else ctxt
            ev.append(
                f"Dialogue: 25,{fmt_ass_time(cs)},{fmt_ass_time(ce)},Cap,,0,0,0,,"
                f"{{\\an5\\pos(540,1445)\\fad(120,90)}}{styled}"
            )

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def mix_audio(manifest: dict) -> Path:
    total_dur = manifest["total_duration"]
    out_wav = BUILD_DIR / "master_audio.wav"
    inputs = ["-stream_loop", "-1", "-i", str(AUDIO_DIR / "dark_bgm_loop.wav")]
    fade_out = max(1.0, total_dur - 2.2)
    filters = [
        f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,volume=0.28,"
        f"afade=t=in:st=0:d=0.8,afade=t=out:st={fade_out:.3f}:d=2.2[bgm]"
    ]
    labels = ["[bgm]"]
    idx = 1
    for ch in manifest["chapters"]:
        inputs += ["-i", str(ch["audio_file"])]
        d_ms = int(round((ch["start"] + 0.12) * 1000))
        filters.append(f"[{idx}:a]adelay={d_ms}|{d_ms},volume=1.08[vo{idx}]")
        labels.append(f"[vo{idx}]")
        idx += 1

        sfx = ch.get("sfx")
        if sfx and (AUDIO_DIR / f"sfx_{sfx}.wav").exists():
            inputs += ["-i", str(AUDIO_DIR / f"sfx_{sfx}.wav")]
            sd_ms = int(round(ch["start"] * 1000))
            filters.append(f"[{idx}:a]adelay={sd_ms}|{sd_ms},volume=0.45[sfx{idx}]")
            labels.append(f"[sfx{idx}]")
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
    """Generates a bold 1280x720 Dark Noir YouTube Thumbnail with HarfBuzz Kanit Thai text."""
    tw, th = 1280, 720
    im = Image.new("RGBA", (tw, th), (9, 12, 20, 255))
    d = ImageDraw.Draw(im)
    for y in range(0, th, 4):
        u = abs(y - 360) / 360.0
        d.rectangle([(0, y), (tw, y + 4)], fill=(int(20 - 10 * u), int(26 - 14 * u), int(40 - 20 * u), 255))

    glow = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    gld = ImageDraw.Draw(glow)
    gld.ellipse([(720, 40), (1240, 660)], fill=(239, 68, 68, 85))
    gld.ellipse([(80, 120), (620, 620)], fill=(245, 158, 11, 55))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=52))
    im.alpha_composite(glow)

    # Right-side Noir Silhouette + Crimson Mind Node + Puppet Strings
    ov = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    cx, cy = 980, 390
    for r, a in [(135, 120), (195, 75), (255, 42)]:
        od.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=(245, 158, 11, a), width=3)
    od.line([(850, 95), (1110, 115)], fill=(245, 158, 11, 240), width=7)
    for px, py in [(980, 245), (905, 390), (1055, 390)]:
        od.line([(980, 105), (px, py)], fill=(250, 204, 21, 170), width=2)
    od.ellipse([(935, 225), (1025, 320)], fill=(12, 16, 26, 255), outline=(245, 158, 11, 230), width=4)
    od.polygon([(980, 335), (890, 375), (855, 680), (1105, 680), (1070, 375)], fill=(12, 16, 26, 255), outline=(245, 158, 11, 230), width=4)
    od.ellipse([(960, 252), (1000, 292)], fill=(239, 68, 68, 245))
    od.ellipse([(972, 264), (988, 280)], fill=(255, 230, 190, 255))
    od.rounded_rectangle([(62, 120), (390, 174)], radius=10, fill=(239, 68, 68, 235))
    im.alpha_composite(ov)

    base_png = BUILD_DIR / "thumb_base.png"
    im.convert("RGB").save(base_png)

    th_meta = manifest.get("thumbnail", {}) or {}
    badge = esc_ass(th_meta.get("badge", f"{manifest['episode_id']} • DARK PSYCHOLOGY"))
    line1 = esc_ass(th_meta.get("line1", manifest["chapters"][0].get("title", "จิตวิทยาด้านมืด")))
    line2 = esc_ass(th_meta.get("line2", manifest["chapters"][0].get("title_hl", "รู้ทันก่อนสาย!")))
    sub = esc_ass(th_meta.get("sub", "รหัสจิตวิทยา • DARK MIND LAB"))

    thumb_ass = Path("/tmp/dark_thumb.ass")
    thumb_ass.write_text(
        f"""[Script Info]
ScriptType: v4.00+
PlayResX: {tw}
PlayResY: {th}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Badge,Kanit,30,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H00000000,1,0,0,0,100,100,2.0,0,1,0,0,5,0,0,0,1
Style: L1,Kanit,96,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H90000000,1,0,0,0,100,100,0.5,0,1,6,5,4,60,60,0,1
Style: L2,Kanit,98,&H000B9EF5,&H000B9EF5,&H00080A10,&H90000000,1,0,0,0,100,100,0.5,0,1,6,5,4,60,60,0,1
Style: Sub,Kanit,38,&H00CBD5E1,&H00CBD5E1,&H00080A10,&H80000000,1,0,0,0,100,100,0.5,0,1,3,2,4,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 10,0:00:00.00,0:00:05.00,Badge,,0,0,0,,{{\\an5\\pos(226,147)}}{badge}
Dialogue: 10,0:00:00.00,0:00:05.00,L1,,0,0,0,,{{\\an4\\pos(64,295)}}{line1}
Dialogue: 10,0:00:00.00,0:00:05.00,L2,,0,0,0,,{{\\an4\\pos(64,425)}}{line2}
Dialogue: 10,0:00:00.00,0:00:05.00,Sub,,0,0,0,,{{\\an4\\pos(64,555)}}{sub}
""",
        encoding="utf-8",
    )
    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [
            FFMPEG, "-y",
            "-i", str(base_png),
            "-vf", f"ass='{thumb_ass}':fontsdir='{fonts_esc}'",
            "-frames:v", "1", "-q:v", "2",
            str(OUT_THUMB),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    print(f"[OK] Rendered 1280x720 thumbnail -> {OUT_THUMB}", flush=True)


def main():
    manifest = json.loads((BUILD_DIR / "manifest.json").read_text(encoding="utf-8"))
    workers = min(4, max(2, os.cpu_count() or 2))
    print(f"Rendering {len(manifest['chapters'])} Dark Noir chapters ({workers} workers)...", flush=True)

    theme_index = int(manifest.get("theme_index", 0) or 0)
    clip_map = {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(render_chapter, ch, theme_index): ch["id"] for ch in manifest["chapters"]}
        for fut in concurrent.futures.as_completed(futs):
            cid = futs[fut]
            clip_map[cid] = fut.result()
            print(f"  [OK] Rendered {cid}", flush=True)

    concat_file = BUILD_DIR / "concat.txt"
    with open(concat_file, "w", encoding="utf-8") as f:
        for ch in manifest["chapters"]:
            p = clip_map[ch["id"]].replace("'", "'\\''")
            f.write(f"file '{p}'\n")

    ass_path = build_ass(manifest)
    tmp_ass = Path("/tmp/dark_episode.ass")
    tmp_ass.write_text(ass_path.read_text(encoding="utf-8"), encoding="utf-8")
    audio_path = mix_audio(manifest)

    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [
            FFMPEG, "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-i", str(audio_path),
            "-vf", f"ass='{tmp_ass}':fontsdir='{fonts_esc}',format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "fast", "-crf", "19", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(OUT_VIDEO),
        ],
        check=True,
    )
    render_thumbnail(manifest)
    print(f"[SUCCESS] Video ({OUT_VIDEO.stat().st_size / 1e6:.1f} MB) -> {OUT_VIDEO}", flush=True)


if __name__ == "__main__":
    main()
