#!/usr/bin/env python3.13
"""One Image: Dog Pretending It Never Touched the Sofa Cushion.

A fully procedural, deterministic illustration drawn with nothing but the
Python standard library: a small scanline rasterizer (2x supersampling for
anti-aliasing), hand-placed shapes, seeded fur/fluff detail, and a minimal
PNG encoder. No external assets, fonts, or network.

Usage:
    python3 main.py [output_path]

Default output is /output/entry.png; argv[1] or the ENTRY_OUTPUT
environment variable override it (handy for local checks).
"""

import math
import os
import random
import struct
import sys
import zlib

W = H = 1024          # final image size
SS = 2                # supersampling factor
CW, CH = W * SS, H * SS

rng = random.Random(20261224)   # fixed seed: every run draws the same dog


# --------------------------------------------------------------------------
# Tiny rasterizer. All coordinates are in final-image (1024) space and get
# scaled by SS internally. Colors are (r, g, b) tuples, alpha 0..255.
# --------------------------------------------------------------------------
class Canvas:
    def __init__(self):
        self.px = bytearray(CW * CH * 3)

    def _span(self, y, x0, x1, color, alpha=255):
        """Fill one horizontal run on supersampled row y."""
        if y < 0 or y >= CH:
            return
        x0 = max(0, int(x0))
        x1 = min(CW - 1, int(x1))
        if x1 < x0:
            return
        i = (y * CW + x0) * 3
        n = x1 - x0 + 1
        if alpha >= 255:
            self.px[i:i + n * 3] = bytes(color) * n
        else:
            a = alpha / 255.0
            ia = 1.0 - a
            r, g, b = color
            px = self.px
            for k in range(i, i + n * 3, 3):
                px[k] = int(r * a + px[k] * ia)
                px[k + 1] = int(g * a + px[k + 1] * ia)
                px[k + 2] = int(b * a + px[k + 2] * ia)

    def rect(self, x, y, w, h, color, alpha=255):
        for yy in range(int(y * SS), int((y + h) * SS)):
            self._span(yy, x * SS, (x + w) * SS - 1, color, alpha)

    def vgradient(self, x, y, w, h, top, bottom):
        for yy in range(int(y * SS), int((y + h) * SS)):
            t = (yy / SS - y) / max(1.0, h)
            c = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            self._span(yy, x * SS, (x + w) * SS - 1, c)

    def ellipse(self, cx, cy, rx, ry, color, alpha=255):
        y0, y1 = int((cy - ry) * SS), int((cy + ry) * SS)
        for yy in range(y0, y1 + 1):
            dy = (yy / SS - cy) / ry
            if abs(dy) >= 1.0:
                continue
            dx = rx * math.sqrt(1.0 - dy * dy)
            self._span(yy, (cx - dx) * SS, (cx + dx) * SS - 1, color, alpha)

    def circle(self, cx, cy, r, color, alpha=255):
        self.ellipse(cx, cy, r, r, color, alpha)

    def polygon(self, pts, color, alpha=255):
        """Scanline polygon fill; pts are (x, y) in final-image space."""
        sp = [(x * SS, y * SS) for x, y in pts]
        ys = [p[1] for p in sp]
        y0, y1 = int(min(ys)), int(max(ys))
        n = len(sp)
        for yy in range(y0, y1 + 1):
            yc = yy + 0.5
            nodes = []
            for i in range(n):
                x1, y1e = sp[i]
                x2, y2e = sp[(i + 1) % n]
                if (y1e <= yc < y2e) or (y2e <= yc < y1e):
                    nodes.append(x1 + (yc - y1e) / (y2e - y1e) * (x2 - x1))
            nodes.sort()
            for i in range(0, len(nodes) - 1, 2):
                self._span(yy, nodes[i], nodes[i + 1] - 1, color, alpha)

    def capsule(self, x1, y1, x2, y2, r, color, alpha=255):
        """Thick line segment with round caps (stamped circles)."""
        dist = math.hypot(x2 - x1, y2 - y1)
        steps = max(1, int(dist / max(1.0, r * 0.45)))
        for i in range(steps + 1):
            t = i / steps
            self.circle(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, r, color, alpha)

    def polyline(self, pts, r, color, alpha=255):
        for i in range(len(pts) - 1):
            self.capsule(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
                         r, color, alpha)

    def strand(self, x, y, angle, length, width, color, alpha=255):
        """One tapered fur strand: a slim triangle pointing along angle."""
        dx, dy = math.cos(angle), math.sin(angle)
        px_, py_ = -dy * width, dx * width
        tip = (x + dx * length, y + dy * length)
        self.polygon([(x + px_, y + py_), (x - px_, y - py_), tip],
                     color, alpha)

    def bezier(self, p0, p1, p2, p3, steps=24):
        pts = []
        for i in range(steps + 1):
            t = i / steps
            mt = 1 - t
            x = (mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0]
                 + 3 * mt * t * t * p2[0] + t ** 3 * p3[0])
            y = (mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1]
                 + 3 * mt * t * t * p2[1] + t ** 3 * p3[1])
            pts.append((x, y))
        return pts

    def blob(self, cx, cy, rx, ry, color, alpha=255, wobble=0.16, phase=0.0):
        """Organic closed blob (wobbled ellipse outline, polygon filled)."""
        pts = []
        for i in range(40):
            a = i / 40 * math.tau
            w = 1.0 + wobble * math.sin(3 * a + phase) \
                + wobble * 0.6 * math.sin(5 * a + phase * 2.1)
            pts.append((cx + math.cos(a) * rx * w, cy + math.sin(a) * ry * w))
        self.polygon(pts, color, alpha)
        return pts

    def rounded_rect(self, x, y, w, h, r, color, alpha=255):
        pts = []
        for cx, cy, a0 in ((x + r, y + r, math.pi), (x + w - r, y + r, -math.pi / 2),
                           (x + w - r, y + h - r, 0.0), (x + r, y + h - r, math.pi / 2)):
            for i in range(9):
                a = a0 + i / 8 * math.pi / 2
                pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
        self.polygon(pts, color, alpha)


