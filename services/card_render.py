"""格连/图鉴卡片预览图渲染。"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
]

BG = (250, 246, 236)
TILE = (255, 252, 245)
INK = (48, 44, 36)
MUTED = (120, 110, 92)
ACCENT = (176, 138, 72)
BORDER = (224, 216, 198)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


class CardRenderer:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin

    @property
    def out_dir(self) -> Path:
        path = self.plugin.data_dir / "generated" / "grilen"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def render(
        self,
        title: str,
        cards: list[dict[str, Any]],
        cols: int = 5,
        tile_w: int = 230,
        tile_h: int = 220,
        thumb: int = 150,
    ) -> Path:
        """cards: [{no, name, thumb(Path|None)}] → PNG 路径。"""

        if not cards:
            cols = 1
            rows = 1
        else:
            cols = max(1, min(cols, len(cards)))
            rows = (len(cards) + cols - 1) // cols
        pad = 24
        head = 76
        width = pad * 2 + cols * tile_w + (cols - 1) * 12
        height = head + rows * (tile_h + 12) + pad
        img = Image.new("RGB", (width, height), BG)
        draw = ImageDraw.Draw(img)
        title_font = _font(40)
        name_font = _font(22)
        num_font = _font(24)
        draw.text((pad, 18), title, font=title_font, fill=INK)
        draw.line([pad, head - 14, width - pad, head - 14], fill=BORDER, width=2)

        for index, card in enumerate(cards):
            col = index % cols
            row = index // cols
            x = pad + col * (tile_w + 12)
            y = head + row * (tile_h + 12)
            draw.rounded_rectangle(
                [x, y, x + tile_w, y + tile_h],
                radius=14,
                fill=TILE,
                outline=BORDER,
                width=2,
            )
            no = card.get("no")
            if no is not None:
                badge = f"{no}"
                draw.rounded_rectangle(
                    [x + 8, y + 8, x + 46, y + 40], radius=10, fill=ACCENT
                )
                draw.text((x + 16, y + 10), badge, font=num_font, fill=(255, 255, 255))
            thumb_path = card.get("thumb")
            box_x = x + (tile_w - thumb) // 2
            box_y = y + 14
            if thumb_path:
                try:
                    with Image.open(thumb_path) as raw:
                        image = raw.convert("RGBA")
                        image.thumbnail((thumb, thumb))
                        img.paste(
                            image,
                            (box_x + (thumb - image.width) // 2, box_y + (thumb - image.height) // 2),
                            image,
                        )
                except Exception:
                    pass
            if not thumb_path or not Path(thumb_path).exists():
                draw.rounded_rectangle(
                    [box_x, box_y, box_x + thumb, box_y + thumb],
                    radius=12,
                    outline=BORDER,
                    width=2,
                )
                draw.text((box_x + 36, box_y + 56), "无图", font=name_font, fill=MUTED)
            name = str(card.get("name") or "")
            self._draw_name(draw, name, x + 10, y + 14 + thumb, tile_w - 20, name_font)
        return self._save(img)

    @staticmethod
    def _draw_name(draw, name, x, y, max_w, font):
        lines = []
        text = ""
        for ch in name:
            if draw.textlength(text + ch, font=font) > max_w:
                lines.append(text)
                text = ch
                if len(lines) == 2:
                    break
            else:
                text += ch
        if text and len(lines) < 2:
            lines.append(text)
        if lines and len(lines) == 2 and len("".join(lines)) < len(name):
            lines[-1] = lines[-1][:-1] + "…"
        for i, line in enumerate(lines):
            draw.text((x, y + i * 28), line, font=font, fill=INK)

    def _save(self, img: Image.Image) -> Path:
        key = hashlib.sha1(f"{time.time_ns()}".encode()).hexdigest()[:12]
        path = self.out_dir / f"card-{key}.png"
        img.save(path, optimize=True)
        # 清理一天前生成的临时卡片
        cutoff = time.time() - 86400
        for old in self.out_dir.glob("card-*.png"):
            try:
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            except Exception:
                pass
        return path
