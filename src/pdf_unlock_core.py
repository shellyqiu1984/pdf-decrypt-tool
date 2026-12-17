# -*- coding: utf-8 -*-
"""PDF 解密核心。

用途：去除 PDF 的「权限密码」（能打开、但禁止复制/打印/编辑/转图的那种），
也可以在知道口令时处理「打开密码」。

实现：pikepdf（内置 qpdf 引擎）完整解析并重写文件，
把所有流和字符串解密后用不加密方式重新保存，页面、书签、表单、附件都保留。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import pikepdf
from pikepdf import PasswordError, PdfError

# 输出文件名后缀
OUT_SUFFIX = "（已解密）"

# (V, R) -> 算法名称；V=4 时再看 /CF 里的 /CFM
_ALG_BY_VR = {
    (1, 2): "RC4 40 位",
    (2, 3): "RC4 128 位",
    (4, 4): "AES-128",
    (5, 5): "AES-256 (R5)",
    (5, 6): "AES-256 (R6)",
    (6, 6): "AES-256 (R6)",
}


@dataclass
class PdfInfo:
    """单个 PDF 的基本信息。"""

    path: Path
    encrypted: bool = False
    pages: int = 0
    size: int = 0
    algorithm: str = ""
    needs_user_password: bool = False
    error: str = ""

    @property
    def name(self) -> str:
        return self.path.name


@dataclass
class UnlockResult:
    """单个文件的解密结果。"""

    path: Path
    ok: bool = False
    skipped: bool = False
    output: Path | None = None
    message: str = ""
    pages: int = 0
    algorithm: str = ""


def _read_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except Exception:
        return default


def describe_encryption(pdf) -> str:
    """返回可读的加密算法描述，读不到就返回空串。"""
    try:
        enc = pdf.trailer.get("/Encrypt")
        if enc is None:
            return ""
        v = _read_int(enc.get("/V"))
        r = _read_int(enc.get("/R"))
        if v == 4:
            cf = enc.get("/CF")
            stream_filter = str(enc.get("/StmF", ""))
            cfm = ""
            try:
                if cf is not None and stream_filter in cf:
                    cfm = str(cf[stream_filter].get("/CFM", ""))
            except Exception:
                cfm = ""
            if "AESV2" in cfm:
                return "AES-128"
            if "V2" in cfm:
                return "RC4 128 位"
            return f"V4/R{r}"
        return _ALG_BY_VR.get((v, r), f"V{v}/R{r}" if v or r else "")
    except Exception:
        return ""


def inspect_pdf(path: str | os.PathLike, password: str = "" ) -> PdfInfo:
    """检查文件是否加密、页数、加密算法；不会修改文件。"""
    p = Path(path)
    info = PdfInfo(path=p)
    try:
        info.size = p.stat().st_size
    except OSError as exc:
        info.error = f"无法读取文件：{exc}"
        return info

    try:
        with pikepdf.open(p) as pdf:
            info.pages = len(pdf.pages)
            info.encrypted = bool(pdf.is_encrypted)
            if info.encrypted:
                info.algorithm = describe_encryption(pdf)
    except PasswordError:
        info.encrypted = True
        info.needs_user_password = True
        info.error = "需要打开密码"
    except PdfError as exc:
        info.error = f"PDF 解析失败：{exc}"
    except Exception as exc:  # 权限、损坏、占位等
        info.error = f"读取失败：{exc}"
    return info


def default_output_path(src: str | os.PathLike, out_dir: str | os.PathLike | None = None) -> Path:
    """生成默认输出路径；重名时自动加 (1)、(2)。"""
    src = Path(src)
    folder = Path(out_dir) if out_dir else src.parent
    stem = f"{src.stem}{OUT_SUFFIX}"
    candidate = folder / f"{stem}.pdf"
    index = 1
    while candidate.exists():
        candidate = folder / f"{stem}({index}).pdf"
        index += 1
    return candidate


def unlock_pdf(
    src: str | os.PathLike,
    dest: str | os.PathLike | None = None,
    password: str = "",
) -> UnlockResult:
    """解密单个 PDF 并保存到 dest（默认原目录加「（已解密）」后缀）。"""
    src = Path(src)
    result = UnlockResult(path=src)

    if not src.is_file():
        result.message = "文件不存在"
        return result

    out = Path(dest) if dest else default_output_path(src)

    try:
        with pikepdf.open(src, password=password) as pdf:
            if not pdf.is_encrypted:
                result.skipped = True
                result.message = "未加密，无需处理"
                result.pages = len(pdf.pages)
                return result

            result.algorithm = describe_encryption(pdf)
            result.pages = len(pdf.pages)

            # 去掉加密字典后保存；qpdf 会把所有对象解密重写
            try:
                pdf.remove_encryption()
            except AttributeError:  # 老版本 pikepdf 没有该方法
                pass

            out.parent.mkdir(parents=True, exist_ok=True)
            pdf.save(out, min_version=pdf.pdf_version)

        # 复核：确认输出确实不带加密、页数一致
        with pikepdf.open(out) as check:
            if check.is_encrypted:
                raise RuntimeError("输出文件仍带加密")
            pages = len(check.pages)
            if result.pages and pages != result.pages:
                raise RuntimeError(f"页数不一致（{result.pages} → {pages}）")

        result.ok = True
        result.output = out
        result.message = f"已解密（{result.algorithm or '未知算法'}，{pages} 页）"
        return result

    except PasswordError:
        # 保留已生成的部分文件没有意义：清理
        _safe_remove(out)
        result.message = "需要打开密码，请输入正确口令后重试"
        return result
    except PdfError as exc:
        _safe_remove(out)
        result.message = f"PDF 解析失败：{exc}"
        return result
    except Exception as exc:
        _safe_remove(out)
        result.message = f"处理失败：{exc}"
        return result


def _safe_remove(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def collect_pdfs(paths, recursive: bool = True) -> list[Path]:
    """把文件/文件夹混合列表展开成 PDF 文件列表（去重、保序）。"""
    found: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        key = str(p).lower()
        if key not in seen and p.suffix.lower() == ".pdf":
            seen.add(key)
            found.append(p)

    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            it = p.rglob("*") if recursive else p.glob("*")
            for child in sorted(it):
                if child.is_file():
                    add(child)
        elif p.is_file():
            add(p)
    return found