def shade(color, f):
    return tuple(max(0, min(255, int(c * f))) for c in color)


def mix(c1, c2, t):
    return tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))


# Palette -------------------------------------------------------------------
WALL_TOP = (23, 66, 66)
WALL_BOT = (13, 42, 46)
FLOOR = (122, 79, 44)
FLOOR_DARK = (96, 60, 33)
RUG = (166, 66, 47)
RUG_DARK = (138, 52, 38)
RUG_CREAM = (232, 205, 164)
SOFA = (110, 52, 70)          # deep plum, makes the gold dog pop
SOFA_LIGHT = (133, 68, 88)
SOFA_DARK = (82, 38, 54)
SOFA_INNER = (233, 219, 190)  # cushion innards
GOLD = (217, 154, 63)
GOLD_LIGHT = (240, 189, 103)
GOLD_DARK = (169, 106, 36)
CREAM = (247, 223, 174)
EAR = (185, 122, 44)
OUTLINE = (94, 58, 26)
NOSE = (43, 33, 28)
EYE = (46, 30, 20)
FLUFF = (255, 246, 232)
FLUFF_SHADOW = (216, 199, 171)
FLUFF_MID = (240, 228, 205)
WOOD = (74, 48, 28)


cv = Canvas()


# --------------------------------------------------------------------------
# Scene pieces
# --------------------------------------------------------------------------
def fluff_puff(cx, cy, r, seed_phase=0.0, shadow=True):
    """One cotton-stuffing puff: shadowed base, lobed white top, fibre ticks."""
    if shadow:
        cv.ellipse(cx + r * 0.10, cy + r * 0.30, r * 0.95, r * 0.55,
                   FLUFF_SHADOW, 150)
    cv.blob(cx, cy, r, r * 0.78, FLUFF_MID, wobble=0.20, phase=seed_phase)
    lobes = 6
    for i in range(lobes):
        a = i / lobes * math.tau + seed_phase
        lx = cx + math.cos(a) * r * 0.52
        ly = cy + math.sin(a) * r * 0.40 - r * 0.08
        cv.circle(lx, ly, r * 0.46, FLUFF)
    cv.circle(cx, cy - r * 0.16, r * 0.55, FLUFF)
    cv.ellipse(cx - r * 0.18, cy - r * 0.34, r * 0.34, r * 0.20, (255, 252, 245))
    for _ in range(7):  # stray fibres
        a = rng.uniform(0, math.tau)
        sx, sy = cx + math.cos(a) * r * 0.8, cy + math.sin(a) * r * 0.6
        cv.strand(sx, sy, a + rng.uniform(-0.5, 0.5), rng.uniform(8, 18),
                  1.6, FLUFF, 200)


