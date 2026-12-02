# -*- coding: utf-8 -*-
"""开发期自检：抓取指定标题的窗口（含标题栏），用于确认最终 exe 的外观。"""
import sys
import time
import ctypes
import win32gui
from PIL import ImageGrab

ctypes.windll.shcore.SetProcessDpiAwareness(1)
title = sys.argv[1]
out = sys.argv[2]

hits = []


def cb(h, _):
    if win32gui.IsWindowVisible(h) and title in win32gui.GetWindowText(h):
        hits.append(h)


win32gui.EnumWindows(cb, None)
if not hits:
    print("NO WINDOW")
    sys.exit(1)
hwnd = hits[0]
win32gui.ShowWindow(hwnd, 9)
win32gui.SetForegroundWindow(hwnd)
time.sleep(1.2)
l, t, r, b = win32gui.GetWindowRect(hwnd)
print("rect", l, t, r, b, r - l, b - t)
ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).save(out)
print("saved", out)
