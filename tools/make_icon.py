# -*- coding: utf-8 -*-
"""生成程序图标 app.ico（白底页面 + 蓝色挂锁），不依赖外部素材。"""

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024  # 先大图再缩小，边缘更干净


def rounded(draw, box, radius, fill):
    draw.rounded_rectangle(box, radius=radius, fill=fill)


def main() -> None:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # 底：蓝色圆角方块
    rounded(d, (40, 40, SIZE - 40, SIZE - 40), int(SIZE * 0.18), (37, 99, 235, 255))

    # 纸张
    paper = (232, 248, SIZE - 232, SIZE - 200)
    d.rounded_rectangle(paper, radius=int(SIZE * 0.03), fill=(255, 255, 255, 255))
    # 折角
    fold = int(SIZE * 0.16)
    x2, y1 = paper[2], paper[1]
    d.polygon(
        [(x2 - fold, y1), (x2, y1 + fold), (x2 - fold, y1 + fold)],
        fill=(203, 213, 225, 255),
    )
    # 文字横线
    line_color = (148, 163, 184, 255)
    for i, w in enumerate((0.52, 0.58, 0.4)):
        y = int(SIZE * 0.30) + i * int(SIZE * 0.055)
        d.rounded_rectangle(
            (paper[0] + 60, y, paper[0] + 60 + int((paper[2] - paper[0] - 120) * w), y + 26),
            radius=13, fill=line_color,
        )

    # 挂锁
    cx = SIZE // 2 + 60
    body = (cx - 160, SIZE - 470, cx + 160, SIZE - 210)
    d.rounded_rectangle(body, radius=46, fill=(250, 204, 21, 255))
    # 锁梁
    d.arc((cx - 105, body[1] - 150, cx + 105, body[1] + 80), start=180, end=360,
          fill=(250, 204, 21, 255), width=46)
    d.rectangle((cx - 105, body[1] - 40, cx - 59, body[1] + 20), fill=(250, 204, 21, 255))
    d.rectangle((cx + 59, body[1] - 40, cx + 105, body[1] + 20), fill=(250, 204, 21, 255))
    # 钥匙孔
    d.ellipse((cx - 34, body[1] + 70, cx + 34, body[1] + 138), fill=(120, 53, 15, 255))
    d.polygon([(cx - 16, body[1] + 120), (cx + 16, body[1] + 120),
               (cx + 24, body[1] + 200), (cx - 24, body[1] + 200)], fill=(120, 53, 15, 255))

    out = Path(__file__).resolve().parent.parent / "src" / "app.ico"
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    img.resize((256, 256), Image.LANCZOS).save(out, format="ICO", sizes=sizes)
    print(f"图标已生成：{out}")


if __name__ == "__main__":
    main()
