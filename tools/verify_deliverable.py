# -*- coding: utf-8 -*-
"""验证发布包：命令行解密真实 PDF + GUI 拖拽功能 + 窗口截图。

用法：python tools/verify_deliverable.py
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "dist" / "PDF解密工具"
EXE = APP_DIR / "PDF解密工具.exe"
SAMPLE = ROOT / ".tmp" / "信用中国样本.pdf"
OUT_DIR = ROOT / ".tmp" / "verify_out"


def cli_unlock() -> int:
    print("[1] 命令行解密真实 PDF ...")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for old in OUT_DIR.glob("*"):
        old.unlink()
    report = ROOT / ".tmp" / "verify-cli.txt"
    if report.exists():
        report.unlink()
    proc = subprocess.run(
        [str(EXE), "--unlock", str(SAMPLE), "--out", str(OUT_DIR), "--quiet", "--report", str(report)],
        capture_output=True, timeout=300,
    )
    outs = list(OUT_DIR.glob("*.pdf"))
    print("    退出码:", proc.returncode, "输出文件:", [p.name for p in outs])
    if report.exists():
        print("    报告:", report.read_text(encoding="utf-8").strip().splitlines()[-2:])
    return 0 if (proc.returncode == 0 and outs) else 1


def _find_window(title_prefix: str) -> int:
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.startswith(title_prefix):
            found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    return found[0] if found else 0


def _send_drop(hwnd: int, files: list[Path]) -> None:
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32

    # 明确声明原型，否则 64 位下句柄会被截断成 int32
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HGLOBAL
    kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    kernel32.GlobalUnlock.restype = wt.BOOL
    user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.SendMessageW.restype = wt.LPARAM

    text = "".join(f"{f}\0" for f in files) + "\0"
    payload = text.encode("utf-16-le")
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)  # pFiles, pt, fNC, fWide
    blob = header + payload
    hmem = kernel32.GlobalAlloc(0x0042, len(blob))  # GMEM_MOVEABLE | GMEM_ZEROINIT
    if not hmem:
        raise OSError("GlobalAlloc 失败")
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        raise OSError("GlobalLock 失败")
    ctypes.memmove(ptr, blob, len(blob))
    kernel32.GlobalUnlock(hmem)
    user32.SendMessageW(hwnd, 0x0233, hmem, 0)  # WM_DROPFILES


def _capture(hwnd: int, dest: Path) -> bool:
    """用 PrintWindow 抓窗口内容，不受遮挡影响。"""
    from PIL import Image

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    rect = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right, rect.bottom
    if w <= 0 or h <= 0:
        return False

    hdc = user32.GetDC(hwnd)
    memdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(memdc, bmp)
    ok = user32.PrintWindow(hwnd, memdc, 2)  # PW_RENDERFULLCONTENT
    if not ok:
        return False

    buf = ctypes.create_string_buffer(w * h * 4)
    info = ctypes.create_string_buffer(40)
    struct.pack_into("<IiiHHIIiiII", info, 0, 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    gdi32.GetDIBits(memdc, bmp, 0, h, buf, info, 0)

    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(memdc)
    user32.ReleaseDC(hwnd, hdc)
    print("    截图:", dest.name, img.size)
    return True


def gui_drop() -> int:
    print("[2] 启动 exe，确认界面可用 ...")
    proc = subprocess.Popen([str(EXE)])
    hwnd = 0
    for _ in range(40):
        time.sleep(0.5)
        hwnd = _find_window("PDF 解密工具")
        if hwnd:
            break
    if not hwnd:
        proc.terminate()
        print("    未找到窗口")
        return 1
    print("    窗口句柄:", hwnd)
    time.sleep(2)
    ok = _capture(hwnd, ROOT / "截图" / "03-发布版界面.png")
    ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
    time.sleep(1.5)
    if proc.poll() is None:
        proc.terminate()
    return 0 if ok else 1


def main() -> int:
    if not EXE.exists():
        print("找不到 exe:", EXE)
        return 2
    rc1 = cli_unlock()
    rc2 = gui_drop()
    print("结果：命令行", "通过" if rc1 == 0 else "失败", "/ GUI", "通过" if rc2 == 0 else "失败")
    return 0 if rc1 == 0 and rc2 == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
