import concurrent.futures
import json
import math
import os
import random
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
FPS = 24  # True cinema documentary framerate (smooth & fast on cloud CPU)

THEMES = [
    {"bg_top": (18, 24, 38), "bg_edge": (8, 10, 18)},   # 0: Obsidian Navy Noir
    {"bg_top": (26, 16, 26), "bg_edge": (11, 8, 14)},   # 1: Blood Velvet Noir
    {"bg_top": (14, 28, 34), "bg_edge": (7, 12, 16)},   # 2: Deep Midnight Cyan Noir
    {"bg_top": (24, 22, 16), "bg_edge": (10, 10, 8)},   # 3: Dark Gold Graphite Noir
]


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


def fit_broll_cover(path: str | None, tw: int, th: int) -> Image.Image | None:
    if not path or not Path(path).exists():
        return None
    try:
        im = Image.open(path).convert("RGB")
        return ImageOps.fit(im, (tw, th), method=Image.Resampling.LANCZOS)
    except Exception:
        return None


def make_backdrop_9x16(visual: str, theme_index: int, broll_path: str | None) -> Image.Image:
    W, H = 1080, 1920
    th = THEMES[theme_index % len(THEMES)]
    t0, e0 = th["bg_top"], th["bg_edge"]

    base = Image.new("RGB", (W, H), e0)
    broll = fit_broll_cover(broll_path, W, H)
    if broll is not None:
        base = Image.blend(base, broll, 0.52)

    im = base.convert("RGBA")
    d = ImageDraw.Draw(im)
    # Top/bottom readability vignette gradient
    for y in range(0, H, 8):
        if y < 440:
            a = int(205 * (1.0 - y / 440.0))
            d.rectangle([(0, y), (W, y + 8)], fill=(e0[0], e0[1], e0[2], a))
        elif y > 1320:
            a = int(225 * min(1.0, (y - 1320) / 380.0))
            d.rectangle([(0, y), (W, y + 8)], fill=(e0[0], e0[1], e0[2], a))

    # Subtle editorial grid
    for x in range(0, W, 90):
        d.line([(x, 0), (x, H)], fill=(255, 255, 255, 10), width=1)
    for y in range(0, H, 90):
        d.line([(0, y), (W, y)], fill=(255, 255, 255, 10), width=1)

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gld = ImageDraw.Draw(glow)
    col_a = (16, 185, 129, 55) if visual == "defense_shield" else (245, 158, 11, 46)
    col_b = (16, 185, 129, 45) if visual == "defense_shield" else (239, 68, 68, 46)
    gld.ellipse([(180, 560), (900, 1260)], fill=col_b)
    gld.polygon([(400, 380), (680, 380), (960, 1360), (120, 1360)], fill=col_a)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=48))
    im.alpha_composite(glow)

    hd = ImageDraw.Draw(im)
    hd.rectangle([(84, 102), (996, 108)], fill=(255, 255, 255, 48))
    bc = (16, 185, 129, 150) if visual == "defense_shield" else (245, 158, 11, 140)
    for (x0, y0, dx, dy) in [(54, 154, 34, 34), (W - 54, 154, -34, 34), (54, 1650, 34, -34), (W - 54, 1650, -34, -34)]:
        hd.line([(x0, y0), (x0 + dx, y0)], fill=bc, width=3)
        hd.line([(x0, y0), (x0, y0 + dy)], fill=bc, width=3)
    return im.convert("RGB")


def make_backdrop_16x9(visual: str, theme_index: int, broll_path: str | None) -> Image.Image:
    W, H = 1920, 1080
    th = THEMES[theme_index % len(THEMES)]
    t0, e0 = th["bg_top"], th["bg_edge"]

    base = Image.new("RGB", (W, H), e0)
    broll = fit_broll_cover(broll_path, W, H)
    if broll is not None:
        base = Image.blend(base, broll, 0.56)

    im = base.convert("RGBA")
    d = ImageDraw.Draw(im)
    # Left & bottom documentary readability vignette
    for x in range(0, 1020, 10):
        a = int(215 * (1.0 - x / 1020.0))
        d.rectangle([(x, 0), (x + 10, H)], fill=(e0[0], e0[1], e0[2], a))
    for y in range(780, H, 8):
        a = int(230 * min(1.0, (y - 780) / 220.0))
        d.rectangle([(0, y), (W, y + 8)], fill=(e0[0], e0[1], e0[2], a))

    # Subtle editorial grid
    for x in range(0, W, 96):
        d.line([(x, 0), (x, H)], fill=(255, 255, 255, 9), width=1)
    for y in range(0, H, 96):
        d.line([(0, y), (W, y)], fill=(255, 255, 255, 9), width=1)

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gld = ImageDraw.Draw(glow)
    c1 = (16, 185, 129, 52) if visual == "defense_shield" else (239, 68, 68, 48)
    c2 = (16, 185, 129, 44) if visual == "defense_shield" else (245, 158, 11, 46)
    gld.ellipse([(1020, 120), (1820, 880)], fill=c1)
    gld.ellipse([(60, 180), (840, 820)], fill=c2)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=52))
    im.alpha_composite(glow)

    # Right-hand framed obsidian showcase panel for live motion graphics (x=960..1850, y=110..845)
    hd = ImageDraw.Draw(im)
    hd.rounded_rectangle([(960, 110), (1850, 845)], radius=26, fill=(10, 14, 24, 195), outline=(245, 158, 11, 130), width=3)
    # Top progress rail
    hd.rectangle([(80, 56), (1840, 62)], fill=(255, 255, 255, 44))
    bc = (16, 185, 129, 155) if visual == "defense_shield" else (245, 158, 11, 145)
    for (x0, y0, dx, dy) in [(52, 92, 34, 34), (W - 52, 92, -34, 34), (52, H - 56, 34, -34), (W - 52, H - 56, -34, -34)]:
        hd.line([(x0, y0), (x0 + dx, y0)], fill=bc, width=3)
        hd.line([(x0, y0), (x0, y0 + dy)], fill=bc, width=3)
    return im.convert("RGB")


