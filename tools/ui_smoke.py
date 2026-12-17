# -*- coding: utf-8 -*-
"""界面冒烟测试：真实创建窗口、加入样本、跑完一轮解密，并保存界面截图。

用法：python tools/ui_smoke.py
"""

from __future__ import annotations

import shutil
import sys
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import pdf_unlocker as app_mod  # noqa: E402

SHOTS = ROOT / "截图"
WORK = ROOT / ".tmp" / "ui"


def pump(root: tk.Tk, seconds: float, until=None) -> bool:
    """在保持界面响应的前提下等待条件成立。"""
    deadline = time.time() + seconds
    while time.time() < deadline:
        root.update()
        if until and until():
            return True
        time.sleep(0.03)
    return bool(until and until())


def grab_window(root: tk.Tk, path: Path) -> None:
    import ctypes
    import ctypes.wintypes as wt
    from PIL import ImageGrab

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()
    user32 = ctypes.windll.user32
    hwnd = user32.GetAncestor(root.winfo_id(), 2)
    user32.ShowWindow(hwnd, 9)
    user32.SetForegroundWindow(hwnd)
    pump(root, 1.2)  # 让排队的行刷新回调跑完，再截图
    time.sleep(0.3)
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    origin = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(origin))
    img = ImageGrab.grab()
    crop = img.crop((origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom))
    path.parent.mkdir(parents=True, exist_ok=True)
    crop.save(path)
    print(f"  截图：{path.name}  {crop.size}")


def simulate_drop(root: tk.Tk, hwnd: int, files: list[Path]) -> None:
    """在本进程内构造 HDROP 并投递 WM_DROPFILES，验证拖拽整条链路。"""
    import ctypes
    import ctypes.wintypes as wt
    import struct

    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalUnlock.restype = wt.BOOL
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]

    text = "".join(f"{f}\0" for f in files) + "\0"
    blob = struct.pack("<IiiII", 20, 0, 0, 0, 1) + text.encode("utf-16-le")
    hmem = kernel32.GlobalAlloc(0x0042, len(blob))
    ptr = kernel32.GlobalLock(hmem)
    ctypes.memmove(ptr, blob, len(blob))
    kernel32.GlobalUnlock(hmem)
    user32.PostMessageW(hwnd, 0x0233, hmem, 0)  # WM_DROPFILES


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    samples = [
        ROOT / ".tmp" / "信用中国样本.pdf",
        ROOT / ".tmp" / "selftest" / "enc-6-empty.pdf",
        ROOT / ".tmp" / "selftest" / "base.pdf",
    ]
    ready = []
    for s in samples:
        if s.exists():
            dst = WORK / s.name
            shutil.copy2(s, dst)
            ready.append(dst)
    if not ready:
        print("缺少样本，请先运行自检生成 .tmp/selftest 下的文件")
        return 2

    root = tk.Tk()
    app = app_mod.App(root)
    print("窗口尺寸:", root.winfo_width(), "x", root.winfo_height())

    # 模拟用户把文件拖进窗口（同进程内发送 WM_DROPFILES）
    hwnd = app.drop.hwnd if app.drop._enabled else root.winfo_id()
    print("拖拽支持:", app.drop._enabled, "hwnd:", hwnd)
    simulate_drop(root, hwnd, ready)
    ok = pump(root, 25, until=lambda: len(app.items) == len(ready) and all(it["size"] for it in app.items))
    print("拖拽添加 + 信息读取:", ok,
          [(it["path"].name, it["enc"], it["status"]) for it in app.items])
    grab_window(root, SHOTS / "01-主界面.png")

    app.var_open_after.set(False)
    app.start()
    done = pump(root, 60, until=lambda: app.worker and not app.worker.is_alive()
                and app.btn_start["state"] == "normal")
    print("解密完成:", done, app.counts)
    for it in app.items:
        print("   ", it["path"].name, "->", it["status"])
    grab_window(root, SHOTS / "02-解密完成.png")

    root.destroy()
    return 0 if done and app.counts["ok"] >= 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