def torn_scrap(cx, cy, w, h, angle, color=SOFA):
    """A jagged piece of torn cushion fabric with stuffing spilling out."""
    pts = []
    n = 13
    for i in range(n):
        a = i / n * math.tau
        # irregular radii (never a neat alternating star)
        rr = rng.uniform(0.72, 1.22)
        lx, ly = math.cos(a) * w * rr, math.sin(a) * h * rr
        pts.append((cx + lx * math.cos(angle) - ly * math.sin(angle),
                    cy + lx * math.sin(angle) + ly * math.cos(angle)))
    cv.polygon([(x, y + 5) for x, y in pts], shade(color, 0.55), 160)
    cv.polygon(pts, shade(color, 1.06))
    inner = [(cx + (x - cx) * 0.55, cy + (y - cy) * 0.55) for x, y in pts]
    cv.polygon(inner, SOFA_INNER)
    # a folded-back fabric flap
    flap = [(cx - w * 0.5, cy - h * 0.2), (cx + w * 0.1, cy - h * 0.75),
            (cx + w * 0.35, cy + h * 0.05), (cx - w * 0.15, cy + h * 0.3)]
    cv.polygon(flap, shade(color, 1.28))
    # stuffing spilling over most of the scrap so it reads as debris
    fluff_puff(cx + w * 0.10, cy - 2, min(w, h) * 0.78, seed_phase=cx * 0.01)
    fluff_puff(cx - w * 0.42, cy + h * 0.18, min(w, h) * 0.42,
               seed_phase=cx * 0.023)


def tear(cx, cy, rx, ry, phase=0.0):
    """An irregular rip in upholstery: dark mouth, cream innards, flaps."""
    pts = []
    n = 17
    for i in range(n):
        a = i / n * math.tau
        rr = 0.78 + 0.30 * abs(math.sin(i * 2.7 + phase)) \
            + rng.uniform(-0.08, 0.10)
        pts.append((cx + math.cos(a) * rx * rr, cy + math.sin(a) * ry * rr))
    cv.polygon([(x, y + 7) for x, y in pts], shade(SOFA_DARK, 0.7))
    cv.polygon(pts, SOFA_INNER)
    inner = [(cx + (x - cx) * 0.66, cy + (y - cy) * 0.62) for x, y in pts]
    cv.polygon(inner, shade(SOFA_INNER, 0.88))
    # torn fabric flaps curling back over the hole
    for fx, fy, fa in ((-0.72, -0.55, 0.5), (0.78, -0.3, -0.4), (0.1, 0.85, 0.2)):
        bx, by = cx + fx * rx, cy + fy * ry
        flap = [(bx, by), (bx + math.cos(fa) * rx * 0.55, by - ry * 0.34),
                (bx + rx * 0.30, by + ry * 0.30)]
        cv.polygon(flap, SOFA_LIGHT)
        cv.polyline([flap[0], flap[1]], 3, SOFA_DARK, 160)


