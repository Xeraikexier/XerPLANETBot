"""每日市场成图渲染：本地 Pillow 合成，不走 t2i。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

CANVAS_W, CANVAS_H = 1440, 1080
MARGIN = 48
GAP = 24
WINDOW_W, WINDOW_H = 660, 371
BG = "#E2DAC7"
FG = "#5A4632"
CARD = "#F4EDDF"
LINE = "#C9B99A"
FONT_DIR = Path(__file__).resolve().parent.parent / "Fonts"


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = ["汉仪元隆黑-90.ttf"] if bold else ["汉仪元隆黑-75.ttf", "2.ttf"]
    for name in candidates:
        path = FONT_DIR / name
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wide_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """副标题用字库更全的微软雅黑，缺失时回退到汉仪元隆黑。"""

    for path in (
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
    ):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return _font(size)


def _fit(image: Image.Image, width: int, height: int) -> Image.Image:
    """等比缩放后居中放到卡片里，不裁剪原图。"""

    ratio = min(width / image.width, height / image.height)
    size = (max(1, int(image.width * ratio)), max(1, int(image.height * ratio)))
    resized = image.resize(size, Image.Resampling.LANCZOS)
    card = Image.new("RGB", (width, height), CARD)
    card.paste(resized, ((width - size[0]) // 2, (height - size[1]) // 2))
    return card


def compose(
    images: list[Path],
    nickname: str,
    code: str,
    content: str,
    date_text: str,
    output: Path,
) -> Path:
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), BG)
    draw = ImageDraw.Draw(canvas)

    title_font = _font(58, True)
    sub_font = _wide_font(32)
    date_font = _font(26)
    tag_font = _font(24)

    draw.text((MARGIN, 42), "每日市场", font=title_font, fill=FG)
    subtitle = f"{nickname} · {code}"
    if content:
        subtitle += f" · {content}"
    draw.text((MARGIN + 4, 120), subtitle, font=sub_font, fill=FG)

    badge = f"{date_text}"
    badge_w = 132
    draw.rounded_rectangle(
        (CANVAS_W - MARGIN - badge_w, 46, CANVAS_W - MARGIN, 98),
        radius=16,
        fill=FG,
    )
    draw.text(
        (CANVAS_W - MARGIN - badge_w / 2, 72),
        badge,
        font=date_font,
        fill=BG,
        anchor="mm",
    )

    positions = [
        (MARGIN, 196),
        (MARGIN + WINDOW_W + GAP, 196),
        (MARGIN, 196 + WINDOW_H + GAP),
        (MARGIN + WINDOW_W + GAP, 196 + WINDOW_H + GAP),
    ]
    for index, slot in enumerate(positions):
        draw.rectangle(
            (slot[0] - 2, slot[1] - 2, slot[0] + WINDOW_W + 2, slot[1] + WINDOW_H + 2),
            outline=LINE,
            width=2,
        )
        if index >= len(images):
            continue
        with Image.open(images[index]) as raw:
            card = _fit(raw.convert("RGB"), WINDOW_W, WINDOW_H)
        canvas.paste(card, slot)
        if len(images) > 1:
            label = str(index + 1)
            draw.rounded_rectangle(
                (slot[0] + 10, slot[1] + 10, slot[0] + 46, slot[1] + 44),
                radius=8,
                fill=FG,
            )
            draw.text(
                (slot[0] + 28, slot[1] + 27),
                label,
                font=tag_font,
                fill=BG,
                anchor="mm",
            )

    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, "JPEG", quality=82, optimize=True)
    return output
