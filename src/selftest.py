# -*- coding: utf-8 -*-
"""自检：现场造出各种加密方式的 PDF，再用解密核心处理，逐项核对结果。

打包后的 exe 也支持 `PDF解密工具.exe --selftest` 运行本自检，
用来确认在目标电脑上引擎工作正常（不需要联网、不需要外部 PDF）。
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

import pikepdf

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pdf_unlock_core import inspect_pdf, unlock_pdf  # noqa: E402


def _usable_dir(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
        return True
    except OSError:
        return False


def default_workdir() -> Path:
    """挑一个可写目录放自检样本（exe 同级优先，其次系统临时目录）。"""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "自检临时")
    else:
        candidates.append(Path(__file__).resolve().parent.parent / ".tmp" / "selftest")
    candidates.append(Path(tempfile.gettempdir()) / "PDF解密工具-自检")
    for path in candidates:
        if _usable_dir(path):
            return path
    return Path(tempfile.mkdtemp(prefix="pdftool-"))


def _make_base_pdf(path: Path, pages: int = 2) -> None:
    """造一个带文字、书签、元数据的普通 PDF。"""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/Type1"),
            BaseFont=pikepdf.Name("/Helvetica"),
        )
    )
    for i in range(1, pages + 1):
        page = pdf.add_blank_page(page_size=(595, 842))
        content = f"BT /F1 28 Tf 72 720 Td (Credit China Report - page {i}) Tj ET".encode()
        page.Contents = pdf.make_stream(content)
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))

    with pdf.open_outline() as outline:
        item = pikepdf.OutlineItem("第一页", 0)
        item.children = [pikepdf.OutlineItem("第二页", 1)]
        outline.root.append(item)

    pdf.docinfo["/Title"] = "信用中国报告（测试用）"
    pdf.docinfo["/Author"] = "自检"
    pdf.save(path)


def _permisssions() -> pikepdf.Permissions:
    return pikepdf.Permissions(
        accessibility=True,
        extract=False,
        modify_annotation=False,
        modify_assembly=False,
        modify_form=False,
        modify_other=False,
        print_lowres=False,
        print_highres=False,
    )


def _encrypt(src: Path, dest: Path, revision: int, user: str = "") -> None:
    with pikepdf.open(src) as pdf:
        pdf.save(
            dest,
            encryption=pikepdf.Encryption(
                owner="owner-secret",
                user=user,
                R=revision,
                allow=_permisssions(),
                metadata=revision >= 4,
                aes=revision >= 4,
            ),
        )


def _text_of(path: Path) -> bytes:
    with pikepdf.open(path) as pdf:
        page = pdf.pages[0]
        return bytes(page.Contents.read_bytes())


def run_selftest(workdir: Path | None = None, cleanup: bool = False) -> int:
    temp_used = workdir is None
    workdir = Path(workdir) if workdir else default_workdir()
    workdir.mkdir(parents=True, exist_ok=True)
    base = workdir / "base.pdf"
    _make_base_pdf(base)

    cases = [
        ("RC4-128（V2/R3）", base, 3, ""),
        ("AES-128（V4/R4）", base, 4, ""),
        ("AES-256（V5/R6）", base, 6, ""),
        ("打开密码 + AES-256", base, 6, "user-secret"),
    ]

    checks: list[tuple[str, bool, str]] = []

    for label, source, revision, user in cases:
        enc = workdir / f"enc-{revision}-{'user' if user else 'empty'}.pdf"
        _encrypt(source, enc, revision, user)

        info = inspect_pdf(enc)
        checks.append((f"{label}：识别为加密", info.encrypted, info.algorithm or "未识别"))

        if user:
            bad = unlock_pdf(enc, workdir / "no-password.pdf")
            checks.append((f"{label}：空口令应被拒绝", not bad.ok, bad.message))
            res = unlock_pdf(enc, workdir / "with-password.pdf", password=user)
        else:
            res = unlock_pdf(enc, workdir / "unlocked.pdf")

        checks.append((f"{label}：解密成功", res.ok, res.message))
        if res.ok and res.output and res.output.exists():
            chk = inspect_pdf(res.output)
            checks.append((f"{label}：输出无加密", not chk.encrypted, chk.algorithm or "无加密"))
            checks.append((f"{label}：页数保留", chk.pages == 2, f"{chk.pages} 页"))
            same = _text_of(res.output) == _text_of(source)
            checks.append((f"{label}：正文内容完整", same, "字节一致" if same else "内容不一致"))

    plain = unlock_pdf(base, workdir / "plain-out.pdf")
    checks.append(("未加密文件：跳过", plain.skipped, plain.message))

    broken = workdir / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4 this is not a real pdf")
    bad = unlock_pdf(broken, workdir / "broken-out.pdf")
    checks.append(("损坏文件：报错不崩溃", not bad.ok, bad.message))

    print("=" * 62)
    print(" PDF 解密工具 · 自检")
    print("=" * 62)
    passed = 0
    for name, ok, detail in checks:
        mark = "PASS" if ok else "FAIL"
        print(f" [{mark}] {name}  {detail}")
        passed += 1 if ok else 0
    print("-" * 62)
    print(f" 结果：{passed}/{len(checks)} 项通过   工作目录：{workdir}")
    code = 0 if passed == len(checks) else 1
    if cleanup and temp_used:
        shutil.rmtree(workdir, ignore_errors=True)
    return code


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    raise SystemExit(run_selftest(target, cleanup=target is None))
