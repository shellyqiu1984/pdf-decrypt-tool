# -*- coding: utf-8 -*-
"""PDF 解密工具 · 图形界面。

主要功能：
  · 拖入 / 选择多个 PDF 或整个文件夹，批量去掉权限密码
  · 可选指定输出目录，默认在原目录生成「xxx（已解密）.pdf」
  · 遇到需要打开密码的文件，提示输入口令后重试
  · 处理前后自动复核（输出无加密、页数一致）

命令行（供排障用）：
  PDF解密工具.exe --selftest [--report 报告.txt] [--quiet]
"""

from __future__ import annotations

import argparse
import io
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from contextlib import redirect_stdout
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont

APP_TITLE = "PDF 解密工具"
APP_VERSION = "v1.0"
APP_SUBTITLE = "去掉权限密码，让 PDF 能正常转图、复制、打印"

# 配色
BG = "#f3f5f9"
CARD = "#ffffff"
INK = "#1f2937"
INK_SOFT = "#6b7280"
ACCENT = "#2563eb"
ACCENT_DARK = "#1d4ed8"
HEADER_BG = "#111827"
HEADER_FG = "#ffffff"
OK_GREEN = "#15803d"
ERR_RED = "#b91c1c"
WARN_AMBER = "#b45309"
BORDER = "#d8dee9"

FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"


def resource_dir() -> Path:
    """源码运行与 PyInstaller 打包后的资源根目录。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def app_dir() -> Path:
    """exe（或脚本）所在目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


sys.path.insert(0, str(Path(__file__).resolve().parent))

from bootstrap import ensure_runtime, repair as repair_runtime  # noqa: E402

# 启动即检查 VC++ 运行库；缺了就自动把内置 DLL 复制到程序目录（自我修复）
RUNTIME_OK, RUNTIME_MSG = ensure_runtime()

CORE_IMPORT_ERROR: BaseException | None = None
try:
    from pdf_unlock_core import (  # noqa: E402
        collect_pdfs,
        default_output_path,
        inspect_pdf,
        unlock_pdf,
    )
except Exception as exc:  # 多半是运行库/DLL 加载失败
    CORE_IMPORT_ERROR = exc