# ---------------------------------------------------------------------------
# Coordinate-transformed Animated Motion-Graphic Primitives
# Authoring space is canonical box (0..1080, 480..1340); maps cleanly into
# BOTH 9:16 vertical (scale=1.0, dx=0, dy=0) AND 16:9 right-panel (scale=0.80, dx=973, dy=-258)!
# ---------------------------------------------------------------------------
class CanvasMapper:
    def __init__(self, draw: ImageDraw.ImageDraw, scale: float, ox: float, oy: float):
        self.d = draw
        self.s = scale
        self.ox = ox
        self.oy = oy

    def pt(self, x: float, y: float) -> tuple[float, float]:
        return (self.ox + x * self.s, self.oy + y * self.s)

    def box(self, x0: float, y0: float, x1: float, y1: float):
        return [self.pt(x0, y0), self.pt(x1, y1)]

    def sw(self, w: float) -> int:
        return max(1, int(round(w * self.s)))

    def line(self, pts, fill, width=2):
        self.d.line([self.pt(x, y) for (x, y) in pts], fill=fill, width=self.sw(width))

    def ellipse(self, x0, y0, x1, y1, fill=None, outline=None, width=2):
        self.d.ellipse(self.box(x0, y0, x1, y1), fill=fill, outline=outline, width=self.sw(width))

    def arc(self, x0, y0, x1, y1, start, end, fill, width=3):
        self.d.arc(self.box(x0, y0, x1, y1), start, end, fill=fill, width=self.sw(width))

    def rect(self, x0, y0, x1, y1, fill=None, outline=None, width=2):
        self.d.rectangle(self.box(x0, y0, x1, y1), fill=fill, outline=outline, width=self.sw(width))

    def rrect(self, x0, y0, x1, y1, radius=12, fill=None, outline=None, width=2):
        self.d.rounded_rectangle(self.box(x0, y0, x1, y1), radius=max(2, int(radius * self.s)), fill=fill, outline=outline, width=self.sw(width))

    def polygon(self, pts, fill=None, outline=None, width=2):
        self.d.polygon([self.pt(x, y) for (x, y) in pts], fill=fill, outline=outline, width=self.sw(width))


def draw_motes(m: CanvasMapper, t: float, accent_rgb=(245, 158, 11)):
    rng = random.Random(77)
    for i in range(18):
        bx = rng.randint(90, 990)
        by = rng.randint(500, 1320)
        r = 2 + (i % 3)
        y = 500 + ((by - 500 - int(t * (16 + (i % 4) * 5))) % 820)
        x = bx + math.sin(t * 1.1 + i) * 14
        col = (*accent_rgb, 115) if i % 2 == 0 else (239, 68, 68, 95)
        m.ellipse(x - r, y - r, x + r, y + r, fill=col)


def anim_hook_puppet(m: CanvasMapper, t: float, dur: float, diag: dict):
    draw_motes(m, t)
    cx, cy = 540, 930
    for r, a in [(190, 95), (275, 58), (355, 32)]:
        m.ellipse(cx - r, cy - r, cx + r, cy + r, outline=(245, 158, 11, a), width=2)
    ang = (t * 28.0) % 360.0
    m.arc(cx - 230, cy - 230, cx + 230, cy + 230, ang, ang + 95, fill=(239, 68, 68, 210), width=5)
    m.arc(cx - 230, cy - 230, cx + 230, cy + 230, ang + 180, ang + 275, fill=(239, 68, 68, 210), width=5)

    sway = math.sin(t * 1.6) * 18.0
    tilt = math.sin(t * 1.6) * 16.0
    x1, y1 = 360 + sway, 545 - tilt
    x2, y2 = 720 + sway, 575 + tilt
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    m.line([(x1, y1), (x2, y2)], fill=(245, 158, 11, 235), width=8)
    m.line([(mx - 65, my + 34), (mx + 65, my - 34)], fill=(245, 158, 11, 235), width=8)
    m.ellipse(mx - 10, my - 10, mx + 10, my + 10, fill=(239, 68, 68, 255))

    l_lift, r_lift = -tilt * 0.65, tilt * 0.65
    for p0, p1 in [
        ((mx, my), (540, 742)),
        ((x1 + 55, y1 + 8), (435, 920 + l_lift * 0.4)),
        ((x2 - 55, y2 - 8), (645, 920 + r_lift * 0.4)),
        ((x1 + 10, y1 + 2), (370, 1085 + l_lift)),
        ((x2 - 10, y2 - 2), (710, 1085 + r_lift)),
    ]:
        m.line([p0, p1], fill=(250, 204, 21, 155), width=2)
        m.ellipse(p1[0] - 5, p1[1] - 5, p1[0] + 5, p1[1] + 5, fill=(239, 68, 68, 235))

    sil, rim = (14, 18, 28, 255), (245, 158, 11, 220)
    m.ellipse(490, 725, 590, 835, fill=sil, outline=rim, width=3)
    m.rect(520, 825, 560, 868, fill=sil)
    torso = [
        (540, 855), (430, 888), (362, 1090 + l_lift), (408, 1105 + l_lift),
        (450, 975), (435, 1295), (645, 1295), (630, 975),
        (672, 1105 + r_lift), (718, 1090 + r_lift), (650, 888),
    ]
    m.polygon(torso, fill=sil, outline=rim, width=3)
    pr = 20 + 6 * math.sin(t * 5.0)
    m.ellipse(540 - pr, 775 - pr, 540 + pr, 775 + pr, fill=(239, 68, 68, 225))
    m.ellipse(530, 765, 550, 785, fill=(255, 225, 185, 245))


