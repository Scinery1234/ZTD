"""Render MadeHappen's app icon, splash and Play Store graphics from the favicon
design (frontend/public/favicon.svg): an orange→amber diagonal gradient with a
white check. Outputs the source images @capacitor/assets expects in assets/,
plus the Play listing graphics in store/.

    python3 scripts/make_icons.py
    npx @capacitor/assets generate --android
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ORANGE, AMBER = (0xF9, 0x73, 0x16), (0xFB, 0xBF, 0x24)
DARK = (0x14, 0x10, 0x08)
CHECK = [(7, 16), (13, 22), (25, 10)]   # favicon.svg polyline, 32-unit grid
STROKE = 3.5
SS = 4                                   # supersampling for smooth edges


def gradient(w, h):
    """Diagonal top-left→bottom-right gradient, as the SVG's linearGradient."""
    g = Image.new('RGB', (w, h))
    px = g.load()
    for y in range(h):
        for x in range(w):
            t = (x / max(w - 1, 1) + y / max(h - 1, 1)) / 2
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(ORANGE, AMBER))
    return g


def gradient_fast(w, h):
    small = gradient(256, 256)
    return small.resize((w, h), Image.BICUBIC)


def draw_check(img, box, colour=(255, 255, 255, 255)):
    """Draw the check so the 32-unit favicon grid fills `box` (x, y, size)."""
    x0, y0, size = box
    big = Image.new('RGBA', (img.width * SS, img.height * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    u = size / 32 * SS
    pts = [((x0 * SS) + px * u, (y0 * SS) + py * u) for px, py in CHECK]
    w = round(STROKE * u)
    d.line(pts, fill=colour, width=w, joint='curve')
    r = w / 2
    for cx, cy in (pts[0], pts[-1]):          # round line caps
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=colour)
    big = big.resize(img.size, Image.LANCZOS)
    img.alpha_composite(big)


def rounded_icon(size, radius_units=7):
    """The favicon itself: gradient tile with rounded corners and the check."""
    tile = gradient_fast(size, size).convert('RGBA')
    mask = Image.new('L', (size * SS, size * SS), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size * SS - 1, size * SS - 1),
                                           radius=radius_units / 32 * size * SS, fill=255)
    tile.putalpha(mask.resize((size, size), Image.LANCZOS))
    draw_check(tile, (0, 0, size))
    return tile


def main():
    a = ROOT / 'assets'
    a.mkdir(exist_ok=True)

    # Full-bleed square icon: launchers and the Play Store apply their own mask.
    icon = gradient_fast(1024, 1024).convert('RGBA')
    draw_check(icon, (0, 0, 1024))
    icon.convert('RGB').save(a / 'icon-only.png')

    # Adaptive icon layers. @capacitor/assets already insets each layer to the
    # visible 72dp of the 108dp canvas, so draw at full size; the check's ends
    # stay inside the 66dp circle every launcher mask keeps.
    fg = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
    draw_check(fg, (0, 0, 1024))
    fg.save(a / 'icon-foreground.png')
    gradient_fast(1024, 1024).save(a / 'icon-background.png')

    # Splash: the rounded icon centred on the app's dark background.
    for name in ('splash.png', 'splash-dark.png'):
        s = Image.new('RGBA', (2732, 2732), DARK + (255,))
        tile = rounded_icon(520)
        s.alpha_composite(tile, ((2732 - 520) // 2, (2732 - 520) // 2))
        s.convert('RGB').save(a / name)

    # Play Store listing graphics.
    st = ROOT / 'store'
    st.mkdir(exist_ok=True)
    icon.resize((512, 512), Image.LANCZOS).convert('RGB').save(st / 'play-icon-512.png')

    fg_img = Image.new('RGBA', (1024, 500), DARK + (255,))
    tile = rounded_icon(260)
    fg_img.alpha_composite(tile, (110, 120))
    d = ImageDraw.Draw(fg_img)
    try:
        title = ImageFont.truetype('DejaVuSans-Bold.ttf', 68)
        sub = ImageFont.truetype('DejaVuSans.ttf', 32)
    except OSError:
        title = sub = ImageFont.load_default()
    d.text((420, 180), 'MadeHappen', font=title, fill=(255, 255, 255))
    d.text((424, 278), 'Big ideas, made to happen.', font=sub, fill=AMBER)
    fg_img.convert('RGB').save(st / 'play-feature-graphic-1024x500.png')
    print('wrote', *sorted(p.name for p in a.iterdir()), *sorted(p.name for p in st.iterdir()))


if __name__ == '__main__':
    main()
