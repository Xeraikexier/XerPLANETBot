"""格连/图鉴卡片预览图渲染（5 格固定、元隆黑字体、序号在上、缩略图在下）。"""

from __future__ import annotations

import glob
import hashlib
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

FONT_DIR = Path(r"C:\Windows\Fonts")
BG = (250, 246, 236)
TILE = (255, 252, 245)
INK = (48, 44, 36)
MUTED = (120, 110, 92)
ACCENT = (176, 138, 72)
BORDER = (224, 216, 198)
PH = (240, 234, 220)

COLS = 5
TILE_W = 300
THUMB_BOX = 250
TOP_PAD = 18
TEXT_THUMB_GAP = 18
BOTTOM_PAD = 18
GAP = 16
PAD = 28
HEADER = 118


def _find_font(weight: int, fallback: list[str]) -> Path | None:
    patterns = [f"*元隆*{weight}.ttf", f"*元隆*{weight}*.ttf", f"*{weight}.ttf"]
    for pattern in patterns:
        for path in glob.glob(str(FONT_DIR / pattern)):
            p = Path(path)
            if "元隆" in p.name or p.name.startswith("hyylh"):
                return p
    for item in fallback:
        p = Path(item)
        if p.exists():
            return p
    return None


class CardRenderer:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    @property
    def out_dir(self) -> Path:
        path = self.plugin.data_dir / "generated" / "grilen"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _font(self, weight: int, size: int) -> ImageFont.FreeTypeFont:
        path = _find_font(weight, [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"])
        try:
            if path:
                return ImageFont.truetype(str(path), size)
        except Exception:
            pass
        return ImageFont.load_default()

    @staticmethod
    def _center_text(draw, box, text, font, fill):
        x0, y0, x1, y1 = box
        l, t, r, b = draw.textbbox((0, 0), text, font=font)
        draw.text(
            (x0 + (x1 - x0 - (r - l)) / 2 - l, y0 + (y1 - y0 - (b - t)) / 2 - t),
            text,
            font=font,
            fill=fill,
        )

    def render(self, title: str, cards: list[dict[str, Any]], rows: int | None = None) -> Path:
        cols = COLS
        if rows is None:
            rows = max(1, min(4, (len(cards) + cols - 1) // cols))
        capacity = cols * rows
        slots = list(cards[:capacity]) + [None] * max(0, capacity - len(cards))
        probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        f_title = self._font(90, 52)
        f_num = self._font(90, 34)
        f_name = self._font(75, 28)
        nl, nt, nr, nb = probe.textbbox((0, 0), "8", font=f_num)
        row_h = (nb - nt) + 6
        tile_h = TOP_PAD + row_h + TEXT_THUMB_GAP + THUMB_BOX + BOTTOM_PAD
        width = PAD * 2 + COLS * TILE_W + (COLS - 1) * GAP
        height = HEADER + rows * (tile_h + GAP) + PAD
        img = Image.new("RGB", (width, height), BG)
        draw = ImageDraw.Draw(img)

        draw.text((PAD, 22), title, font=f_title, fill=INK)
        draw.line([PAD, 96, width - PAD, 96], fill=BORDER, width=2)

        for index, card in enumerate(slots):
            col = index % cols
            row = index // cols
            x = PAD + col * (TILE_W + GAP)
            y = HEADER + row * (tile_h + GAP)
            draw.rounded_rectangle([x, y, x + TILE_W, y + tile_h], radius=18, fill=TILE, outline=BORDER, width=2)
            if card is None:
                self._center_text(draw, (x, y, x + TILE_W, y + tile_h), "空位", f_name, MUTED)
                continue
            # 序号与项目名作为一个整体水平居中，序号在项目名左侧
            name = str(card.get("name") or "")
            l, t, r, b = draw.textbbox((0, 0), name, font=f_name)
            name_w, name_h = r - l, b - t
            nl, nt, nr, nb = draw.textbbox((0, 0), "8", font=f_num)
            num_h, num_w = nb - nt, nr - nl
            badge_h = num_h + 6
            badge_w = max(badge_h, num_w + 12)
            gap = 10
            total_w = badge_w + gap + name_w
            gx = x + (TILE_W - total_w) // 2
            top = y + TOP_PAD
            draw.rounded_rectangle([gx, top, gx + badge_w, top + badge_h], radius=10, fill=ACCENT)
            self._center_text(
                draw,
                (gx, top, gx + badge_w, top + badge_h),
                str(card.get("no", index + 1)),
                f_num,
                (255, 255, 255),
            )
            draw.text(
                (gx + badge_w + gap - l, top + (badge_h - name_h) / 2 - t),
                name,
                font=f_name,
                fill=INK,
            )
            # 250x250 缩略图背景放在下半区，和文字间距与距上边框一致
            bx, by = x + (TILE_W - THUMB_BOX) // 2, top + badge_h + TEXT_THUMB_GAP
            draw.rounded_rectangle([bx, by, bx + 250, by + 250], radius=16, fill=PH)
            thumb = card.get("thumb")
            if thumb:
                try:
                    with Image.open(thumb) as raw:
                        image = raw.convert("RGBA")
                        image.thumbnail((200, 200))
                        img.paste(
                            image,
                            (bx + (250 - image.width) // 2, by + (250 - image.height) // 2),
                            image,
                        )
                except Exception:
                    pass
        return self._save(img)

    def _save(self, img: Image.Image) -> Path:
        key = hashlib.sha1(f"{time.time_ns()}".encode()).hexdigest()[:12]
        path = self.out_dir / f"card-{key}.png"
        img.save(path, optimize=True)
        cutoff = time.time() - 86400
        for old in self.out_dir.glob("card-*.png"):
            try:
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            except Exception:
                pass
        return path