def background():
    cv.vgradient(0, 0, W, 740, WALL_TOP, WALL_BOT)
    # subtle wall panelling
    for x in (96, 320, 704, 928):
        cv.rect(x, 60, 3, 620, shade(WALL_TOP, 1.25), 90)
    cv.rect(0, 690, W, 10, shade(WALL_BOT, 0.7))
    # crooked picture frame, knocked askew in the commotion
    cx, cy, ang = 196, 196, -0.13
    def rot(x, y):
        return (cx + x * math.cos(ang) - y * math.sin(ang),
                cy + x * math.sin(ang) + y * math.cos(ang))
    cv.polygon([rot(-108, -84), rot(108, -84), rot(108, 84), rot(-108, 84)], WOOD)
    cv.polygon([rot(-92, -68), rot(92, -68), rot(92, 68), rot(-92, 68)],
               (196, 216, 205))
    cv.polygon([rot(-92, 68), rot(-30, -6), rot(8, 30), rot(46, -22),
                rot(92, 68)], (92, 130, 102))          # little hills
    sx, sy = rot(52, -38)
    cv.circle(sx, sy, 17, (244, 197, 92))              # sun
    # floor with plank seams running to a vanishing point
    cv.vgradient(0, 700, W, H - 700, shade(FLOOR, 1.12), FLOOR_DARK)
    for i in range(-4, 9):
        x_bot = i * 170 - 60
        cv.capsule(512 + (x_bot - 512) * 0.32, 700, x_bot, H, 2.2,
                   shade(FLOOR_DARK, 0.8), 160)
    for y, a in ((748, 90), (812, 110), (892, 130), (982, 150)):
        cv.rect(0, y, W, 3, shade(FLOOR_DARK, 0.85), a)
    # braided rug the crime scene sits on
    cv.ellipse(512, 902, 470, 118, RUG_DARK)
    cv.ellipse(512, 896, 452, 110, RUG)
    cv.ellipse(512, 896, 392, 92, RUG_CREAM)
    cv.ellipse(512, 896, 372, 86, RUG)
    cv.ellipse(512, 896, 300, 68, shade(RUG, 1.08))
    for i in range(46):  # rug fringe ticks
        a = i / 46 * math.tau
        x, y = 512 + math.cos(a) * 458, 898 + math.sin(a) * 112
        if y > 800:
            cv.strand(x, y, a, 12, 2.0, RUG_CREAM, 170)


def sofa():
    # ground shadow
    cv.ellipse(512, 846, 452, 62, (40, 22, 14), 110)
    # backrest
    cv.rounded_rect(96, 330, 832, 330, 74, SOFA_DARK)
    cv.rounded_rect(110, 318, 804, 330, 70, SOFA)
    cv.rounded_rect(132, 338, 760, 150, 56, SOFA_LIGHT, 120)
    # back cushions: left intact, right slumped and ripped open
    cv.rounded_rect(150, 356, 330, 252, 48, shade(SOFA_LIGHT, 1.04))
    cv.rounded_rect(168, 372, 294, 120, 40, shade(SOFA_LIGHT, 1.14), 110)
    cv.rounded_rect(544, 366, 330, 242, 48, shade(SOFA_LIGHT, 0.94))
    # irregular rip in the right back cushion, stuffing bulging out
    tear(724, 478, 104, 74, phase=1.3)
    fluff_puff(706, 462, 58, 1.7)
    fluff_puff(772, 500, 44, 4.2)
    fluff_puff(664, 512, 36, 2.9)
    # seat cushions
    cv.rounded_rect(150, 596, 340, 128, 40, SOFA_LIGHT)
    cv.rounded_rect(166, 608, 308, 44, 22, shade(SOFA_LIGHT, 1.16), 120)
    cv.rounded_rect(534, 596, 340, 128, 40, shade(SOFA_LIGHT, 0.96))
    tear(700, 652, 122, 40, phase=3.1)
    fluff_puff(652, 640, 40, 0.6)
    fluff_puff(742, 656, 48, 3.3)
    # arms
    for x in (66, 828):
        cv.rounded_rect(x, 470, 130, 300, 52, SOFA_DARK)
        cv.rounded_rect(x + 8, 458, 114, 300, 48, SOFA)
        cv.ellipse(x + 65, 492, 52, 34, SOFA_LIGHT, 160)
    # soft seam curve on the intact cushion + tufting buttons
    seam = cv.bezier((186, 404), (300, 386), (430, 386), (446, 420))
    cv.polyline(seam, 3.5, shade(SOFA_DARK, 1.1), 130)
    seam2 = cv.bezier((186, 560), (300, 580), (430, 580), (446, 548))
    cv.polyline(seam2, 3.5, shade(SOFA_DARK, 1.1), 110)
    for bx, by in ((238, 452), (392, 452), (238, 540), (392, 540)):
        cv.circle(bx, by, 8, SOFA_DARK)
        cv.circle(bx - 2, by - 2, 3, SOFA_LIGHT)
    # stubby wooden legs
    for x in (150, 830):
        cv.polygon([(x, 756), (x + 44, 756), (x + 36, 812), (x + 8, 812)], WOOD)


