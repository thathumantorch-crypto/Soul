#!/usr/bin/env python3
"""Render Soul logo assets.

Professional mark: a soul flame in gradient, with the letter S
cut through it in negative space. No face, no decoration that
does not earn its place. A single gold spark sits beside the
flame tip: the point of contact with the outside world.

Generates SVG (source of truth for scaling) and PNG exports
from the same geometry.
"""

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
INK = (10, 16, 30, 255)
INK_LIGHT = (18, 28, 48, 255)
TEAL = (45, 212, 191, 255)
SKY = (56, 189, 248, 255)
GOLD = (245, 196, 81, 255)
WHITE = (248, 250, 252, 255)
TAGLINE_LIGHT = (14, 116, 144, 255)
SS = 4

FLAME_PATH = (
    "M 336 54 "
    "C 356 128, 428 178, 428 272 "
    "C 428 368, 352 438, 256 438 "
    "C 160 438, 84 368, 84 272 "
    "C 84 204, 128 158, 176 108 "
    "C 184 158, 208 190, 238 204 "
    "C 226 142, 268 92, 336 54 Z"
)
S_PATH = (
    "M 326 250 "
    "C 300 216, 206 216, 199 262 "
    "C 192 309, 322 300, 326 348 "
    "C 330 397, 226 406, 189 366"
)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(4))


def gradient(t):
    if t < 0.5:
        return lerp(TEAL, SKY, t / 0.5)
    return lerp(SKY, GOLD, (t - 0.5) / 0.5)


def cubic(p0, p1, p2, p3, steps=90):
    points = []
    for i in range(steps + 1):
        t = i / steps
        u = 1 - t
        points.append((
            u**3 * p0[0] + 3 * u**2 * t * p1[0]
            + 3 * u * t**2 * p2[0] + t**3 * p3[0],
            u**3 * p0[1] + 3 * u**2 * t * p1[1]
            + 3 * u * t**2 * p2[1] + t**3 * p3[1]))
    return points


def flame_outline():
    return (cubic((336, 54), (356, 128), (428, 178), (428, 272))
            + cubic((428, 272), (428, 368), (352, 438), (256, 438))
            + cubic((256, 438), (160, 438), (84, 368), (84, 272))
            + cubic((84, 272), (84, 204), (128, 158), (176, 108))
            + cubic((176, 108), (184, 158), (208, 190), (238, 204))
            + cubic((238, 204), (226, 142), (268, 92), (336, 54)))


def s_spine():
    return (cubic((326, 250), (300, 216), (206, 216), (199, 262))
            + cubic((199, 262), (192, 309), (322, 300), (326, 348))
            + cubic((326, 348), (330, 397), (226, 406), (189, 366)))


def icon_svg():
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img" aria-label="Soul logo">
  <defs>
    <linearGradient id="tileGradient" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#121C30"/>
      <stop offset="100%" stop-color="#0A101E"/>
    </linearGradient>
    <linearGradient id="soulGradient" x1="0%" y1="0%" x2="35%" y2="100%">
      <stop offset="0%" stop-color="#2DD4BF"/>
      <stop offset="50%" stop-color="#38BDF8"/>
      <stop offset="100%" stop-color="#F5C451"/>
    </linearGradient>
    <mask id="sCutout">
      <rect width="512" height="512" fill="black"/>
      <path d="{FLAME_PATH}" fill="white"/>
      <path d="{S_PATH}" fill="none" stroke="black" stroke-width="40"
            stroke-linecap="round"/>
    </mask>
  </defs>
  <rect x="16" y="16" width="480" height="480" rx="112"
        fill="url(#tileGradient)"/>
  <!-- Soul flame with the S cut through in negative space. -->
  <rect width="512" height="512" fill="url(#soulGradient)"
        mask="url(#sCutout)"/>
  <!-- Spark: the point of contact with the outside world. -->
  <circle cx="398" cy="108" r="14" fill="#F5C451"/>
  <circle cx="432" cy="156" r="7" fill="#2DD4BF"/>
