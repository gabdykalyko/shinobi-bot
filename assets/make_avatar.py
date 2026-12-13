"""Shinobi avatar: a masked ninja in a headband on orange speed rays. Our own drawing, no real characters or emblems."""

import math
import random
import sys

from PIL import Image, ImageDraw, ImageFilter

K = 4
W = 640 * K


def s(v):
    return int(round(v * K))


rad = Image.radial_gradient("L").resize((W, W))
img = Image.composite(Image.new("RGB", (W, W), (232, 84, 20)), Image.new("RGB", (W, W), (255, 168, 40)), rad)
d = ImageDraw.Draw(img, "RGBA")

cx, cy = 320, 330
for i in range(28):
    a0 = 2 * math.pi * i / 28
    a1 = a0 + 2 * math.pi / 28 * 0.45
    d.polygon([(s(cx), s(cy)), (s(cx + 700 * math.cos(a0)), s(cy + 700 * math.sin(a0))), (s(cx + 700 * math.cos(a1)), s(cy + 700 * math.sin(a1)))], fill=(255, 220, 120, 45))


def shuriken(x, y, r, rot, col=(52, 58, 72, 255)):
    pts = []
    for k in range(8):
        ang = rot + k * math.pi / 4
        rr = r if k % 2 == 0 else r * 0.32
        pts.append((s(x + rr * math.cos(ang)), s(y + rr * math.sin(ang))))
    d.polygon(pts, fill=col)
    d.ellipse([s(x - r * 0.12), s(y - r * 0.12), s(x + r * 0.12), s(y + r * 0.12)], fill=(255, 190, 80, 255))


random.seed(5)
for x, y, r in [(90, 140, 26), (555, 115, 22), (75, 440, 18), (565, 430, 24), (190, 70, 14), (455, 70, 13)]:
    shuriken(x, y, r, random.uniform(0, math.pi))

# shadow under the head
sh = Image.new("RGBA", (W, W), (0, 0, 0, 0))
ImageDraw.Draw(sh).ellipse([s(150), s(520), s(490), s(570)], fill=(110, 30, 0, 110))
sh = sh.filter(ImageFilter.GaussianBlur(s(12)))
img.paste(sh, (0, 0), sh)
d = ImageDraw.Draw(img, "RGBA")

hood = (36, 44, 70)
hood_dark = (26, 32, 54)
skin = (255, 214, 170)

# headband tails flying to the right, behind the head
d.polygon([(s(440), s(225)), (s(590), s(180)), (s(600), s(212)), (s(452), s(262))], fill=hood_dark)
d.polygon([(s(442), s(245)), (s(575), s(265)), (s(565), s(296)), (s(440), s(275))], fill=(20, 26, 46))

# hooded head
d.ellipse([s(160), s(130), s(480), s(530)], fill=hood)
# face opening (eyes band)
d.rounded_rectangle([s(200), s(270), s(440), s(350)], radius=s(36), fill=skin)
# lower mask over the face
d.chord([s(185), s(300), s(455), s(540)], 180, 360, fill=hood)
d.rectangle([s(185), s(338), s(455), s(352)], fill=hood)
d.line([s(220), s(345), s(420), s(345)], fill=hood_dark, width=s(4))

# eyes: determined anime eyes
for ex, flip in ((268, 1), (372, -1)):
    d.ellipse([s(ex - 30), s(292), s(ex + 30), s(334)], fill=(255, 255, 255))
    d.ellipse([s(ex - 15), s(296), s(ex + 15), s(332)], fill=(40, 110, 210))
    d.ellipse([s(ex - 8), s(304), s(ex + 8), s(324)], fill=(14, 20, 40))
    d.ellipse([s(ex + 2), s(302), s(ex + 9), s(310)], fill=(255, 255, 255))
    # brow slanting toward the nose
    d.polygon([(s(ex - 36 * flip), s(282)), (s(ex + 34 * flip), s(292)), (s(ex + 34 * flip), s(300)), (s(ex - 36 * flip), s(290))], fill=hood_dark)

# headband with a metal plate
d.rounded_rectangle([s(172), s(215), s(468), s(268)], radius=s(16), fill=hood_dark)
px0, px1, py0, py1 = 245, 395, 205, 275
d.rounded_rectangle([s(px0), s(py0), s(px1), s(py1)], radius=s(10), fill=(196, 204, 214))
d.rounded_rectangle([s(px0 + 5), s(py0 + 5), s(px1 - 5), s(py0 + 17)], radius=s(6), fill=(232, 238, 244))
for bx in (px0 + 14, px1 - 14):
    for by in (py0 + 14, py1 - 14):
        d.ellipse([s(bx - 5), s(by - 5), s(bx + 5), s(by + 5)], fill=(140, 150, 162))

# engraved shuriken on the plate (our own mark)
shuriken(320, 242, 24, math.pi / 8, col=(92, 102, 116, 255))

# rank chevrons on the forehead of the hood
for i, y in enumerate((168, 186)):
    d.line([s(298), s(y), s(320), s(y - 10 + 0 * i), s(342), s(y)], fill=(255, 168, 40), width=s(6), joint="curve")

out = img.resize((640, 640), Image.LANCZOS)
out.save(sys.argv[1] if len(sys.argv) > 1 else "avatar.png")
