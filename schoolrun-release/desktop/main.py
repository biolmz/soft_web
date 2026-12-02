# -*- coding: utf-8 -*-
"""
SchoolRun Desktop —— 路线工作台 v1.0.0

把手机端的路线绘制搬到电脑上：在高德瓦片地图上描点画线，实时算里程与用时，
导出成「牢大肘击校园跑」可直接导入的路线 JSON（同时支持 GPX）。

说明：桌面端不承担定位模拟。Android 的模拟定位必须由手机端 App 自身申请
「模拟位置信息应用」权限后写入，电脑无法跨设备改写手机 GPS。
"""

import os
import sys
import json
import math
import time
import queue
import threading
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_NAME = "SchoolRun Desktop"
APP_VERSION = "1.0.0"

# ---------------------------------------------------------------- 配色
BG = "#f2f4f7"
PANEL = "#ffffff"
INK = "#16181d"
MUTED = "#77808c"
ACCENT = "#e8482a"
ACCENT_DARK = "#c5331a"
LINE = "#e2e6eb"
MAP_BG = "#e6eaee"
OK = "#1f9d55"

FONT = ("Microsoft YaHei UI", 9)
FONT_S = ("Microsoft YaHei UI", 8)
FONT_B = ("Microsoft YaHei UI", 9, "bold")
FONT_TITLE = ("Microsoft YaHei UI", 13, "bold")
FONT_NUM = ("Segoe UI", 15, "bold")

# 界面像素常量按系统 DPI 缩放（字体已按点自动缩放，这里只处理几何尺寸）
SCALE = 1.0


def S(v):
    return int(round(v * SCALE))

TILE_SOURCES = {
    "vector": "https://webrd0{sub}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}",
    "satellite": "https://webst0{sub}.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}",
}
TILE_SIZE = 256


# ---------------------------------------------------------------- 路径
def data_dir() -> str:
    """优先把数据放在 exe 同目录（便携），不可写时退回 LOCALAPPDATA。"""
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.join(base, "SchoolRunDesktop_data")
    try:
        os.makedirs(candidate, exist_ok=True)
        probe = os.path.join(candidate, ".probe")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return candidate
    except Exception:
        fallback = os.path.join(
            os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "SchoolRunDesktop"
        )
        os.makedirs(fallback, exist_ok=True)
        return fallback


def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


DATA_DIR = data_dir()
TILE_DIR = os.path.join(DATA_DIR, "tiles")
ROUTE_DIR = os.path.join(DATA_DIR, "routes")
SETTING_FILE = os.path.join(DATA_DIR, "settings.json")
for _d in (TILE_DIR, ROUTE_DIR):
    os.makedirs(_d, exist_ok=True)


# ---------------------------------------------------------------- 坐标转换
PI = 3.14159265358979324
AXIS = 6378245.0
EE = 0.00669342162296594323
X_PI = PI * 3000.0 / 180.0


def _tf_lat(x, y):
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * PI) + 20.0 * math.sin(2.0 * x * PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(y * PI) + 40.0 * math.sin(y / 3.0 * PI)) * 2.0 / 3.0
    ret += (160.0 * math.sin(y / 12.0 * PI) + 320 * math.sin(y * PI / 30.0)) * 2.0 / 3.0
    return ret


def _tf_lon(x, y):
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * PI) + 20.0 * math.sin(2.0 * x * PI)) * 2.0 / 3.0
    ret += (20.0 * math.sin(x * PI) + 40.0 * math.sin(x / 3.0 * PI)) * 2.0 / 3.0
    ret += (150.0 * math.sin(x / 12.0 * PI) + 300.0 * math.sin(x / 30.0 * PI)) * 2.0 / 3.0
    return ret


def out_of_china(lng, lat):
    return not (72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271)


def wgs2gcj(lng, lat):
    if out_of_china(lng, lat):
        return lng, lat
    dlat = _tf_lat(lng - 105.0, lat - 35.0)
    dlng = _tf_lon(lng - 105.0, lat - 35.0)
    rad = lat / 180.0 * PI
    magic = 1 - EE * math.sin(rad) ** 2
    sm = math.sqrt(magic)
    dlat = (dlat * 180.0) / ((AXIS * (1 - EE)) / (magic * sm) * PI)
    dlng = (dlng * 180.0) / (AXIS / sm * math.cos(rad) * PI)
    return lng + dlng, lat + dlat


def gcj2wgs(lng, lat):
    """迭代反解，误差 < 1e-8 度（约 1 米以内）。"""
    wlng, wlat = lng, lat
    for _ in range(6):
        glng, glat = wgs2gcj(wlng, wlat)
        wlng += lng - glng
        wlat += lat - glat
    return wlng, wlat


def gcj2bd(lng, lat):
    z = math.sqrt(lng * lng + lat * lat) + 0.00002 * math.sin(lat * X_PI)
    theta = math.atan2(lat, lng) + 0.000003 * math.cos(lng * X_PI)
    return z * math.cos(theta) + 0.0065, z * math.sin(theta) + 0.006


def bd2gcj(lng, lat):
    x = lng - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * X_PI)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * X_PI)
    return z * math.cos(theta), z * math.sin(theta)


def wgs2bd09(lng, lat):
    return gcj2bd(*wgs2gcj(lng, lat))


def bd2wgs(lng, lat):
    return gcj2wgs(*bd2gcj(lng, lat))