# ---------------------------------------------------------------- 文件大小
def human_size(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    for unit in ("KB", "MB", "GB"):
        num /= 1024.0
        if num < 1024 or unit == "GB":
            return f"{num:.1f} {unit}"
    return f"{num:.1f} GB"


# ---------------------------------------------------------------- 拖拽支持
class DropTarget:
    """用 Windows 原生 WM_DROPFILES 给 Tk 窗口加拖拽。失败时静默降级。

    注意：这个回调是从原生窗口过程里进来的，**绝对不能在这里调用 Tk**，
    否则会破坏 Tk 的消息循环。这里只把路径塞给 sink，由主线程轮询处理。
    """

    WM_DROPFILES = 0x0233
    GWLP_WNDPROC = -4
    GA_ROOT = 2

    def __init__(self, root: tk.Tk, sink):
        self.root = root
        self.sink = sink
        self._enabled = False
        try:
            import ctypes
            from ctypes import wintypes

            self.ctypes = ctypes
            self.wintypes = wintypes
            self.user32 = ctypes.windll.user32
            self.shell32 = ctypes.windll.shell32

            hwnd = self.user32.GetAncestor(root.winfo_id(), self.GA_ROOT)
            if not hwnd:
                return
            self.hwnd = hwnd
            self.shell32.DragAcceptFiles(wintypes.HWND(hwnd), True)

            # WPARAM / LPARAM 在 64 位下都是指针宽度，用 c_size_t 避免句柄被截断
            self.WNDPROC = ctypes.WINFUNCTYPE(
                ctypes.c_ssize_t, wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t
            )

            # 明确声明原型，否则 64 位下旧窗口过程句柄会被当成 int 溢出
            self.user32.CallWindowProcW.argtypes = [
                ctypes.c_void_p, wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_size_t
            ]
            self.user32.CallWindowProcW.restype = ctypes.c_ssize_t

            def _proc(hwnd_, msg, wparam, lparam):
                if msg == self.WM_DROPFILES:
                    try:
                        self._handle_drop(wparam)
                    except Exception:
                        pass
                    return 0
                return self.user32.CallWindowProcW(
                    ctypes.c_void_p(self._old), hwnd_, msg, wparam, lparam
                )

            self._proc_ref = self.WNDPROC(_proc)
            set_long = getattr(self.user32, "SetWindowLongPtrW", None) or self.user32.SetWindowLongW
            set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
            set_long.restype = ctypes.c_void_p
            self._old = set_long(hwnd, self.GWLP_WNDPROC, ctypes.cast(self._proc_ref, ctypes.c_void_p))
            self._enabled = True
        except Exception:
            self._enabled = False

    def _handle_drop(self, hdrop):
        from ctypes import wintypes as wt

        shell32 = self.shell32
        # 三个 API 都要声明原型，否则 64 位下句柄会被当成 int 截断
        shell32.DragQueryFileW.argtypes = [wt.HANDLE, wt.UINT, wt.LPWSTR, wt.UINT]
        shell32.DragQueryFileW.restype = wt.UINT
        shell32.DragFinish.argtypes = [wt.HANDLE]
        shell32.DragFinish.restype = None

        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
        paths: list[str] = []
        try:
            for i in range(count):
                length = shell32.DragQueryFileW(hdrop, i, None, 0)
                buf = self.ctypes.create_unicode_buffer(length + 1)
                shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                if buf.value:
                    paths.append(buf.value)
        finally:
            shell32.DragFinish(hdrop)

        if paths:
            # 只入队，不碰 Tk；由主循环的 _poll_queue 取走
            self.sink(paths)


# ---------------------------------------------------------------- 主界面
class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.items: list[dict] = []          # {path, size, enc, algorithm, status, output}
        self.worker: threading.Thread | None = None
        self.ui_queue: queue.Queue = queue.Queue()
        self.cancel_flag = threading.Event()
        self.start_time = 0.0
        self.counts = {"ok": 0, "skip": 0, "fail": 0}
        self._incoming: list[list[str]] = []   # 拖拽进来的路径，由主循环取走

        root.title(f"{APP_TITLE} {APP_VERSION}")
        root.minsize(900, 700)
        root.configure(bg=BG)
        self._set_icon()
        self._init_style()
        self._build_ui()
        self._fit_window()
        self.drop = DropTarget(root, self._incoming.append)
        root.after(120, self._poll_queue)

    def _fit_window(self):
        """按内容实际需要的大小开窗，避免底部日志被裁掉。"""
        self.root.update_idletasks()
        width = max(980, self.root.winfo_reqwidth() + 8)
        height = max(780, self.root.winfo_reqheight() + 8)
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        height = min(height, screen_h - 70)
        width = min(width, screen_w - 40)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 24)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    # ---------------- 外观
    def _set_icon(self):
        icon = resource_dir() / "app.ico"
        if icon.exists():
            try:
                self.root.iconbitmap(default=str(icon))
            except Exception:
                pass

    def _init_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", font=(FONT_UI, 10), background=BG, foreground=INK)
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD, relief="flat")
        style.configure("TLabel", background=BG, foreground=INK, font=(FONT_UI, 10))
        style.configure("Card.TLabel", background=CARD, foreground=INK, font=(FONT_UI, 10))
        style.configure("Soft.TLabel", background=BG, foreground=INK_SOFT, font=(FONT_UI, 9))
        style.configure("CardSoft.TLabel", background=CARD, foreground=INK_SOFT, font=(FONT_UI, 9))
        style.configure("Title.TLabel", background=HEADER_BG, foreground=HEADER_FG, font=(FONT_UI, 16, "bold"))
        style.configure("Sub.TLabel", background=HEADER_BG, foreground="#9ca3af", font=(FONT_UI, 9))
        style.configure("TCheckbutton", background=CARD, foreground=INK, font=(FONT_UI, 10))
        style.map("TCheckbutton", background=[("active", CARD)])
        style.configure("TRadiobutton", background=CARD, foreground=INK, font=(FONT_UI, 10))
        style.map("TRadiobutton", background=[("active", CARD)])
        style.configure(
            "Treeview",
            background=CARD, fieldbackground=CARD, foreground=INK,
            rowheight=28, borderwidth=0, font=(FONT_UI, 10),
        )
        style.configure(
            "Treeview.Heading",
            background="#eef1f6", foreground="#374151", font=(FONT_UI, 9, "bold"),
            relief="flat", padding=(6, 6),
        )
        style.map("Treeview.Heading", background=[("active", "#e2e8f0")])
        style.map("Treeview", background=[("selected", "#dbeafe")], foreground=[("selected", INK)])
        style.configure("Accent.TButton", font=(FONT_UI, 10, "bold"))
        style.configure("Horizontal.TProgressbar", troughcolor="#e5e7eb", background=ACCENT, borderwidth=0)

    def _build_ui(self):
        # 顶部标题条
        header = tk.Frame(self.root, bg=HEADER_BG, height=86)
        header.pack(fill="x")
        header.pack_propagate(False)
        left = tk.Frame(header, bg=HEADER_BG)
        left.pack(side="left", padx=22, pady=12)
        tk.Label(left, text=f"{APP_TITLE}", bg=HEADER_BG, fg=HEADER_FG,
                 font=(FONT_UI, 17, "bold")).pack(anchor="w")
        tk.Label(left, text=APP_SUBTITLE, bg=HEADER_BG, fg="#9ca3af",
                 font=(FONT_UI, 9)).pack(anchor="w", pady=(2, 0))
        tk.Label(header, text=f"{APP_VERSION}", bg=HEADER_BG, fg="#4b5563",
                 font=(FONT_UI, 9)).pack(side="right", padx=22)

        body = ttk.Frame(self.root, padding=(18, 14, 18, 12))
        body.pack(fill="both", expand=True)

        # 工具条
        bar = ttk.Frame(body)
        bar.pack(fill="x", pady=(0, 10))
        self.btn_add_file = self._button(bar, "＋ 添加文件", self.pick_files, width=11)
        self.btn_add_dir = self._button(bar, "添加文件夹", self.pick_folder, width=11)
        self.btn_remove = self._button(bar, "移除选中", self.remove_selected, width=10, ghost=True)
        self.btn_clear = self._button(bar, "清空列表", self.clear_all, width=10, ghost=True)
        for b in (self.btn_add_file, self.btn_add_dir, self.btn_remove, self.btn_clear):
            b.pack(side="left", padx=(0, 8))
        self.lbl_drop = ttk.Label(bar, text="可直接拖入 PDF 或文件夹", style="Soft.TLabel")
        self.lbl_drop.pack(side="right", padx=(8, 6))

        # 文件列表卡片
        list_card = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        list_card.pack(fill="both", expand=True)

        columns = ("name", "size", "enc", "status")
        self.tree = ttk.Treeview(list_card, columns=columns, show="headings", selectmode="extended")
        self.tree.heading("name", text="文件")
        self.tree.heading("size", text="大小")
        self.tree.heading("enc", text="加密算法")
        self.tree.heading("status", text="状态")
        self.tree.column("name", width=470, anchor="w")
        self.tree.column("size", width=90, anchor="e", stretch=False)
        self.tree.column("enc", width=130, anchor="center", stretch=False)
        self.tree.column("status", width=200, anchor="w", stretch=False)

        vsb = ttk.Scrollbar(list_card, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(1, 0), pady=1)
        vsb.pack(side="right", fill="y", pady=1, padx=(0, 1))

        self.tree.tag_configure("ok", foreground=OK_GREEN)
        self.tree.tag_configure("fail", foreground=ERR_RED)
        self.tree.tag_configure("skip", foreground=INK_SOFT)
        self.tree.tag_configure("wait", foreground="#334155")
        self.tree.tag_configure("needpwd", foreground=WARN_AMBER)
        self.tree.bind("<Double-1>", self._open_selected)
        self.tree.bind("<Delete>", lambda _e: self.remove_selected())

        # 选项卡片
        opts = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        opts.pack(fill="x", pady=(12, 10))
        inner = tk.Frame(opts, bg=CARD)
        inner.pack(fill="x", padx=14, pady=12)

        self.var_outmode = tk.StringVar(value="same")
        row1 = tk.Frame(inner, bg=CARD)
        row1.pack(fill="x")
        tk.Label(row1, text="输出位置：", bg=CARD, fg=INK, font=(FONT_UI, 10)).pack(side="left")
        ttk.Radiobutton(row1, text="原文件同目录（文件名加“（已解密）”）", variable=self.var_outmode,
                        value="same", command=self._toggle_outdir).pack(side="left", padx=(0, 14))
        ttk.Radiobutton(row1, text="指定目录：", variable=self.var_outmode,
                        value="custom", command=self._toggle_outdir).pack(side="left")
        self.var_outdir = tk.StringVar(value=str(Path.home() / "Desktop" / "PDF已解密"))
        self.ent_outdir = ttk.Entry(row1, textvariable=self.var_outdir, width=42)
        self.ent_outdir.pack(side="left", padx=(4, 6))
        self.btn_browse = self._button(row1, "浏览…", self.pick_outdir, width=7, ghost=True)
        self.btn_browse.pack(side="left")

        row2 = tk.Frame(inner, bg=CARD)
        row2.pack(fill="x", pady=(10, 0))
        self.var_recursive = tk.BooleanVar(value=True)
        self.var_open_after = tk.BooleanVar(value=True)
        ttk.Checkbutton(row2, text="包含子文件夹", variable=self.var_recursive).pack(side="left", padx=(0, 18))
        ttk.Checkbutton(row2, text="完成后打开输出目录", variable=self.var_open_after).pack(side="left", padx=(0, 18))
        tk.Label(row2, text="打开密码（可选）：", bg=CARD, fg=INK, font=(FONT_UI, 10)).pack(side="left", padx=(14, 0))
        self.var_password = tk.StringVar()
        self.ent_password = ttk.Entry(row2, textvariable=self.var_password, width=20, show="●")
        self.ent_password.pack(side="left", padx=(4, 0))

        # 进度与操作
        bottom = ttk.Frame(body)
        bottom.pack(fill="x")
        self.pbar = ttk.Progressbar(bottom, style="Horizontal.TProgressbar", mode="determinate")
        self.pbar.pack(fill="x", pady=(2, 6))
        line = ttk.Frame(bottom)
        line.pack(fill="x")
        self.lbl_status = ttk.Label(line, text="等待添加文件…", style="Soft.TLabel")
        self.lbl_status.pack(side="left")
        self.btn_open_out = self._button(line, "打开输出目录", self.open_output_dir, width=12, ghost=True)
        self.btn_start = tk.Button(
            line, text="开始解密", command=self.start,
            bg=ACCENT, fg="white", activebackground=ACCENT_DARK, activeforeground="white",
            font=(FONT_UI, 11, "bold"), relief="flat", bd=0, cursor="hand2",
            padx=26, pady=8,
        )
        self.btn_start.pack(side="right")

        # 日志
        self.log = tk.Text(body, height=4, bg="#0f172a", fg="#cbd5e1", bd=0,
                           font=(FONT_MONO, 9), padx=10, pady=8, wrap="none")
        self.log.pack(fill="x", pady=(10, 0))
        self.log.configure(state="disabled")
        self._log("就绪。把 PDF 拖进来，点“开始解密”即可。")

        self._toggle_outdir()

    def _button(self, parent, text, command, width=None, ghost=False):
        if ghost:
            return tk.Button(
                parent, text=text, command=command, width=width,
                bg=CARD, fg=INK, activebackground="#eef2f7", activeforeground=INK,
                font=(FONT_UI, 10), relief="solid", bd=1, highlightthickness=0,
                cursor="hand2", padx=10, pady=5, highlightbackground=BORDER,
            )
        return tk.Button(
            parent, text=text, command=command, width=width,
            bg=ACCENT, fg="white", activebackground=ACCENT_DARK, activeforeground="white",
            font=(FONT_UI, 10, "bold"), relief="flat", bd=0,
            cursor="hand2", padx=12, pady=6,
        )

    # ---------------- 小工具
    def _log(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", f"{time.strftime('%H:%M:%S')}  {text}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _toggle_outdir(self):
        custom = self.var_outmode.get() == "custom"
        state = "normal" if custom else "disabled"
        self.ent_outdir.configure(state=state)
        self.btn_browse.configure(state=state)

    def open_output_dir(self):
        target = self.var_outdir.get() if self.var_outmode.get() == "custom" else None
        if not target:
            outs = [it["output"] for it in self.items if it.get("output")]
            target = str(Path(outs[0]).parent) if outs else str(app_dir())
        try:
            os.startfile(str(target))  # noqa: S606
        except Exception as exc:
            messagebox.showwarning(APP_TITLE, f"打不开目录：{target}\n{exc}")

    def _open_selected(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        idx = self.tree.index(sel[0])
        item = self.items[idx]
        target = item.get("output") if item.get("output") else item["path"]
        try:
            os.startfile(str(target))  # noqa: S606
        except Exception:
            pass

    # ---------------- 添加文件
    def pick_files(self):
        files = filedialog.askopenfilenames(
            title="选择 PDF 文件", filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")]
        )
        if files:
            self.add_paths(list(files))

    def pick_folder(self):
        folder = filedialog.askdirectory(title="选择包含 PDF 的文件夹")
        if folder:
            self.add_paths([folder])

    def pick_outdir(self):
        folder = filedialog.askdirectory(title="选择输出目录")
        if folder:
            self.var_outdir.set(folder)

    def add_paths(self, paths):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo(APP_TITLE, "正在解密，请等这一批处理完。")
            return
        pdfs = collect_pdfs(paths, recursive=self.var_recursive.get())
        if not pdfs:
            self._log("没有找到 PDF 文件。")
            return
        exist = {str(it["path"]).lower() for it in self.items}
        added = 0
        for p in pdfs:
            if str(p).lower() in exist:
                continue
            exist.add(str(p).lower())
            self.items.append({
                "path": p, "size": 0, "enc": "…", "status": "待处理", "output": None, "tag": "wait",
            })
            added += 1
        self._refresh_tree()
        self._log(f"添加 {added} 个文件（共 {len(self.items)} 个）。")
        self.lbl_status.configure(text=f"共 {len(self.items)} 个文件，点“开始解密”。")
        threading.Thread(target=self._inspect_all, daemon=True).start()

    def _inspect_all(self):
        for idx, it in enumerate(self.items):
            if it["size"]:
                continue
            info = inspect_pdf(it["path"])
            it["size"] = info.size
            if info.needs_user_password:
                it["enc"] = "需密码"
                it["status"] = "需要打开密码"
                it["tag"] = "needpwd"
            elif info.error:
                it["enc"] = "—"
                it["status"] = info.error
                it["tag"] = "fail"
            elif info.encrypted:
                it["enc"] = info.algorithm or "已加密"
                it["status"] = "待解密"
                it["tag"] = "wait"
            else:
                it["enc"] = "无"
                it["status"] = "未加密，将跳过"
                it["tag"] = "skip"
            self.ui_queue.put(("row", idx))

    def _refresh_tree(self):
        self.tree.delete(*self.tree.get_children())
        for it in self.items:
            self.tree.insert("", "end", values=(
                it["path"].name,
                human_size(it["size"]) if it["size"] else "—",
                it["enc"],
                it["status"],
            ), tags=(it.get("tag", "wait"),))

    def _update_row(self, idx: int):
        children = self.tree.get_children()
        if idx >= len(children):
            return
        it = self.items[idx]
        self.tree.item(children[idx], values=(
            it["path"].name,
            human_size(it["size"]) if it["size"] else "—",
            it["enc"],
            it["status"],
        ), tags=(it.get("tag", "wait"),))

    def remove_selected(self):
        sel = self.tree.selection()
        if not sel or (self.worker and self.worker.is_alive()):
            return
        for i in reversed([self.tree.index(s) for s in sel]):
            del self.items[i]
        self._refresh_tree()
        self.lbl_status.configure(text=f"共 {len(self.items)} 个文件。")

    def clear_all(self):
        if self.worker and self.worker.is_alive():
            return
        self.items.clear()
        self._refresh_tree()
        self.pbar["value"] = 0
        self.lbl_status.configure(text="等待添加文件…")

    # ---------------- 解密
    def start(self):
        if self.worker and self.worker.is_alive():
            return
        pending = [it for it in self.items if it.get("tag") in ("wait", "needpwd") and it["enc"] != "无"]
        pending = [it for it in pending if it.get("tag") != "needpwd" or self.var_password.get()]
        if not pending:
            messagebox.showinfo(APP_TITLE, "没有需要解密的文件。\n（未加密的文件会被自动跳过）")
            return

        outdir = None
        if self.var_outmode.get() == "custom":
            outdir = Path(self.var_outdir.get()).expanduser()
            try:
                outdir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                messagebox.showerror(APP_TITLE, f"无法创建输出目录：\n{outdir}\n{exc}")
                return

        self.counts = {"ok": 0, "skip": sum(1 for it in self.items if it.get("tag") == "skip"), "fail": 0}
        self.pbar["value"] = 0
        self.pbar["maximum"] = len(self.items)
        self.btn_start.configure(state="disabled", text="处理中…")
        password = self.var_password.get()
        self.start_time = time.time()
        self.worker = threading.Thread(
            target=self._run_batch, args=(list(self.items), outdir, password), daemon=True
        )
        self.worker.start()

    def _run_batch(self, items, outdir: Path | None, password: str):
        total = len(items)
        for idx, it in enumerate(items):
            if self.cancel_flag.is_set():
                break
            path = it["path"]
            if it.get("tag") not in ("wait",):
                self.ui_queue.put(("progress", idx + 1, total))
                continue

            dest = None
            if outdir:
                dest = default_output_path(path, outdir)
            res = unlock_pdf(path, dest, password=password)

            if res.ok:
                it.update(status=res.message, enc=res.algorithm or it["enc"],
                          output=str(res.output), tag="ok")
                self.counts["ok"] += 1
            elif res.skipped:
                it.update(status="未加密，已跳过", tag="skip")
                self.counts["skip"] += 1
            else:
                it.update(status=res.message, tag="fail")
                self.counts["fail"] += 1
            self.ui_queue.put(("row", idx))
            self.ui_queue.put(("progress", idx + 1, total))
            self.ui_queue.put(("log", f"{path.name} → {it['status']}"))

        self.ui_queue.put(("done", total))

    def _poll_queue(self):
        while self._incoming:            # 处理拖拽进来的文件
            paths = self._incoming.pop(0)
            try:
                self.add_paths(paths)
            except Exception:
                pass
        try:
            while True:
                msg = self.ui_queue.get_nowait()
                kind = msg[0]
                if kind == "row":
                    self._update_row(msg[1])
                elif kind == "progress":
                    done, total = msg[1], msg[2]
                    self.pbar["value"] = done
                    self.lbl_status.configure(text=f"正在处理 {done}/{total} …")
                elif kind == "log":
                    self._log(msg[1])
                elif kind == "done":
                    self._finish()
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _finish(self):
        self.btn_start.configure(state="normal", text="开始解密")
        c = self.counts
        elapsed = time.time() - self.start_time if self.start_time else 0
        self.lbl_status.configure(
            text=f"完成：成功 {c['ok']}，跳过 {c['skip']}，失败 {c['fail']}，用时 {elapsed:.1f} 秒"
        )
        self._log(f"本批结束：成功 {c['ok']}，跳过 {c['skip']}，失败 {c['fail']}。")
        if c["ok"] and self.var_open_after.get():
            outs = [it["output"] for it in self.items if it.get("output")]
            if outs:
                try:
                    os.startfile(str(Path(outs[0]).parent))  # noqa: S606
                except Exception:
                    pass


# ---------------------------------------------------------------- 命令行入口
def _write_report(lines: list[str], report_path: Path | None) -> None:
    text = "\n".join(lines)
    try:
        print(text)  # 窗口版 exe 没有控制台，stdout 为 None，忽略即可
    except Exception:
        pass
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(text, encoding="utf-8")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=APP_TITLE, add_help=True)
    parser.add_argument("--selftest", action="store_true", help="运行内置自检")
    parser.add_argument("--report", default=None, help="把结果写入文本文件")
    parser.add_argument("--quiet", action="store_true", help="不弹窗")
    parser.add_argument("--unlock", nargs="+", metavar="PDF", help="命令行批量解密（文件或文件夹）")
    parser.add_argument("--out", default=None, help="命令行模式的输出目录")
    parser.add_argument("--password", default="", help="打开密码（可选）")
    parser.add_argument("--repair", action="store_true", help="检查并修复 VC++ 运行库")
    args, _unknown = parser.parse_known_args(argv)

    if args.repair:
        ok, detail = repair_runtime()
        lines = [f"{APP_TITLE} 运行库自检", "-" * 40,
                 f"当前状态：{'正常' if RUNTIME_OK else '异常'}（{RUNTIME_MSG}）",
                 f"修复结果：{'成功' if ok else '失败'}（{detail}）"]
        _write_report(lines, Path(args.report) if args.report else None)
        if not args.quiet:
            (messagebox.showinfo if ok else messagebox.showerror)(APP_TITLE, "\n".join(lines))
        return 0 if ok else 1

    if CORE_IMPORT_ERROR is not None:
        detail = (
            f"{RUNTIME_MSG}\n\n底层错误：{CORE_IMPORT_ERROR}"
            if not RUNTIME_OK
            else f"PDF 引擎加载失败：{CORE_IMPORT_ERROR}"
        )
        lines = [f"{APP_TITLE} 无法启动", "-" * 40, detail]
        _write_report(lines, Path(args.report) if args.report else None)
        if not args.quiet:
            _popup_error(lines)
        return 2

    if args.selftest:
        from selftest import run_selftest

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = run_selftest(cleanup=True)
        lines = buf.getvalue().rstrip().splitlines()
        _write_report(lines, Path(args.report) if args.report else None)
        if not args.quiet and code != 0:
            _popup_error(lines[-8:])
        return code

    if args.unlock:
        files = collect_pdfs(args.unlock, recursive=True)
        outdir = Path(args.out).expanduser() if args.out else None
        lines = [f"{APP_TITLE} 命令行模式：共 {len(files)} 个 PDF", "-" * 60]
        failed = 0
        for src in files:
            dest = default_output_path(src, outdir) if outdir else None
            res = unlock_pdf(src, dest, password=args.password)
            if res.ok:
                lines.append(f"[成功] {src.name} → {res.output.name}  {res.message}")
            elif res.skipped:
                lines.append(f"[跳过] {src.name}  {res.message}")
            else:
                failed += 1
                lines.append(f"[失败] {src.name}  {res.message}")
        lines.append("-" * 60)
        lines.append(f"成功 {len(files) - failed}，失败 {failed}")
        _write_report(lines, Path(args.report) if args.report else None)
        if not args.quiet:
            _popup_info(lines[-12:])
        return 0 if failed == 0 else 1

    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


def _popup_error(lines: list[str]) -> None:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(APP_TITLE, "\n".join(lines))
    root.destroy()


def _popup_info(lines: list[str]) -> None:
    root = tk.Tk()
    root.withdraw()
    messagebox.showinfo(APP_TITLE, "\n".join(lines))
    root.destroy()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
