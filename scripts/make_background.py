"""Генерирует фон мини-приложения (вечер над горами Душанбе) в SVG.

    python scripts/make_background.py bg.svg
Затем SVG рендерится в webapp/bg.jpg (1440x2560, JPEG ~75 КБ) любым браузером/Playwright.
"""
import math, random
random.seed(7)
W, H = 1440, 2560

def ridge(base, amp, rough, seed, step=60):
    """Плавный хребет: сумма синусоид + немного шума, сглаживание кривыми."""
    random.seed(seed)
    ph = [random.uniform(0, 6.28) for _ in range(4)]
    pts = []
    for x in range(-step, W + 2 * step, step):
        t = x / W
        y = base - amp * (0.55 * math.sin(t * 2.2 * math.pi + ph[0]) + 0.3 * math.sin(t * 5.1 * math.pi + ph[1])
                          + 0.15 * math.sin(t * 11 * math.pi + ph[2])) - random.uniform(0, rough)
        pts.append((x, y))
    d = f"M{-step},{H} L{pts[0][0]},{pts[0][1]:.0f} "
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        d += f"Q{x0:.0f},{y0:.0f} {(x0 + x1) / 2:.0f},{(y0 + y1) / 2:.0f} "
    return d + f"L{W + 2*step},{H} Z"

lights = []
for _ in range(420):
    x = random.uniform(0, W); y = random.uniform(2240, 2560)
    r = random.choice([1.2, 1.6, 2.0, 2.6]); o = random.uniform(0.35, 0.95)
    c = random.choice(["#ffd59a", "#ffc27a", "#fff1d6", "#ffb36b"])
    lights.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r}" fill="{c}" opacity="{o:.2f}"/>')
stars = []
for _ in range(160):
    x = random.uniform(0, W); y = random.uniform(0, 1100)
    stars.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{random.uniform(0.6,1.8):.1f}" fill="#fff" opacity="{random.uniform(0.2,0.8)*(1-y/1300):.2f}"/>')

svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs>
  <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#0a1433"/><stop offset="0.28" stop-color="#1d2a6b"/>
    <stop offset="0.50" stop-color="#4b3a95"/><stop offset="0.66" stop-color="#a24f8f"/>
    <stop offset="0.78" stop-color="#ef8a62"/><stop offset="0.86" stop-color="#f7c48a"/>
  </linearGradient>
  <radialGradient id="sun" cx="0.62" cy="0.80" r="0.42">
    <stop offset="0" stop-color="#ffe2b0" stop-opacity="0.95"/><stop offset="0.25" stop-color="#ffb077" stop-opacity="0.55"/>
    <stop offset="1" stop-color="#ff8a65" stop-opacity="0"/>
  </radialGradient>
  <filter id="blur" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="120"/></filter>
  <filter id="soft"><feGaussianBlur stdDeviation="2"/></filter>
  <linearGradient id="m1" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#6b4c9a"/><stop offset="1" stop-color="#3b2f6e"/></linearGradient>
  <linearGradient id="m2" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a2d6a"/><stop offset="1" stop-color="#1f1a45"/></linearGradient>
  <linearGradient id="m3" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1a163b"/><stop offset="1" stop-color="#0b0a1f"/></linearGradient>
  <linearGradient id="haze" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f7b88a" stop-opacity="0"/><stop offset="1" stop-color="#f7b88a" stop-opacity="0.35"/></linearGradient>
</defs>
<rect width="{W}" height="{H}" fill="url(#sky)"/>
<g filter="url(#blur)" opacity="0.75">
  <circle cx="220" cy="520" r="380" fill="#3a7bd5"/>
  <circle cx="1260" cy="900" r="420" fill="#b24592"/>
  <circle cx="420" cy="1500" r="360" fill="#2bc0c9" opacity="0.6"/>
</g>
{''.join(stars)}
<rect width="{W}" height="{H}" fill="url(#sun)"/>
<path d="{ridge(1830, 240, 26, 1)}" fill="url(#m1)" opacity="0.9"/>
<rect y="1600" width="{W}" height="500" fill="url(#haze)"/>
<path d="{ridge(2010, 200, 30, 4)}" fill="url(#m2)"/>
<path d="{ridge(2200, 150, 22, 9)}" fill="url(#m3)"/>
<g filter="url(#soft)">{''.join(lights)}</g>
</svg>'''
open(__import__("sys").argv[1], "w").write(svg)