def haversine(lon1, lat1, lon2, lat2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def project(lon, lat, zoom):
    n = (2 ** zoom) * TILE_SIZE
    x = (lon + 180.0) / 360.0 * n
    s = math.sin(math.radians(max(min(lat, 85.05), -85.05)))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def unproject(x, y, zoom):
    n = (2 ** zoom) * TILE_SIZE
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lon, lat


def fmt_distance(meters):
    if meters >= 1000:
        return "%.2f km" % (meters / 1000.0)
    return "%.0f m" % meters


def fmt_duration(seconds):
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "%d 小时 %02d 分" % (h, m)
    if m:
        return "%d 分 %02d 秒" % (m, s)
    return "%d 秒" % s


# ---------------------------------------------------------------- 瓦片
class TileStore:
    """内存 + 磁盘二级缓存；网络下载全部走线程池，回主线程建图。"""

    def __init__(self, root, on_ready):
        self.root = root
        self.on_ready = on_ready
        self.mem = {}
        self.order = []
        self.pending = set()
        self.done_q = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=6)
        self.style = "vector"
        self.failed = 0

    def key(self, z, x, y, style):
        return (z, x, y, style)

    def path(self, z, x, y, style):
        return os.path.join(TILE_DIR, style, str(z), str(x), "%d.png" % y)

    def get(self, z, x, y):
        k = self.key(z, x, y, self.style)
        img = self.mem.get(k)
        if img is not None:
            return img
        p = self.path(z, x, y, self.style)
        if os.path.exists(p):
            try:
                img = tk.PhotoImage(file=p)
                self._store(k, img)
                return img
            except Exception:
                try:
                    os.remove(p)
                except OSError:
                    pass
        if k not in self.pending:
            self.pending.add(k)
            self.pool.submit(self._fetch, k, z, x, y, self.style)
        return None

    def _fetch(self, k, z, x, y, style):
        url = TILE_SOURCES[style].format(sub=(x + y) % 4 + 1, x=x, y=y, z=z)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 SchoolRunDesktop"})
        ok = False
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
            if data and len(data) > 200:
                p = self.path(z, x, y, style)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as fh:
                    fh.write(data)
                ok = True
        except Exception:
            ok = False
        self.done_q.put((k, ok))

    def _store(self, k, img):
        self.mem[k] = img
        self.order.append(k)
        if len(self.order) > 700:
            old = self.order.pop(0)
            self.mem.pop(old, None)

    def drain(self, limit=12):
        changed = False
        for _ in range(limit):
            try:
                k, ok = self.done_q.get_nowait()
            except queue.Empty:
                break
            self.pending.discard(k)
            if ok:
                z, x, y, style = k
                try:
                    img = tk.PhotoImage(file=self.path(z, x, y, style))
                    self._store(k, img)
                    changed = True
                except Exception:
                    pass
            else:
                self.failed += 1
        return changed

    def clear_memory(self):
        self.mem.clear()
        self.order.clear()

    def alive(self):
        return len(self.pending)

    def shutdown(self):
        self.pool.shutdown(wait=False)


