"""截图处理：压到合适尺寸再发给模型 / QQ。

不装 Pillow 也能跑（原图透传），装了自动降采样——能省一大笔图片 token。
"""

from __future__ import annotations

import base64
import io


def _pil():
    try:
        from PIL import Image  # type: ignore
    except ImportError:  # pragma: no cover - 取决于环境
        return None
    return Image


def prepare(png: bytes, *, max_width: int = 720, quality: int = 75) -> tuple[bytes, str]:
    """返回 (图片字节, mime)。没有 Pillow 时原样返回 PNG。"""
    if not png:
        return b"", "image/png"

    Image = _pil()
    if Image is None:
        return png, "image/png"

    try:
        with Image.open(io.BytesIO(png)) as img:
            img = img.convert("RGB")
            if img.width > max_width:
                ratio = max_width / float(img.width)
                img = img.resize((max_width, max(1, int(img.height * ratio))), Image.LANCZOS)
            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=quality, optimize=True)
        return buffer.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 - 图片坏了就退回原图，不要让整个任务失败
        return png, "image/png"


def to_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def data_url(data: bytes, mime: str = "image/jpeg") -> str:
    return f"data:{mime};base64,{to_base64(data)}"