def scattered_stuffing_behind():
    # drifts piled against the sofa base and across the rug
    for cx, cy, r in ((196, 792, 62), (300, 822, 48), (828, 788, 66),
                      (716, 826, 50), (128, 862, 44), (906, 858, 48),
                      (392, 852, 38), (640, 856, 42)):
        fluff_puff(cx, cy, r, seed_phase=cx * 0.013)
    torn_scrap(250, 742, 74, 34, 0.4)
    torn_scrap(806, 724, 84, 38, -0.5)


def fur_fill(cx, cy, rx, ry, count, base_angle, spread, colors,
             length=(16, 34), alpha=120):
    """Short directional fur strokes scattered inside an ellipse."""
    for _ in range(count):
        a = rng.uniform(0, math.tau)
        d = math.sqrt(rng.uniform(0, 1))
        x = cx + math.cos(a) * rx * d
        y = cy + math.sin(a) * ry * d
        ang = base_angle + rng.uniform(-spread, spread)
        cv.strand(x, y, ang, rng.uniform(*length), rng.uniform(1.6, 2.6),
                  rng.choice(colors), alpha)


def paw(cx, cy, rx, ry, angle=0.0, toes=4):
    # rounded paw with toe bumps along the front edge, not a flat pancake
    cv.ellipse(cx, cy + 4, rx, ry, GOLD_DARK)
    cv.ellipse(cx, cy, rx, ry, GOLD)
    cv.ellipse(cx, cy - ry * 0.30, rx * 0.82, ry * 0.58,
               mix(GOLD_LIGHT, CREAM, 0.45))
    for i in range(toes):
        t = (i / (toes - 1) - 0.5) if toes > 1 else 0
        tx = cx + t * rx * 1.28
        ty = cy + ry * 0.52
        cv.ellipse(tx, ty, rx * 0.30, ry * 0.52, GOLD_LIGHT)
        cv.ellipse(tx, ty - ry * 0.16, rx * 0.20, ry * 0.30,
                   mix(GOLD_LIGHT, CREAM, 0.55))
        if i < toes - 1:  # groove between toes
            gx = cx + (t + 0.5 / (toes - 1)) * rx * 1.28
            cv.capsule(gx, cy + ry * 0.30, gx, cy + ry * 0.86, 2.4,
                       GOLD_DARK, 190)
        cv.strand(tx, cy + ry * 0.98, math.pi / 2, 8, 2.6, (90, 70, 60))