# ---------------------------------------------------------------- 地图画布
class MapView(tk.Canvas):
    def __init__(self, master, app):
        super().__init__(master, bg=MAP_BG, highlightthickness=0, bd=0)
        self.app = app
        self.z = 16
        self.center = wgs2gcj(116.3974, 39.9093)  # GCJ-02 天安门
        self.tiles = TileStore(self, self._on_tile)
        self._press = None
        self._moved = False
        self._drag_idx = None
        self._mouse = None
        self._after_job = None

        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_motion)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Button-3>", self._on_right)
        self.bind("<MouseWheel>", self._on_wheel)
        self.bind("<Motion>", self._on_hover)
        self.bind("<Leave>", lambda e: self.app.set_cursor_info(None))
        self._poll()

    # ------------------------------------------------------------ 坐标
    def _origin(self):
        cx, cy = project(self.center[0], self.center[1], self.z)
        return cx - self.winfo_width() / 2.0, cy - self.winfo_height() / 2.0

    def geo_at(self, sx, sy):
        ox, oy = self._origin()
        return unproject(ox + sx, oy + sy, self.z)

    def screen_at(self, lon, lat):
        ox, oy = self._origin()
        px, py = project(lon, lat, self.z)
        return px - ox, py - oy

    def _on_tile(self, *_):
        self.app.schedule_redraw()

    def jump(self, lon, lat, zoom=None):
        self.center = (lon, lat)
        if zoom is not None:
            self.z = max(3, min(18, zoom))
        self.redraw()

    def zoom_by(self, delta, anchor=None):
        new_z = max(3, min(18, self.z + delta))
        if new_z == self.z:
            return
        if anchor is None:
            self.z = new_z
        else:
            lon, lat = self.geo_at(*anchor)
            self.z = new_z
            nx, ny = project(lon, lat, self.z)
            self.center = unproject(nx - (anchor[0] - self.winfo_width() / 2.0),
                                    ny - (anchor[1] - self.winfo_height() / 2.0), self.z)
        self.redraw()

    # ------------------------------------------------------------ 绘制
    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20 or h < 20:
            return
        ox, oy = self._origin()
        n = 2 ** self.z
        tx0 = int(math.floor(ox / TILE_SIZE))
        tx1 = int(math.floor((ox + w) / TILE_SIZE))
        ty0 = int(math.floor(oy / TILE_SIZE))
        ty1 = int(math.floor((oy + h) / TILE_SIZE))
        for tx in range(tx0, tx1 + 1):
            for ty in range(ty0, ty1 + 1):
                if ty < 0 or ty >= n:
                    continue
                sx = tx * TILE_SIZE - ox
                sy = ty * TILE_SIZE - oy
                img = self.tiles.get(self.z, tx % n, ty)
                if img is not None:
                    self.create_image(sx, sy, image=img, anchor="nw")
                else:
                    self.create_rectangle(sx, sy, sx + TILE_SIZE, sy + TILE_SIZE,
                                          outline="#dde2e7", fill="#e9edf1")
        self._draw_route()
        self._draw_chrome(w, h)

    def _draw_route(self):
        pts = self.app.points
        if not pts:
            w, h = self.winfo_width(), self.winfo_height()
            cw, ch = S(430), S(100)
            x1, y1 = w / 2 - cw / 2, h / 2 - ch / 2
            x2, y2 = x1 + cw, y1 + ch
            self._round_rect(x1, y1, x2, y2, S(14), fill="#ffffff", outline="#e4e8ec")
            self.create_text(w / 2, y1 + 36, text="在地图上点击，开始描点",
                             fill="#2b333d", font=("Microsoft YaHei UI", 11, "bold"))
            self.create_text(w / 2, y1 + 66,
                             text="拖动平移 · 滚轮缩放 · 按住顶点拖动 · 右键删除",
                             fill="#8d96a1", font=("Microsoft YaHei UI", 8))
            return

        coords = []
        for p in pts:
            coords.extend(self.screen_at(p["gcj"][0], p["gcj"][1]))

        if len(pts) >= 2:
            self.create_line(*coords, fill="#ffffff", width=S(7), capstyle="round",
                             joinstyle="round", smooth=True)
            self.create_line(*coords, fill=ACCENT, width=S(4), capstyle="round",
                             joinstyle="round", smooth=True)
        if self.app.closed and len(pts) >= 3:
            sx, sy = self.screen_at(pts[0]["gcj"][0], pts[0]["gcj"][1])
            ex, ey = self.screen_at(pts[-1]["gcj"][0], pts[-1]["gcj"][1])
            self.create_line(ex, ey, sx, sy, fill=ACCENT, width=S(3), dash=(S(7), S(5)))

        last_idx = len(pts) - 1
        for i, p in enumerate(pts):
            x, y = self.screen_at(p["gcj"][0], p["gcj"][1])
            tag = ("vtx", "vtx_%d" % i)
            if i == 0:
                r = S(6)
                self.create_oval(x - r, y - r, x + r, y + r, fill=OK, outline="#ffffff",
                                 width=S(2.5), tags=tag)
            elif i == last_idx:
                r = S(5)
                self.create_oval(x - r, y - r, x + r, y + r, fill=ACCENT,
                                 outline="#ffffff", width=S(2.5), tags=tag)
            else:
                r = S(4.5)
                self.create_oval(x - r, y - r, x + r, y + r, fill="#ffffff",
                                 outline=ACCENT, width=S(2), tags=tag)

    def _draw_chrome(self, w, h):
        # 比例尺：让线段长度落在 60~240 像素之间
        meters = 90.0
        mpp = max(self._meters_per_pixel(), 1e-9)
        px = meters / mpp
        for _ in range(24):
            if px > S(240):
                meters /= 2
            elif px < S(60):
                meters *= 2
            else:
                break
            px = meters / mpp
        label = "%d m" % meters if meters < 1000 else "%.0f km" % (meters / 1000)
        pad = S(12)
        by1 = h - S(12)
        by0 = by1 - S(40)
        bx0 = S(12)
        self._round_rect(bx0, by0, bx0 + px + pad * 2, by1, S(8),
                         fill="#ffffff", outline="#e2e6eb")
        y0 = by1 - S(14)
        self.create_line(bx0 + pad, y0, bx0 + pad + px, y0, fill="#3c4650", width=S(2))
        for xx in (bx0 + pad, bx0 + pad + px):
            self.create_line(xx, y0 - S(4), xx, y0 + S(4), fill="#3c4650", width=S(2))
        self.create_text(bx0 + pad + px / 2, y0 - S(11), text=label,
                         fill="#3c4650", font=FONT_S)

        # 层级角标
        self.create_text(w - S(14), h - S(22), text="Z%d · 高德" % self.z, anchor="e",
                         fill="#5c666f", font=FONT_S)

    def _meters_per_pixel(self):
        lat = self.center[1]
        return 156543.03392 * math.cos(math.radians(lat)) / (2 ** self.z)

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        points = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        return self.create_polygon(points, smooth=True, splinesteps=24, **kw)

    # ------------------------------------------------------------ 交互
    def _vertex_at(self, x, y):
        d = S(8)
        for item in self.find_overlapping(x - d, y - d, x + d, y + d):
            for tag in self.gettags(item):
                if tag.startswith("vtx_"):
                    return int(tag.split("_")[1])
        return None

    def _on_press(self, e):
        self._press = (e.x, e.y)
        self._moved = False
        if not self.app.draw_mode:
            return
        idx = self._vertex_at(e.x, e.y)
        if idx is not None:
            self._drag_idx = idx
            self.config(cursor="fleur")

    def _on_motion(self, e):
        if self._press is None:
            return
        dx = e.x - self._press[0]
        dy = e.y - self._press[1]
        if abs(dx) > 3 or abs(dy) > 3:
            self._moved = True
        if self._drag_idx is not None:
            lon, lat = self.geo_at(e.x, e.y)
            self.app.move_point(self._drag_idx, lon, lat)
            self._press = (e.x, e.y)
            return
        if self._moved:
            self.config(cursor="fleur")
            ox, oy = self._origin()
            self.center = unproject(ox + self.winfo_width() / 2.0 - dx,
                                    oy + self.winfo_height() / 2.0 - dy, self.z)
            self._press = (e.x, e.y)
            self.redraw()

    def _on_release(self, e):
        self.config(cursor="")
        if self._drag_idx is not None:
            self._drag_idx = None
            self.app.refresh_stats()
            self._press = None
            return
        if self._press is not None and not self._moved and self.app.draw_mode:
            lon, lat = self.geo_at(e.x, e.y)
            self.app.add_point(lon, lat)
        self._press = None

    def _on_right(self, e):
        if not self.app.draw_mode:
            return
        idx = self._vertex_at(e.x, e.y)
        if idx is not None:
            self.app.remove_point(idx)

    def _on_wheel(self, e):
        self.zoom_by(1 if e.delta > 0 else -1, anchor=(e.x, e.y))

    def _on_hover(self, e):
        lon, lat = self.geo_at(e.x, e.y)
        self.app.set_cursor_info((lon, lat))

    # ------------------------------------------------------------ 定时
    def _poll(self):
        if self.tiles.drain():
            self.app.schedule_redraw()
        self.after(90, self._poll)


