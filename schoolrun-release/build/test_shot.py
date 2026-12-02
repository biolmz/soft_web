# -*- coding: utf-8 -*-
"""开发期自检：把窗口自身区域抓成图片，用于人工检查界面。"""
import os
import sys
import math
import traceback
import tkinter as tk
from PIL import ImageGrab

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "desktop"))
import main as m  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else "ui.png"
DEMO = "--route" in sys.argv
LOG = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "shot_trace.log"),
           "w", encoding="utf-8", buffering=1)


def log(msg):
    LOG.write(msg + "\n")


log("boot")
try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass
root = tk.Tk()
app = m.App(root)

if DEMO:
    cx, cy = 116.3974, 39.9088
    pts = []
    for i in range(14):
        a = 2 * math.pi * i / 14
        wlon = cx + 0.0022 * math.cos(a)
        wlat = cy + 0.0017 * math.sin(a)
        pts.append({"gcj": m.wgs2gcj(wlon, wlat), "wgs": (wlon, wlat), "alt": 55.0})
    app._apply_loaded("午门环线", pts, None)
    app.name_var.set("午门环线 · 3.2km")
    app.refresh_stats()

if "--search" in sys.argv:
    app.search_var.set("山东大学")
    app.search_place()

log("app built")
root.update_idletasks()
root.update()
log("first update done, geom=%dx%d" % (root.winfo_width(), root.winfo_height()))


def shoot():
    try:
        log("shoot start")
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)
        root.focus_force()
        root.update()
        import time
        time.sleep(0.6)
        x, y = root.winfo_rootx(), root.winfo_rooty()
        w, h = root.winfo_width(), root.winfo_height()
        log("bbox %d %d %d %d" % (x, y, w, h))
        img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
        log("grabbed %s" % (img.size,))
        img.save(OUT)
        log("saved " + OUT)
    except Exception:
        log(traceback.format_exc())
    finally:
        root.destroy()


root.after(2600, shoot)
log("mainloop")
root.mainloop()
log("bye")
