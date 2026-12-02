# -*- coding: utf-8 -*-
"""生成 SchoolRun 的品牌图标（多尺寸 .ico + 网页用 png）。"""
import os
import math
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = 1024          # 设计基准
SS = 2            # 超采样倍数
OUT_DIR = os.path.dirname(os.path.abspath(__file__))


def rounded_mask(size, radius, ss=SS):
    m = Image.new("L", (size * ss, size * ss), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([0, 0, size * ss - 1, size * ss - 1], radius=radius * ss, fill=255)
    return m.resize((size, size), Image.LANCZOS)


def linear_gradient(size, c1, c2, angle_deg=135):
    w, h = size
    ang = math.radians(angle_deg)
    xs = np.linspace(0, 1, w)[None, :]
    ys = np.linspace(0, 1, h)[:, None]
    t = xs * math.cos(ang) + ys * math.sin(ang)
    t = (t - t.min()) / (t.max() - t.min())
    c1 = np.array(c1, dtype=float)
    c2 = np.array(c2, dtype=float)
    arr = c1[None, None, :] * (1 - t)[..., None] + c2[None, None, :] * t[..., None]
    return Image.fromarray(arr.astype(np.uint8), "RGB")


def bezier(p0, p1, p2, n=80):
    pts = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        pts.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                    u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
    return pts


def pin_points(cx, cy, r, tip_y, n=64):
    """水滴形定位针轮廓：顶部圆弧 + 两条向下的贝塞尔侧边。"""
    left = (cx - r * math.cos(math.radians(30)), cy - r * math.sin(math.radians(30)))
    right = (cx + r * math.cos(math.radians(30)), cy - r * math.sin(math.radians(30)))
    pts = []
    for i in range(n + 1):
        a = math.radians(150 - 120 * i / n)
        pts.append((cx + r * math.cos(a), cy - r * math.sin(a)))
    pts += bezier(right, (cx + 1.04 * r, cy + 0.92 * r), (cx, tip_y), 56)[1:]
    pts += bezier((cx, tip_y), (cx - 1.04 * r, cy + 0.92 * r), left, 56)[1:]
    return pts


def design_pin(size, c1, c2, angle, pin_rgb, hole_rgb, glow=True):
    """通用：渐变底 + 定位针 + 圆孔。"""
    w = S * SS
    base = linear_gradient((w, w), c1, c2, angle).convert("RGBA")

    if glow:
        g = Image.new("L", (w, w), 0)
        ImageDraw.Draw(g).ellipse([-w * 0.30, -w * 0.50, w * 0.72, w * 0.42], fill=255)
        g = g.filter(ImageFilter.GaussianBlur(w * 0.10))
        white = Image.new("RGBA", (w, w), (255, 255, 255, 255))
        alpha = g.point(lambda v: int(v * 0.16))
        base = Image.composite(white, base, alpha)

    r = 0.222 * w
    cx, cy = w / 2, w * 0.425
    tip = w * 0.855
    pts = pin_points(cx, cy, r, tip)

    # 针体投影
    sh = Image.new("L", (w, w), 0)
    ImageDraw.Draw(sh).polygon([(x + 0.012 * w, y + 0.016 * w) for x, y in pts], fill=70)
    sh = sh.filter(ImageFilter.GaussianBlur(w * 0.018))
    dark = Image.new("RGBA", (w, w), (0, 0, 0, 255))
    base = Image.composite(dark, base, sh)

    d = ImageDraw.Draw(base)
    d.polygon(pts, fill=pin_rgb + (255,))
    hr = 0.395 * r
    d.ellipse([cx - hr, cy - hr, cx + hr, cy + hr], fill=hole_rgb + (255,))

    return base.resize((size, size), Image.LANCZOS)


def design_a(size=512):
    """暖橙红渐变底 + 白色针。"""
    return design_pin(size, (255, 128, 74), (206, 30, 22), 128,
                      (255, 255, 255), (226, 46, 30), glow=True)


def design_b(size=512):
    """深墨底 + 橙色路线环 + 白色节点。"""
    w = S * SS
    base = linear_gradient((w, w), (34, 40, 48), (13, 16, 20), 135).convert("RGBA")
    d = ImageDraw.Draw(base)
    box = [w * 0.22, w * 0.26, w * 0.78, w * 0.76]
    d.arc(box, start=112, end=-12, fill=(255, 104, 64, 255), width=int(w * 0.085))
    ex, ey = w * 0.748, w * 0.60
    d.ellipse([ex - w * 0.072, ey - w * 0.072, ex + w * 0.072, ey + w * 0.072],
              fill=(255, 255, 255, 255))
    sx, sy = w * 0.345, w * 0.295
    d.ellipse([sx - w * 0.042, sy - w * 0.042, sx + w * 0.042, sy + w * 0.042],
              fill=(255, 104, 64, 255))
    return base.resize((size, size), Image.LANCZOS)


def design_c(size=512):
    """深墨底 + 白色针 + 橙色孔。"""
    return design_pin(size, (38, 45, 54), (12, 15, 19), 150,
                      (255, 255, 255), (255, 92, 52), glow=False)


def save_all(img_fn, name):
    img = img_fn(512)
    mask = rounded_mask(512, 512 * 0.235, ss=2)
    out = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    png = os.path.join(OUT_DIR, "%s.png" % name)
    out.save(png)
    ico = os.path.join(OUT_DIR, "%s.ico" % name)
    out.save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("saved", png, ico)
    return out


if __name__ == "__main__":
    a = save_all(design_a, "icon_a")
    b = save_all(design_b, "icon_b")
    c = save_all(design_c, "icon_c")
    sheet = Image.new("RGBA", (3 * 512 + 80, 512 + 120 + 80), (245, 246, 248, 255))
    for i, im in enumerate((a, b, c)):
        sheet.paste(im, (20 + i * 540, 20), im)
        for j, sz in enumerate((32, 48)):
            small = im.resize((sz, sz), Image.LANCZOS)
            sheet.paste(small, (60 + i * 540 + j * 70, 560), small)
    sheet.save(os.path.join(OUT_DIR, "icon_sheet.png"))
    print("sheet ok")
