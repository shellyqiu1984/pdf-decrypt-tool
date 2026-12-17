# -*- coding: utf-8 -*-
"""运行库自检 / 自修复。

程序依赖 Microsoft Visual C++ 运行库（MSVCP140.dll、VCRUNTIME140.dll 等）。
打包时这些 DLL 已经随程序一起分发，正常情况下用户什么都不用做。

但在某些电脑上（缺 VC++ 运行库、系统策略拦截解压、DLL 版本过旧），
启动时会报「计算机中丢失 MSVCP140.dll」。本模块负责：

  1. 启动时探测 msvcp140.dll 能否加载；
  2. 加载不到时，依次尝试 程序目录 / runtime 子目录 / 内置目录；
  3. 仍失败则把内置的运行库复制到 exe 同级目录（真正的「自我修复」）；
  4. 返回结论，供界面提示用户。

所有操作都在程序自己的目录里完成，不写系统目录、不需要管理员权限。
"""

from __future__ import annotations

import ctypes
import os
import shutil
import sys
from pathlib import Path

# PDF 引擎（qpdf）需要的 VC++ 运行库
VC_DLLS = (
    "msvcp140.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "concrt140.dll",
)
PROBE_DLL = "msvcp140.dll"


def exe_dir() -> Path:
    """exe 所在目录（源码运行时为脚本目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def bundle_dir() -> Path:
    """PyInstaller 的运行期内置目录（onedir 为 _internal，onefile 为 _MEIxxxx）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", exe_dir()))
    return Path(__file__).resolve().parent


def _probe() -> bool:
    try:
        ctypes.WinDLL(PROBE_DLL)
        return True
    except OSError:
        return False
    except Exception:
        return False


def _enable_dir(path: Path) -> None:
    try:
        os.add_dll_directory(str(path))
    except Exception:
        pass
    os.environ["PATH"] = str(path) + os.pathsep + os.environ.get("PATH", "")


def _candidate_dirs() -> list[Path]:
    dirs = [
        exe_dir(),
        exe_dir() / "runtime",
        bundle_dir(),
        bundle_dir() / "_internal",
    ]
    unique: list[Path] = []
    seen = set()
    for d in dirs:
        key = str(d).lower()
        if key not in seen and d.is_dir():
            seen.add(key)
            unique.append(d)
    return unique


def repair(log_path: Path | None = None) -> tuple[bool, str]:
    """把内置运行库复制到 exe 同级目录，然后重试加载。"""
    target = exe_dir()
    copied: list[str] = []
    for name in VC_DLLS:
        dst = target / name
        if dst.exists():
            continue
        for src_dir in (bundle_dir(), bundle_dir() / "_internal", target / "runtime"):
            src = src_dir / name
            if src.is_file():
                try:
                    shutil.copy2(src, dst)
                    copied.append(name)
                except OSError:
                    pass
                break
    _enable_dir(target)
    ok = _probe()
    detail = f"已复制 {', '.join(copied)}" if copied else "未找到可复制的运行库文件"
    _write_log(log_path, f"[repair] {detail} -> {'成功' if ok else '仍然失败'}")
    return ok, detail


def ensure_runtime(log_path: Path | None = None) -> tuple[bool, str]:
    """返回 (是否可用, 说明)。必要时自动修复。"""
    if not sys.platform.startswith("win"):
        return True, "非 Windows 平台，跳过运行库检查"

    if _probe():
        return True, "运行库正常"

    for d in _candidate_dirs():
        if (d / PROBE_DLL).is_file():
            _enable_dir(d)
            if _probe():
                _write_log(log_path, f"[runtime] 从 {d} 加载运行库成功")
                return True, f"已从 {d.name} 目录加载运行库"

    ok, detail = repair(log_path)
    if ok:
        return True, f"已自动修复运行库（{detail}）"

    _write_log(log_path, "[runtime] 运行库缺失且自动修复失败")
    return False, (
        "缺少 Microsoft Visual C++ 运行库（MSVCP140.dll）。\n\n"
        "自动修复没有成功，请任选一种方式：\n"
        "1. 安装「Microsoft Visual C++ 2015-2022 可再发行组件（x64）」；\n"
        "2. 把程序压缩包里的 msvcp140.dll、vcruntime140.dll、"
        "vcruntime140_1.dll、concrt140.dll 复制到本程序所在文件夹后重新打开。"
    )


def _write_log(log_path: Path | None, line: str) -> None:
    try:
        target = log_path or (exe_dir() / "运行库自检.log")
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    ok, message = ensure_runtime()
    print(("OK  " if ok else "FAIL") + " " + message)
    raise SystemExit(0 if ok else 1)