# ---------------------------------------------------------------- 主程序
class App:
    def __init__(self, root):
        self.root = root
        self.points = []          # [{"gcj":(lon,lat), "wgs":(lon,lat), "alt":float}]
        self.closed = False
        self.draw_mode = True
        self.current_file = None
        self._hits = []
        self.bg_q = queue.Queue()
        self.route_loaded_hint = ""
        self._redraw_job = None
        self._cursor = None
        self.prefs = self._load_prefs()

        try:
            root.iconbitmap(default=resource_path("icon.ico"))
        except Exception:
            pass
        try:
            self._logo = tk.PhotoImage(file=resource_path("logo.png"))
            root.iconphoto(True, self._logo)
        except Exception:
            pass

        global SCALE
        try:
            SCALE = max(1.0, float(root.tk.call("tk", "scaling")) / 1.3333333)
        except Exception:
            SCALE = 1.0

        root.title("%s v%s · 路线工作台" % (APP_NAME, APP_VERSION))
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        win_w = max(S(980), min(S(1200), sw - S(60)))
        win_h = max(S(620), min(S(820), sh - S(110)))
        root.geometry("%dx%d+%d+%d" % (win_w, win_h,
                                       max(0, (sw - win_w) // 2),
                                       max(0, (sh - win_h) // 2 - S(20))))
        root.minsize(S(940), S(600))
        root.configure(bg=BG)
        self._init_style()
        self._build()
        self._restore_view()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ------------------------------------------------------------ 外观
    def _init_style(self):
        st = ttk.Style()
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", font=FONT, background=PANEL, foreground=INK)
        st.configure("TFrame", background=PANEL)
        st.configure("Bg.TFrame", background=BG)
        st.configure("TLabel", background=PANEL, foreground=INK, font=FONT)
        st.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=FONT_S)
        st.configure("H1.TLabel", background=PANEL, foreground=INK, font=FONT_TITLE)
        st.configure("Stat.TLabel", background=PANEL, foreground=INK, font=FONT_NUM)
        st.configure("TSeparator", background=LINE)
        st.configure("TEntry", fieldbackground="#f7f8fa", bordercolor=LINE,
                     lightcolor=LINE, darkcolor=LINE, insertcolor=INK, padding=5)
        st.configure("Accent.TButton", background=ACCENT, foreground="#ffffff",
                     borderwidth=0, focusthickness=0, focuscolor=ACCENT, padding=(12, 7))
        st.map("Accent.TButton", background=[("active", ACCENT_DARK), ("pressed", ACCENT_DARK)])
        st.configure("Ghost.TButton", background="#ffffff", foreground=INK,
                     bordercolor=LINE, borderwidth=1, padding=(10, 6), focusthickness=0)
        st.map("Ghost.TButton", background=[("active", "#f0f2f5"), ("pressed", "#e8ebef")])
        st.configure("Mini.TButton", background="#f2f4f7", foreground=INK,
                     borderwidth=0, padding=(9, 5), font=FONT_S, focusthickness=0)
        st.map("Mini.TButton", background=[("active", "#e4e8ed")])
        st.configure("TCheckbutton", background=PANEL, foreground=INK, font=FONT)
        st.map("TCheckbutton", background=[("active", PANEL)])
        st.configure("TCombobox", fieldbackground="#f7f8fa", background="#ffffff",
                     bordercolor=LINE, arrowcolor=INK, padding=4)

    # ------------------------------------------------------------ 布局
    def _build(self):
        # 顶部条
        top = tk.Frame(self.root, bg=PANEL, height=S(60))
        top.pack(side="top", fill="x")
        top.pack_propagate(False)
        tk.Frame(top, bg=LINE, height=1).pack(side="bottom", fill="x")

        brand = tk.Frame(top, bg=PANEL)
        brand.pack(side="left", padx=(S(20), 0))
        tk.Label(brand, text="SchoolRun", bg=PANEL, fg=ACCENT,
                 font=("Microsoft YaHei UI", 11, "bold")).pack(side="left")
        tk.Label(brand, text="路线工作台", bg=PANEL, fg="#39414c",
                 font=("Microsoft YaHei UI", 11)).pack(side="left", padx=(5, 0))
        tk.Label(brand, text="v" + APP_VERSION, bg=PANEL, fg="#a6adb6",
                 font=FONT_S).pack(side="left", padx=(7, 0))

        right = tk.Frame(top, bg=PANEL)
        right.pack(side="right", padx=S(16))
        ttk.Button(right, text="跳转坐标", style="Mini.TButton",
                   command=self.dialog_jump).pack(side="right", padx=(6, 0))
        self.layer_var = tk.StringVar(value="矢量图")
        cb = ttk.Combobox(right, textvariable=self.layer_var, width=6, state="readonly",
                          values=["矢量图", "卫星图"], font=FONT_S)
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", self._on_layer)
        tk.Label(right, text="图层", bg=PANEL, fg=MUTED, font=FONT_S).pack(
            side="right", padx=(0, 6))

        mid = tk.Frame(top, bg=PANEL)
        mid.pack(side="left", padx=S(28))
        self.mode_btn = ttk.Button(mid, text="✏  绘制模式", style="Accent.TButton",
                                   command=self.toggle_mode)
        self.mode_btn.pack(side="left")
        ttk.Button(mid, text="撤销", style="Mini.TButton",
                   command=self.undo).pack(side="left", padx=(12, 0))
        ttk.Button(mid, text="闭合", style="Mini.TButton",
                   command=self.toggle_closed).pack(side="left", padx=4)
        ttk.Button(mid, text="清空", style="Mini.TButton",
                   command=self.clear_points).pack(side="left", padx=(0, 0))

        # 主体
        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True)

        side = tk.Frame(body, bg=PANEL, width=S(316))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(body, bg=LINE, width=1).pack(side="left", fill="y")

        self.map = MapView(body, self)
        self.map.pack(side="left", fill="both", expand=True)

        # 底部状态栏
        bar = tk.Frame(self.root, bg="#eef1f4", height=S(26))
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        tk.Frame(bar, bg=LINE, height=1).pack(side="top", fill="x")
        self.status = tk.Label(bar, text="就绪", bg="#eef1f4", fg=MUTED, font=FONT_S, anchor="w")
        self.status.pack(side="left", padx=S(12))
        self.cursor_lbl = tk.Label(bar, text="", bg="#eef1f4", fg=MUTED, font=("Segoe UI", 8))
        self.cursor_lbl.pack(side="right", padx=S(12))

        self._build_sidebar(side)
        self.refresh_stats()
        self.refresh_library()
        self.map.focus_set()
        self.root.after(120, self.poll_background)

    def _section(self, parent, title):
        wrap = tk.Frame(parent, bg=PANEL)
        wrap.pack(fill="x", padx=S(18), pady=(S(16), 0))
        tk.Label(wrap, text=title, bg=PANEL, fg=MUTED,
                 font=("Microsoft YaHei UI", 8, "bold")).pack(anchor="w")
        tk.Frame(wrap, bg=LINE, height=1).pack(fill="x", pady=(6, 10))
        return wrap

    def _build_sidebar(self, side):
        # 搜索定位
        sec = self._section(side, "搜索与定位")
        row = tk.Frame(sec, bg=PANEL)
        row.pack(fill="x")
        self.search_var = tk.StringVar()
        ent = ttk.Entry(row, textvariable=self.search_var)
        ent.pack(side="left", fill="x", expand=True)
        ent.bind("<Return>", lambda e: self.search_place())
        ttk.Button(row, text="搜索", style="Mini.TButton",
                   command=self.search_place).pack(side="left", padx=(6, 0))

        self.result_box = tk.Frame(sec, bg="#f7f8fa", highlightthickness=1,
                                   highlightbackground=LINE)
        self.result_list = tk.Listbox(self.result_box, bg="#f7f8fa", fg=INK, bd=0,
                                      highlightthickness=0, activestyle="none",
                                      font=FONT_S, selectbackground="#dfe3e8",
                                      selectforeground=INK, height=5)
        self.result_list.pack(fill="x", padx=2, pady=2)
        self.result_list.bind("<Double-Button-1>", lambda e: self.pick_result())
        self.result_list.bind("<Return>", lambda e: self.pick_result())

        self.locate_btn = ttk.Button(sec, text="◎  定位到当前位置", style="Ghost.TButton",
                                     command=self.locate_me)
        self.locate_btn.pack(fill="x", pady=(9, 0))

        # 名称
        sec = self._section(side, "路线名称")
        self.name_var = tk.StringVar(value="未命名路线")
        ttk.Entry(sec, textvariable=self.name_var).pack(fill="x")

        # 统计
        sec = self._section(side, "里程与用时")
        self.stat_len = tk.Label(sec, text="0 m", bg=PANEL, fg=INK, font=FONT_NUM, anchor="w")
        self.stat_len.pack(fill="x")
        self.stat_sub = tk.Label(sec, text="0 个点 · 尚未闭合", bg=PANEL, fg=MUTED,
                                 font=FONT_S, anchor="w", justify="left", wraplength=S(268))
        self.stat_sub.pack(fill="x", pady=(2, 12))

        row = tk.Frame(sec, bg=PANEL)
        row.pack(fill="x", pady=(0, 7))
        tk.Label(row, text="速度", bg=PANEL, fg=MUTED, font=FONT_S, width=5, anchor="w").pack(side="left")
        self.speed_var = tk.StringVar(value=str(self.prefs.get("speed", 3.6)))
        e = ttk.Entry(row, textvariable=self.speed_var, width=7)
        e.pack(side="left")
        e.bind("<KeyRelease>", lambda ev: self.refresh_stats())
        tk.Label(row, text="m/s", bg=PANEL, fg=MUTED, font=FONT_S).pack(side="left", padx=(5, 0))

        row2 = tk.Frame(sec, bg=PANEL)
        row2.pack(fill="x", pady=(0, 12))
        tk.Label(row2, text="循环", bg=PANEL, fg=MUTED, font=FONT_S, width=5, anchor="w").pack(side="left")
        self.loop_var = tk.StringVar(value=str(self.prefs.get("loop", 1)))
        e2 = ttk.Entry(row2, textvariable=self.loop_var, width=7)
        e2.pack(side="left")
        e2.bind("<KeyRelease>", lambda ev: self.refresh_stats())
        tk.Label(row2, text="次", bg=PANEL, fg=MUTED, font=FONT_S).pack(side="left", padx=(5, 0))

        self.stat_time = tk.Label(sec, text="—", bg="#f7f8fa", fg=INK, font=FONT,
                                  anchor="w", padx=S(12), pady=S(9), justify="left",
                                  wraplength=S(250))
        self.stat_time.pack(fill="x")
        tk.Label(sec, text="绿点=起点 · 红点=终点 · 白点=途经点", bg=PANEL, fg="#9aa3ad",
                 font=FONT_S, anchor="w").pack(fill="x", pady=(7, 0))

        # 导出
        sec = self._section(side, "导出 / 导入")
        ttk.Button(sec, text="导出路线 JSON", style="Accent.TButton",
                   command=self.export_json).pack(fill="x")
        tk.Label(sec, text="手机端「路线模拟 → 选路线」里可直接导入", bg=PANEL, fg=MUTED,
                 font=FONT_S, anchor="w", justify="left", wraplength=S(268)).pack(
            fill="x", pady=(6, 0))
        row3 = tk.Frame(sec, bg=PANEL)
        row3.pack(fill="x", pady=(10, 0))
        ttk.Button(row3, text="导出 GPX", style="Ghost.TButton",
                   command=self.export_gpx).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ttk.Button(row3, text="导入 GPX / JSON", style="Ghost.TButton",
                   command=self.import_any).pack(side="left", expand=True, fill="x", padx=(4, 0))

        # 路线库
        sec = self._section(side, "本地路线库")
        list_wrap = tk.Frame(sec, bg="#f7f8fa", highlightthickness=1,
                             highlightbackground=LINE)
        list_wrap.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(list_wrap, bg="#f7f8fa", fg=INK, bd=0,
                                  highlightthickness=0, activestyle="none",
                                  font=FONT_S, selectbackground=ACCENT,
                                  selectforeground="#ffffff", height=7)
        self.listbox.pack(fill="both", expand=True, padx=2, pady=2)
        self.listbox.bind("<Double-Button-1>", lambda e: self.load_selected())
        row4 = tk.Frame(sec, bg=PANEL)
        row4.pack(fill="x", pady=(8, 0))
        ttk.Button(row4, text="载入选中", style="Mini.TButton",
                   command=self.load_selected).pack(side="left")
        ttk.Button(row4, text="刷新", style="Mini.TButton",
                   command=self.refresh_library).pack(side="left", padx=4)
        ttk.Button(row4, text="打开目录", style="Mini.TButton",
                   command=self.open_route_dir).pack(side="right")

        tk.Frame(side, bg=PANEL, height=12).pack(fill="both", expand=True)

    # ------------------------------------------------------------ 状态
    def set_status(self, text):
        self.status.config(text=text)

    def set_cursor_info(self, geo):
        if geo is None:
            self.cursor_lbl.config(text="")
            return
        glon, glat = geo
        wlon, wlat = gcj2wgs(glon, glat)
        self._cursor = (wlon, wlat)
        self.cursor_lbl.config(text="WGS %.6f, %.6f   Z%d" % (wlat, wlon, self.map.z))

    def schedule_redraw(self):
        if self._redraw_job is None:
            self._redraw_job = self.root.after(40, self._do_redraw)

    def _do_redraw(self):
        self._redraw_job = None
        self.map.redraw()

    # ------------------------------------------------------------ 点操作
    def add_point(self, glon, glat):
        wlon, wlat = gcj2wgs(glon, glat)
        self.points.append({"gcj": (glon, glat), "wgs": (wlon, wlat),
                            "alt": float(self.prefs.get("alt", 55.0))})
        self.route_loaded_hint = "x"
        self.map.redraw()
        self.refresh_stats()

    def move_point(self, idx, glon, glat):
        if 0 <= idx < len(self.points):
            wlon, wlat = gcj2wgs(glon, glat)
            self.points[idx]["gcj"] = (glon, glat)
            self.points[idx]["wgs"] = (wlon, wlat)
            self.map.redraw()

    def remove_point(self, idx):
        if 0 <= idx < len(self.points):
            del self.points[idx]
            self.map.redraw()
            self.refresh_stats()

    def undo(self):
        if self.points:
            self.points.pop()
            self.map.redraw()
            self.refresh_stats()
            self.set_status("已撤销上一个点")

    def clear_points(self):
        if not self.points:
            return
        if messagebox.askyesno("清空路线", "确定要清空当前已描的 %d 个点吗？" % len(self.points)):
            self.points.clear()
            self.closed = False
            self.current_file = None
            self.map.redraw()
            self.refresh_stats()

    def toggle_closed(self):
        self.closed = not self.closed
        self.map.redraw()
        self.refresh_stats()

    def toggle_mode(self):
        self.draw_mode = not self.draw_mode
        if self.draw_mode:
            self.mode_btn.config(text="✏  绘制模式")
            self.map.config(cursor="")
        else:
            self.mode_btn.config(text="✋  浏览模式")
            self.map.config(cursor="fleur")
        self.set_status("绘制模式：点一下加一个点" if self.draw_mode else "浏览模式：拖动地图查看")

    # ------------------------------------------------------------ 统计
    def route_length(self):
        total = 0.0
        seq = list(self.points)
        for a, b in zip(seq, seq[1:]):
            total += haversine(a["wgs"][0], a["wgs"][1], b["wgs"][0], b["wgs"][1])
        if self.closed and len(seq) >= 3:
            total += haversine(seq[-1]["wgs"][0], seq[-1]["wgs"][1],
                               seq[0]["wgs"][0], seq[0]["wgs"][1])
        return total

    def refresh_stats(self):
        length = self.route_length()
        self.stat_len.config(text=fmt_distance(length))
        state = "已闭合" if self.closed else "未闭合"
        self.stat_sub.config(text="%d 个点 · %s" % (len(self.points), state))

        try:
            speed = float(self.speed_var.get())
            if speed <= 0:
                raise ValueError
        except Exception:
            speed = 3.6
        try:
            loops = max(1, int(float(self.loop_var.get())))
        except Exception:
            loops = 1

        if length <= 0:
            self.stat_time.config(text="描出至少两个点后显示预计用时")
            return
        per_loop = length / speed
        total = per_loop * loops
        pace = (1000.0 / speed) / 60.0
        if loops > 1:
            total_line = "合计 %s（%d 圈）" % (fmt_duration(total), loops)
        else:
            total_line = "跑完 1 圈"
        self.stat_time.config(
            text="单圈 %s\n%s\n配速 %d'%02d\"/km" % (
                fmt_duration(per_loop), total_line,
                int(pace), int(round((pace - int(pace)) * 60))
            )
        )

    # ------------------------------------------------------------ 文件
    def _default_name(self):
        name = self.name_var.get().strip() or "未命名路线"
        return "".join(c for c in name if c not in '\\/:*?"<>|').strip() or "route"

    def export_json(self):
        if len(self.points) < 2:
            messagebox.showinfo("还差一点", "至少描出两个点才能导出路线。")
            return
        path = filedialog.asksaveasfilename(
            title="导出路线 JSON", defaultextension=".json",
            initialdir=ROUTE_DIR, initialfile=self._default_name() + ".json",
            filetypes=[("SchoolRun 路线", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        data = self.route_payload()
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        self.current_file = path
        self.prefs["speed"] = self.speed_var.get()
        self.prefs["loop"] = self.loop_var.get()
        self.save_prefs()
        self.refresh_library()
        self.set_status("已导出 %s" % os.path.basename(path))
        messagebox.showinfo(
            "导出成功",
            "路线已保存到：\n%s\n\n把文件传到手机，在 App 的「路线模拟 → 选路线」里直接导入即可。" % path)

    def route_payload(self):
        now = int(time.time() * 1000)
        pts = []
        for p in self.points:
            blon, blat = wgs2bd09(p["wgs"][0], p["wgs"][1])
            pts.append({
                "bdLongitude": round(blon, 8),
                "bdLatitude": round(blat, 8),
                "wgsLongitude": round(p["wgs"][0], 8),
                "wgsLatitude": round(p["wgs"][1], 8),
                "altitude": float(p["alt"]),
            })
        if self.closed and len(pts) >= 3:
            pts.append(dict(pts[0]))
        return {
            "version": 1,
            "name": self.name_var.get().strip() or "未命名路线",
            "createdAt": int(self.prefs.get("created_at", now)),
            "updatedAt": now,
            "points": pts,
        }

    def export_gpx(self):
        if len(self.points) < 2:
            messagebox.showinfo("还差一点", "至少描出两个点才能导出 GPX。")
            return
        path = filedialog.asksaveasfilename(
            title="导出 GPX", defaultextension=".gpx",
            initialdir=ROUTE_DIR, initialfile=self._default_name() + ".gpx",
            filetypes=[("GPX 轨迹", "*.gpx"), ("所有文件", "*.*")])
        if not path:
            return
        seg = list(self.points)
        if self.closed and len(seg) >= 3:
            seg = seg + [seg[0]]
        lines = ['<?xml version="1.0" encoding="UTF-8"?>',
                 '<gpx version="1.1" creator="SchoolRun Desktop" xmlns="http://www.topografix.com/GPX/1/1">',
                 "  <trk>",
                 "    <name>%s</name>" % (self.name_var.get().strip() or "route"),
                 "    <trkseg>"]
        for p in seg:
            lines.append('      <trkpt lat="%.8f" lon="%.8f"><ele>%.1f</ele></trkpt>'
                         % (p["wgs"][1], p["wgs"][0], p["alt"]))
        lines += ["    </trkseg>", "  </trk>", "</gpx>"]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        self.set_status("已导出 %s" % os.path.basename(path))

    def import_any(self):
        path = filedialog.askopenfilename(
            title="导入路线", initialdir=ROUTE_DIR,
            filetypes=[("路线文件", "*.json *.gpx"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            if path.lower().endswith(".gpx"):
                self._load_gpx(path)
            else:
                self._load_json(path)
        except Exception as exc:
            messagebox.showerror("导入失败", "无法解析该文件：\n%s" % exc)

    def _apply_loaded(self, name, pts, path):
        self.points = pts
        self.name_var.set(name)
        self.current_file = path
        self.route_loaded_hint = "x"
        self.closed = False
        if len(pts) >= 2:
            a, b = pts[0]["wgs"], pts[-1]["wgs"]
            if haversine(a[0], a[1], b[0], b[1]) < 1.5 and len(pts) >= 4:
                self.closed = True
                self.points = pts[:-1]
        if self.points:
            lons = [p["gcj"][0] for p in self.points]
            lats = [p["gcj"][1] for p in self.points]
            self.map.center = (sum(lons) / len(lons), sum(lats) / len(lats))
        self.map.z = 16
        self.map.redraw()
        self.refresh_stats()
        self.set_status("已载入 %s（%d 个点）" % (name, len(self.points)))

    def _load_json(self, path):
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        name = os.path.splitext(os.path.basename(path))[0]
        if isinstance(raw, list):
            arr, name = raw, name
        else:
            arr = raw.get("points") or []
            name = raw.get("name") or name
            self.prefs["created_at"] = raw.get("createdAt", int(time.time() * 1000))
        pts = []
        for item in arr:
            wlon = item.get("wgsLongitude", item.get("gpsLongitude"))
            wlat = item.get("wgsLatitude", item.get("gpsLatitude"))
            if wlon is not None and wlat is not None:
                w = (float(wlon), float(wlat))
                g = wgs2gcj(*w)
            else:
                blon = item.get("bdLongitude", item.get("bdLng"))
                blat = item.get("bdLatitude", item.get("bdLat"))
                if blon is None or blat is None:
                    continue
                g = bd2gcj(float(blon), float(blat))
                w = gcj2wgs(*g)
            pts.append({"gcj": g, "wgs": w, "alt": float(item.get("altitude", 55.0))})
        if not pts:
            raise ValueError("文件里没有可用的坐标点")
        self._apply_loaded(name, pts, path)

    def _load_gpx(self, path):
        tree = ET.parse(path)
        pts = []
        name = os.path.splitext(os.path.basename(path))[0]
        for el in tree.iter():
            tag = el.tag.split("}")[-1]
            if tag == "name" and el.text and name == os.path.splitext(os.path.basename(path))[0]:
                name = el.text.strip() or name
                break
        for el in tree.iter():
            tag = el.tag.split("}")[-1]
            if tag in ("trkpt", "wpt", "rtept"):
                try:
                    w = (float(el.get("lon")), float(el.get("lat")))
                except (TypeError, ValueError):
                    continue
                ele = 55.0
                for child in el:
                    if child.tag.split("}")[-1] == "ele" and child.text:
                        try:
                            ele = float(child.text)
                        except ValueError:
                            pass
                pts.append({"gcj": wgs2gcj(*w), "wgs": w, "alt": ele})
        if not pts:
            raise ValueError("GPX 里没有找到轨迹点")
        self._apply_loaded(name, pts, path)

    def refresh_library(self):
        self.listbox.delete(0, "end")
        try:
            names = sorted([f for f in os.listdir(ROUTE_DIR) if f.lower().endswith((".json", ".gpx"))])
        except OSError:
            names = []
        self._lib = names
        if not names:
            self.listbox.insert("end", "  还没有保存的路线")
            self.listbox.itemconfig(0, foreground="#a6adb6")
        for n in names:
            self.listbox.insert("end", "  " + n)

    def load_selected(self):
        sel = self.listbox.curselection()
        if not sel or not self._lib:
            return
        path = os.path.join(ROUTE_DIR, self._lib[sel[0]])
        try:
            if path.lower().endswith(".gpx"):
                self._load_gpx(path)
            else:
                self._load_json(path)
        except Exception as exc:
            messagebox.showerror("载入失败", str(exc))

    # ------------------------------------------------------------ 搜索 / 定位
    def search_place(self):
        kw = self.search_var.get().strip()
        if not kw:
            self.set_status("先输入要搜索的地点名称")
            return
        self.set_status("正在搜索「%s」…" % kw)
        threading.Thread(target=self._search_worker, args=(kw,), daemon=True).start()

    def _search_worker(self, kw):
        try:
            url = ("https://photon.komoot.io/api/?q=%s&limit=8&lang=default"
                   % urllib.parse.quote(kw))
            req = urllib.request.Request(url, headers={"User-Agent": "SchoolRunDesktop/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            hits = []
            for feat in data.get("features", [])[:8]:
                props = feat.get("properties") or {}
                coords = (feat.get("geometry") or {}).get("coordinates") or []
                if len(coords) < 2:
                    continue
                name = props.get("name") or props.get("street") or kw
                bits = [name]
                for key in ("district", "city", "state"):
                    val = props.get(key)
                    if val and val not in bits:
                        bits.append(val)
                hits.append({
                    "label": " · ".join(bits[:3]),
                    "lon": float(coords[0]),
                    "lat": float(coords[1]),
                    "extent": props.get("extent"),
                })
            seen = set()
            unique = []
            for hit in hits:
                if hit["label"] in seen:
                    continue
                seen.add(hit["label"])
                unique.append(hit)
            self.bg_q.put(lambda: self._show_results(unique[:6], kw))
        except Exception as exc:
            msg = str(exc)
            self.bg_q.put(lambda: self.set_status("搜索失败：%s" % msg))

    def _show_results(self, hits, kw):
        self._hits = hits
        self.result_list.delete(0, "end")
        if not hits:
            self.result_box.pack_forget()
            self.set_status("没有找到「%s」，换个关键词试试" % kw)
            return
        for hit in hits:
            self.result_list.insert("end", " " + hit["label"])
        if not self.result_box.winfo_manager():
            self.result_box.pack(fill="x", pady=(8, 0), before=self.locate_btn)
        self.result_list.config(height=min(len(hits), 6))
        self.result_list.selection_clear(0, "end")
        self.result_list.selection_set(0)
        self.set_status("找到 %d 个结果，双击定位" % len(hits))

    def pick_result(self):
        sel = self.result_list.curselection()
        if not sel or not self._hits:
            return
        hit = self._hits[sel[0]]
        glon, glat = wgs2gcj(hit["lon"], hit["lat"])
        self.map.jump(glon, glat, self._zoom_for_extent(hit.get("extent")))
        self.set_status("已定位到 %s" % hit["label"])

    def _zoom_for_extent(self, extent):
        try:
            minx, maxy, maxx, miny = [float(v) for v in extent]
        except Exception:
            return 17
        span = max(abs(maxx - minx), abs(maxy - miny), 0.0006)
        width = max(self.map.winfo_width(), 400)
        z = math.log2(max(1.0, 0.62 * width * 360.0 / (span * TILE_SIZE)))
        return int(max(12, min(18, round(z))))

    def locate_me(self):
        self.set_status("正在获取当前位置…")
        threading.Thread(target=self._locate_worker, daemon=True).start()

    def _locate_worker(self):
        try:
            req = urllib.request.Request(
                "http://ip-api.com/json/?lang=zh-CN"
                "&fields=status,country,regionName,city,lat,lon",
                headers={"User-Agent": "SchoolRunDesktop/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("status") != "success":
                raise RuntimeError("定位服务没有返回结果")
            self.bg_q.put(lambda: self._apply_locate(data))
        except Exception as exc:
            msg = str(exc)
            self.bg_q.put(lambda: self.set_status(
                "定位失败：%s（可在「跳转坐标」里手动输入）" % msg))

    def poll_background(self):
        try:
            while True:
                job = self.bg_q.get_nowait()
                try:
                    job()
                except Exception:
                    pass
        except queue.Empty:
            pass
        self.root.after(120, self.poll_background)

    def _apply_locate(self, data):
        glon, glat = wgs2gcj(float(data["lon"]), float(data["lat"]))
        place = " ".join([x for x in (data.get("regionName"), data.get("city")) if x])
        self.map.jump(glon, glat, 11)
        self.set_status("已定位到 %s（网络定位，仅到城市级，请手动拖动到具体位置）"
                        % (place or "当前位置"))

    def open_route_dir(self):
        try:
            os.startfile(ROUTE_DIR)
        except Exception:
            messagebox.showinfo("路线目录", ROUTE_DIR)

    # ------------------------------------------------------------ 对话框
    def _on_layer(self, _evt=None):
        self.map.tiles.style = "satellite" if self.layer_var.get() == "卫星图" else "vector"
        self.map.tiles.clear_memory()
        self.map.redraw()

    def dialog_jump(self):
        win = tk.Toplevel(self.root)
        win.title("跳转到坐标")
        win.configure(bg=PANEL)
        win.resizable(False, False)
        win.transient(self.root)
        win.grab_set()

        pad = tk.Frame(win, bg=PANEL, padx=22, pady=18)
        pad.pack(fill="both", expand=True)

        tk.Label(pad, text="输入经度 / 纬度", bg=PANEL, fg=INK,
                 font=("Microsoft YaHei UI", 11, "bold")).grid(row=0, column=0, columnspan=2,
                                                               sticky="w", pady=(0, 12))
        tk.Label(pad, text="经度", bg=PANEL, fg=MUTED, font=FONT).grid(row=1, column=0, sticky="w")
        lon_var = tk.StringVar(value="%.6f" % (self._cursor[0] if self._cursor else 116.3974))
        ttk.Entry(pad, textvariable=lon_var, width=24).grid(row=1, column=1, pady=4, padx=(10, 0))
        tk.Label(pad, text="纬度", bg=PANEL, fg=MUTED, font=FONT).grid(row=2, column=0, sticky="w")
        lat_var = tk.StringVar(value="%.6f" % (self._cursor[1] if self._cursor else 39.9093))
        ttk.Entry(pad, textvariable=lat_var, width=24).grid(row=2, column=1, pady=4, padx=(10, 0))

        sys_var = tk.StringVar(value="wgs")
        box = tk.Frame(pad, bg=PANEL)
        box.grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 0))
        tk.Radiobutton(box, text="WGS-84（GPS 原始）", variable=sys_var, value="wgs",
                       bg=PANEL, fg=INK, font=FONT, selectcolor="#ffffff",
                       activebackground=PANEL, highlightthickness=0).pack(anchor="w")
        tk.Radiobutton(box, text="GCJ-02（高德坐标）", variable=sys_var, value="gcj",
                       bg=PANEL, fg=INK, font=FONT, selectcolor="#ffffff",
                       activebackground=PANEL, highlightthickness=0).pack(anchor="w")

        def go():
            try:
                lon = float(lon_var.get())
                lat = float(lat_var.get())
            except ValueError:
                messagebox.showerror("格式有误", "经纬度要填数字。", parent=win)
                return
            if sys_var.get() == "wgs":
                lon, lat = wgs2gcj(lon, lat)
            self.map.jump(lon, lat, 17)
            win.destroy()

        btns = tk.Frame(pad, bg=PANEL)
        btns.grid(row=4, column=0, columnspan=2, sticky="e", pady=(18, 0))
        ttk.Button(btns, text="取消", style="Ghost.TButton", command=win.destroy).pack(side="right")
        ttk.Button(btns, text="跳转", style="Accent.TButton", command=go).pack(side="right", padx=(0, 8))
        win.bind("<Return>", lambda e: go())
        win.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - win.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - win.winfo_height()) // 2
        win.geometry("+%d+%d" % (x, y))

    # ------------------------------------------------------------ 偏好
    def _load_prefs(self):
        try:
            with open(SETTING_FILE, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def save_prefs(self):
        try:
            self.prefs["center"] = list(self.map.center)
            self.prefs["zoom"] = self.map.z
            with open(SETTING_FILE, "w", encoding="utf-8") as fh:
                json.dump(self.prefs, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _restore_view(self):
        c = self.prefs.get("center")
        if isinstance(c, list) and len(c) == 2:
            self.map.center = (float(c[0]), float(c[1]))
        self.map.z = int(self.prefs.get("zoom", 16))
        self.map.redraw()

    def on_close(self):
        self.save_prefs()
        try:
            self.map.tiles.shutdown()
        except Exception:
            pass
        self.root.destroy()


def main():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    try:
        root.iconbitmap(default=os.path.join(getattr(sys, "_MEIPASS", ""), "icon.ico"))
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