def dog():
    # soft shadow under the very innocent suspect
    cv.ellipse(512, 918, 300, 46, (52, 26, 16), 120)

    # tail sweeping out to the right, thick and feathered
    tail = cv.bezier((636, 836), (772, 876), (858, 824), (842, 730))
    cv.polyline(tail, 44, GOLD_DARK)
    cv.polyline(tail, 36, GOLD)
    for i, (x, y) in enumerate(tail):  # fluffy lobes break the banana outline
        if i % 3 == 0:
            cv.circle(x + rng.uniform(-8, 8), y + rng.uniform(-6, 10),
                      rng.uniform(24, 36),
                      rng.choice((GOLD, GOLD_LIGHT, mix(GOLD, CREAM, 0.4))))
    for i, (x, y) in enumerate(tail):
        if i % 2 == 0:
            cv.strand(x, y + 10, rng.uniform(0.6, 1.25), rng.uniform(30, 52),
                      4.0, rng.choice((GOLD_LIGHT, CREAM, GOLD)), 200)
    cv.circle(842, 730, 26, mix(GOLD, CREAM, 0.28))  # pale tail tip

    # haunches: wide sitting base
    cv.blob(512, 792, 238, 150, GOLD_DARK, wobble=0.05, phase=0.4)
    cv.blob(512, 780, 228, 146, GOLD, wobble=0.05, phase=0.4)
    cv.ellipse(372, 796, 104, 116, GOLD)          # left thigh
    cv.ellipse(652, 796, 104, 116, GOLD)          # right thigh
    cv.ellipse(356, 762, 70, 82, GOLD_LIGHT, 150)
    cv.ellipse(668, 762, 70, 82, GOLD_LIGHT, 150)
    fur_fill(372, 800, 84, 96, 80, math.pi / 2, 0.55,
             (GOLD_LIGHT, mix(GOLD, GOLD_DARK, 0.5), CREAM), alpha=85)
    fur_fill(652, 800, 84, 96, 80, math.pi / 2, 0.55,
             (GOLD_LIGHT, mix(GOLD, GOLD_DARK, 0.5), CREAM), alpha=85)

    # torso rising proud and upright
    torso = cv.bezier((392, 830), (388, 640), (420, 520), (512, 500)) + \
        cv.bezier((512, 500), (604, 520), (636, 640), (632, 830))[::-1]
    cv.polygon([(x, y + 6) for x, y in torso], GOLD_DARK)
    cv.polygon(torso, GOLD)
    fur_fill(452, 660, 52, 150, 90, math.pi / 2, 0.4,
             (mix(GOLD, GOLD_DARK, 0.5), GOLD_LIGHT), length=(18, 34), alpha=85)
    fur_fill(572, 660, 52, 150, 90, math.pi / 2, 0.4,
             (mix(GOLD, GOLD_DARK, 0.5), GOLD_LIGHT), length=(18, 34), alpha=85)

    # cream chest ruff, chest out like a medal ceremony
    chest = []
    for i in range(21):
        t = i / 20
        y = 512 + t * 316
        wdt = 96 * math.sin(math.pi * (0.16 + 0.72 * t)) + 8
        jag = 9 if i % 2 else -2
        chest.append((512 - wdt - jag, y))
    for i in range(20, -1, -1):
        t = i / 20
        y = 512 + t * 316
        wdt = 96 * math.sin(math.pi * (0.16 + 0.72 * t)) + 8
        jag = 9 if i % 2 else -2
        chest.append((512 + wdt + jag, y))
    cv.polygon(chest, CREAM)
    fur_fill(512, 680, 74, 150, 140, math.pi / 2, 0.35,
             (mix(CREAM, GOLD_LIGHT, 0.55), (255, 240, 205), GOLD_LIGHT),
             length=(18, 34), alpha=80)

    # front legs: ramrod straight, soldier at attention
    for lx in (446, 578):
        cv.rounded_rect(lx - 34, 640, 68, 252, 30, GOLD_DARK)
        cv.rounded_rect(lx - 30, 636, 60, 252, 28, GOLD)
        cv.rounded_rect(lx - 30, 636, 24, 252, 12, GOLD_LIGHT, 130)
        fur_fill(lx, 740, 24, 110, 38, math.pi / 2, 0.3,
                 (GOLD_LIGHT, mix(GOLD, GOLD_DARK, 0.5)), length=(14, 24),
                 alpha=85)
    # hind paws splayed either side
    paw(322, 916, 66, 30)
    paw(702, 916, 66, 30)
    # front paws planted; the right one rests, oh so casually, on the
    # torn cushion scrap it definitely never touched
    torn_scrap(596, 902, 92, 40, -0.18)
    paw(446, 900, 46, 30)
    paw(578, 894, 46, 30)

    head()