def anim_decoy_bars(m: CanvasMapper, t: float, dur: float, diag: dict):
    draw_motes(m, t)
    m.rect(70, 1110, 1010, 1116, fill=(245, 158, 11, 150))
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
        m.rrect(cx - w // 2, y_top, cx + w // 2, base_y, radius=16, fill=fcol, outline=bcol, width=4)
        if u > 0.5:
            band_c = (239, 68, 68, 80) if idx == 1 else ((245, 158, 11, 100) if idx == 2 else (148, 163, 184, 42))
            m.rrect(cx - w // 2 + 12, y_top + 18, cx + w // 2 - 12, y_top + 78, radius=10, fill=band_c)

    if t > 1.2:
        pulse = int(160 + 95 * math.sin(t * 5.0))
        m.rrect(435, 815, 615, 1126, radius=16, outline=(239, 68, 68, pulse), width=4)
        m.arc(540, 685, 805, 845, 200, 340, fill=(245, 158, 11, 255), width=5)
        m.polygon([(804, 748), (780, 730), (792, 768)], fill=(245, 158, 11, 255))

    pct = max(20, min(98, int(diag.get("bar_pct", 78) or 78))) / 100.0
    m.rrect(110, 1205, 970, 1300, radius=16, fill=(18, 24, 38, 230), outline=(245, 158, 11, 150), width=2)
    m.rrect(140, 1262, 940, 1282, radius=8, fill=(255, 255, 255, 32))
    bar_u = ease_out_cubic((t - 2.0) / 1.8)
    m.rrect(140, 1262, 140 + max(12, int(800 * pct * bar_u)), 1282, radius=8, fill=(245, 158, 11, 255))


def anim_maze_blueprint(m: CanvasMapper, t: float, dur: float, diag: dict):
    draw_motes(m, t, (239, 68, 68))
    m.rrect(130, 540, 950, 1180, radius=20, fill=(14, 19, 32, 235), outline=(148, 163, 184, 180), width=4)
    for sx0, sy0, sx1, sy1, col in [
        (210, 950, 720, 1020, (239, 68, 68, 85)),
        (360, 780, 870, 850, (245, 158, 11, 85)),
        (210, 620, 680, 690, (239, 68, 68, 85)),
    ]:
        m.rrect(sx0, sy0, sx1, sy1, radius=10, fill=col, outline=(245, 158, 11, 190), width=3)

    pulse = int(170 + 85 * math.sin(t * 4.5))
    m.rrect(725, 575, 920, 695, radius=12, fill=(16, 185, 129, 75), outline=(16, 185, 129, pulse), width=4)
    m.rrect(180, 1152, 340, 1196, radius=8, fill=(245, 158, 11, 235))

    waypoints = [
        (260, 1150), (260, 1075), (840, 1075), (840, 905),
        (240, 905), (240, 735), (820, 735), (820, 645),
    ]
    segs, tot_len = [], 0.0
    for i in range(len(waypoints) - 1):
        p0, p1 = waypoints[i], waypoints[i + 1]
        l = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        segs.append((p0, p1, l))
        tot_len += l

    target_d = tot_len * ease_out_cubic(min(1.0, ((t % 8.5) / 6.2)))
    drawn, cur_pt = 0.0, waypoints[0]
    for p0, p1, l in segs:
        if drawn + l <= target_d:
            m.line([p0, p1], fill=(245, 158, 11, 240), width=6)
            drawn += l
            cur_pt = p1
        else:
            frac = max(0.0, target_d - drawn) / max(1.0, l)
            cur_pt = (p0[0] + (p1[0] - p0[0]) * frac, p0[1] + (p1[1] - p0[1]) * frac)
            m.line([p0, cur_pt], fill=(245, 158, 11, 240), width=6)
            break

    m.ellipse(cur_pt[0] - 16, cur_pt[1] - 16, cur_pt[0] + 16, cur_pt[1] + 16, fill=(239, 68, 68, 110))
    m.ellipse(cur_pt[0] - 9, cur_pt[1] - 9, cur_pt[0] + 9, cur_pt[1] + 9, fill=(255, 255, 255, 255), outline=(239, 68, 68, 255), width=3)

    m.rrect(130, 1218, 950, 1312, radius=16, fill=(18, 24, 38, 230), outline=(239, 68, 68, 160), width=2)
    clk_x, clk_y = 205, 1265
    m.ellipse(clk_x - 28, clk_y - 28, clk_x + 28, clk_y + 28, outline=(245, 158, 11, 230), width=4)
    a_hand = t * 2.5
    m.line([(clk_x, clk_y), (clk_x + 18 * math.cos(a_hand), clk_y + 18 * math.sin(a_hand))], fill=(255, 255, 255, 230), width=3)
    m.line([(clk_x - 26, clk_y - 26), (clk_x + 26, clk_y + 26)], fill=(239, 68, 68, 255), width=5)


def anim_fomo_oscilloscope(m: CanvasMapper, t: float, dur: float, diag: dict):
    draw_motes(m, t, (239, 68, 68))
    m.rrect(235, 535, 845, 1130, radius=38, fill=(16, 20, 32, 245), outline=(148, 163, 184, 160), width=5)
    m.rrect(460, 549, 620, 567, radius=9, fill=(9, 12, 20, 255))

    flash = int(175 + 80 * math.sin(t * 7.0))
    m.rrect(280, 595, 800, 745, radius=18, fill=(239, 68, 68, 45), outline=(239, 68, 68, flash), width=4)
    m.rrect(280, 795, 800, 885, radius=16, fill=(24, 28, 42, 240), outline=(245, 158, 11, 150), width=2)
    m.rrect(310, 848, 770, 866, radius=8, fill=(255, 255, 255, 30))
    m.rrect(310, 848, 420, 866, radius=8, fill=(239, 68, 68, 255))

    m.rrect(280, 920, 800, 995, radius=16, fill=(24, 28, 42, 240), outline=(239, 68, 68, 140), width=2)
    dot_r = 9 + 4 * math.sin(t * 8.0)
    m.ellipse(325 - dot_r, 957 - dot_r, 325 + dot_r, 957 + dot_r, fill=(239, 68, 68, 255))

    btn_s = int(4 * math.sin(t * 6.0))
    m.rrect(300 - btn_s, 1025 - btn_s // 2, 780 + btn_s, 1098 + btn_s // 2, radius=20, fill=(239, 68, 68, 245))

    m.rrect(110, 1175, 970, 1315, radius=16, fill=(14, 18, 30, 235), outline=(239, 68, 68, 175), width=2)
    pts = []
    for x in range(130, 950, 10):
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
    m.line(pts, fill=(239, 68, 68, 255), width=4)


def anim_anchor_meters(m: CanvasMapper, t: float, dur: float, diag: dict):
    draw_motes(m, t)
    m.rrect(155, 550, 925, 955, radius=28, fill=(16, 22, 36, 240), outline=(245, 158, 11, 180), width=4)
    m.ellipse(520, 575, 560, 615, fill=(9, 12, 20, 255), outline=(245, 158, 11, 180), width=3)

    su = ease_out_cubic((t - 0.6) / 0.55)
    if su > 0:
        m.line([(330, 725), (330 + 420 * su, 725 - 68 * su)], fill=(239, 68, 68, 255), width=11)

    if t > 1.0:
        pulse = int(175 + 80 * math.sin(t * 4.5))
        m.rrect(270, 775, 810, 915, radius=18, fill=(245, 158, 11, 35), outline=(245, 158, 11, pulse), width=4)

    m.rrect(120, 1015, 960, 1295, radius=20, fill=(16, 22, 36, 235), outline=(148, 163, 184, 130), width=2)
    u = ease_out_cubic((t - 1.6) / 1.8)
    m2_pct = max(25, min(98, int(diag.get("meter2_pct", 90) or 90))) / 100.0
    m.rrect(160, 1105, 920, 1132, radius=10, fill=(255, 255, 255, 28))
    m.rrect(160, 1105, 160 + max(16, int(760 * (0.85 - 0.63 * u))), 1132, radius=10, fill=(239, 68, 68, 235))
    m.rrect(160, 1228, 920, 1255, radius=10, fill=(255, 255, 255, 28))
    m.rrect(160, 1228, 160 + max(16, int(760 * m2_pct * u)), 1255, radius=10, fill=(16, 185, 129, 255))


def anim_split_comparison(m: CanvasMapper, t: float, dur: float, diag: dict):
    draw_motes(m, t, (56, 189, 248))
    m.rrect(75, 560, 515, 1120, radius=24, fill=(28, 18, 26, 235), outline=(239, 68, 68, 210), width=4)
    m.rrect(155, 675, 435, 815, radius=14, fill=(45, 26, 36, 255), outline=(239, 68, 68, 230), width=4)
    lpts = [(x, 965 + 36 * math.sin(x * 0.14 + t * 9.0) * math.cos(x * 0.05 - t * 4.0)) for x in range(110, 480, 12)]
    m.line(lpts, fill=(239, 68, 68, 255), width=4)

    m.rrect(565, 560, 1005, 1120, radius=24, fill=(16, 26, 40, 235), outline=(56, 189, 248, 210), width=4)
    cx, cy = 785, 745
    for k in range(3):
        u = (t * 0.8 + k * 0.33) % 1.0
        rr = int(32 + u * 92)
        a = int(230 * (1.0 - u))
        m.ellipse(cx - rr, cy - rr, cx + rr, cy + rr, outline=(56, 189, 248, a), width=4)
    m.rrect(cx - 56, cy - 46, cx + 56, cy + 46, radius=14, fill=(22, 38, 60, 255), outline=(56, 189, 248, 255), width=4)
    rpts = [(x, 965 + 3 * math.sin(x * 0.06 + t * 3.0)) for x in range(600, 970, 14)]
    m.line(rpts, fill=(56, 189, 248, 245), width=4)

    spct = max(25, min(98, int(diag.get("stat_pct", 80) or 80))) / 100.0
    m.rrect(110, 1185, 970, 1300, radius=18, fill=(18, 24, 38, 235), outline=(245, 158, 11, 175), width=3)
    m.rrect(145, 1255, 935, 1278, radius=9, fill=(255, 255, 255, 30))
    bu = ease_out_cubic((t - 1.5) / 1.8)
    m.rrect(145, 1255, 145 + max(14, int(790 * spct * bu)), 1278, radius=9, fill=(239, 68, 68, 255))


def anim_defense_shield(m: CanvasMapper, t: float, dur: float, diag: dict):
    draw_motes(m, t, (16, 185, 129))
    cx, cy = 540, 865
    for r, a in [(220, 110), (305, 65)]:
        m.ellipse(cx - r, cy - r, cx + r, cy + r, outline=(16, 185, 129, a), width=3)
    ang = (-t * 24.0) % 360.0
    m.arc(cx - 260, cy - 260, cx + 260, cy + 260, ang, ang + 115, fill=(245, 158, 11, 225), width=5)
    m.arc(cx - 260, cy - 260, cx + 260, cy + 260, ang + 180, ang + 295, fill=(16, 185, 129, 225), width=5)
    for sx in (420, 540, 660):
        m.line([(sx, 505), (sx + math.sin(t * 3 + sx) * 14, 595)], fill=(245, 158, 11, 145), width=3)

    pulse = 1.0 + 0.025 * math.sin(t * 3.5)
    sw, sh = 175 * pulse, 210 * pulse
    shield = [
        (cx, cy - sh), (cx + sw, cy - sh * 0.62), (cx + sw * 0.88, cy + sh * 0.25),
        (cx, cy + sh), (cx - sw * 0.88, cy + sh * 0.25), (cx - sw, cy - sh * 0.62),
    ]
    m.polygon(shield, fill=(14, 38, 36, 240), outline=(16, 185, 129, 255), width=7)
    inner = [(cx + (px - cx) * 0.84, cy + (py - cy) * 0.84) for (px, py) in shield]
    m.polygon(inner, outline=(245, 158, 11, 210), width=3)
    m.rrect(125, 1165, 955, 1280, radius=20, fill=(14, 34, 34, 235), outline=(16, 185, 129, 210), width=3)


ANIM_DISPATCH = {
    "hook_puppet": anim_hook_puppet,
    "decoy_bars": anim_decoy_bars,
    "maze_blueprint": anim_maze_blueprint,
    "fomo_oscilloscope": anim_fomo_oscilloscope,
    "anchor_meters": anim_anchor_meters,
    "split_comparison": anim_split_comparison,
    "defense_shield": anim_defense_shield,
}


def render_chapter_pair(args: tuple) -> tuple[str, str, str]:
    """Renders BOTH 9:16 (Facebook) and 16:9 (YouTube) raw clips for one chapter using fast direct-RGBA drawing."""
    ch, theme_index = args
    cid = ch["id"]
    dur = ch["duration"]
    frames = int(round(dur * FPS))
    vis = ch.get("visual", "hook_puppet")
    diag = ch.get("diagram", {}) or {}
    broll = ch.get("broll_image")
    anim_fn = ANIM_DISPATCH.get(vis, anim_hook_puppet)

    out_9x16 = BUILD_DIR / f"{cid}_9x16_raw.mp4"
    out_16x9 = BUILD_DIR / f"{cid}_16x9_raw.mp4"

    bg_9x16 = make_backdrop_9x16(vis, theme_index, broll)
    bg_16x9 = make_backdrop_16x9(vis, theme_index, broll)

    def _encode(out_path: Path, w: int, h: int, bg_rgb: Image.Image, scale: float, ox: float, oy: float):
        cmd = [
            FFMPEG, "-y",
            "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(FPS),
            "-i", "-",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            str(out_path),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for fi in range(frames):
            t = fi / FPS
            frame = bg_rgb.copy()
            d = ImageDraw.Draw(frame, "RGBA")
            anim_fn(CanvasMapper(d, scale, ox, oy), t, dur, diag)
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError(f"FFmpeg raw encode failed on {out_path.name}")

    _encode(out_9x16, 1080, 1920, bg_9x16, 1.0, 0.0, 0.0)
    # Map canonical (0..1080, 480..1340) cleanly inside right panel (x=973..1837, y=126..814)
    _encode(out_16x9, 1920, 1080, bg_16x9, 0.80, 973.0, -258.0)
    return cid, str(out_9x16), str(out_16x9)


def append_diagram_ass(ev: list[str], ch: dict, t0: float, t1: float, scale: float, ox: float, oy: float):
    """Emits chapter-specific diagram labels mapped to either 9:16 or 16:9 showcase coordinates."""
    vis = ch.get("visual", "hook_puppet")
    dg = ch.get("diagram", {}) or {}

    def p(x: float, y: float) -> str:
        return f"\\pos({int(round(ox + x * scale))},{int(round(oy + y * scale))})"

    if vis == "decoy_bars":
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.4)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(230,975)}\\fad(200,150)}}{esc_ass(dg.get('col1_top', 'A'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(230,1152)}\\fad(200,150)}}{esc_ass(dg.get('col1_bot', 'ทางเลือก 1'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.7)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(525,925)}\\1c&H4444EF&\\fad(200,150)}}{esc_ass(dg.get('col2_top', 'TRAP'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.7)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(525,1152)}\\1c&H4444EF&\\fad(200,150)}}{esc_ass(dg.get('col2_bot', 'ตัวล่อ'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(815,870)}\\1c&H0B9EF5&\\fad(200,150)}}{esc_ass(dg.get('col3_top', 'TARGET'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(815,1152)}\\1c&H0B9EF5&\\fad(200,150)}}{esc_ass(dg.get('col3_bot', 'เป้าหมายจริง'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(672,665)}\\1c&H0B9EF5&\\fad(200,150)}}{esc_ass(dg.get('arrow_label', 'กับดักสมอง'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4{p(142,1235)}\\fad(200,150)}}{esc_ass(dg.get('bar_label', 'ผลกระทบทางจิตวิทยา:'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.5)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an6{p(938,1235)}\\1c&H0B9EF5&\\fad(200,150)}}{int(dg.get('bar_pct', 78) or 78)}%")
    elif vis == "maze_blueprint":
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(260,1173)}\\1c&H10141E&\\bord0}}{esc_ass(dg.get('entry', 'จุดเริ่ม'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(822,635)}\\1c&H81B910&}}{esc_ass(dg.get('goal', 'เป้าหมาย'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(465,985)}\\1c&HFFFFFF&}}{esc_ass(dg.get('lane1', 'ด่าน 1'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(615,815)}\\1c&HFFFFFF&}}{esc_ass(dg.get('lane2', 'ด่าน 2'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(445,655)}\\1c&HFFFFFF&}}{esc_ass(dg.get('lane3', 'ด่าน 3'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.8)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an4{p(265,1265)}\\1c&H0B9EF5&}}{esc_ass(dg.get('footer', 'สมองถูกลดความระวังตัว'))}")
    elif vis == "fomo_oscilloscope":
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(540,625)}\\1c&H4444EF&}}{esc_ass(dg.get('top_label', 'ALERT'))}")
        ev.append(f"Dialogue: 15,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5{p(540,695)}\\1c&H4444EF&}}{esc_ass(dg.get('metric_big', 'HIGH RISK'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(540,822)}\\1c&H0B9EF5&}}{esc_ass(dg.get('row1', 'แรงกดดันทางจิตวิทยา'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4{p(355,957)}\\1c&HFFFFFF&}}{esc_ass(dg.get('row2', 'ปิดสวิตช์เหตุผลทันที'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(540,1062)}\\1c&HFFFFFF&}}{esc_ass(dg.get('cta_btn', 'กับดักอารมณ์'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.5)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4{p(135,1198)}\\1c&H4444EF&}}{esc_ass(dg.get('wave_label', 'ระดับอะดรีนาลีน / ความกลัว'))}")
    elif vis == "anchor_meters":
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(540,635)}\\1c&H94A3B8&}}{esc_ass(dg.get('top_tag', 'ภาพลวงตา'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.2)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5{p(540,695)}\\1c&H94A3B8&}}{esc_ass(dg.get('strike_val', 'ภาพหลอก'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.8)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5{p(540,845)}\\1c&H0B9EF5&\\fad(220,150)}}{esc_ass(dg.get('real_val', 'ความจริง'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4{p(162,1072)}\\1c&H4444EF&}}{esc_ass(dg.get('meter1_label', 'สมองส่วนเหตุผล'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an6{p(918,1072)}\\1c&H4444EF&}}{esc_ass(dg.get('meter1_val', 'ลดฮวบ'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4{p(162,1195)}\\1c&H81B910&}}{esc_ass(dg.get('meter2_label', 'อิทธิพลทางจิตวิทยา'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.4)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an6{p(918,1195)}\\1c&H81B910&}}{esc_ass(dg.get('meter2_val', '90%'))}")
    elif vis == "split_comparison":
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(295,612)}\\1c&H4444EF&}}{esc_ass(dg.get('left_title', 'แบบเดิม'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(295,745)}\\1c&HFFFFFF&}}{esc_ass(dg.get('left_mid', 'เตือนภัย'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(295,882)}\\1c&H4444EF&}}{esc_ass(dg.get('left_sub', 'สมองตื่นตัว'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(785,612)}\\1c&HF8BD38&}}{esc_ass(dg.get('right_title', 'กับดักแนบเนียน'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(785,745)}\\1c&HFFFFFF&}}{esc_ass(dg.get('right_mid', 'เงียบ'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(785,882)}\\1c&HF8BD38&}}{esc_ass(dg.get('right_sub', 'ไม่ทันรู้ตัว'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an4{p(145,1222)}\\1c&HFFFFFF&}}{esc_ass(dg.get('stat_label', 'ผลกระทบที่พบในงานวิจัย'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 1.0)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an6{p(935,1222)}\\1c&H4444EF&}}{esc_ass(dg.get('stat_val', '+80%'))}")
    elif vis == "defense_shield":
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},BigStat,,0,0,0,,{{\\an5{p(540,842)}\\1c&H81B910&}}{esc_ass(dg.get('shield_big', 'SHIELD'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.3)},{fmt_ass_time(t1)},SmallLabel,,0,0,0,,{{\\an5{p(540,932)}\\1c&H0B9EF5&}}{esc_ass(dg.get('shield_sub', 'DEFENSE'))}")
        ev.append(f"Dialogue: 14,{fmt_ass_time(t0 + 0.6)},{fmt_ass_time(t1)},Label,,0,0,0,,{{\\an5{p(540,1222)}\\1c&H81B910&}}{esc_ass(dg.get('cta_bar', 'กดเซฟไว้เตือนสติ • กดติดตาม @รหัสจิตวิทยา'))}")


def build_ass_9x16(manifest: dict) -> Path:
    W, H = 1080, 1920
    ass_path = Path("/tmp/dark_9x16.ass")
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
    ev.append(
        f"Dialogue: 12,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},VectorShape,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H4444EF&\\bord0\\shad0\\clip(84,98,84,112)\\t(0,{dur_ms},\\clip(84,98,996,112))\\p1}}m 84 102 l 996 102 l 996 108 l 84 108{{\\p0}}"
    )
    ev.append(f"Dialogue: 12,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Tag,,0,0,0,,@รหัสจิตวิทยา  •  DARK MIND LAB")

    for ch in manifest["chapters"]:
        t0, t1, vo_dur = ch["start"], ch["end"], ch["vo_duration"]
        acc = hex_to_ass_c(ch.get("accent", "#EF4444"))
        hl_c = hex_to_ass_c(ch.get("title_hl_color", ch.get("accent", "#EF4444")))
        t_clean, hl_clean = esc_ass(ch.get("title", "")), esc_ass(ch.get("title_hl", ""))
        title_txt = t_clean.replace(hl_clean, f"{{\\1c{hl_c}}}{hl_clean}{{\\1c&HFFFFFF&}}", 1) if (hl_clean and hl_clean in t_clean) else t_clean

        ev.append(f"Dialogue: 10,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Kicker,,0,0,0,,{{\\1c{acc}\\fad(220,160)}}{esc_ass(ch.get('kicker', ''))}")
        ev.append(f"Dialogue: 10,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Title,,0,0,0,,{{\\an8\\move(540,280,540,260,0,280)\\fad(220,160)}}{title_txt}")
        ev.append(f"Dialogue: 10,{fmt_ass_time(t0 + 0.12)},{fmt_ass_time(t1)},Sub,,0,0,0,,{{\\an8\\move(540,372,540,356,0,280)\\fad(220,160)}}{esc_ass(ch.get('sub', ''))}")
        append_diagram_ass(ev, ch, t0, t1, 1.0, 0.0, 0.0)

        caps = ch.get("captions", [])
        weights = [max(5, len(c[0])) for c in caps]
        tot_w = max(1, sum(weights))
        cur, usable = t0 + 0.15, max(2.0, vo_dur - 0.55)
        for ci, item in enumerate(caps):
            ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
            hl = esc_ass(item[1] if (isinstance(item, list) and len(item) > 1) else "")
            cs, ce = cur, min(t1 - 0.08, cur + usable * (weights[ci] / tot_w))
            cur = ce
            styled = ctxt.replace(hl, f"{{\\1c{acc}}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in ctxt) else ctxt
            ev.append(f"Dialogue: 25,{fmt_ass_time(cs)},{fmt_ass_time(ce)},Cap,,0,0,0,,{{\\an5\\pos(540,1445)\\fad(120,90)}}{styled}")

    ass_path.write_text(header + "\n".join(ev) + "\n", encoding="utf-8")
    return ass_path


def build_ass_16x9(manifest: dict) -> Path:
    W, H = 1920, 1080
    ass_path = Path("/tmp/dark_16x9.ass")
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
Style: Tag,Kanit,24,&H45FFFFFF,&H00FFFFFF,&H80000000,&H00000000,1,0,0,0,100,100,3.0,0,1,2,0,7,88,60,82,1
Style: Kicker,Kanit,30,&H000B9EF5,&H000B9EF5,&H60000000,&H00000000,1,0,0,0,100,100,3.0,0,1,2,0,4,88,980,0,1
Style: Title,Kanit,76,&H00FFFFFF,&H00FFFFFF,&H30080A10,&H90000000,1,0,0,0,100,100,0.5,0,1,5,4,7,88,990,0,1
Style: Sub,Kanit,38,&H00CBD5E1,&H00CBD5E1,&H50080A10,&H80000000,0,0,0,0,100,100,0.5,0,1,3,2,7,88,990,0,1
Style: Cap,Kanit,58,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H98000000,1,0,0,0,100,100,0.5,0,1,6.5,4,5,120,120,0,1
Style: Label,Kanit,26,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H80000000,1,0,0,0,100,100,0.5,0,1,2.5,0,5,30,30,0,1
Style: BigStat,Kanit,50,&H000B9EF5,&H000B9EF5,&H00080A10,&H80000000,1,0,0,0,100,100,1.0,0,1,3.5,2,5,30,30,0,1
Style: SmallLabel,Kanit,21,&H00CBD5E1,&H00CBD5E1,&H00080A10,&H80000000,1,0,0,0,100,100,0.5,0,1,2,0,5,30,30,0,1
Style: VectorShape,Kanit,20,&H004444EF,&H004444EF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    ev.append(
        f"Dialogue: 12,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},VectorShape,,0,0,0,,"
        f"{{\\an7\\pos(0,0)\\1c&H4444EF&\\bord0\\shad0\\clip(80,52,80,66)\\t(0,{dur_ms},\\clip(80,52,1840,66))\\p1}}m 80 56 l 1840 56 l 1840 62 l 80 62{{\\p0}}"
    )
    ev.append(f"Dialogue: 12,{fmt_ass_time(0)},{fmt_ass_time(total_dur)},Tag,,0,0,0,,@รหัสจิตวิทยา  •  DARK MIND LAB")

    for ch in manifest["chapters"]:
        t0, t1, vo_dur = ch["start"], ch["end"], ch["vo_duration"]
        acc = hex_to_ass_c(ch.get("accent", "#EF4444"))
        hl_c = hex_to_ass_c(ch.get("title_hl_color", ch.get("accent", "#EF4444")))
        t_clean, hl_clean = esc_ass(ch.get("title", "")), esc_ass(ch.get("title_hl", ""))
        title_txt = t_clean.replace(hl_clean, f"{{\\1c{hl_c}}}{hl_clean}{{\\1c&HFFFFFF&}}", 1) if (hl_clean and hl_clean in t_clean) else t_clean

        ev.append(f"Dialogue: 10,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Kicker,,0,0,0,,{{\\an4\\pos(92,265)\\1c{acc}\\fad(220,160)}}{esc_ass(ch.get('kicker', ''))}")
        ev.append(f"Dialogue: 10,{fmt_ass_time(t0)},{fmt_ass_time(t1)},Title,,0,0,0,,{{\\an7\\move(92,335,92,315,0,280)\\fad(220,160)}}{title_txt}")
        ev.append(f"Dialogue: 10,{fmt_ass_time(t0 + 0.12)},{fmt_ass_time(t1)},Sub,,0,0,0,,{{\\an7\\move(92,505,92,485,0,280)\\fad(220,160)}}{esc_ass(ch.get('sub', ''))}")
        append_diagram_ass(ev, ch, t0, t1, 0.80, 973.0, -258.0)

        caps = ch.get("captions", [])
        weights = [max(5, len(c[0])) for c in caps]
        tot_w = max(1, sum(weights))
        cur, usable = t0 + 0.15, max(2.0, vo_dur - 0.55)
        for ci, item in enumerate(caps):
            ctxt = esc_ass(item[0] if isinstance(item, list) else str(item))
            hl = esc_ass(item[1] if (isinstance(item, list) and len(item) > 1) else "")
            cs, ce = cur, min(t1 - 0.08, cur + usable * (weights[ci] / tot_w))
            cur = ce
            styled = ctxt.replace(hl, f"{{\\1c{acc}}}{hl}{{\\1c&HFFFFFF&}}", 1) if (hl and hl in ctxt) else ctxt
            ev.append(f"Dialogue: 25,{fmt_ass_time(cs)},{fmt_ass_time(ce)},Cap,,0,0,0,,{{\\an5\\pos(960,962)\\fad(120,90)}}{styled}")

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
    """Generates unique 1280x720 YouTube Thumbnail blending Ch1 documentary B-roll + Noir graphic + bold Kanit text."""
    tw, th = 1280, 720
    base = Image.new("RGB", (tw, th), (9, 12, 20))
    broll = fit_broll_cover(manifest["chapters"][0].get("broll_image"), tw, th)
    if broll is not None:
        base = Image.blend(base, broll, 0.58)

    im = base.convert("RGBA")
    d = ImageDraw.Draw(im)
    for x in range(0, 820, 8):
        a = int(235 * (1.0 - x / 820.0))
        d.rectangle([(x, 0), (x + 8, th)], fill=(9, 12, 20, a))

    glow = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    gld = ImageDraw.Draw(glow)
    gld.ellipse([(720, 40), (1240, 660)], fill=(239, 68, 68, 90))
    gld.ellipse([(60, 120), (620, 620)], fill=(245, 158, 11, 55))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=50))
    im.alpha_composite(glow)

    od = ImageDraw.Draw(im)
    cx, cy = 985, 390
    for r, a in [(135, 125), (195, 78), (255, 42)]:
        od.ellipse([(cx - r, cy - r), (cx + r, cy + r)], outline=(245, 158, 11, a), width=3)
    od.line([(855, 95), (1115, 115)], fill=(245, 158, 11, 240), width=7)
    for px, py in [(985, 245), (910, 390), (1060, 390)]:
        od.line([(985, 105), (px, py)], fill=(250, 204, 21, 170), width=2)
    od.ellipse([(940, 225), (1030, 320)], fill=(12, 16, 26, 235), outline=(245, 158, 11, 230), width=4)
    od.polygon([(985, 335), (895, 375), (860, 680), (1110, 680), (1075, 375)], fill=(12, 16, 26, 235), outline=(245, 158, 11, 230), width=4)
    od.ellipse([(965, 252), (1005, 292)], fill=(239, 68, 68, 245))
    od.ellipse([(977, 264), (993, 280)], fill=(255, 230, 190, 255))
    od.rounded_rectangle([(62, 118), (430, 174)], radius=10, fill=(239, 68, 68, 240))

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
Style: L1,Kanit,92,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H90000000,1,0,0,0,100,100,0.5,0,1,6,5,4,60,60,0,1
Style: L2,Kanit,96,&H000B9EF5,&H000B9EF5,&H00080A10,&H90000000,1,0,0,0,100,100,0.5,0,1,6,5,4,60,60,0,1
Style: Sub,Kanit,38,&H00CBD5E1,&H00CBD5E1,&H00080A10,&H80000000,1,0,0,0,100,100,0.5,0,1,3,2,4,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 10,0:00:00.00,0:00:05.00,Badge,,0,0,0,,{{\\an5\\pos(246,146)}}{badge}
Dialogue: 10,0:00:00.00,0:00:05.00,L1,,0,0,0,,{{\\an4\\pos(64,295)}}{line1}
Dialogue: 10,0:00:00.00,0:00:05.00,L2,,0,0,0,,{{\\an4\\pos(64,425)}}{line2}
Dialogue: 10,0:00:00.00,0:00:05.00,Sub,,0,0,0,,{{\\an4\\pos(64,555)}}{sub}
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
    print(f"[OK] Rendered 1280x720 documentary thumbnail -> {OUT_THUMB}", flush=True)


