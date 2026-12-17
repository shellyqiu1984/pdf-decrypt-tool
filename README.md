# PDF 解密工具

去掉 PDF 的**权限密码**（能打开、但禁止复制 / 打印 / 编辑），让「信用中国」等网站下载的报告可以正常转图片、复制、打印。

- 全程本机处理，不上传文件、不联网
- Windows 桌面程序：拖入 PDF 或文件夹，点一下按钮即可
- 支持 RC4 40/128 位、AES-128、AES-256（R5/R6）
- 保存后自动复核：输出无加密 + 页数一致，不通过直接报错
- 自带 VC++ 运行库，缺失时自动修复（MSVCP140.dll 等）

## 快速使用

1. 到 [Releases](../../releases) 下载 `PDF解密工具_v1.0.zip`；
2. 解压到任意文件夹，双击 `PDF解密工具.exe`；
3. 把 PDF（或文件夹）拖进窗口，点「开始解密」；
4. 原文件旁生成 `原名（已解密）.pdf`。

需要「打开密码」的 PDF（一打开就要输口令），在界面「打开密码」框里填入口令即可；不知道口令则无法处理。

> 解密会重写文件结构，原有电子签章会失效。请保留原件，只用解密副本去转图或排版。

## 命令行

```bat
PDF解密工具.exe --unlock "D:\标书\信用报告.pdf" --quiet
PDF解密工具.exe --unlock "D:\标书\2026-11" --out "D:\标书\已解密" --quiet
PDF解密工具.exe --unlock "D:\a.pdf" --password 123456 --quiet
PDF解密工具.exe --selftest --report "%TEMP%\自检.txt" --quiet
PDF解密工具.exe --repair --report "%TEMP%\修复.txt" --quiet
```

## 开发

```powershell
# 1. 安装依赖到 libs\（不依赖 pip）
powershell -ExecutionPolicy Bypass -File tools\fetch_libs.ps1
# 2. 打包（会先跑自检，再出 dist\PDF解密工具_v1.0.zip）
powershell -ExecutionPolicy Bypass -File build.ps1
```

技术栈：Python 3.12 + tkinter + pikepdf（qpdf 引擎）+ PyInstaller（onedir）。

## 目录

```
PDF解密工具/
├─ src/
│  ├─ pdf_unlocker.pyw     图形界面 + 命令行入口
│  ├─ pdf_unlock_core.py   解密核心（pikepdf）
│  ├─ bootstrap.py         VC++ 运行库自检/自修复
│  ├─ selftest.py          23 项内置自检
│  └─ app.ico              程序图标
├─ tools/
│  ├─ fetch_libs.ps1       下载依赖
│  ├─ make_icon.py         生成图标
│  ├─ ui_smoke.py          界面冒烟测试
│  └─ verify_deliverable.py 打包产物验证
├─ build.ps1               构建脚本
└─ 使用说明.md
```

## 许可

本程序仅供处理自己有权处理的文件。请遵守相关法律法规。