def head():
    cx, cy = 512, 372
    # ears first: long, floppy, slightly pinned back in innocence
    for side in (-1, 1):
        ear = cv.bezier((cx + side * 96, cy - 96), (cx + side * 196, cy - 60),
                        (cx + side * 206, cy + 92), (cx + side * 148, cy + 168))
        ear += cv.bezier((cx + side * 148, cy + 168), (cx + side * 104, cy + 120),
                         (cx + side * 96, cy + 20), (cx + side * 92, cy - 70))[::-1]
        cv.polygon([(x + side * 5, y + 6) for x, y in ear], shade(EAR, 0.78))
        cv.polygon(ear, EAR)
        fur_fill(cx + side * 146, cy + 44, 40, 108, 90, math.pi / 2, 0.45,
                 (shade(EAR, 0.86), mix(EAR, GOLD_DARK, 0.5), GOLD_LIGHT),
                 length=(18, 36), alpha=90)
        # wavy ear edge
        for i in range(9):
            t = i / 8
            ex = cx + side * (196 - 46 * t)
            ey = cy - 44 + t * 196
            cv.strand(ex, ey, math.pi / 2 + side * 0.5, 26, 3.6,
                      rng.choice((EAR, GOLD_DARK)), 190)

    # skull: big, round, held high
    cv.blob(cx, cy + 6, 158, 148, GOLD_DARK, wobble=0.03, phase=1.2)
    cv.blob(cx, cy, 152, 144, GOLD, wobble=0.03, phase=1.2)
    cv.ellipse(cx, cy - 62, 118, 74, GOLD_LIGHT, 170)     # forehead sheen
    # cheek fluff
    for side in (-1, 1):
        for i in range(12):
            t = i / 11
            x = cx + side * (128 - 26 * math.sin(t * math.pi))
            y = cy + 6 + t * 118
            cv.strand(x, y, math.pi / 2 + side * 0.6, rng.uniform(20, 34), 4.2,
                      rng.choice((GOLD, GOLD_LIGHT, CREAM)), 185)
    fur_fill(cx, cy - 70, 104, 46, 42, math.pi / 2, 0.7,
             (GOLD_LIGHT, mix(GOLD, GOLD_DARK, 0.4)), length=(12, 22), alpha=90)

    # muzzle
    cv.ellipse(cx, cy + 92, 88, 64, GOLD_DARK)
    cv.ellipse(cx, cy + 86, 84, 62, mix(GOLD, CREAM, 0.62))
    cv.ellipse(cx, cy + 66, 62, 40, mix(CREAM, (255, 246, 226), 0.5))
    fur_fill(cx, cy + 104, 62, 34, 40, math.pi / 2, 0.5,
             (mix(CREAM, GOLD_LIGHT, 0.4),), length=(10, 20), alpha=160)

    # nose with a guilty little highlight -- and a tuft stuck to it
    cv.blob(cx, cy + 52, 40, 30, NOSE, wobble=0.06, phase=0.3)
    cv.ellipse(cx - 14, cy + 40, 15, 9, (112, 94, 84))
    cv.ellipse(cx - 17, cy + 37, 7, 4, (214, 196, 182))
    for side in (-1, 1):  # nostrils
        cv.ellipse(cx + side * 17, cy + 60, 8, 6, (18, 13, 11))

    # mouth: a flat, dignified, totally unbothered line with a smirk hook
    cv.polyline(cv.bezier((cx, cy + 80), (cx, cy + 98), (cx, cy + 104),
                          (cx, cy + 110)), 5, shade(OUTLINE, 0.9))
    cv.polyline(cv.bezier((cx, cy + 110), (cx - 30, cy + 124),
                          (cx - 56, cy + 118), (cx - 66, cy + 104)), 5.5,
                shade(OUTLINE, 0.9))
    cv.polyline(cv.bezier((cx, cy + 110), (cx + 34, cy + 126),
                          (cx + 62, cy + 116), (cx + 70, cy + 98)), 5.5,
                shade(OUTLINE, 0.9))
    # chin fluff
    for i in range(9):
        x = cx - 44 + i * 11
        cv.strand(x, cy + 128, math.pi / 2 + rng.uniform(-0.3, 0.3),
                  rng.uniform(18, 30), 4.5, CREAM, 220)

    # eyes: wide, shining, and sliding sideways toward the exit
    for side in (-1, 1):
        ex = cx + side * 66
        ey = cy - 18
        cv.ellipse(ex, ey, 27, 32, (255, 250, 240))            # sclera
        cv.ellipse(ex - 12, ey + 3, 19, 22, (122, 74, 34))     # iris, glanced left
        cv.ellipse(ex - 14, ey + 3, 11, 14, EYE)               # pupil
        cv.circle(ex - 18, ey - 5, 5.5, (255, 255, 255))       # sparkle
        cv.circle(ex - 8, ey + 11, 3, (255, 240, 220))
        # upper lid line, raised in feigned surprise
        lid = [(ex + math.cos(a) * 31, ey + math.sin(a) * 35)
               for a in [math.pi + i / 12 * math.pi for i in range(13)]]
        cv.polyline(lid, 5, OUTLINE)
        # worried brow, inner ends lifted
        brow = cv.bezier((ex - side * 34, ey - 58), (ex - side * 8, ey - 74),
                         (ex + side * 22, ey - 70), (ex + side * 38, ey - 54))
        cv.polyline(brow, 8, GOLD_DARK)
        cv.polyline(brow, 4.5, shade(GOLD_DARK, 0.82))
    # forehead worry creases
    for dy, wdt in ((-92, 52), (-108, 38)):
        crease = cv.bezier((cx - wdt, cy + dy + 8), (cx - wdt * 0.4, cy + dy - 6),
                           (cx + wdt * 0.4, cy + dy - 6), (cx + wdt, cy + dy + 8))
        cv.polyline(crease, 4, GOLD_DARK, 150)

    # THE evidence: a puff of stuffing perched on top of the head,
    # plus a wisp stuck to the nose. Nothing to see here.
    fluff_puff(cx + 34, cy - 148, 46, seed_phase=2.2, shadow=False)
    fluff_puff(cx - 22, cy - 136, 30, seed_phase=5.1, shadow=False)
    fluff_puff(cx + 30, cy + 44, 17, seed_phase=0.9, shadow=False)