def finalize_video(concat_file: Path, audio_path: Path, ass_path: Path, out_video: Path):
    fonts_esc = str(FONTS_DIR).replace("\\", "/").replace(":", "\\:")
    subprocess.run(
        [
            FFMPEG, "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-i", str(audio_path),
            "-vf", f"ass='{ass_path}':fontsdir='{fonts_esc}',format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.2",
            "-preset", "veryfast", "-crf", "19", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest",
            str(out_video),
        ],
        check=True,
    )


def main():
    manifest = json.loads((BUILD_DIR / "manifest.json").read_text(encoding="utf-8"))
    theme_index = int(manifest.get("theme_index", 0) or 0)
    workers = min(4, max(2, os.cpu_count() or 2))
    print(f"Rendering DUAL 16:9 + 9:16 chapters at {FPS}fps ({workers} workers, theme={theme_index})...", flush=True)

    clips_9x16, clips_16x9 = {}, {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(render_chapter_pair, (ch, theme_index)) for ch in manifest["chapters"]]
        for fut in concurrent.futures.as_completed(futs):
            cid, p9, p16 = fut.result()
            clips_9x16[cid] = p9
            clips_16x9[cid] = p16
            print(f"  [OK] Rendered dual chapter: {cid} (16:9 + 9:16)", flush=True)

    concat_9x16 = BUILD_DIR / "concat_9x16.txt"
    concat_16x9 = BUILD_DIR / "concat_16x9.txt"
    with open(concat_9x16, "w", encoding="utf-8") as f9, open(concat_16x9, "w", encoding="utf-8") as f16:
        for ch in manifest["chapters"]:
            cid = ch["id"]
            f9.write("file '" + clips_9x16[cid].replace("'", "'\\''") + "'\n")
            f16.write("file '" + clips_16x9[cid].replace("'", "'\\''") + "'\n")

    audio_path = mix_audio(manifest)
    ass_9x16 = build_ass_9x16(manifest)
    ass_16x9 = build_ass_16x9(manifest)

    finalize_video(concat_16x9, audio_path, ass_16x9, OUT_YT_16X9)
    print(f"[SUCCESS] YouTube 16:9 ({OUT_YT_16X9.stat().st_size/1e6:.1f} MB) -> {OUT_YT_16X9}", flush=True)

    finalize_video(concat_9x16, audio_path, ass_9x16, OUT_FB_9X16)
    print(f"[SUCCESS] Facebook 9:16 ({OUT_FB_9X16.stat().st_size/1e6:.1f} MB) -> {OUT_FB_9X16}", flush=True)

    render_thumbnail(manifest)


if __name__ == "__main__":
    main()