</svg>
"""


def wordmark_svg(dark=False):
    text_fill = "#F8FAFC" if dark else "#0A101E"
    tagline_fill = "#2DD4BF" if dark else "#0E7490"
    icon = icon_svg()
    inner = icon[icon.index(">") + 1:icon.rindex("</svg>")]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1420 512" role="img" aria-label="Soul, a language for AI agents">
{inner}
  <text x="585" y="292" font-family="Noto Sans, DejaVu Sans, sans-serif"
        font-size="205" font-weight="700" letter-spacing="-4"
        fill="{text_fill}">soul</text>
  <text x="592" y="372" font-family="Noto Sans, DejaVu Sans, sans-serif"
        font-size="40" font-weight="600" letter-spacing="9"
        fill="{tagline_fill}">A LANGUAGE FOR AI AGENTS</text>
</svg>
"""


def gradient_fill(image, mask, scale, ox, oy, colour_fn):
    gradient_image = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(gradient_image)
    width, height = image.size
    step = max(4, int(scale * 2))
    for y in range(0, height, step):
        local_y = (y - oy) / scale
        for x in range(0, width, step):
            local_x = (x - ox) / scale
            draw.rectangle([x, y, x + step, y + step],
                           fill=colour_fn(local_x, local_y))
    image.paste(gradient_image, (0, 0), mask)


def draw_icon(image, scale, ox=0, oy=0):
    def pt(x, y):
        return (ox + x * scale, oy + y * scale)

    # Tile with a quiet diagonal gradient.
    tile_mask = Image.new("L", image.size, 0)
    ImageDraw.Draw(tile_mask).rounded_rectangle(
        [pt(16, 16), pt(496, 496)], radius=112 * scale, fill=255)
    gradient_fill(
        image, tile_mask, scale, ox, oy,
        lambda x, y: lerp(INK_LIGHT, INK,
                          min(1.0, max(0.0, (x + y) / 1024))))

    # Flame mask with the S cut out.
    mask = Image.new("L", image.size, 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.polygon([pt(x, y) for x, y in flame_outline()],
                      fill=255)
    r = 20 * scale
    for x, y in s_spine():
        cx, cy = pt(x, y)
        mask_draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=0)
    gradient_fill(
        image, mask, scale, ox, oy,
        lambda x, y: gradient(min(1.0, max(
            0.0, (y + 0.35 * x) / 560))))

    draw = ImageDraw.Draw(image)
    for cx, cy, r, colour in ((398, 108, 14, GOLD),
                               (432, 156, 7, TEAL)):
        x, y = pt(cx, cy)
        rr = r * scale
        draw.ellipse([x - rr, y - rr, x + rr, y + rr], fill=colour)


def render_icon(size=1024):
    scale = size / 512 * SS
    image = Image.new("RGBA", (size * SS, size * SS), (0, 0, 0, 0))
    draw_icon(image, scale)
    return image.resize((size, size), Image.LANCZOS)


def render_wordmark(dark=False, width=2048):
    height = int(width * 512 / 1420)
    scale = width / 1420 * SS
    image = Image.new("RGBA", (width * SS, height * SS), (0, 0, 0, 0))
    draw_icon(image, scale)
    draw = ImageDraw.Draw(image)
    bold = ImageFont.truetype(
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        int(205 * scale))
    regular = ImageFont.truetype(
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        int(40 * scale))
    draw.text((585 * scale, 292 * scale), "soul", font=bold,
              fill=WHITE if dark else INK, anchor="ls")
    x = 592 * scale
    for char in "A LANGUAGE FOR AI AGENTS":
        draw.text((x, 372 * scale), char, font=regular,
                  fill=TEAL if dark else TAGLINE_LIGHT, anchor="ls")
        x += draw.textlength(char, font=regular) + 9 * scale
    return image.resize((width, height), Image.LANCZOS)


def main():
    (HERE / "logo-icon.svg").write_text(icon_svg(),
                                        encoding="utf-8")
    (HERE / "logo.svg").write_text(wordmark_svg(dark=False),
                                   encoding="utf-8")
    (HERE / "logo-dark.svg").write_text(wordmark_svg(dark=True),
                                        encoding="utf-8")
    render_icon().save(HERE / "logo-icon.png")
    render_wordmark(dark=False).save(HERE / "logo.png")
    render_wordmark(dark=True).save(HERE / "logo-dark.png")
    print("logo assets rendered")


if __name__ == "__main__":
    main()