def foreground():
    # airborne puffs still drifting down
    for cx, cy, r in ((238, 330, 30), (806, 300, 36), (884, 452, 26),
                      (150, 520, 24), (700, 208, 22), (330, 168, 20)):
        fluff_puff(cx, cy, r, seed_phase=cx * 0.02, shadow=False)
    # foreground drifts framing the bottom corners
    for cx, cy, r in ((96, 964, 66), (238, 986, 52), (928, 958, 70),
                      (792, 990, 50), (512, 992, 44)):
        fluff_puff(cx, cy, r, seed_phase=cx * 0.017)
    torn_scrap(150, 918, 66, 30, 0.7)
    torn_scrap(884, 900, 72, 32, -0.9)
    # loose fibres floating in the light
    for _ in range(46):
        x, y = rng.uniform(60, 964), rng.uniform(120, 860)
        cv.strand(x, y, rng.uniform(0, math.tau), rng.uniform(7, 16), 1.4,
                  FLUFF, rng.randint(90, 170))


def render():
    background()
    sofa()
    scattered_stuffing_behind()
    dog()
    foreground()
    return cv


# --------------------------------------------------------------------------
# Downsample + PNG encode (stdlib only)
# --------------------------------------------------------------------------
def downsample(canvas):
    src = canvas.px
    out = bytearray(W * H * 3)
    for y in range(H):
        row0 = (2 * y) * CW * 3
        row1 = (2 * y + 1) * CW * 3
        dst = y * W * 3
        for x in range(W):
            i0 = row0 + 6 * x
            i1 = row1 + 6 * x
            j = dst + 3 * x
            out[j] = (src[i0] + src[i0 + 3] + src[i1] + src[i1 + 3]) >> 2
            out[j + 1] = (src[i0 + 1] + src[i0 + 4] + src[i1 + 1] + src[i1 + 4]) >> 2
            out[j + 2] = (src[i0 + 2] + src[i0 + 5] + src[i1 + 2] + src[i1 + 5]) >> 2
    return out


def write_png(path, rgb):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)  # filter: none
        raw += rgb[y * stride:(y + 1) * stride]
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 6))
           + chunk(b"IEND", b""))
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)


def main(argv):
    out = (argv[1] if len(argv) > 1
           else os.environ.get("ENTRY_OUTPUT", "/output/entry.png"))
    write_png(out, downsample(render()))
    print(f"wrote {out} ({W}x{H})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
