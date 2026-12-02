# -*- coding: utf-8 -*-
"""开发期自检：截取窗口画面（PrintWindow）。"""
import sys
import ctypes
import win32gui
import win32ui
from PIL import Image


def grab(title_sub, out):
    hits = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            t = win32gui.GetWindowText(h)
            if title_sub.lower() in t.lower():
                hits.append((h, t))

    win32gui.EnumWindows(cb, None)
    if not hits:
        print("NO WINDOW")
        return 1
    hwnd, title = hits[0]
    print("hwnd=%s title=%s" % (hwnd, title))
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    w, h = right - left, bottom - top
    print("size=%dx%d" % (w, h))
    hdc = win32gui.GetWindowDC(hwnd)
    mfc = win32ui.CreateDCFromHandle(hdc)
    mem = mfc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc, w, h)
    mem.SelectObject(bmp)
    ok = ctypes.windll.user32.PrintWindow(hwnd, mem.GetSafeHdc(), 2)
    print("PrintWindow=%s" % ok)
    bmp.SaveBitmapFile(mem, out + ".bmp")
    mem.DeleteDC()
    mfc.DeleteDC()
    win32gui.ReleaseDC(hwnd, hdc)
    Image.open(out + ".bmp").save(out, "PNG")
    print("saved " + out)
    return 0


if __name__ == "__main__":
    sys.exit(grab(sys.argv[1], sys.argv[2]))
